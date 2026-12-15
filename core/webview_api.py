"""
core/webview_api.py
Python API Bridge exposed to the Liquid Glass JavaScript frontend via pywebview.
Coordinates MIDI engine (with bounded LRU cache), background player worker,
library manager, persistent zero-allocation JS dispatcher queue, and native Tkinter overlay.
"""

import os
import re
import sys
import json
import ctypes
import base64
import random
import shutil
import threading
import time
import unicodedata
from collections import OrderedDict, deque
from ctypes import wintypes
from typing import Dict, Any, Optional, Set, Tuple
import webview

from core.input_driver import is_admin, play_chord_keys
from core.midi_engine import MidiEngine
from core.player_worker import (
    PlayerWorker,
    PlayerState,
    find_game_hwnd,
    restore_game_focus,
    scan_game_process,
    clamp_key_hold_ms,
    clamp_humanize_strum_ms,
    validate_humanize_max_fingers,
    PROCESS_QUERY_LIMITED_INFORMATION,
    STILL_ACTIVE,
)
from core.library_manager import LibraryManager, SongItem, SUPPORTED_EXTENSIONS, APP_DIR as _INITIAL_APP_DIR, DEFAULT_SONGS_DIR as _INITIAL_SONGS_DIR
from gui.floating_overlay import FloatingOverlay

MAX_ENGINE_LRU_SIZE = 8

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
advapi32 = ctypes.windll.advapi32
_DEFAULT_USER32 = user32

user32.IsZoomed.argtypes = [wintypes.HWND]
user32.IsZoomed.restype = wintypes.BOOL
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

PROCESS_QUERY_INFORMATION = 0x0400
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20

advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
advapi32.GetTokenInformation.restype = wintypes.BOOL


def is_process_elevated_blocked(pid: int) -> bool:
    """Return True if target PID is elevated (Admin) while current process is non-Admin (UIPI blocks input)."""
    if pid <= 0 or is_admin():
        return False
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not h_proc:
        return ctypes.GetLastError() == 5  # ERROR_ACCESS_DENIED -> elevated/protected target
    try:
        h_token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_token)):
            return ctypes.GetLastError() == 5
        try:
            elev = wintypes.DWORD()
            ret_len = wintypes.DWORD()
            if advapi32.GetTokenInformation(h_token, TOKEN_ELEVATION, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)):
                return bool(elev.value)
        finally:
            kernel32.CloseHandle(h_token)
    finally:
        kernel32.CloseHandle(h_proc)
    return False

# Win32 OpenFileName structure
class OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ('lStructSize', wintypes.DWORD),
        ('hwndOwner', wintypes.HWND),
        ('hInstance', wintypes.HINSTANCE),
        ('lpstrFilter', wintypes.LPCWSTR),
        ('lpstrCustomFilter', wintypes.LPWSTR),
        ('nMaxCustFilter', wintypes.DWORD),
        ('nFilterIndex', wintypes.DWORD),
        ('lpstrFile', wintypes.LPWSTR),
        ('nMaxFile', wintypes.DWORD),
        ('lpstrFileTitle', wintypes.LPWSTR),
        ('nMaxFileTitle', wintypes.DWORD),
        ('lpstrInitialDir', wintypes.LPCWSTR),
        ('lpstrTitle', wintypes.LPCWSTR),
        ('Flags', wintypes.DWORD),
        ('nFileOffset', wintypes.WORD),
        ('nFileExtension', wintypes.WORD),
        ('lpstrDefExt', wintypes.LPCWSTR),
        ('lCustData', wintypes.LPARAM),
        ('lpfnHook', wintypes.LPVOID),
        ('lpTemplateName', wintypes.LPCWSTR),
        ('pvReserved', wintypes.LPVOID),
        ('dwReserved', wintypes.DWORD),
        ('FlagsEx', wintypes.DWORD)
    ]


def pick_midi_file_win32() -> str:
    """Open Windows Explorer file picker for MIDI / TXT / JSON sheets."""
    custom_filter = (
        "All Supported Sheets (*.mid;*.midi;*.txt;*.json;*.skysheet)\0*.mid;*.midi;*.txt;*.json;*.skysheet\0"
        "MIDI Files (*.mid;*.midi)\0*.mid;*.midi\0"
        "Text & JSON Sheets (*.txt;*.json;*.skysheet)\0*.txt;*.json;*.skysheet\0"
        "All Files (*.*)\0*.*\0\0"
    )
    file_buffer = ctypes.create_unicode_buffer(1024)

    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.lpstrFilter = custom_filter
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(file_buffer, wintypes.LPWSTR)
    ofn.nMaxFile = 1024
    ofn.lpstrTitle = "Select Music Sheet (MIDI or TXT) to Import"
    ofn.Flags = 0x00080000 | 0x00001000 | 0x00000800 | 0x00000004

    if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
        return file_buffer.value
    return ""


class OverlayManager:
    """Thread-safe controller for pure-Tkinter In-Game Floating Overlay (lazy-initialized)."""
    def __init__(self, api: 'JsApi'):
        self._api = api
        self._root = None
        self._overlay: Optional[FloatingOverlay] = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._is_visible = False

    def _ensure_started(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            ready_evt = threading.Event()

            def _tk_loop():
                try:
                    import tkinter as tk
                    self._root = tk.Tk()
                    self._root.withdraw()
                    self._overlay = FloatingOverlay(
                        self._root,
                        self._api._player_worker,
                        on_next_song=self._api.play_next_song,
                        on_prev_song=self._api.play_prev_song,
                        on_speed_change=self._api.set_speed_from_overlay,
                        on_select_song=self._api.select_song_from_overlay,
                        on_toggle_humanize=self._api.toggle_humanize_from_overlay,
                        on_state_persist=self._api.save_overlay_state,
                        initial_state=self._api.get_overlay_initial_state()
                    )
                    self._overlay.withdraw()
                    ready_evt.set()
                    self._root.mainloop()
                except Exception as e:
                    print(f"Overlay initialization error: {e}")
                    ready_evt.set()

            self._thread = threading.Thread(target=_tk_loop, daemon=True)
            self._thread.start()
            ready_evt.wait(timeout=2.0)

    def toggle(self):
        self._ensure_started()
        if not self._root or not self._overlay:
            return

        def _do_toggle():
            try:
                if self._overlay.winfo_viewable():
                    self._overlay.hide_overlay()
                    self._is_visible = False
                else:
                    self._overlay.show_overlay()
                    self._is_visible = True
                    self.sync_full_state()
            except Exception:
                pass
        try:
            self._root.after(0, _do_toggle)
        except Exception:
            pass

    def sync_full_state(self):
        """Push complete state to overlay window immediately upon opening."""
        if not self._root or not self._overlay:
            return

        def _do_sync():
            try:
                song_title = self._api._current_song.title if self._api._current_song else "No Song Loaded"
                tot_dur = self._api._player_worker.total_duration
                cur_dur = self._api._player_worker.current_time
                state_val = self._api._player_worker.state.value
                speed_val = self._api._speed_val
                play_k = getattr(self._api._player_worker, 'hotkey_play', '1')
                stop_k = getattr(self._api._player_worker, 'hotkey_stop', '2')
                hum_en = getattr(self._api._player_worker, 'humanize_enabled', False)
                songs_tuples = [(s.id, s.title) for s in self._api._library_mgr.songs]
                self._overlay.sync_full_state(
                    song_title=song_title,
                    duration_sec=tot_dur,
                    current_sec=cur_dur,
                    state_str=state_val,
                    speed_val=speed_val,
                    hotkey_play=play_k,
                    hotkey_stop=stop_k,
                    humanize_enabled=hum_en,
                    songs=songs_tuples
                )
            except Exception as e:
                print(f"Overlay sync error: {e}")
        try:
            self._root.after(0, _do_sync)
        except Exception:
            pass

    def update_song_info(self, title: str, duration_sec: float, speed_val: float):
        if self._root and self._overlay:
            try:
                self._root.after(0, lambda: self._overlay.update_song_info(title, duration_sec, speed_val))
            except Exception:
                pass

    def update_progress(self, current_sec: float, total_sec: float):
        if self._root and self._overlay and self._is_visible:
            try:
                self._root.after(0, lambda: self._overlay.update_progress(current_sec, total_sec))
            except Exception:
                pass

    def update_state(self, state_str: str):
        if self._root and self._overlay and self._is_visible:
            try:
                self._root.after(0, lambda: self._overlay.update_state(state_str))
            except Exception:
                pass

    def update_hotkey_label(self, play_key: str, stop_key: str):
        if self._root and self._overlay:
            try:
                self._root.after(0, lambda: self._overlay.update_hotkey_label(play_key, stop_key))
            except Exception:
                pass

    def update_speed(self, speed_val: float):
        if self._root and self._overlay:
            try:
                self._root.after(0, lambda: self._overlay.update_speed(speed_val))
            except Exception:
                pass

    def update_humanize(self, enabled: bool):
        if self._root and self._overlay:
            try:
                self._root.after(0, lambda: self._overlay.update_humanize(enabled))
            except Exception:
                pass

    def update_song_list(self, songs: list):
        if self._root and self._overlay:
            try:
                self._root.after(0, lambda: self._overlay.update_song_list(songs))
            except Exception:
                pass

    def destroy(self):
        if self._root:
            try:
                self._root.after(0, self._root.destroy)
            except Exception:
                pass


class JsApi:
    def __init__(
        self,
        library_mgr: LibraryManager,
        player_worker: PlayerWorker,
        defer_bootstrap: bool = True,
        settings_file: Optional[str] = None
    ):
        self._library_mgr = library_mgr
        self._player_worker = player_worker
        self._settings_file: Optional[str] = settings_file
        self._song_prefs_file: Optional[str] = None

        # Auto-isolate settings & song_prefs when LibraryManager uses a non-default temporary directory
        import core.library_manager as _lm
        if (
            self._settings_file is None
            and getattr(self._player_worker, "_settings_file", None) is None
            and _lm.APP_DIR == _INITIAL_APP_DIR
            and getattr(library_mgr, "songs_dir", None)
            and os.path.normcase(os.path.abspath(library_mgr.songs_dir))
            != os.path.normcase(os.path.abspath(_INITIAL_SONGS_DIR))
        ):
            iso_root = os.path.dirname(os.path.abspath(library_mgr.songs_dir))
            self._settings_file = os.path.join(iso_root, "data", "settings.json")
            self._song_prefs_file = os.path.join(iso_root, "data", "song_prefs.json")

        if self._settings_file and getattr(self._player_worker, "_settings_file", None) != self._settings_file:
            self._player_worker._settings_file = self._settings_file
            self._player_worker._load_hotkey_settings()
        elif _lm.APP_DIR != _INITIAL_APP_DIR and getattr(self._player_worker, "_settings_file", None) is None:
            self._player_worker._load_hotkey_settings()
        self._midi_engine: Optional[MidiEngine] = None
        self._engine_cache: OrderedDict[Tuple[str, str, float], MidiEngine] = OrderedDict()
        self._current_song: Optional[SongItem] = None
        self._current_chords = []
        self._window: Optional[webview.Window] = None
        self._is_maximized: bool = False
        self._overlay = OverlayManager(self)
        self._f11_hook = None

        self._transpose_val: int = 0
        self._speed_val: float = 1.0
        self._playback_mode: str = "stop"
        self._shuffle_enabled: bool = False
        self._history_stack: deque = deque(maxlen=50)
        self._target_instrument: str = "genshin"
        self._track_states: Dict[int, bool] = {}
        self._overlay_state: Dict[str, Any] = {"x": 100, "y": 100, "opacity": 0.95, "compact": False}
        self._song_prefs: Dict[str, Dict[str, Any]] = {}
        self._settings_lock = threading.Lock()
        self._load_ui_settings()
        self._load_song_prefs()

        # Cached game process state for O(1) process checks
        self._cached_game_pid: int = 0
        self._cached_game_name: Optional[str] = None
        self._last_full_scan_ts: float = 0.0

        # Dedicated persistent GUI dispatcher thread (Tkinter) & persistent JS eval worker (zero per-frame thread spawn)
        self._progress_lock = threading.Lock()
        self._progress_event = threading.Event()
        self._pending_progress = None

        self._js_eval_event = threading.Event()
        self._js_progress_lock = threading.Lock()
        self._pending_js_progress: Optional[Tuple[float, float, list]] = None
        self._js_queue: deque = deque(maxlen=64)

        self._dispatcher_running = True
        self._gui_dispatcher_thread = threading.Thread(target=self._gui_dispatcher_loop, daemon=True)
        self._gui_dispatcher_thread.start()
        self._js_eval_thread = threading.Thread(target=self._js_eval_worker_loop, daemon=True)
        self._js_eval_thread.start()

        # Worker callbacks
        self._load_lock = threading.Lock()
        self._player_worker.on_progress = self._on_progress
        self._player_worker.on_state_change = self._on_state_change
        self._player_worker.on_finished = self._on_finished
        self._player_worker.on_speed_change = self._on_speed_changed_from_worker
        self._player_worker.on_empty_play = self._preload_default_song
        self._player_worker.on_safety_trigger = self._on_safety_trigger

        if defer_bootstrap:
            threading.Thread(target=self._deferred_hotkey_init, daemon=True).start()
        else:
            self._deferred_hotkey_init()

    def _preload_default_song(self):
        """Preload the first song into PlayerWorker so hotkeys (1/F8) work immediately on startup."""
        try:
            if not self._library_mgr.songs:
                self._library_mgr.refresh_library()
            if self._library_mgr.songs and self._current_song is None:
                self.load_song(self._library_mgr.songs[0].id, auto_play=False)
        except Exception as e:
            print(f"Preload default song error: {e}")

    def _deferred_hotkey_init(self):
        """Initialize global Win32 keyboard hooks and default song asynchronously off cold-start path."""
        try:
            import keyboard
            self._f11_hook = keyboard.add_hotkey('f11', self.launch_floating_overlay)
        except Exception as e:
            print(f"Could not bind F11 for overlay: {e}")
        try:
            self._player_worker.setup_hotkeys()
        except Exception as e:
            print(f"Deferred hotkey setup error: {e}")
        self._preload_default_song()

    def _get_settings_path(self) -> str:
        if self._settings_file:
            return self._settings_file
        pw_path = getattr(self._player_worker, "_settings_file", None)
        if pw_path:
            return pw_path
        import core.library_manager as _lm
        return os.path.join(_lm.APP_DIR, "data", "settings.json")

    def _load_ui_settings(self):
        """Restore persisted playback mode, shuffle, target instrument, and engine settings from settings.json."""
        try:
            settings_file = self._get_settings_path()
            if os.path.exists(settings_file):
                with open(settings_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                mode = data.get("playback_mode", "stop")
                if mode in ("stop", "loop", "next"):
                    self._playback_mode = mode
                self._shuffle_enabled = bool(data.get("shuffle_enabled", False))
                inst = data.get("target_instrument", "genshin")
                if inst in ("genshin", "sky", "sky_steam"):
                    self._target_instrument = inst
                ov = data.get("overlay_state")
                if isinstance(ov, dict):
                    self._overlay_state.update(ov)

                # Ensure PlayerWorker fields are also hydrated from this settings path
                with self._player_worker._lock:
                    if "key_hold_ms" in data:
                        self._player_worker.key_hold_ms = clamp_key_hold_ms(data["key_hold_ms"], default=26)
                    if "humanize_strum_ms" in data:
                        self._player_worker.humanize_strum_ms = clamp_humanize_strum_ms(data["humanize_strum_ms"], default=12)
                    if "humanize_max_fingers" in data:
                        self._player_worker.humanize_max_fingers = validate_humanize_max_fingers(data["humanize_max_fingers"], default=0)
                    if "humanize_enabled" in data:
                        self._player_worker.humanize_enabled = bool(data["humanize_enabled"])
                    if "humanize_mistake_enabled" in data:
                        self._player_worker.humanize_mistake_enabled = bool(data["humanize_mistake_enabled"])
                    if "humanize_error_rate" in data:
                        self._player_worker.humanize_error_rate = max(0.001, min(0.05, float(data["humanize_error_rate"])))
                    if "humanize_jitter_ms" in data:
                        self._player_worker.humanize_jitter_ms = max(0.0, min(30.0, float(data["humanize_jitter_ms"])))
                    if "genshin_only" in data or "genshin_window_only" in data:
                        self._player_worker.genshin_only = bool(data.get("genshin_only", data.get("genshin_window_only", False)))
                    if "auto_stop_on_esc" in data or "auto_stop_esc" in data:
                        self._player_worker.auto_stop_on_esc = bool(data.get("auto_stop_on_esc", data.get("auto_stop_esc", True)))
                    if "auto_pause_on_blur" in data or "auto_pause_blur" in data:
                        self._player_worker.auto_pause_on_blur = bool(data.get("auto_pause_on_blur", data.get("auto_pause_blur", False)))
        except Exception:
            pass

    def _get_song_prefs_path(self) -> str:
        if self._song_prefs_file:
            return self._song_prefs_file
        if self._settings_file:
            return os.path.join(os.path.dirname(os.path.abspath(self._settings_file)), "song_prefs.json")
        import core.library_manager as _lm
        return os.path.join(_lm.APP_DIR, "data", "song_prefs.json")

    def _load_song_prefs(self):
        """Load per-song remembered transpose, speed, and track selections from data/song_prefs.json."""
        try:
            prefs_file = self._get_song_prefs_path()
            if os.path.exists(prefs_file):
                with open(prefs_file, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    self._song_prefs = raw
        except Exception:
            self._song_prefs = {}

    def _save_song_prefs(self):
        """Persist per-song preferences cleanly."""
        with self._settings_lock:
            try:
                prefs_file = self._get_song_prefs_path()
                data_dir = os.path.dirname(prefs_file)
                if data_dir:
                    os.makedirs(data_dir, exist_ok=True)
                with open(prefs_file, "w", encoding="utf-8") as f:
                    json.dump(self._song_prefs, f, indent=2, ensure_ascii=False)
            except Exception as e:
                print(f"Error saving song_prefs: {e}")

    def _update_current_song_pref(self, **kwargs):
        if not self._current_song:
            return
        sid = self._current_song.id
        entry = self._song_prefs.get(sid)
        if not isinstance(entry, dict):
            entry = {}
            self._song_prefs[sid] = entry
        entry.update(kwargs)
        # Bound dictionary to 500 entries
        if len(self._song_prefs) > 500:
            first_key = next(iter(self._song_prefs))
            if first_key != sid:
                del self._song_prefs[first_key]
        self._save_song_prefs()

    def _save_ui_settings(self):
        """Persist UI, engine, and playback preferences into settings.json."""
        with self._settings_lock:
            try:
                settings_file = self._get_settings_path()
                data_dir = os.path.dirname(settings_file)
                if data_dir:
                    os.makedirs(data_dir, exist_ok=True)
                data = {}
                if os.path.exists(settings_file):
                    try:
                        with open(settings_file, "r", encoding="utf-8") as f:
                            loaded = json.load(f)
                            if isinstance(loaded, dict):
                                data = loaded
                    except Exception:
                        data = {}
                data["playback_mode"] = self._playback_mode
                data["shuffle_enabled"] = self._shuffle_enabled
                data["target_instrument"] = self._target_instrument
                data["key_hold_ms"] = clamp_key_hold_ms(self._player_worker.key_hold_ms, default=26)
                data["humanize_strum_ms"] = clamp_humanize_strum_ms(self._player_worker.humanize_strum_ms, default=12)
                data["humanize_max_fingers"] = validate_humanize_max_fingers(self._player_worker.humanize_max_fingers, default=0)
                data["humanize_enabled"] = bool(self._player_worker.humanize_enabled)
                data["humanize_mistake_enabled"] = bool(self._player_worker.humanize_mistake_enabled)
                data["humanize_error_rate"] = float(self._player_worker.humanize_error_rate)
                data["humanize_jitter_ms"] = float(self._player_worker.humanize_jitter_ms)
                data["genshin_only"] = bool(self._player_worker.genshin_only)
                data["auto_stop_on_esc"] = bool(self._player_worker.auto_stop_on_esc)
                data["auto_pause_on_blur"] = bool(self._player_worker.auto_pause_on_blur)
                data["overlay_state"] = self._overlay_state
                with open(settings_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
            except Exception as e:
                print(f"Error saving UI settings: {e}")

    def _persist_all_settings(self):
        """Persist worker & UI settings while honoring mocked persistence hooks in unit tests."""
        self._player_worker.save_hotkey_settings()
        self._save_ui_settings()

    def get_overlay_initial_state(self) -> Dict[str, Any]:
        st = dict(self._overlay_state)
        st["humanize"] = self._player_worker.humanize_enabled
        return st

    def save_overlay_state(self, state_dict: Dict[str, Any]):
        if isinstance(state_dict, dict):
            self._overlay_state.update(state_dict)
            self._save_ui_settings()

    def select_song_from_overlay(self, song_id: str):
        """Load & auto-play a song picked from the in-game floating overlay popup."""
        info = self.load_song(song_id, auto_play=True)
        if self._current_song:
            s = self._current_song
            payload = json.dumps({
                "id": s.id,
                "title": s.title,
                "artist_or_game": s.artist_or_game,
                "category": s.category,
                "bpm": s.bpm,
                "note_count": s.note_count,
                "duration_seconds": s.duration_seconds,
                "recommended_transpose": info.get("recommended_transpose", self._transpose_val),
                "speed": info.get("speed", self._speed_val),
                "tracks": info.get("tracks", [])
            }, ensure_ascii=False)
            self._enqueue_js(f"if (window.onSongLoadedFromPython) window.onSongLoadedFromPython({payload});")

    def toggle_humanize_from_overlay(self, enabled: bool):
        """Sync humanize toggle clicked on the in-game overlay with PlayerWorker and main Studio UI."""
        cfg = self._player_worker.set_humanize(enabled)
        payload = json.dumps(cfg)
        self._enqueue_js(f"if (window.onHumanizeChangedFromOverlay) window.onHumanizeChangedFromOverlay({payload});")

    def _on_safety_trigger(self, reason: str):
        """Notify frontend when ESC or Alt-Tab safety guard halts playback."""
        safe_reason = "esc" if reason == "esc" else "alt_tab"
        self._enqueue_js(f"if (window.onSafetyTriggered) window.onSafetyTriggered('{safe_reason}');")

    def _build_settings_dict(self) -> Dict[str, Any]:
        """Build unified engine & startup settings snapshot."""
        jit = self._player_worker.humanize_jitter_ms
        jit_out = int(jit) if float(jit).is_integer() else float(jit)
        return {
            "key_hold_ms": clamp_key_hold_ms(self._player_worker.key_hold_ms, default=26),
            "humanize_strum_ms": clamp_humanize_strum_ms(self._player_worker.humanize_strum_ms, default=12),
            "humanize_max_fingers": validate_humanize_max_fingers(self._player_worker.humanize_max_fingers, default=0),
            "genshin_only": bool(self._player_worker.genshin_only),
            "genshin_window_only": bool(self._player_worker.genshin_only),
            "auto_stop_esc": bool(self._player_worker.auto_stop_on_esc),
            "auto_stop_on_esc": bool(self._player_worker.auto_stop_on_esc),
            "auto_pause_blur": bool(self._player_worker.auto_pause_on_blur),
            "auto_pause_on_blur": bool(self._player_worker.auto_pause_on_blur),
            "humanize_enabled": bool(self._player_worker.humanize_enabled),
            "humanize_jitter_ms": jit_out,
            "humanize_mistake_enabled": bool(self._player_worker.humanize_mistake_enabled),
            "humanize_error_rate": float(self._player_worker.humanize_error_rate),
            "playback_mode": self._playback_mode,
            "shuffle_enabled": bool(self._shuffle_enabled),
            "target_instrument": self._target_instrument,
            "speed": float(self._speed_val),
        }

    def get_initial_state(self) -> Dict[str, Any]:
        """Return initial startup & engine settings hydrated from settings.json."""
        cfg = self._build_settings_dict()
        state = dict(cfg)
        state["is_admin"] = is_admin()
        state["hotkeys"] = self.get_hotkeys()
        state["settings"] = cfg
        return state

    def get_engine_settings(self) -> Dict[str, Any]:
        """Return persisted engine & transport preferences for UI synchronization."""
        return self._build_settings_dict()

    def _enqueue_js(self, js_code: str):
        """Enqueue JS code onto the persistent eval worker thread without spawning new threads."""
        if not self._window or not self._dispatcher_running:
            return
        self._js_queue.append(js_code)
        self._js_eval_event.set()

    def _on_speed_changed_from_worker(self, speed: float):
        self._speed_val = speed
        if self._overlay:
            self._overlay.update_speed(speed)
        self._enqueue_js(f"if (window.onSpeedChangedFromHotkey) window.onSpeedChangedFromHotkey({speed:.2f});")

    def set_window(self, window: webview.Window):
        self._window = window

    def get_library_data(self) -> Dict[str, Any]:
        """Return all indexed songs to JS."""
        if not self._library_mgr.songs:
            self._library_mgr.refresh_library()
        songs_data = [
            {
                "id": s.id,
                "title": s.title,
                "artist_or_game": s.artist_or_game,
                "category": s.category,
                "filepath": s.filepath,
                "duration_seconds": s.duration_seconds,
                "bpm": s.bpm,
                "note_count": s.note_count,
                "is_favorite": s.is_favorite,
                "is_custom": s.is_custom,
                "can_delete": s.can_delete
            }
            for s in self._library_mgr.songs
        ]
        return {
            "songs": songs_data,
            "is_admin": is_admin()
        }

    def get_playback_state(self) -> Dict[str, Any]:
        """Fast state snapshot for client-side polling and time synchronization."""
        return {
            "is_playing": self._player_worker.state == PlayerState.PLAYING,
            "is_paused": self._player_worker.state == PlayerState.PAUSED,
            "current_time": self._player_worker.current_time,
            "total_duration": self._player_worker.total_duration,
            "speed": self._speed_val,
            "current_song": {
                "id": self._current_song.id,
                "title": self._current_song.title,
                "duration_seconds": self._current_song.duration_seconds
            } if self._current_song else None
        }

    def _is_pid_running(self, pid: int) -> bool:
        """O(1) Win32 kernel check if a cached process ID is still alive."""
        if pid <= 0:
            return False
        h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h_proc:
            return False
        exit_code = wintypes.DWORD()
        ok = kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code))
        kernel32.CloseHandle(h_proc)
        return bool(ok and exit_code.value == STILL_ACTIVE)

    def get_game_status(self, force_scan: bool = False) -> Dict[str, Any]:
        """
        Detect running Genshin Impact or Sky COTL process in <0.5ms using pure Win32 ctypes
        (FindWindowW / EnumWindows / OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) / QueryFullProcessImageNameW)
        with zero subprocess / tasklist overhead.
        """
        if not force_scan and self._cached_game_pid and self._cached_game_name and self._is_pid_running(self._cached_game_pid):
            return {
                "connected": True,
                "process_name": self._cached_game_name,
                "pid": self._cached_game_pid,
                "uipi_blocked": is_process_elevated_blocked(self._cached_game_pid),
                "is_admin": is_admin()
            }

        scan_res = scan_game_process(force_scan=force_scan)
        if scan_res.get("connected") and scan_res.get("pid"):
            pid = int(scan_res["pid"])
            detected_game = str(scan_res["process_name"] or "GenshinImpact.exe")
            self._cached_game_pid = pid
            self._cached_game_name = detected_game
            return {
                "connected": True,
                "process_name": detected_game,
                "pid": pid,
                "uipi_blocked": is_process_elevated_blocked(pid),
                "is_admin": is_admin()
            }

        self._cached_game_pid = 0
        self._cached_game_name = None
        return {
            "connected": False,
            "process_name": "Chưa phát hiện Game",
            "pid": 0,
            "uipi_blocked": False,
            "is_admin": is_admin()
        }

    def toggle_pin_window(self) -> Dict[str, Any]:
        """Toggle always-on-top state for the main application window."""
        try:
            if self._window:
                current = getattr(self._window, 'on_top', False)
                self._window.on_top = not current
                return {"success": True, "on_top": self._window.on_top}
        except Exception as e:
            print("Pin window error:", e)
        return {"success": False, "on_top": False}

    def _get_or_create_engine(self, filepath: str, instrument: str) -> MidiEngine:
        """Retrieve a parsed MidiEngine from bounded LRU cache or parse and cache it."""
        try:
            mtime = os.path.getmtime(filepath)
        except Exception:
            mtime = 0.0
        cache_key = (filepath, instrument, mtime)
        cached_eng = self._engine_cache.get(cache_key)
        if cached_eng is not None:
            self._engine_cache.move_to_end(cache_key)
            return cached_eng

        eng = MidiEngine(filepath, target_instrument=instrument)
        self._engine_cache[cache_key] = eng
        self._engine_cache.move_to_end(cache_key)
        while len(self._engine_cache) > MAX_ENGINE_LRU_SIZE:
            self._engine_cache.popitem(last=False)
        return eng

    def load_song(self, song_id: str, auto_play: bool = False) -> Dict[str, Any]:
        with self._load_lock:
            raw_query = str(song_id or '')
            songs_snapshot = self._library_mgr.songs
            target_song = None

            # Fast O(N) exact ID lookup without Unicode normalization overhead
            for s in songs_snapshot:
                if s.id == raw_query:
                    target_song = s
                    break

            if not target_song:
                clean_target = unicodedata.normalize('NFC', raw_query).strip().lower()
                if clean_target.endswith(SUPPORTED_EXTENSIONS):
                    clean_target = os.path.splitext(clean_target)[0]

                norm_pairs = []
                for s in songs_snapshot:
                    sid_norm = unicodedata.normalize('NFC', s.id).strip().lower()
                    stitle_norm = unicodedata.normalize('NFC', s.title).strip().lower()
                    if sid_norm == clean_target or stitle_norm == clean_target:
                        target_song = s
                        break
                    norm_pairs.append((s, sid_norm, stitle_norm))

                if not target_song and clean_target:
                    for s, sid_norm, stitle_norm in norm_pairs:
                        if clean_target in sid_norm or sid_norm in clean_target or clean_target in stitle_norm or stitle_norm in clean_target:
                            target_song = s
                            break

            if not target_song:
                print(f"Warning: load_song could not find song with id '{song_id}'")
                return {}

            # If already preloaded and actively playing/paused, do not interrupt during cold UI boot
            if (
                not auto_play
                and self._current_song is not None
                and self._current_song.id == target_song.id
                and self._midi_engine is not None
                and self._player_worker.state != PlayerState.STOPPED
            ):
                tracks_info = [
                    {"index": trk.index, "name": trk.name, "channel": trk.channel, "note_count": trk.note_count, "enabled": self._track_states.get(trk.index, trk.enabled)}
                    for trk in self._midi_engine.tracks
                ]
                return {
                    "recommended_transpose": self._transpose_val,
                    "duration": self._player_worker.total_duration,
                    "tracks": tracks_info
                }

            self._current_song = target_song
            self._player_worker.stop()
            self._midi_engine = self._get_or_create_engine(target_song.filepath, self._target_instrument)

            if target_song.filepath.lower().endswith(('.txt', '.json', '.skysheet')):
                default_trans = 0
            else:
                default_trans = getattr(self._midi_engine, 'recommended_transpose', 0)

            saved_pref = self._song_prefs.get(target_song.id)
            if isinstance(saved_pref, dict):
                self._transpose_val = int(saved_pref.get("transpose", default_trans))
                if "speed" in saved_pref:
                    self._speed_val = max(0.1, min(4.0, float(saved_pref["speed"])))
                disabled_set = set(saved_pref.get("disabled_tracks", []))
                candidate_states = {
                    trk.index: (False if trk.index in disabled_set else trk.enabled)
                    for trk in self._midi_engine.tracks
                }
                if any(candidate_states.values()):
                    self._track_states = candidate_states
                else:
                    self._track_states = {trk.index: trk.enabled for trk in self._midi_engine.tracks}
            else:
                self._transpose_val = default_trans
                self._track_states = {trk.index: trk.enabled for trk in self._midi_engine.tracks}

            self._recompile()

            if auto_play:
                self._player_worker.play()

            if self._overlay:
                self._overlay.update_song_info(target_song.title, self._player_worker.total_duration, self._speed_val)

            tracks_info = [
                {"index": trk.index, "name": trk.name, "channel": trk.channel, "note_count": trk.note_count, "enabled": self._track_states.get(trk.index, trk.enabled)}
                for trk in self._midi_engine.tracks
            ]

            return {
                "recommended_transpose": self._transpose_val,
                "speed": self._speed_val,
                "duration": self._player_worker.total_duration,
                "tracks": tracks_info
            }

    def _recompile(self):
        if not self._midi_engine:
            return

        enabled_tracks: Set[int] = {idx for idx, en in self._track_states.items() if en}
        self._current_chords = self._midi_engine.get_playable_chords(
            transpose_semitones=self._transpose_val,
            handle_accidentals='nearest',
            enabled_tracks=enabled_tracks,
            speed_factor=1.0,
            instrument=self._target_instrument
        )
        was_playing = (self._player_worker.state == PlayerState.PLAYING)
        was_paused = (self._player_worker.state == PlayerState.PAUSED)
        current_pos = self._player_worker.current_time

        self._player_worker.set_chords(self._current_chords, self._midi_engine.duration_seconds)
        self._player_worker.set_speed(self._speed_val)

        if was_playing:
            self._player_worker.play(current_pos)
        elif was_paused:
            self._player_worker.seek(current_pos)

    def toggle_play_pause(self):
        if self._player_worker.state == PlayerState.PLAYING:
            self._player_worker.pause()
        elif self._player_worker.state == PlayerState.PAUSED:
            self._player_worker.resume()
            self.refocus_game()
        else:
            self._player_worker.play()
            self.refocus_game()

    def play(self):
        self._player_worker.play()
        self.refocus_game()

    def pause(self):
        self._player_worker.pause()

    def stop_playback(self):
        self._player_worker.stop()
        self._enqueue_js("if (window.onPlaybackProgress) window.onPlaybackProgress(0, 0, []);")

    def panic_kill(self):
        """Emergency stop exposed to JS HUD Panic button."""
        self._player_worker.panic_kill()
        self._enqueue_js("if (window.onPlaybackProgress) window.onPlaybackProgress(0, 0, []);")
        return {"success": True}

    def seek(self, seconds: float):
        self._player_worker.seek(seconds)

    def play_next_song(self):
        songs = self._library_mgr.songs
        if not songs:
            return
        cur_idx = 0
        if self._current_song:
            for i, s in enumerate(songs):
                if s.id == self._current_song.id:
                    cur_idx = i
                    break
            if self._shuffle_enabled:
                self._history_stack.append(self._current_song.id)

        if self._shuffle_enabled and len(songs) > 1:
            candidates = [i for i in range(len(songs)) if i != cur_idx]
            next_idx = random.choice(candidates)
        else:
            next_idx = (cur_idx + 1) % len(songs)

        next_song = songs[next_idx]
        self.load_song(next_song.id, auto_play=True)
        payload = json.dumps({
            "id": next_song.id,
            "title": next_song.title,
            "artist_or_game": next_song.artist_or_game,
            "category": next_song.category,
            "bpm": next_song.bpm,
            "note_count": next_song.note_count,
            "duration_seconds": next_song.duration_seconds
        }, ensure_ascii=False)
        self._enqueue_js(f"if (window.onSongLoadedFromPython) window.onSongLoadedFromPython({payload});")

    def play_prev_song(self):
        songs = self._library_mgr.songs
        if not songs:
            return

        prev_song = None
        if self._shuffle_enabled and self._history_stack:
            while self._history_stack:
                prev_id = self._history_stack.pop()
                for s in songs:
                    if s.id == prev_id:
                        prev_song = s
                        break
                if prev_song:
                    break

        if prev_song is None:
            cur_idx = 0
            if self._current_song:
                for i, s in enumerate(songs):
                    if s.id == self._current_song.id:
                        cur_idx = i
                        break
            prev_idx = (cur_idx - 1 + len(songs)) % len(songs)
            prev_song = songs[prev_idx]

        self.load_song(prev_song.id, auto_play=True)
        payload = json.dumps({
            "id": prev_song.id,
            "title": prev_song.title,
            "artist_or_game": prev_song.artist_or_game,
            "category": prev_song.category,
            "bpm": prev_song.bpm,
            "note_count": prev_song.note_count,
            "duration_seconds": prev_song.duration_seconds
        }, ensure_ascii=False)
        self._enqueue_js(f"if (window.onSongLoadedFromPython) window.onSongLoadedFromPython({payload});")

    def set_playback_mode(self, mode: str) -> Dict[str, Any]:
        """Set playback mode: 'stop' (single song), 'loop' (repeat current), or 'next' (auto advance)."""
        if mode in ("stop", "loop", "next"):
            self._playback_mode = mode
            self._save_ui_settings()
            return {"success": True, "mode": self._playback_mode}
        return {"success": False, "mode": self._playback_mode}

    def set_shuffle(self, enabled: bool) -> Dict[str, Any]:
        """Toggle random shuffle order for Next track and auto-advance."""
        self._shuffle_enabled = bool(enabled)
        if not self._shuffle_enabled:
            self._history_stack.clear()
        self._save_ui_settings()
        return {"success": True, "shuffle_enabled": self._shuffle_enabled}

    def set_target_instrument(self, instrument: str) -> Dict[str, Any]:
        """Change instrument layout: 'genshin', 'sky', or 'sky_steam'."""
        if instrument in ("genshin", "sky", "sky_steam"):
            self._target_instrument = instrument
            self._save_ui_settings()
            rec = 0
            if self._midi_engine and self._current_song:
                if self._current_song.filepath.lower().endswith(('.txt', '.json', '.skysheet')):
                    self._midi_engine = self._get_or_create_engine(self._current_song.filepath, self._target_instrument)
                    rec = 0
                else:
                    rec = self._midi_engine.calculate_best_transpose(instrument=self._target_instrument)
                self._transpose_val = rec
                self._recompile()
            return {
                "success": True,
                "instrument": self._target_instrument,
                "recommended_transpose": rec
            }
        return {"success": False, "instrument": self._target_instrument, "recommended_transpose": 0}

    def get_target_instrument(self) -> str:
        return self._target_instrument

    def toggle_favorite(self, song_id: str) -> bool:
        return self._library_mgr.toggle_favorite(song_id)

    def set_transpose(self, val: int):
        new_val = int(val)
        if new_val == self._transpose_val:
            return
        self._transpose_val = new_val
        self._update_current_song_pref(transpose=self._transpose_val)
        self._recompile()

    def auto_transpose(self) -> int:
        if self._midi_engine:
            if self._current_song and self._current_song.filepath.lower().endswith(('.txt', '.json', '.skysheet')):
                best = 0
            else:
                best = self._midi_engine.calculate_best_transpose(instrument=self._target_instrument)
            if best != self._transpose_val:
                self._transpose_val = best
                self._recompile()
            self._update_current_song_pref(transpose=best)
            return best
        return 0

    def set_speed(self, speed: float):
        self._speed_val = max(0.1, min(4.0, float(speed)))
        self._player_worker.set_speed(self._speed_val)
        self._update_current_song_pref(speed=self._speed_val)
        if self._overlay:
            self._overlay.update_speed(self._speed_val)
        if self._player_worker.state == PlayerState.PLAYING:
            restore_game_focus()

    def refocus_game(self) -> Dict[str, Any]:
        """Restore foreground window focus to the game."""
        def _bg_refocus():
            time.sleep(0.05)
            try:
                restore_game_focus()
            except Exception:
                pass
        threading.Thread(target=_bg_refocus, daemon=True).start()
        return {"success": True}

    def set_speed_from_overlay(self, speed: float):
        """Called when user clicks speed badge on floating overlay."""
        self.set_speed(speed)
        self._enqueue_js(f"if (window.onSpeedChangedFromOverlay) window.onSpeedChangedFromOverlay({self._speed_val});")

    def set_genshin_only(self, val: bool) -> Dict[str, Any]:
        self._player_worker.genshin_only = bool(val)
        self._persist_all_settings()
        return {"success": True, "genshin_only": self._player_worker.genshin_only}

    def set_genshin_window_only(self, val: bool) -> Dict[str, Any]:
        """Set Window Guard (only type keys when game window is focused) and persist."""
        self._player_worker.genshin_only = bool(val)
        self._persist_all_settings()
        return {
            "status": "ok",
            "success": True,
            "genshin_only": self._player_worker.genshin_only,
            "genshin_window_only": self._player_worker.genshin_only,
        }

    def set_auto_stop_esc(self, val: bool) -> Dict[str, Any]:
        self._player_worker.auto_stop_on_esc = bool(val)
        self._persist_all_settings()
        return {"success": True, "auto_stop_on_esc": self._player_worker.auto_stop_on_esc}

    def set_auto_pause_blur(self, val: bool) -> Dict[str, Any]:
        self._player_worker.auto_pause_on_blur = bool(val)
        self._persist_all_settings()
        return {"success": True, "auto_pause_on_blur": self._player_worker.auto_pause_on_blur}

    def set_key_hold_duration(self, ms: Any) -> Dict[str, Any]:
        """Clamp key hold duration to 15..80ms, update PlayerWorker, and persist."""
        val = clamp_key_hold_ms(ms, default=26)
        with self._player_worker._lock:
            self._player_worker.key_hold_ms = val
        self._persist_all_settings()
        return {"status": "ok", "key_hold_ms": val}

    def set_humanize_strum(self, ms: Any) -> Dict[str, Any]:
        """Clamp chord strum spread to 0..35ms, update PlayerWorker, and persist."""
        val = clamp_humanize_strum_ms(ms, default=12)
        with self._player_worker._lock:
            self._player_worker.humanize_strum_ms = val
        self._persist_all_settings()
        return {"status": "ok", "humanize_strum_ms": val}

    def set_humanize_max_fingers(self, max_fingers: Any) -> Dict[str, Any]:
        """Validate max human fingers in {0, 2, 3, 4, 6} (default 0), update PlayerWorker, and persist."""
        val = validate_humanize_max_fingers(max_fingers, default=0)
        with self._player_worker._lock:
            self._player_worker.humanize_max_fingers = val
        self._persist_all_settings()
        return {"status": "ok", "humanize_max_fingers": val}

    def apply_engine_preset(self, preset_name: str) -> Dict[str, Any]:
        """Apply one-click engine preset ('natural', 'competitive', 'practice', 'reset') and persist."""
        name = str(preset_name or "").strip().lower()
        presets = {
            "natural": {
                "humanize_enabled": True,
                "humanize_jitter_ms": 10.0,
                "humanize_strum_ms": 12,
                "humanize_max_fingers": 0,
                "humanize_mistake_enabled": False,
                "key_hold_ms": 26,
            },
            "competitive": {
                "humanize_enabled": False,
                "humanize_jitter_ms": 4.0,
                "humanize_strum_ms": 0,
                "humanize_max_fingers": 6,
                "humanize_mistake_enabled": False,
                "key_hold_ms": 24,
            },
            "practice": {
                "humanize_enabled": True,
                "humanize_jitter_ms": 16.0,
                "humanize_strum_ms": 18,
                "humanize_max_fingers": 3,
                "humanize_mistake_enabled": True,
                "humanize_error_rate": 0.012,
                "key_hold_ms": 32,
            },
            "reset": {
                "humanize_enabled": True,
                "humanize_jitter_ms": 10.0,
                "humanize_strum_ms": 12,
                "humanize_max_fingers": 0,
                "humanize_mistake_enabled": False,
                "humanize_error_rate": 0.005,
                "key_hold_ms": 26,
                "auto_stop_on_esc": True,
                "auto_pause_on_blur": False,
                "genshin_only": False,
            },
        }
        cfg = presets.get(name)
        if cfg is None:
            return {"status": "error", "settings": self._build_settings_dict()}

        with self._player_worker._lock:
            self._player_worker.humanize_enabled = bool(cfg["humanize_enabled"])
            self._player_worker.humanize_jitter_ms = float(cfg["humanize_jitter_ms"])
            self._player_worker.humanize_strum_ms = int(cfg["humanize_strum_ms"])
            self._player_worker.humanize_max_fingers = int(cfg["humanize_max_fingers"])
            self._player_worker.humanize_mistake_enabled = bool(cfg["humanize_mistake_enabled"])
            if "humanize_error_rate" in cfg:
                self._player_worker.humanize_error_rate = float(cfg["humanize_error_rate"])
            self._player_worker.key_hold_ms = int(cfg["key_hold_ms"])
            if "auto_stop_on_esc" in cfg:
                self._player_worker.auto_stop_on_esc = bool(cfg["auto_stop_on_esc"])
            if "auto_pause_on_blur" in cfg:
                self._player_worker.auto_pause_on_blur = bool(cfg["auto_pause_on_blur"])
            if "genshin_only" in cfg:
                self._player_worker.genshin_only = bool(cfg["genshin_only"])

        if self._overlay:
            self._overlay.update_humanize(bool(self._player_worker.humanize_enabled))
        self._persist_all_settings()
        return {"status": "ok", "settings": self._build_settings_dict()}

    def set_humanize(
        self,
        enabled: bool,
        error_rate: Optional[float] = None,
        jitter_ms: Optional[float] = None,
        mistake_enabled: Optional[bool] = None,
        strum_ms: Optional[float] = None,
        max_fingers: Optional[int] = None
    ) -> Dict[str, Any]:
        """Update humanization hand-physics settings (independent from mistake simulation)."""
        res = self._player_worker.set_humanize(
            enabled,
            error_rate=error_rate,
            jitter_ms=jitter_ms,
            strum_ms=strum_ms,
            mistake_enabled=mistake_enabled,
            max_fingers=max_fingers
        )
        self._save_ui_settings()
        if self._overlay:
            self._overlay.update_humanize(bool(enabled))
        return res

    def set_humanize_mistake(self, enabled: bool, error_rate: Optional[float] = None) -> Dict[str, Any]:
        """Toggle independent occasional wrong-note / fat-finger simulation."""
        res = self._player_worker.set_humanize_mistake(enabled, error_rate=error_rate)
        self._save_ui_settings()
        return res

    def get_humanize_settings(self) -> Dict[str, Any]:
        """Return humanization & mistake simulation settings."""
        return self._player_worker.get_humanize_settings()

    def toggle_track(self, track_idx: int, enabled: bool):
        self._track_states[track_idx] = enabled
        disabled_list = [idx for idx, en in self._track_states.items() if not en]
        self._update_current_song_pref(disabled_tracks=disabled_list)
        self._recompile()

    def press_key_manually(self, key_char: str):
        play_chord_keys([key_char], hold_duration_ms=30)

    def _evict_engine_cache_for_path(self, target_path: str):
        norm = os.path.abspath(target_path)
        for k in [k for k in self._engine_cache if os.path.abspath(k[0]) == norm]:
            del self._engine_cache[k]

    def _sync_overlay_songs(self):
        if self._overlay:
            self._overlay.update_song_list([(s.id, s.title) for s in self._library_mgr.songs])

    def save_text_sheet(self, title: str, content: str, bpm: float = 120.0) -> Dict[str, Any]:
        """Save pasted text/JSON sheet or recorded live performance directly into imported_songs/."""
        try:
            raw_content = (content or "").strip()
            if not raw_content:
                return {"success": False, "error": "Nội dung sheet đang trống"}

            safe_bpm = max(20.0, min(600.0, float(bpm or 120.0)))
            clean_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', (title or "").strip()).strip(' ._')
            if not clean_title:
                clean_title = f"Sheet_{int(time.time())}"

            is_json = (raw_content.startswith('{') and raw_content.endswith('}')) or (
                raw_content.startswith('[') and raw_content.endswith(']')
            )
            ext = ".json" if is_json else ".txt"
            if clean_title.lower().endswith(SUPPORTED_EXTENSIONS):
                clean_title = os.path.splitext(clean_title)[0].strip()

            final_text = raw_content
            if not is_json and not re.search(r'(?:bpm|tempo|speed|nhịp|tốc độ)\s*[:=]', raw_content, re.IGNORECASE):
                final_text = f"BPM: {int(round(safe_bpm))}\n{raw_content}"

            os.makedirs(self._library_mgr.imported_dir, exist_ok=True)
            fname = f"{clean_title}{ext}"
            dest = os.path.join(self._library_mgr.imported_dir, fname)
            with open(dest, "w", encoding="utf-8") as f:
                f.write(final_text)

            self._evict_engine_cache_for_path(dest)
            eng = MidiEngine(dest, target_instrument=self._target_instrument)
            if not eng.raw_notes:
                try:
                    os.remove(dest)
                except Exception:
                    pass
                return {"success": False, "error": "Không nhận diện được nốt nhạc hợp lệ trong nội dung đã nhập"}

            self._library_mgr.refresh_library()
            self._sync_overlay_songs()
            song_id = unicodedata.normalize('NFC', os.path.splitext(fname)[0]).strip()
            return {
                "success": True,
                "path": dest,
                "filename": fname,
                "song_id": song_id,
                "note_count": len(eng.raw_notes),
                "duration": round(eng.duration_seconds, 1)
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def import_midi_file(self) -> Dict[str, Any]:
        """Open native Win32 File Dialog to select MIDI file."""
        filepath = pick_midi_file_win32()
        if filepath and os.path.exists(filepath):
            fname = os.path.basename(filepath)
            dest = os.path.join(self._library_mgr.imported_dir, fname)
            if os.path.abspath(filepath) != os.path.abspath(dest):
                shutil.copyfile(filepath, dest)
            self._evict_engine_cache_for_path(dest)
            self._library_mgr.refresh_library()
            self._sync_overlay_songs()
            song_id = unicodedata.normalize('NFC', os.path.splitext(fname)[0]).strip()
            return {"success": True, "path": dest, "filename": fname, "song_id": song_id}
        return {"success": False}

    def import_midi_base64(self, filename: str, base64_str: str) -> Dict[str, Any]:
        """Import MIDI or TXT file directly via HTML5 file reader / drag and drop."""
        try:
            raw_bytes = base64.b64decode(base64_str)
            fname = os.path.basename(filename)
            if not fname.lower().endswith(SUPPORTED_EXTENSIONS):
                fname += ".mid"
            dest = os.path.join(self._library_mgr.imported_dir, fname)
            with open(dest, 'wb') as f:
                f.write(raw_bytes)
            self._evict_engine_cache_for_path(dest)
            self._library_mgr.refresh_library()
            self._sync_overlay_songs()
            song_id = unicodedata.normalize('NFC', os.path.splitext(fname)[0]).strip()
            return {"success": True, "path": dest, "filename": fname, "song_id": song_id}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_song(self, song_id: str) -> Dict[str, Any]:
        """Delete a song file permanently, evict from engine cache, and refresh library."""
        if self._current_song and self._current_song.id == song_id:
            target_path = self._current_song.filepath
            self.stop_playback()
            self._current_song = None
            self._midi_engine = None
            self._current_chords = []
            for k in [k for k in self._engine_cache if k[0] == target_path]:
                del self._engine_cache[k]
        if song_id in self._song_prefs:
            del self._song_prefs[song_id]
            self._save_song_prefs()
        success = self._library_mgr.delete_song(song_id)
        self._sync_overlay_songs()
        return {"success": success}

    def open_imported_folder(self) -> Dict[str, Any]:
        """Open imported_songs folder in Windows Explorer."""
        success = self._library_mgr.open_imported_folder()
        return {"success": success}

    def launch_floating_overlay(self):
        """Open or toggle the always-on-top in-game floating overlay directly on the screen."""
        if self._overlay:
            self._overlay.toggle()
        return {"success": True}

    def restart_as_admin(self):
        """Relaunch the application with Administrator privileges when UIPI blocks elevated games."""
        if is_admin():
            return {"success": True, "already_admin": True}
        try:
            exe = sys.executable
            workdir = os.path.dirname(os.path.abspath(sys.argv[0]))
            if getattr(sys, 'frozen', False):
                params = ""
            else:
                script_path = os.path.abspath(sys.argv[0])
                params = f'"{script_path}"'
            ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, workdir, 1)
            if ret > 32:
                self.close_window()
                return {"success": True}
            return {"success": False, "error": "UAC cancelled"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_hotkeys(self) -> Dict[str, str]:
        """Return currently active hotkeys."""
        return {
            "play": self._player_worker.hotkey_play,
            "stop": self._player_worker.hotkey_stop,
            "pause": self._player_worker.hotkey_pause,
            "speed_down": getattr(self._player_worker, 'hotkey_speed_down', '['),
            "speed_up": getattr(self._player_worker, 'hotkey_speed_up', ']'),
            "speed_reset": getattr(self._player_worker, 'hotkey_speed_reset', '\\')
        }

    def save_hotkeys(
        self,
        play_key: str,
        stop_key: str,
        pause_key: str = "",
        speed_down_key: str = "",
        speed_up_key: str = "",
        speed_reset_key: str = ""
    ) -> Dict[str, Any]:
        """Update hotkey configuration."""
        res = self._player_worker.update_hotkeys(
            play_key, stop_key, pause_key, speed_down_key, speed_up_key, speed_reset_key
        )
        if self._overlay and hasattr(self._overlay, "update_hotkey_label"):
            self._overlay.update_hotkey_label(play_key, stop_key)
        return res

    def minimize_window(self):
        if self._window:
            self._window.minimize()

    def _resolve_window_hwnd(self) -> int:
        """Resolve the Win32 HWND for the active pywebview window safely (0 if unavailable)."""
        win = self._window
        if not win:
            return 0

        u32 = user32 if user32 is not _DEFAULT_USER32 else getattr(ctypes.windll, "user32", user32)

        # 1. Primary path: pywebview WinForms Form.Handle.ToInt64()
        try:
            native = getattr(win, "native", None)
            if native is not None and getattr(native, "IsHandleCreated", True) is not False:
                handle_obj = getattr(native, "Handle", None)
                if handle_obj is not None:
                    if isinstance(handle_obj, int) and not isinstance(handle_obj, bool) and handle_obj > 0:
                        return handle_obj
                    to_int64 = getattr(handle_obj, "ToInt64", None)
                    if callable(to_int64):
                        hwnd_val = to_int64()
                        if isinstance(hwnd_val, int) and not isinstance(hwnd_val, bool) and hwnd_val > 0:
                            return hwnd_val
                    to_int32 = getattr(handle_obj, "ToInt32", None)
                    if callable(to_int32):
                        hwnd_val = to_int32()
                        if isinstance(hwnd_val, int) and not isinstance(hwnd_val, bool) and hwnd_val > 0:
                            return hwnd_val
        except Exception:
            pass

        # 2. Fallback path: FindWindowW verified against current process PID
        try:
            current_pid = os.getpid()
            titles_to_try = ["GsMusicLyre Pro Studio"]
            win_title = getattr(win, "title", None)
            if isinstance(win_title, str) and win_title.strip() and win_title not in titles_to_try:
                titles_to_try.insert(0, win_title)

            for title in titles_to_try:
                candidate = u32.FindWindowW(None, title)
                if isinstance(candidate, int) and not isinstance(candidate, bool) and candidate > 0:
                    win_pid = wintypes.DWORD(0)
                    u32.GetWindowThreadProcessId(candidate, ctypes.byref(win_pid))
                    if int(win_pid.value) == current_pid:
                        return candidate
        except Exception:
            pass

        return 0

    def _query_win32_is_zoomed(self) -> Optional[bool]:
        """Query live Win32 IsZoomed(hwnd) state, or return None if no valid HWND is available."""
        if not self._window:
            return None
        try:
            hwnd = self._resolve_window_hwnd()
            if not hwnd:
                return None
            u32 = user32 if user32 is not _DEFAULT_USER32 else getattr(ctypes.windll, "user32", user32)
            zoomed = u32.IsZoomed(hwnd)
            if isinstance(zoomed, (int, bool)):
                return bool(zoomed)
            return bool(int(zoomed))
        except Exception:
            return None

    def get_window_maximized(self) -> bool:
        """Return live window maximized state via Win32 IsZoomed (falling back to cached _is_maximized)."""
        live_zoomed = self._query_win32_is_zoomed()
        if live_zoomed is not None:
            self._is_maximized = bool(live_zoomed)
            return self._is_maximized
        return bool(getattr(self, "_is_maximized", False))

    def toggle_maximize_window(self) -> bool:
        """Toggle between maximized and normal window state using live Win32 IsZoomed state sync."""
        if not self._window:
            return False
        try:
            live_zoomed = self._query_win32_is_zoomed()
            current_maximized = (
                bool(live_zoomed)
                if live_zoomed is not None
                else bool(getattr(self, "_is_maximized", False))
            )
            target = not current_maximized
            if target:
                self._window.maximize()
            else:
                self._window.restore()
            self._is_maximized = bool(target)
            return bool(self._is_maximized)
        except Exception as e:
            print(f"Toggle maximize error: {e}")
            return bool(getattr(self, "_is_maximized", False))

    def shutdown_resources(self):
        """Synchronously release all hooks, threads, timers, and caches."""
        self._dispatcher_running = False
        self._progress_event.set()
        self._js_eval_event.set()
        try:
            if self._f11_hook is not None:
                import keyboard
                keyboard.remove_hotkey(self._f11_hook)
                self._f11_hook = None
        except Exception:
            pass
        try:
            if self._player_worker:
                self._player_worker.cleanup_hotkeys()
                self._player_worker.stop()
        except Exception:
            pass
        try:
            if self._overlay:
                self._overlay.destroy()
        except Exception:
            pass
        self._engine_cache.clear()
        self._js_queue.clear()

    def close_window(self):
        """Clean up all resources and close the application cleanly and immediately."""
        def _terminate():
            self.shutdown_resources()
            try:
                if self._window:
                    self._window.destroy()
            except Exception:
                pass
            time.sleep(0.10)
            try:
                os._exit(0)
            except Exception:
                pass

        threading.Thread(target=_terminate, daemon=True).start()
        return {"success": True}

    def _js_eval_worker_loop(self):
        """
        Single persistent daemon thread dedicated to WebView2 evaluate_js calls.
        Eliminates 30-FPS ephemeral thread creation while isolating Tkinter & PlayerWorker
        from any WebView2 UI thread stalls during window drag/minimize.
        """
        while self._dispatcher_running:
            self._js_eval_event.wait(timeout=0.25)
            self._js_eval_event.clear()

            if not self._dispatcher_running:
                break

            # 1. Drain discrete state events in strict FIFO order
            while self._js_queue and self._dispatcher_running:
                try:
                    js_cmd = self._js_queue.popleft()
                    if self._window:
                        self._window.evaluate_js(js_cmd)
                except Exception:
                    pass

            # 2. Drain latest coalesced playback progress frame (with merged chord keys)
            prog = None
            with self._js_progress_lock:
                if self._pending_js_progress is not None:
                    prog = self._pending_js_progress
                    self._pending_js_progress = None

            if prog is not None and self._window and self._dispatcher_running:
                c_sec, t_sec, k_list = prog
                try:
                    keys_json = json.dumps(k_list)
                    self._window.evaluate_js(
                        f"if (window.onPlaybackProgress) window.onPlaybackProgress({c_sec:.3f}, {t_sec:.3f}, {keys_json});"
                    )
                except Exception:
                    pass

    def _gui_dispatcher_loop(self):
        """
        Dedicated persistent background loop that pushes 30-FPS progress updates to Tkinter
        immediately and hands coalesced JS progress frames to _js_eval_worker_loop.
        """
        while self._dispatcher_running:
            self._progress_event.wait(timeout=0.1)
            self._progress_event.clear()

            if not self._dispatcher_running:
                break

            with self._progress_lock:
                if not self._pending_progress:
                    continue
                c_sec, t_sec, k_list = self._pending_progress
                self._pending_progress = None

            if self._overlay:
                try:
                    self._overlay.update_progress(c_sec, t_sec)
                except Exception:
                    pass

            if self._window:
                with self._js_progress_lock:
                    prev_keys = self._pending_js_progress[2] if self._pending_js_progress else []
                    merged_keys = list(dict.fromkeys(prev_keys + (k_list or []))) if (prev_keys or k_list) else []
                    self._pending_js_progress = (c_sec, t_sec, merged_keys)
                self._js_eval_event.set()

            # Smooth 30 FPS throttle for progress frames
            time.sleep(0.033)

    def _on_progress(self, cur_sec: float, tot_sec: float, keys: list):
        """Zero-latency progress event hook invoked from the player worker thread."""
        with self._progress_lock:
            prev_keys = self._pending_progress[2] if self._pending_progress else []
            combined_keys = list(dict.fromkeys(prev_keys + (keys or []))) if (prev_keys or keys) else []
            self._pending_progress = (cur_sec, tot_sec, combined_keys)
            self._progress_event.set()

    def _on_state_change(self, new_state: PlayerState):
        self._enqueue_js(f"if (window.onStateChange) window.onStateChange('{new_state.value}');")
        if self._overlay:
            self._overlay.update_state(new_state.value)

    def _on_finished(self):
        if self._playback_mode == "loop":
            self._player_worker.stop()
            self._player_worker.play(0.0)
        elif self._playback_mode == "next" or self._shuffle_enabled:
            self.play_next_song()
        else:
            self._player_worker.stop()
            self._enqueue_js(
                "if (window.onPlaybackFinished) window.onPlaybackFinished(); "
                "else if (window.onStateChange) window.onStateChange('STOPPED');"
            )
