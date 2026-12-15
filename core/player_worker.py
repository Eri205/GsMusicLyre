"""
core/player_worker.py
Background player worker thread with high-precision drift compensation,
global hotkeys (F8, F9, F12), and O(1) cached active window safety detection.
"""

import os
import json
import bisect
import threading
import time
import random
import ctypes
from ctypes import wintypes
from enum import Enum
from typing import List, Callable, Optional, Tuple, Dict, Any
import keyboard

from core.input_driver import (
    press_chord_keys,
    press_chord_keys_strummed,
    release_scancodes_up,
    release_all_keys,
    SCAN_CODES,
    CHAR_TO_SCANCODE,
    ADJACENT_KEYS
)
from core.midi_engine import (
    PlaybackChord,
    enable_high_precision_timer,
    disable_high_precision_timer
)

# Win32 functions for window & process detection (explicit 64-bit safe ctypes signatures)
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetExitCodeProcess.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
GAME_EXES = frozenset(("genshinimpact.exe", "yuanshen.exe", "sky.exe"))
_EXE_DISPLAY_NAMES: Dict[str, str] = {
    "genshinimpact.exe": "GenshinImpact.exe",
    "yuanshen.exe": "GenshinImpact.exe",
    "sky.exe": "Sky.exe",
}
GAME_TITLE_KEYWORDS = ("genshin", "原神", "sky: children", "sky children", "sky studio", "specy", "sky music")
ALLOWED_MAX_FINGERS = frozenset((0, 2, 3, 4, 6))

# O(1) Foreground HWND & Game Process Caches (zero subprocess / zero per-chord OpenProcess overhead)
_LAST_FG_HWND: int = 0
_LAST_FG_IS_GAME: bool = False
_LAST_FG_CHECK_TS: float = 0.0
_CACHED_GAME_HWND: int = 0

_SCAN_LOCK = threading.Lock()
_CACHED_PROC_PID: int = 0
_CACHED_PROC_NAME: Optional[str] = None
_CACHED_PROC_HWND: int = 0
_LAST_NEG_SCAN_TS: float = 0.0


def clamp_key_hold_ms(ms: Any, default: int = 26) -> int:
    """Clamp key hold duration strictly within 15..80 ms as an integer."""
    try:
        if isinstance(ms, bool):
            return default
        val = int(round(float(ms)))
    except (TypeError, ValueError):
        return default
    return max(15, min(80, val))


def clamp_humanize_strum_ms(ms: Any, default: int = 12) -> int:
    """Clamp chord strum spread strictly within 0..35 ms as an integer."""
    try:
        if isinstance(ms, bool):
            return default
        val = int(round(float(ms)))
    except (TypeError, ValueError):
        return default
    return max(0, min(35, val))


def validate_humanize_max_fingers(max_fingers: Any, default: int = 0) -> int:
    """Validate max human fingers in {0, 2, 3, 4, 6}, defaulting to 0 (auto 1-4)."""
    try:
        if isinstance(max_fingers, bool):
            return default
        val = int(max_fingers)
    except (TypeError, ValueError):
        return default
    return val if val in ALLOWED_MAX_FINGERS else default


def _get_pid_process_name(pid: int) -> str:
    """Resolve the lowercase executable basename for a PID via Unicode QueryFullProcessImageNameW."""
    if pid <= 0:
        return ""
    h_process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h_process:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(h_process, 0, buf, ctypes.byref(size)):
            full_path = buf.value
            sep_idx = full_path.rfind("\\")
            if sep_idx == -1:
                sep_idx = full_path.rfind("/")
            return (full_path[sep_idx + 1:] if sep_idx >= 0 else full_path).lower()
    except Exception:
        pass
    finally:
        kernel32.CloseHandle(h_process)
    return ""


def _is_pid_alive(pid: int) -> bool:
    """O(1) Win32 check whether a cached PID is still alive."""
    if pid <= 0:
        return False
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h_proc:
        return False
    try:
        exit_code = wintypes.DWORD()
        ok = kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code))
        return bool(ok and exit_code.value == STILL_ACTIVE)
    finally:
        kernel32.CloseHandle(h_proc)


def _get_hwnd_process_name(hwnd: int) -> str:
    """Resolve the lowercase executable filename for a given window handle."""
    if not hwnd:
        return ""
    try:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        return _get_pid_process_name(pid.value)
    except Exception:
        return ""


def scan_game_process(force_scan: bool = False) -> Dict[str, Any]:
    """
    Ultra-fast (<0.5ms) zero-subprocess Win32 game process & window detector.
    Uses cached PID liveness check, FindWindowW fast paths, and PID-deduplicated
    EnumWindows + OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) + QueryFullProcessImageNameW.
    """
    global _CACHED_PROC_PID, _CACHED_PROC_NAME, _CACHED_PROC_HWND, _LAST_NEG_SCAN_TS, _CACHED_GAME_HWND

    with _SCAN_LOCK:
        if _CACHED_PROC_PID and _CACHED_PROC_NAME and _is_pid_alive(_CACHED_PROC_PID):
            if _CACHED_PROC_HWND and not user32.IsWindow(_CACHED_PROC_HWND):
                _CACHED_PROC_HWND = 0
            return {
                "connected": True,
                "process_name": _CACHED_PROC_NAME,
                "pid": _CACHED_PROC_PID,
                "hwnd": _CACHED_PROC_HWND,
            }

        _CACHED_PROC_PID = 0
        _CACHED_PROC_NAME = None
        _CACHED_PROC_HWND = 0

        now = time.perf_counter()
        if not force_scan and (now - _LAST_NEG_SCAN_TS) < 0.45:
            return {"connected": False, "process_name": None, "pid": 0, "hwnd": 0}

    # Fast Path 1: Known window titles & UnityWndClass
    candidate_hwnds = []
    for title in ("Genshin Impact", "原神", "Sky", "Sky: Children of the Light"):
        hw = user32.FindWindowW(None, title)
        if hw:
            candidate_hwnds.append(hw)
    hw_unity = user32.FindWindowW("UnityWndClass", None)
    if hw_unity:
        candidate_hwnds.append(hw_unity)

    seen_pids = set()
    for hw in candidate_hwnds:
        pid_dw = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hw, ctypes.byref(pid_dw))
        pid_val = pid_dw.value
        if pid_val and pid_val not in seen_pids:
            seen_pids.add(pid_val)
            exe_low = _get_pid_process_name(pid_val)
            disp = _EXE_DISPLAY_NAMES.get(exe_low)
            if disp:
                with _SCAN_LOCK:
                    _CACHED_PROC_PID = pid_val
                    _CACHED_PROC_NAME = disp
                    _CACHED_PROC_HWND = hw
                    if user32.IsWindowVisible(hw):
                        _CACHED_GAME_HWND = hw
                return {"connected": True, "process_name": disp, "pid": pid_val, "hwnd": hw}

    # Fast Path 2: EnumWindows across top-level windows with PID deduplication (<0.25ms, zero subprocess)
    found: List[Tuple[str, int, int]] = []

    def _enum_proc_cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) <= 0:
            return True
        pid_dw = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
        pid_val = pid_dw.value
        if not pid_val or pid_val in seen_pids:
            return True
        seen_pids.add(pid_val)
        exe_low = _get_pid_process_name(pid_val)
        disp = _EXE_DISPLAY_NAMES.get(exe_low)
        if disp:
            found.append((disp, pid_val, hwnd))
            return False
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_enum_proc_cb), 0)
    except Exception:
        pass

    if found:
        disp, pid_val, hw = found[0]
        with _SCAN_LOCK:
            _CACHED_PROC_PID = pid_val
            _CACHED_PROC_NAME = disp
            _CACHED_PROC_HWND = hw
            if user32.IsWindowVisible(hw):
                _CACHED_GAME_HWND = hw
        return {"connected": True, "process_name": disp, "pid": pid_val, "hwnd": hw}

    with _SCAN_LOCK:
        _LAST_NEG_SCAN_TS = time.perf_counter()
    return {"connected": False, "process_name": None, "pid": 0, "hwnd": 0}


def get_foreground_process_name() -> str:
    """Get the executable name of the currently focused window."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    return _get_hwnd_process_name(hwnd)


def is_genshin_focused() -> bool:
    """
    Check if Genshin Impact or Sky: Children of the Light window is active.
    Uses O(1) HWND memoization so chord playback loops incur zero kernel handle overhead.
    """
    global _LAST_FG_HWND, _LAST_FG_IS_GAME, _LAST_FG_CHECK_TS
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False

        now = time.perf_counter()
        if hwnd == _LAST_FG_HWND and (now - _LAST_FG_CHECK_TS) < 0.5:
            return _LAST_FG_IS_GAME

        _LAST_FG_HWND = hwnd
        _LAST_FG_CHECK_TS = now

        proc_name = _get_hwnd_process_name(hwnd)
        if proc_name in GAME_EXES:
            _LAST_FG_IS_GAME = True
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            if any(k in title for k in GAME_TITLE_KEYWORDS):
                _LAST_FG_IS_GAME = True
                return True

        _LAST_FG_IS_GAME = False
        return False
    except Exception:
        return False


def find_game_hwnd() -> Optional[int]:
    """Find the HWND of running Genshin Impact, YuanShen, or Sky window with HWND caching."""
    global _CACHED_GAME_HWND
    if _CACHED_GAME_HWND and user32.IsWindow(_CACHED_GAME_HWND) and user32.IsWindowVisible(_CACHED_GAME_HWND):
        return _CACHED_GAME_HWND

    # Fast path 1: Direct Win32 Title search
    for title in ("Genshin Impact", "原神", "Sky", "Sky: Children of the Light"):
        hw = user32.FindWindowW(None, title)
        if hw and user32.IsWindowVisible(hw):
            _CACHED_GAME_HWND = hw
            return hw

    # Fast path 2: Unity window class with matching process
    hw = user32.FindWindowW("UnityWndClass", None)
    if hw and user32.IsWindowVisible(hw):
        if _get_hwnd_process_name(hw) in GAME_EXES:
            _CACHED_GAME_HWND = hw
            return hw

    # Fallback: Enumerate top-level windows with PID deduplication
    target_hwnds = []
    seen_pids = set()

    def enum_cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            if any(k in title for k in ("genshin", "原神", "sky: children", "sky children", "sky studio")):
                target_hwnds.append(hwnd)
                return False

        pid_dw = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
        if pid_dw.value and pid_dw.value not in seen_pids:
            seen_pids.add(pid_dw.value)
            if _get_pid_process_name(pid_dw.value) in GAME_EXES:
                target_hwnds.append(hwnd)
                return False
        return True

    user32.EnumWindows(EnumWindowsProc(enum_cb), 0)
    if target_hwnds:
        _CACHED_GAME_HWND = target_hwnds[0]
        return _CACHED_GAME_HWND
    _CACHED_GAME_HWND = 0
    return None


def restore_game_focus() -> bool:
    """Bring the game window back into the foreground smoothly."""
    hwnd = find_game_hwnd()
    if not hwnd:
        return False
    try:
        fore_hwnd = user32.GetForegroundWindow()
        if fore_hwnd == hwnd:
            return True
        if fore_hwnd:
            fore_tid = user32.GetWindowThreadProcessId(fore_hwnd, None)
            cur_tid = kernel32.GetCurrentThreadId()
            if fore_tid and cur_tid and fore_tid != cur_tid:
                user32.AttachThreadInput(cur_tid, fore_tid, True)
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                user32.AttachThreadInput(cur_tid, fore_tid, False)
                return True
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception as e:
        print(f"restore_game_focus error: {e}")
        return False


class PlayerState(Enum):
    STOPPED = "STOPPED"
    PLAYING = "PLAYING"
    PAUSED = "PAUSED"


class PlayerWorker:
    def __init__(self, settings_file: Optional[str] = None):
        self._settings_file: Optional[str] = settings_file
        self.state: PlayerState = PlayerState.STOPPED
        self.chords: List[PlaybackChord] = []
        self._chord_timestamps: List[float] = []
        self.total_duration: float = 0.0
        self.speed: float = 1.0

        # Options & Safety Guards
        self.genshin_only: bool = False
        self.auto_stop_on_esc: bool = True
        self.auto_pause_on_blur: bool = False
        self.key_hold_ms: int = 26

        # Callbacks
        self.on_progress: Optional[Callable[[float, float, List[str]], None]] = None
        self.on_state_change: Optional[Callable[[PlayerState], None]] = None
        self.on_finished: Optional[Callable[[], None]] = None
        self.on_speed_change: Optional[Callable[[float], None]] = None
        self.on_empty_play: Optional[Callable[[], None]] = None
        self.on_safety_trigger: Optional[Callable[[str], None]] = None

        # Internal thread controls
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._current_index: int = 0
        self._elapsed_time: float = 0.0
        self._lock = threading.RLock()
        self._last_hotkey_toggle_ts: float = 0.0

        # Configurable hotkeys (Default: 1 for Play/Pause, 2 for Stop, 3 for Pause)
        self.hotkey_play: str = "1"
        self.hotkey_stop: str = "2"
        self.hotkey_pause: str = "3"
        self.hotkey_speed_down: str = "["
        self.hotkey_speed_up: str = "]"
        self.hotkey_speed_reset: str = "\\"
        self._hotkey_play_hook = None
        self._hotkey_play_f8_hook = None
        self._hotkey_stop_hook = None
        self._hotkey_stop_f9_hook = None
        self._hotkey_panic_f12_hook = None
        self._hotkey_pause_hook = None
        self._hotkey_speed_down_hook = None
        self._hotkey_speed_up_hook = None
        self._hotkey_speed_reset_hook = None
        self._esc_safety_hook = None
        self._hotkeys_registered = False

        # Humanization (Hand Physics) & Separate Optional Mistake Simulation
        self.humanize_enabled: bool = False
        self.humanize_mistake_enabled: bool = False
        self.humanize_error_rate: float = 0.005
        self.humanize_jitter_ms: float = 10.0
        self.humanize_strum_ms: int = 12
        self.humanize_max_fingers: int = 0

        self._load_hotkey_settings()

    def _get_settings_path(self) -> str:
        if self._settings_file:
            return self._settings_file
        import core.library_manager as _lm
        return os.path.join(_lm.APP_DIR, "data", "settings.json")

    def _reset_persisted_defaults(self):
        self.hotkey_play = "1"
        self.hotkey_stop = "2"
        self.hotkey_pause = "3"
        self.hotkey_speed_down = "["
        self.hotkey_speed_up = "]"
        self.hotkey_speed_reset = "\\"
        self.key_hold_ms = 26
        self.humanize_enabled = False
        self.humanize_mistake_enabled = False
        self.humanize_error_rate = 0.005
        self.humanize_jitter_ms = 10.0
        self.humanize_strum_ms = 12
        self.humanize_max_fingers = 0
        self.genshin_only = False
        self.auto_stop_on_esc = True
        self.auto_pause_on_blur = False

    def _load_hotkey_settings(self):
        self._reset_persisted_defaults()
        try:
            settings_file = self._get_settings_path()
            if os.path.exists(settings_file):
                with open(settings_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.hotkey_play = data.get("hotkey_play", "1")
                    self.hotkey_stop = data.get("hotkey_stop", "2")
                    self.hotkey_pause = data.get("hotkey_pause", "3")
                    self.hotkey_speed_down = data.get("hotkey_speed_down", "[")
                    self.hotkey_speed_up = data.get("hotkey_speed_up", "]")
                    self.hotkey_speed_reset = data.get("hotkey_speed_reset", "\\")
                    self.key_hold_ms = clamp_key_hold_ms(data.get("key_hold_ms", 26), default=26)
                    self.humanize_enabled = bool(data.get("humanize_enabled", False))
                    self.humanize_mistake_enabled = bool(data.get("humanize_mistake_enabled", False))
                    self.humanize_error_rate = max(0.001, min(0.05, float(data.get("humanize_error_rate", 0.005))))
                    self.humanize_jitter_ms = max(0.0, min(30.0, float(data.get("humanize_jitter_ms", 10.0))))
                    self.humanize_strum_ms = clamp_humanize_strum_ms(data.get("humanize_strum_ms", 12), default=12)
                    self.humanize_max_fingers = validate_humanize_max_fingers(data.get("humanize_max_fingers", 0), default=0)
                    raw_genshin_only = data.get("genshin_only", data.get("genshin_window_only", False))
                    raw_auto_esc = data.get("auto_stop_on_esc", data.get("auto_stop_esc", True))
                    raw_auto_blur = data.get("auto_pause_on_blur", data.get("auto_pause_blur", False))
                    self.genshin_only = bool(raw_genshin_only)
                    self.auto_stop_on_esc = bool(raw_auto_esc)
                    self.auto_pause_on_blur = bool(raw_auto_blur)
        except Exception as e:
            print(f"Error loading hotkey settings: {e}")

    def save_hotkey_settings(self):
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
            data["hotkey_play"] = self.hotkey_play
            data["hotkey_stop"] = self.hotkey_stop
            data["hotkey_pause"] = self.hotkey_pause
            data["hotkey_speed_down"] = self.hotkey_speed_down
            data["hotkey_speed_up"] = self.hotkey_speed_up
            data["hotkey_speed_reset"] = self.hotkey_speed_reset
            data["key_hold_ms"] = clamp_key_hold_ms(self.key_hold_ms)
            data["humanize_enabled"] = bool(self.humanize_enabled)
            data["humanize_mistake_enabled"] = bool(self.humanize_mistake_enabled)
            data["humanize_error_rate"] = float(self.humanize_error_rate)
            data["humanize_jitter_ms"] = float(self.humanize_jitter_ms)
            data["humanize_strum_ms"] = clamp_humanize_strum_ms(self.humanize_strum_ms)
            data["humanize_max_fingers"] = validate_humanize_max_fingers(self.humanize_max_fingers)
            data["genshin_only"] = bool(self.genshin_only)
            data["auto_stop_on_esc"] = bool(self.auto_stop_on_esc)
            data["auto_pause_on_blur"] = bool(self.auto_pause_on_blur)
            with open(settings_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Error saving hotkey settings: {e}")

    def set_key_hold_duration(self, ms: Any) -> int:
        with self._lock:
            self.key_hold_ms = clamp_key_hold_ms(ms, default=26)
            self.save_hotkey_settings()
            return self.key_hold_ms

    def set_humanize_strum(self, ms: Any) -> int:
        with self._lock:
            self.humanize_strum_ms = clamp_humanize_strum_ms(ms, default=12)
            self.save_hotkey_settings()
            return self.humanize_strum_ms

    def set_humanize_max_fingers(self, max_fingers: Any) -> int:
        with self._lock:
            self.humanize_max_fingers = validate_humanize_max_fingers(max_fingers, default=0)
            self.save_hotkey_settings()
            return self.humanize_max_fingers

    def set_humanize(
        self,
        enabled: bool,
        error_rate: Optional[float] = None,
        jitter_ms: Optional[float] = None,
        strum_ms: Optional[float] = None,
        mistake_enabled: Optional[bool] = None,
        max_fingers: Optional[int] = None
    ) -> dict:
        with self._lock:
            self.humanize_enabled = bool(enabled)
            if mistake_enabled is not None:
                self.humanize_mistake_enabled = bool(mistake_enabled)
            if error_rate is not None:
                self.humanize_error_rate = max(0.001, min(0.05, float(error_rate)))
            if jitter_ms is not None:
                self.humanize_jitter_ms = max(0.0, min(30.0, float(jitter_ms)))
            if strum_ms is not None:
                self.humanize_strum_ms = clamp_humanize_strum_ms(strum_ms, default=12)
            if max_fingers is not None:
                self.humanize_max_fingers = validate_humanize_max_fingers(max_fingers, default=0)
            self.save_hotkey_settings()
        return self.get_humanize_settings()

    def set_humanize_mistake(
        self,
        mistake_enabled: bool,
        error_rate: Optional[float] = None
    ) -> dict:
        with self._lock:
            self.humanize_mistake_enabled = bool(mistake_enabled)
            if error_rate is not None:
                self.humanize_error_rate = max(0.001, min(0.05, float(error_rate)))
            self.save_hotkey_settings()
        return self.get_humanize_settings()

    def get_humanize_settings(self) -> dict:
        return {
            "enabled": self.humanize_enabled,
            "mistake_enabled": self.humanize_mistake_enabled,
            "error_rate": self.humanize_error_rate,
            "jitter_ms": self.humanize_jitter_ms,
            "strum_ms": self.humanize_strum_ms,
            "max_fingers": self.humanize_max_fingers,
            "key_hold_ms": self.key_hold_ms,
        }

    def setup_hotkeys(self):
        """Register global hotkeys with the configured keys and standard F-key fallbacks."""
        self.cleanup_hotkeys()
        try:
            if self.hotkey_play:
                try:
                    self._hotkey_play_hook = keyboard.add_hotkey(self.hotkey_play, self.hotkey_play_toggle)
                except Exception as e:
                    print(f"Error registering play hotkey ({self.hotkey_play}): {e}")

            if str(self.hotkey_play).lower() != 'f8':
                try:
                    self._hotkey_play_f8_hook = keyboard.add_hotkey('f8', self.hotkey_play_toggle)
                except Exception:
                    pass

            if self.hotkey_stop:
                try:
                    self._hotkey_stop_hook = keyboard.add_hotkey(self.hotkey_stop, self.stop)
                except Exception as e:
                    print(f"Error registering stop hotkey ({self.hotkey_stop}): {e}")

            if str(self.hotkey_stop).lower() != 'f9':
                try:
                    self._hotkey_stop_f9_hook = keyboard.add_hotkey('f9', self.stop)
                except Exception:
                    pass

            try:
                self._hotkey_panic_f12_hook = keyboard.add_hotkey('f12', self.panic_kill)
            except Exception:
                pass

            if self.hotkey_pause and self.hotkey_pause != self.hotkey_play and self.hotkey_pause != self.hotkey_stop:
                try:
                    self._hotkey_pause_hook = keyboard.add_hotkey(self.hotkey_pause, self.pause)
                except Exception:
                    pass
            if self.hotkey_speed_down:
                try:
                    self._hotkey_speed_down_hook = keyboard.add_hotkey(self.hotkey_speed_down, self.hotkey_speed_down_handler)
                except Exception:
                    pass
            if self.hotkey_speed_up:
                try:
                    self._hotkey_speed_up_hook = keyboard.add_hotkey(self.hotkey_speed_up, self.hotkey_speed_up_handler)
                except Exception:
                    pass
            if self.hotkey_speed_reset:
                try:
                    self._hotkey_speed_reset_hook = keyboard.add_hotkey(self.hotkey_speed_reset, self.hotkey_speed_reset_handler)
                except Exception:
                    pass
            try:
                self._esc_safety_hook = keyboard.on_press_key('esc', self._on_esc_key_event, suppress=False)
            except Exception:
                pass
            self._hotkeys_registered = True
        except Exception as e:
            print(f"Warning: Could not register global hotkeys: {e}")

    def _on_esc_key_event(self, _event=None):
        """Non-blocking ESC safety guard: stops playback immediately when user closes in-game lyre."""
        if self.auto_stop_on_esc and self.state == PlayerState.PLAYING:
            self._stop_event.set()
            release_all_keys()
            threading.Thread(target=self._complete_esc_safety_stop, daemon=True).start()

    def _complete_esc_safety_stop(self):
        self.stop()
        if self.on_safety_trigger:
            try:
                self.on_safety_trigger("esc")
            except Exception:
                pass

    @staticmethod
    def _prune_chord_for_human_hand(
        chord: PlaybackChord,
        wall_gap_prev: float,
        wall_gap_next: float,
        last_key_wall_ts: dict,
        now_wall: float,
        humanize_max_fingers: int = 0,
        max_fingers: Optional[int] = None
    ) -> List[str]:
        """
        Realistic PC-keyboard hand physics for Humanize v2:
        1. Filters out physical key repeats faster than human finger reflex (< 45ms on same key).
        2. Scales simultaneous finger count dynamically by tempo density (1-2 on fast runs, 2-3 medium, max 4 slow),
           or caps to humanize_max_fingers when > 0 (allowing up to humanize_max_fingers on sustained chords).
        3. Preserves top melody + strongest velocity voice + bass root when pruning inner chord fillers.
        """
        raw_keys = chord.keys
        if not raw_keys:
            return []

        allowed_keys = [k for k in raw_keys if (now_wall - last_key_wall_ts.get(k, -1.0)) >= 0.045]
        if not allowed_keys:
            return []

        finger_cap_cfg = int(max_fingers) if max_fingers is not None else int(humanize_max_fingers or 0)
        min_gap = min(wall_gap_prev, wall_gap_next)
        if min_gap < 0.065:
            dynamic_cap = 1
        elif min_gap < 0.115:
            dynamic_cap = 2
        elif min_gap < 0.250:
            dynamic_cap = 3
        else:
            dynamic_cap = finger_cap_cfg if finger_cap_cfg > 0 else 4

        target_fingers = min(dynamic_cap, finger_cap_cfg) if finger_cap_cfg > 0 else dynamic_cap
        target_fingers = max(1, target_fingers)

        if len(allowed_keys) <= target_fingers:
            return allowed_keys

        allowed_set = set(allowed_keys)
        avail_notes = [n for n in (chord.notes or []) if n.key in allowed_set]
        if len(avail_notes) <= target_fingers:
            return allowed_keys[:target_fingers]

        avail_notes.sort(key=lambda n: n.transposed_pitch)
        top_note = avail_notes[-1]

        if target_fingers == 1:
            strongest = max(avail_notes, key=lambda n: getattr(n, 'velocity', 90))
            if getattr(strongest, 'velocity', 90) >= getattr(top_note, 'velocity', 90) + 22:
                return [strongest.key]
            return [top_note.key]

        selected = [top_note]
        remaining = avail_notes[:-1]

        bot_note = remaining[0]
        if (top_note.transposed_pitch - bot_note.transposed_pitch) >= 5:
            selected.append(bot_note)
            remaining = remaining[1:]

        slots_left = target_fingers - len(selected)
        if slots_left > 0 and remaining:
            remaining_by_vel = sorted(remaining, key=lambda n: (getattr(n, 'velocity', 90), n.transposed_pitch), reverse=True)
            selected.extend(remaining_by_vel[:slots_left])

        selected.sort(key=lambda n: n.transposed_pitch)
        return [n.key for n in selected]

    def panic_kill(self):
        """Emergency stop: Immediately halt playback and release all held keys."""
        self.stop()
        release_all_keys()

    def cleanup_hotkeys(self):
        """Unregister global hotkeys cleanly."""
        for hook_name in (
            '_hotkey_play_hook', '_hotkey_play_f8_hook',
            '_hotkey_stop_hook', '_hotkey_stop_f9_hook',
            '_hotkey_panic_f12_hook', '_hotkey_pause_hook',
            '_hotkey_speed_down_hook', '_hotkey_speed_up_hook',
            '_hotkey_speed_reset_hook'
        ):
            hook = getattr(self, hook_name, None)
            if hook is not None:
                try:
                    keyboard.remove_hotkey(hook)
                except Exception:
                    pass
                setattr(self, hook_name, None)
        if self._esc_safety_hook is not None:
            try:
                keyboard.unhook(self._esc_safety_hook)
            except Exception:
                pass
            self._esc_safety_hook = None
        self._hotkeys_registered = False

    def update_hotkeys(
        self,
        play_key: str,
        stop_key: str,
        pause_key: str = "",
        speed_down_key: str = "",
        speed_up_key: str = "",
        speed_reset_key: str = ""
    ) -> dict:
        """Update hotkey configuration, persist to settings.json, and rebind."""
        if play_key:
            self.hotkey_play = play_key.strip()
        if stop_key:
            self.hotkey_stop = stop_key.strip()
        self.hotkey_pause = pause_key.strip() if pause_key else ""
        if speed_down_key:
            self.hotkey_speed_down = speed_down_key.strip()
        if speed_up_key:
            self.hotkey_speed_up = speed_up_key.strip()
        if speed_reset_key:
            self.hotkey_speed_reset = speed_reset_key.strip()
        self.save_hotkey_settings()
        self.setup_hotkeys()
        return {
            "success": True,
            "hotkey_play": self.hotkey_play,
            "hotkey_stop": self.hotkey_stop,
            "hotkey_pause": self.hotkey_pause,
            "hotkey_speed_down": self.hotkey_speed_down,
            "hotkey_speed_up": self.hotkey_speed_up,
            "hotkey_speed_reset": self.hotkey_speed_reset
        }

    def hotkey_speed_down_handler(self):
        new_speed = max(0.1, round((self.speed - 0.05) * 100) / 100)
        self.set_speed(new_speed)
        if self.on_speed_change:
            self.on_speed_change(new_speed)

    def hotkey_speed_up_handler(self):
        new_speed = min(4.0, round((self.speed + 0.05) * 100) / 100)
        self.set_speed(new_speed)
        if self.on_speed_change:
            self.on_speed_change(new_speed)

    def hotkey_speed_reset_handler(self):
        self.set_speed(1.0)
        if self.on_speed_change:
            self.on_speed_change(1.0)

    def hotkey_play_toggle(self):
        """Handler for play / resume / pause toggle with key-repeat debounce."""
        now = time.monotonic()
        if now - self._last_hotkey_toggle_ts < 0.25:
            return
        self._last_hotkey_toggle_ts = now

        if self.state == PlayerState.PLAYING:
            self.pause()
        elif self.state == PlayerState.PAUSED:
            self.resume()
        elif self.state == PlayerState.STOPPED:
            self.play()

    @property
    def current_time(self) -> float:
        return self._elapsed_time

    def set_speed(self, speed: float):
        """Update playback speed dynamically on the fly without stopping or resetting position."""
        with self._lock:
            self.speed = max(0.1, min(4.0, float(speed)))

    def set_chords(self, chords: List[PlaybackChord], duration: float):
        """Load prepared chords into the player worker and precompute binary-search timestamps."""
        with self._lock:
            self.stop()
            self.chords = chords
            self._chord_timestamps = [c.timestamp for c in chords]
            self.total_duration = duration
            self._current_index = 0
            self._elapsed_time = 0.0

    def play(self, start_time: Optional[float] = None):
        """Start playback from start_time or current elapsed time using O(log N) binary search."""
        if not self.chords and self.on_empty_play:
            try:
                self.on_empty_play()
            except Exception as e:
                print(f"on_empty_play error: {e}")

        with self._lock:
            if not self.chords:
                return
            if self.state == PlayerState.PLAYING:
                return

            old_thread = self._thread
            if old_thread and old_thread.is_alive() and threading.current_thread() != old_thread:
                self._stop_event.set()

        if old_thread and old_thread.is_alive() and threading.current_thread() != old_thread:
            old_thread.join(timeout=0.2)

        with self._lock:
            self._thread = None
            self._stop_event.clear()
            self._pause_event.clear()

            if start_time is not None:
                self._elapsed_time = max(0.0, min(self.total_duration, float(start_time)))
            elif self._elapsed_time >= self.total_duration:
                self._elapsed_time = 0.0

            # O(log N) binary search for starting chord index
            self._current_index = bisect.bisect_left(self._chord_timestamps, self._elapsed_time)

            self._set_state(PlayerState.PLAYING)
            self._thread = threading.Thread(target=self._run_playback_loop, daemon=True)
            self._thread.start()

    def resume(self):
        """Resume playback from paused state."""
        with self._lock:
            if self.state == PlayerState.PAUSED:
                if self._thread is None or not self._thread.is_alive():
                    self.play(self._elapsed_time)
                else:
                    self._pause_event.clear()
                    self._set_state(PlayerState.PLAYING)

    def pause(self):
        """Pause playback and release pressed keys."""
        with self._lock:
            if self.state == PlayerState.PLAYING:
                self._pause_event.set()
                release_all_keys()
                self._set_state(PlayerState.PAUSED)

    def stop(self):
        """Stop playback immediately, release keys and reset position."""
        with self._lock:
            self._stop_event.set()
            self._pause_event.clear()
            release_all_keys()
            old_thread = self._thread

        if old_thread and old_thread.is_alive() and threading.current_thread() != old_thread:
            old_thread.join(timeout=0.1)

        with self._lock:
            self._thread = None
            self._current_index = 0
            self._elapsed_time = 0.0
            self._set_state(PlayerState.STOPPED)

    def seek(self, target_time: float):
        """Seek to a specific timestamp in seconds smoothly using O(log N) binary search."""
        prev_state = self.state
        with self._lock:
            self._stop_event.set()
            self._pause_event.clear()
            release_all_keys()
            old_thread = self._thread

        if old_thread and old_thread.is_alive() and threading.current_thread() != old_thread:
            old_thread.join(timeout=0.1)

        with self._lock:
            self._thread = None
            self._elapsed_time = max(0.0, min(self.total_duration, float(target_time)))
            self._current_index = bisect.bisect_left(self._chord_timestamps, self._elapsed_time)

            if prev_state == PlayerState.PLAYING:
                self._stop_event.clear()
                self._pause_event.clear()
                self._set_state(PlayerState.PLAYING)
                self._thread = threading.Thread(target=self._run_playback_loop, daemon=True)
                self._thread.start()
            elif prev_state == PlayerState.PAUSED:
                self._stop_event.clear()
                self._pause_event.set()
                self._set_state(PlayerState.PAUSED)
                if self.on_progress:
                    self.on_progress(self._elapsed_time, self.total_duration, [])
            else:
                self._set_state(PlayerState.STOPPED)
                if self.on_progress:
                    self.on_progress(self._elapsed_time, self.total_duration, [])

    def _set_state(self, new_state: PlayerState):
        self.state = new_state
        if self.on_state_change:
            self.on_state_change(new_state)

    def _run_playback_loop(self):
        """High-precision execution loop running in background thread with guaranteed WinMM cleanup."""
        enable_high_precision_timer()
        active_releases: List[Tuple[float, List[int]]] = []
        next_release_perf: float = float('inf')

        try:
            start_timestamp = self._elapsed_time
            last_perf = time.perf_counter()
            current_song_time = start_timestamp
            last_progress_update = current_song_time
            n_chords = len(self.chords)

            # Stable per-chord scheduling state for true organic humanization
            scheduled_chord_idx = -1
            scheduled_target_sec = 0.0
            last_strike_time = start_timestamp - 0.25
            last_strike_wall = time.perf_counter() - 0.25
            last_key_wall_ts = {}
            had_game_focus = is_genshin_focused()

            while not self._stop_event.is_set():
                now_perf = time.perf_counter()
                dt_wall = now_perf - last_perf
                last_perf = now_perf

                # Safety Guard: Auto-Pause immediately if user Alt-Tabs out of an active game session
                if self.auto_pause_on_blur and not self._pause_event.is_set():
                    fg_now = is_genshin_focused()
                    if fg_now:
                        had_game_focus = True
                    elif had_game_focus:
                        had_game_focus = False
                        active_releases.clear()
                        next_release_perf = float('inf')
                        release_all_keys()
                        self._pause_event.set()
                        self._set_state(PlayerState.PAUSED)
                        if self.on_safety_trigger:
                            try:
                                self.on_safety_trigger("alt_tab")
                            except Exception:
                                pass

                # Process scheduled key releases only when earliest deadline is reached (O(1) guard)
                if now_perf >= next_release_perf:
                    pending_rem = []
                    earliest = float('inf')
                    for rel_time, sc_list in active_releases:
                        if now_perf >= rel_time:
                            release_scancodes_up(sc_list)
                        else:
                            pending_rem.append((rel_time, sc_list))
                            if rel_time < earliest:
                                earliest = rel_time
                    active_releases = pending_rem
                    next_release_perf = earliest

                # Handle Pausing
                if self._pause_event.is_set():
                    active_releases.clear()
                    next_release_perf = float('inf')
                    release_all_keys()
                    while self._pause_event.is_set() and not self._stop_event.is_set():
                        self._stop_event.wait(0.02)
                    if self._stop_event.is_set():
                        break
                    last_perf = time.perf_counter()

                current_speed = self.speed
                current_song_time += dt_wall * current_speed
                self._elapsed_time = current_song_time

                # If all chords played, wait until total duration or song tail
                if self._current_index >= n_chords:
                    if not active_releases and (
                        current_song_time >= self.total_duration
                        or (n_chords > 0 and current_song_time >= self.chords[-1].timestamp + 1.0)
                    ):
                        break
                    if current_song_time - last_progress_update >= 0.04:
                        last_progress_update = current_song_time
                        self._elapsed_time = min(current_song_time, self.total_duration)
                        if self.on_progress:
                            self.on_progress(self._elapsed_time, self.total_duration, [])
                    self._stop_event.wait(0.005)
                    continue

                chord = self.chords[self._current_index]
                base_target_sec = chord.timestamp

                # Determine stable chord strike target once per chord index (prevents jitter re-roll collapse)
                if self._current_index != scheduled_chord_idx:
                    scheduled_chord_idx = self._current_index
                    if self.humanize_enabled and self.humanize_jitter_ms > 0:
                        max_jitter = self.humanize_jitter_ms / 1000.0
                        # Gaussian distribution centered at 0 with realistic spread clamped to [-max_jitter, +max_jitter]
                        jitter_sec = max(-max_jitter, min(max_jitter, random.gauss(0, max_jitter * 0.60)))
                        # Preserve note monotonicity: a human physically cannot hit successive keys faster than 20ms
                        scheduled_target_sec = max(last_strike_time + 0.020, base_target_sec + jitter_sec)
                    else:
                        scheduled_target_sec = base_target_sec

                target_sec = scheduled_target_sec
                song_remaining = target_sec - current_song_time

                if current_song_time - last_progress_update >= 0.035:
                    last_progress_update = current_song_time
                    self._elapsed_time = min(current_song_time, self.total_duration)
                    if self.on_progress:
                        self.on_progress(self._elapsed_time, self.total_duration, [])

                wall_remaining = song_remaining / current_speed if current_speed > 0 else song_remaining

                if wall_remaining > 0.015:
                    sleep_dur = min(0.010, wall_remaining - 0.008)
                    if next_release_perf < float('inf'):
                        rel_wait = next_release_perf - now_perf
                        if rel_wait <= 0.001:
                            sleep_dur = 0.0005
                        elif rel_wait < sleep_dur:
                            sleep_dur = rel_wait
                    self._stop_event.wait(sleep_dur)
                    now_after_sleep = time.perf_counter()
                    dt_sleep = now_after_sleep - last_perf
                    last_perf = now_after_sleep
                    current_song_time += dt_sleep * self.speed
                    self._elapsed_time = current_song_time
                    continue

                if wall_remaining > 0.003:
                    time.sleep(0.0005)
                    now_after_sleep = time.perf_counter()
                    dt_sleep = now_after_sleep - last_perf
                    last_perf = now_after_sleep
                    current_song_time += dt_sleep * self.speed
                    self._elapsed_time = current_song_time
                    continue

                # Busy-wait for remaining sub-millisecond precision (< 3ms)
                while not self._stop_event.is_set() and not self._pause_event.is_set():
                    now_perf = time.perf_counter()
                    if now_perf >= next_release_perf:
                        pending_rem = []
                        earliest = float('inf')
                        for rel_time, sc_list in active_releases:
                            if now_perf >= rel_time:
                                release_scancodes_up(sc_list)
                            else:
                                pending_rem.append((rel_time, sc_list))
                                if rel_time < earliest:
                                    earliest = rel_time
                        active_releases = pending_rem
                        next_release_perf = earliest

                    dt_busy = now_perf - last_perf
                    last_perf = now_perf
                    current_song_time += dt_busy * self.speed
                    self._elapsed_time = current_song_time

                    if current_song_time >= target_sec:
                        break

                if self._stop_event.is_set():
                    break
                if self._pause_event.is_set():
                    continue

                should_press = True
                fg_game = is_genshin_focused()
                if fg_game:
                    had_game_focus = True
                elif self.auto_pause_on_blur and had_game_focus:
                    had_game_focus = False
                    active_releases.clear()
                    next_release_perf = float('inf')
                    release_all_keys()
                    self._pause_event.set()
                    self._set_state(PlayerState.PAUSED)
                    if self.on_safety_trigger:
                        try:
                            self.on_safety_trigger("alt_tab")
                        except Exception:
                            pass
                    continue

                if self.genshin_only and not fg_game:
                    should_press = False

                keys_to_report = chord.keys
                if should_press:
                    now_wall_strike = time.perf_counter()
                    wall_gap_next = 0.50
                    if self._current_index + 1 < n_chords:
                        next_song_gap = max(0.0, self.chords[self._current_index + 1].timestamp - base_target_sec)
                        wall_gap_next = next_song_gap / current_speed if current_speed > 0 else next_song_gap

                    if self.humanize_enabled:
                        wall_gap_prev = max(0.0, now_wall_strike - last_strike_wall)
                        keys_to_press = self._prune_chord_for_human_hand(
                            chord,
                            wall_gap_prev,
                            wall_gap_next,
                            last_key_wall_ts,
                            now_wall_strike,
                            self.humanize_max_fingers
                        )
                    else:
                        keys_to_press = list(chord.keys)

                    if not keys_to_press:
                        current_song_time = max(current_song_time, target_sec)
                        self._elapsed_time = current_song_time
                        self._current_index += 1
                        last_perf = time.perf_counter()
                        continue

                    if self.humanize_mistake_enabled and self.humanize_error_rate > 0 and random.random() < self.humanize_error_rate:
                        idx = random.randrange(len(keys_to_press))
                        orig_key = keys_to_press[idx].upper()
                        neighbors = ADJACENT_KEYS.get(orig_key)
                        if neighbors:
                            keys_to_press[idx] = random.choice(neighbors)

                    keys_to_report = keys_to_press
                    cfg_strum = clamp_humanize_strum_ms(self.humanize_strum_ms, default=12)
                    if self.humanize_enabled and cfg_strum > 0 and len(keys_to_press) > 1:
                        raw_strum = random.uniform(cfg_strum * 0.65, float(cfg_strum))
                        max_safe_strum = max(1.0, (wall_gap_next * 450.0) / max(1, len(keys_to_press) - 1))
                        strum_delay = min(raw_strum, max_safe_strum)
                        pressed_sc = press_chord_keys_strummed(keys_to_press, strum_delay_ms=strum_delay)
                    else:
                        pressed_sc = press_chord_keys(keys_to_press)

                    if pressed_sc:
                        now_stamp = time.perf_counter()
                        last_strike_wall = now_stamp
                        for k_pressed in keys_to_press:
                            last_key_wall_ts[k_pressed] = now_stamp

                        # Purge any stale scheduled key-up for re-struck scancodes so old timers never cut off new strikes
                        if active_releases:
                            pressed_set = set(pressed_sc)
                            cleaned_releases = []
                            earliest_rem = float('inf')
                            for rel_t, sc_tup in active_releases:
                                rem_sc = tuple(s for s in sc_tup if s not in pressed_set)
                                if rem_sc:
                                    cleaned_releases.append((rel_t, rem_sc))
                                    if rel_t < earliest_rem:
                                        earliest_rem = rel_t
                            active_releases = cleaned_releases
                            next_release_perf = earliest_rem

                        next_key_timestamps = {}
                        lookahead_end = min(n_chords, self._current_index + 6)
                        for fut_idx in range(self._current_index + 1, lookahead_end):
                            fut_chord = self.chords[fut_idx]
                            for fut_k in fut_chord.keys:
                                if fut_k not in next_key_timestamps:
                                    next_key_timestamps[fut_k] = fut_chord.timestamp

                        base_hold_sec = clamp_key_hold_ms(self.key_hold_ms, default=26) / 1000.0
                        for k in keys_to_press:
                            sc = CHAR_TO_SCANCODE.get(k)
                            if not sc:
                                continue
                            if self.humanize_enabled:
                                finger_hold = max(
                                    0.014,
                                    min(0.095, random.gauss(base_hold_sec, max(0.003, base_hold_sec * 0.16)))
                                )
                            else:
                                finger_hold = base_hold_sec

                            if k in next_key_timestamps:
                                song_gap = next_key_timestamps[k] - target_sec
                                wall_gap = song_gap / current_speed if current_speed > 0 else song_gap
                                if wall_gap > 0:
                                    effective_hold = min(finger_hold, max(0.012, wall_gap - 0.012))
                                    if wall_gap < 0.032:
                                        effective_hold = max(0.010, wall_gap * 0.55)
                                else:
                                    effective_hold = finger_hold
                            else:
                                effective_hold = finger_hold

                            rel_at = now_stamp + effective_hold
                            active_releases.append((rel_at, (sc,)))
                            if rel_at < next_release_perf:
                                next_release_perf = rel_at

                current_song_time = max(current_song_time, target_sec)
                last_strike_time = current_song_time
                self._elapsed_time = current_song_time
                last_progress_update = current_song_time
                last_perf = time.perf_counter()

                if self.on_progress:
                    self.on_progress(self._elapsed_time, self.total_duration, keys_to_report)

                self._current_index += 1

            # Playback completed naturally
            if not self._stop_event.is_set() and self._current_index >= n_chords:
                self._elapsed_time = self.total_duration
                if self.on_progress:
                    self.on_progress(self.total_duration, self.total_duration, [])
                self._set_state(PlayerState.STOPPED)
                if self.on_finished:
                    self.on_finished()

        finally:
            active_releases.clear()
            release_all_keys()
            disable_high_precision_timer()
