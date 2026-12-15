"""
tests/test_midi_and_core.py
Automated unit tests verifying MidiEngine (binary multi-tempo MIDI, auto-transpose histogram,
Sky JSON, QWERT, Sky ABC, Sky 1-15, Jianpu, and Sky Steam punctuation sheets),
LibraryManager duplicate-extension sanitization, input_driver pre-allocated C tables,
Humanize v2 hand physics, safety guards (ESC / Alt-Tab), quick paste & per-song memory,
FloatingOverlay headless smoke checks, and JsApi shuffle/history & resource lifecycle.
"""

import gc
import json
import os
import tempfile
import threading
import tkinter as tk
import unittest
from unittest.mock import MagicMock, patch
import mido

from core.input_driver import (
    SCAN_CODES,
    CHAR_TO_SCANCODE,
    _SINGLE_KEYDOWN_ARR,
    _SINGLE_KEYUP_ARR,
)
from core.midi_engine import MidiEngine, PlaybackChord, PlaybackNote
from core.library_manager import LibraryManager
import core.player_worker as pw_mod
from core.player_worker import (
    PlayerWorker,
    PlayerState,
    clamp_key_hold_ms,
    clamp_humanize_strum_ms,
    validate_humanize_max_fingers,
    scan_game_process,
)
import core.webview_api as wv_mod
from core.webview_api import JsApi
from gui.floating_overlay import FloatingOverlay, COLOR_CYAN


class TestInputDriverTables(unittest.TestCase):
    def test_char_to_scancode_case_and_punctuation(self):
        for key, sc in SCAN_CODES.items():
            self.assertEqual(CHAR_TO_SCANCODE[key], sc)
            self.assertEqual(CHAR_TO_SCANCODE[key.lower()], sc)
            self.assertIn(sc, _SINGLE_KEYDOWN_ARR)
            self.assertIn(sc, _SINGLE_KEYUP_ARR)

        # Verify Sky Steam punctuation keys exist
        for punct in (';', ',', '.', '/'):
            self.assertIn(punct, CHAR_TO_SCANCODE)


class TestMidiEngine(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _write_temp(self, filename: str, content: str) -> str:
        path = os.path.join(self.tmpdir.name, filename)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        return path

    def test_binary_midi_multitempo_duration_and_drum_filter(self):
        mid = mido.MidiFile(ticks_per_beat=480)

        # Track 0: Melody at 120 BPM (0.5s/beat) for 4 beats = 2.0s, then short 60 BPM tail
        melody = mido.MidiTrack()
        melody.append(mido.MetaMessage('track_name', name='Lead Lyre', time=0))
        melody.append(mido.MetaMessage('set_tempo', tempo=mido.bpm2tempo(120), time=0))
        for pitch in (60, 62, 64, 65):
            melody.append(mido.Message('note_on', note=pitch, velocity=90, channel=0, time=0))
            melody.append(mido.Message('note_off', note=pitch, velocity=0, channel=0, time=480))
        # Brief 60 BPM tail note lasting 0.5 beat = 0.5s -> total duration = 2.5s
        melody.append(mido.MetaMessage('set_tempo', tempo=mido.bpm2tempo(60), time=0))
        melody.append(mido.Message('note_on', note=67, velocity=90, channel=0, time=0))
        melody.append(mido.Message('note_off', note=67, velocity=0, channel=0, time=240))
        mid.tracks.append(melody)

        # Track 1: Channel 9 percussion (should be disabled automatically)
        drums = mido.MidiTrack()
        drums.append(mido.Message('note_on', note=36, velocity=100, channel=9, time=0))
        drums.append(mido.Message('note_off', note=36, velocity=0, channel=9, time=480))
        mid.tracks.append(drums)

        midi_path = os.path.join(self.tmpdir.name, 'multitempo.mid')
        mid.save(midi_path)

        eng = MidiEngine(midi_path, target_instrument='genshin')
        self.assertEqual(eng.bpm, 120.0)  # Dominant tempo (2.0s vs 0.5s), not overwritten by tail
        self.assertAlmostEqual(eng.duration_seconds, 2.5, places=2)
        self.assertTrue(eng.tracks[0].enabled)
        self.assertFalse(eng.tracks[1].enabled)

        chords = eng.get_playable_chords(transpose_semitones=0, instrument='genshin')
        self.assertEqual([c.keys for c in chords], [['A'], ['S'], ['D'], ['F'], ['G']])
        self.assertAlmostEqual(chords[-1].timestamp, 2.0, places=2)

    def test_auto_transpose_csharp_major_to_c_major(self):
        mid = mido.MidiFile(ticks_per_beat=480)
        trk = mido.MidiTrack()
        # C# Major scale: 61, 63, 65, 66, 68, 70, 72
        for p in (61, 63, 65, 66, 68, 70, 72):
            trk.append(mido.Message('note_on', note=p, velocity=80, channel=0, time=0))
            trk.append(mido.Message('note_off', note=p, velocity=0, channel=0, time=240))
        mid.tracks.append(trk)

        path = os.path.join(self.tmpdir.name, 'csharp.mid')
        mid.save(path)

        eng = MidiEngine(path, target_instrument='genshin')
        self.assertEqual(eng.recommended_transpose, -1)
        chords = eng.get_playable_chords(transpose_semitones=eng.recommended_transpose, instrument='genshin')
        self.assertEqual([c.keys for c in chords], [['A'], ['S'], ['D'], ['F'], ['G'], ['H'], ['J']])

    def test_text_sheets_qwert_abc_jianpu_and_sky_steam(self):
        # 1. Genshin QWERT chord & melody sheet
        p_qwert = self._write_temp('genshin_demo.txt', 'BPM: 120\n[ADG] Q W E')
        e_qwert = MidiEngine(p_qwert, target_instrument='genshin')
        c_qwert = e_qwert.get_playable_chords(instrument='genshin')
        self.assertEqual(c_qwert[0].keys, ['A', 'D', 'G'])
        self.assertEqual([c.keys[0] for c in c_qwert[1:]], ['Q', 'W', 'E'])

        # 2. Sky ABC notation
        p_abc = self._write_temp('sky_abc.txt', 'A1 A2 A3 B3 C5')
        e_abc = MidiEngine(p_abc, target_instrument='sky')
        c_abc = e_abc.get_playable_chords(instrument='sky')
        self.assertEqual([c.keys[0] for c in c_abc], ['Q', 'W', 'E', 'D', 'B'])

        # 3. Jianpu numbered notation
        p_jianpu = self._write_temp('jianpu.txt', '1 2 3 +1 -7')
        e_jianpu = MidiEngine(p_jianpu, target_instrument='genshin')
        c_jianpu = e_jianpu.get_playable_chords(instrument='genshin')
        self.assertEqual([c.keys[0] for c in c_jianpu], ['A', 'S', 'D', 'Q', 'M'])

        # 4. Sky Steam punctuation keys (; , . /) must NOT be stripped as comments/rests
        p_steam = self._write_temp('sky_steam_sheet.txt', 'Y U I O P H J K L ; N M , . /')
        e_steam = MidiEngine(p_steam, target_instrument='sky_steam')
        c_steam = e_steam.get_playable_chords(instrument='sky_steam')
        self.assertEqual(
            [c.keys[0] for c in c_steam],
            ['Y', 'U', 'I', 'O', 'P', 'H', 'J', 'K', 'L', ';', 'N', 'M', ',', '.', '/']
        )

    def test_sky_studio_json_sheet(self):
        payload = [{
            "name": "Sky JSON Song",
            "bpm": 120,
            "songNotes": [
                {"time": 0, "key": "1Key0"},
                {"time": 0, "key": "1Key2"},
                {"time": 500, "key": "1Key7"},
                {"time": 1000, "key": "1Key14"}
            ]
        }]
        p_json = self._write_temp('sky_song.json', json.dumps(payload))
        eng = MidiEngine(p_json, target_instrument='sky')
        chords = eng.get_playable_chords(instrument='sky')
        self.assertEqual(len(chords), 3)
        self.assertEqual(chords[0].keys, ['Q', 'E'])
        self.assertEqual(chords[1].keys, ['D'])
        self.assertEqual(chords[2].keys, ['B'])


class TestLibraryAndBridge(unittest.TestCase):
    def test_duplicate_extension_title_cleaning_and_shuffle_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            songs_dir = os.path.join(tmp, 'songs')
            imp_dir = os.path.join(tmp, 'imported')
            os.makedirs(songs_dir)
            os.makedirs(imp_dir)

            for name in ('Song_A.mid.mid', 'Song_B.txt', 'Song_C.txt'):
                with open(os.path.join(imp_dir, name), 'w', encoding='utf-8') as f:
                    f.write('BPM: 120\nA S D F')

            mgr = LibraryManager(songs_dir=songs_dir, imported_dir=imp_dir)
            titles = {s.id: s.title for s in mgr.songs}
            self.assertEqual(titles['Song_A.mid'], 'Song A')

            worker = PlayerWorker()
            worker.setup_hotkeys = lambda: None
            worker.play = lambda *a, **kw: None  # Never inject Win32 SendInput during unit tests
            api = JsApi(mgr, worker, defer_bootstrap=True)
            api._deferred_hotkey_init = lambda: None
            api._save_ui_settings = lambda: None  # Prevent mutating user's live settings.json during tests
            try:
                api.load_song(mgr.songs[0].id, auto_play=False)
                first_id = api._current_song.id
                api.set_shuffle(True)
                api.play_next_song()
                second_id = api._current_song.id
                worker.stop()
                self.assertNotEqual(first_id, second_id)

                # Prev song during shuffle must unwind back to exact first_id
                api.play_prev_song()
                worker.stop()
                self.assertEqual(api._current_song.id, first_id)
            finally:
                api.shutdown_resources()

    def test_real_imported_songs_parse_cleanly(self):
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        imp_dir = os.path.join(project_root, 'imported_songs')
        if not os.path.isdir(imp_dir):
            return
        files = [f for f in os.listdir(imp_dir) if f.lower().endswith(('.mid', '.midi', '.txt', '.json'))]
        self.assertGreater(len(files), 0)
        for fname in files:
            fpath = os.path.join(imp_dir, fname)
            eng = MidiEngine(fpath, target_instrument='genshin')
            self.assertGreater(eng.duration_seconds, 0.0, f"{fname} had zero duration")
            self.assertGreater(eng.bpm, 0.0, f"{fname} had invalid BPM")
            chords = eng.get_playable_chords(transpose_semitones=eng.recommended_transpose, instrument='genshin')
            self.assertGreater(len(chords), 0, f"{fname} produced zero playable chords")

    def test_pwa_manifest_and_service_worker_assets_exist(self):
        import re
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        web_dir = os.path.join(project_root, 'web')

        with open(os.path.join(web_dir, 'manifest.json'), 'r', encoding='utf-8') as f:
            manifest = json.load(f)
        for icon in manifest.get('icons', []):
            self.assertTrue(os.path.isfile(os.path.join(web_dir, icon['src'])), f"Missing icon: {icon['src']}")

        with open(os.path.join(web_dir, 'sw.js'), 'r', encoding='utf-8') as f:
            sw_src = f.read()
        m = re.search(r'ASSETS_TO_CACHE\s*=\s*\[(.*?)\]', sw_src, re.DOTALL)
        self.assertIsNotNone(m)
        assets = re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))
        self.assertIn('./js/standalone_player.js', assets)
        self.assertIn('./js/builtin_songs.js', assets)
        for rel in assets:
            if rel == './':
                continue
            clean_rel = rel[2:] if rel.startswith('./') else rel
            self.assertTrue(os.path.isfile(os.path.join(web_dir, clean_rel)), f"Missing SW precache asset: {rel}")

    def test_save_text_sheet_valid_empty_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            songs_dir = os.path.join(tmp, 'songs')
            imp_dir = os.path.join(tmp, 'imported')
            os.makedirs(songs_dir)
            os.makedirs(imp_dir)

            with patch.object(LibraryManager, '_save_cache', lambda self: None):
                mgr = LibraryManager(songs_dir=songs_dir, imported_dir=imp_dir)
                worker = PlayerWorker()
                worker.setup_hotkeys = lambda: None
                worker.save_hotkey_settings = lambda: None
                worker.play = lambda *a, **kw: None
                api = JsApi(mgr, worker, defer_bootstrap=True)
                api._deferred_hotkey_init = lambda: None
                api._save_ui_settings = lambda: None
                api._save_song_prefs = lambda: None
                try:
                    res = api.save_text_sheet("Bài Test Mới", "Q W E [ADG]", bpm=132)
                    self.assertTrue(res["success"])
                    self.assertEqual(res["note_count"], 6)
                    self.assertEqual(res["filename"], "Bài Test Mới.txt")

                    saved_path = os.path.join(imp_dir, "Bài Test Mới.txt")
                    self.assertTrue(os.path.isfile(saved_path))
                    with open(saved_path, "r", encoding="utf-8") as f:
                        content = f.read()
                    self.assertTrue(content.startswith("BPM: 132\n"))
                    self.assertIn(res["song_id"], [s.id for s in mgr.songs])

                    empty_res = api.save_text_sheet("Empty Sheet", "   \n  ", bpm=120)
                    self.assertFalse(empty_res["success"])

                    invalid_res = api.save_text_sheet("Invalid Sheet", "--- ~~~ ???", bpm=120)
                    self.assertFalse(invalid_res["success"])
                    self.assertFalse(os.path.exists(os.path.join(imp_dir, "Invalid Sheet.txt")))
                finally:
                    api.shutdown_resources()

    def test_per_song_memory_transpose_and_speed(self):
        with tempfile.TemporaryDirectory() as tmp:
            songs_dir = os.path.join(tmp, 'songs')
            imp_dir = os.path.join(tmp, 'imported')
            os.makedirs(songs_dir)
            os.makedirs(imp_dir)

            with open(os.path.join(imp_dir, 'Song_A.txt'), 'w', encoding='utf-8') as f:
                f.write('BPM: 120\nA S D F')
            with open(os.path.join(imp_dir, 'Song_B.txt'), 'w', encoding='utf-8') as f:
                f.write('BPM: 120\nQ W E R')

            with patch.object(LibraryManager, '_save_cache', lambda self: None):
                mgr = LibraryManager(songs_dir=songs_dir, imported_dir=imp_dir)
                worker = PlayerWorker()
                worker.setup_hotkeys = lambda: None
                worker.save_hotkey_settings = lambda: None
                worker.play = lambda *a, **kw: None
                api = JsApi(mgr, worker, defer_bootstrap=True)
                api._deferred_hotkey_init = lambda: None
                api._save_ui_settings = lambda: None
                api._save_song_prefs = lambda: None
                api._song_prefs = {}
                try:
                    api.load_song("Song_A", auto_play=False)
                    api.set_transpose(3)
                    api.set_speed(1.35)

                    res_b = api.load_song("Song_B", auto_play=False)
                    self.assertEqual(res_b["recommended_transpose"], 0)
                    api.set_speed(1.0)

                    res_a2 = api.load_song("Song_A", auto_play=False)
                    self.assertEqual(res_a2["recommended_transpose"], 3)
                    self.assertAlmostEqual(res_a2["speed"], 1.35, places=2)
                    self.assertAlmostEqual(worker.speed, 1.35, places=2)
                finally:
                    api.shutdown_resources()


class TestHumanizeV2HandPhysics(unittest.TestCase):
    @staticmethod
    def _make_six_note_chord(velocities=None) -> PlaybackChord:
        pitches_keys = [(48, 'Z'), (52, 'C'), (60, 'A'), (64, 'D'), (67, 'G'), (72, 'Q')]
        if velocities is None:
            velocities = [70, 75, 80, 85, 90, 95]
        notes = [
            PlaybackNote(
                timestamp=1.0,
                key=k,
                original_pitch=p,
                transposed_pitch=p,
                track_index=0,
                velocity=v,
            )
            for (p, k), v in zip(pitches_keys, velocities)
        ]
        return PlaybackChord(timestamp=1.0, keys=[n.key for n in notes], notes=notes)

    def test_fast_run_prunes_to_one_finger_and_strong_inner_voice(self):
        chord = self._make_six_note_chord([70, 75, 80, 85, 90, 95])
        keys = PlayerWorker._prune_chord_for_human_hand(chord, 0.05, 0.05, {}, 10.0)
        self.assertEqual(keys, ['Q'])

        # Inner voice D (vel 117 >= top vel 95 + 22) takes priority over top melody
        accented = self._make_six_note_chord([70, 75, 80, 117, 90, 95])
        keys_accented = PlayerWorker._prune_chord_for_human_hand(accented, 0.05, 0.05, {}, 10.0)
        self.assertEqual(keys_accented, ['D'])

    def test_medium_fast_run_prunes_to_two_fingers(self):
        chord = self._make_six_note_chord()
        keys = PlayerWorker._prune_chord_for_human_hand(chord, 0.08, 0.08, {}, 10.0)
        self.assertEqual(len(keys), 2)
        self.assertEqual(keys, ['Z', 'Q'])

    def test_moderate_beat_prunes_to_three_fingers(self):
        chord = self._make_six_note_chord()
        keys = PlayerWorker._prune_chord_for_human_hand(chord, 0.18, 0.18, {}, 10.0)
        self.assertEqual(len(keys), 3)
        self.assertEqual(keys, ['Z', 'G', 'Q'])

    def test_slow_sustained_chord_caps_at_four_fingers(self):
        chord = self._make_six_note_chord()
        keys = PlayerWorker._prune_chord_for_human_hand(chord, 0.40, 0.40, {}, 10.0)
        self.assertEqual(len(keys), 4)
        self.assertEqual(keys, ['Z', 'D', 'G', 'Q'])

    def test_per_key_repeat_reflex_filter(self):
        chord = self._make_six_note_chord()
        now_wall = 10.0
        # Z (30ms) and A (44ms) are below 45ms threshold; G (50ms) and Q (100ms) pass; C & D are fresh
        last_ts = {'Z': 9.970, 'A': 9.956, 'G': 9.950, 'Q': 9.900}
        keys = PlayerWorker._prune_chord_for_human_hand(chord, 0.40, 0.40, last_ts, now_wall)
        self.assertNotIn('Z', keys)
        self.assertNotIn('A', keys)
        self.assertEqual(keys, ['C', 'D', 'G', 'Q'])

        # When all keys were struck < 45ms ago, return empty list
        all_recent = {k: 9.980 for k in chord.keys}
        self.assertEqual(PlayerWorker._prune_chord_for_human_hand(chord, 0.40, 0.40, all_recent, now_wall), [])


class TestSafetyGuards(unittest.TestCase):
    def test_esc_safety_guard_stops_playback_and_fires_callback(self):
        with patch('core.player_worker.press_chord_keys', return_value=[]), \
             patch('core.player_worker.press_chord_keys_strummed', return_value=[]), \
             patch('core.player_worker.release_scancodes_up'), \
             patch('core.player_worker.release_all_keys') as mock_release_all, \
             patch('core.player_worker.enable_high_precision_timer'), \
             patch('core.player_worker.disable_high_precision_timer'):
            worker = PlayerWorker()
            worker.setup_hotkeys = lambda: None
            worker.save_hotkey_settings = lambda: None
            worker.auto_stop_on_esc = True

            triggered = []
            evt = threading.Event()

            def _on_safety(reason: str):
                triggered.append(reason)
                evt.set()

            worker.on_safety_trigger = _on_safety
            chord = PlaybackChord(timestamp=2.0, keys=['A'], notes=[PlaybackNote(2.0, 'A', 60, 60, 0, 90)])
            worker.set_chords([chord], duration=3.0)
            try:
                worker.play(0.0)
                self.assertEqual(worker.state, PlayerState.PLAYING)

                worker._on_esc_key_event()
                self.assertTrue(evt.wait(timeout=2.0), "ESC safety callback did not fire in time")
                self.assertEqual(triggered, ["esc"])
                self.assertEqual(worker.state, PlayerState.STOPPED)
                self.assertTrue(mock_release_all.called)

                # When disabled, ESC event must not stop playback
                triggered.clear()
                evt.clear()
                worker.auto_stop_on_esc = False
                worker.play(0.0)
                self.assertEqual(worker.state, PlayerState.PLAYING)
                worker._on_esc_key_event()
                self.assertFalse(evt.wait(timeout=0.1))
                self.assertEqual(triggered, [])
                self.assertEqual(worker.state, PlayerState.PLAYING)
            finally:
                worker.stop()

    def test_auto_pause_on_blur_pauses_and_fires_alt_tab_callback(self):
        focus_calls = 0

        def _fake_focus():
            nonlocal focus_calls
            focus_calls += 1
            return focus_calls == 1

        with patch('core.player_worker.is_genshin_focused', side_effect=_fake_focus), \
             patch('core.player_worker.press_chord_keys', return_value=[]), \
             patch('core.player_worker.press_chord_keys_strummed', return_value=[]), \
             patch('core.player_worker.release_scancodes_up'), \
             patch('core.player_worker.release_all_keys') as mock_release_all, \
             patch('core.player_worker.enable_high_precision_timer'), \
             patch('core.player_worker.disable_high_precision_timer'):
            worker = PlayerWorker()
            worker.setup_hotkeys = lambda: None
            worker.save_hotkey_settings = lambda: None
            worker.auto_pause_on_blur = True

            triggered = []
            evt = threading.Event()

            def _on_safety(reason: str):
                triggered.append(reason)
                evt.set()

            worker.on_safety_trigger = _on_safety
            chord = PlaybackChord(timestamp=2.0, keys=['A'], notes=[PlaybackNote(2.0, 'A', 60, 60, 0, 90)])
            worker.set_chords([chord], duration=3.0)
            try:
                worker.play(0.0)
                self.assertTrue(evt.wait(timeout=2.0), "Alt-Tab safety callback did not fire in time")
                self.assertEqual(triggered, ["alt_tab"])
                self.assertEqual(worker.state, PlayerState.PAUSED)
                self.assertTrue(mock_release_all.called)
            finally:
                worker.stop()

    def test_js_api_safety_flags_and_engine_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            songs_dir = os.path.join(tmp, 'songs')
            imp_dir = os.path.join(tmp, 'imported')
            os.makedirs(songs_dir)
            os.makedirs(imp_dir)

            with patch.object(LibraryManager, '_save_cache', lambda self: None):
                mgr = LibraryManager(songs_dir=songs_dir, imported_dir=imp_dir)
                worker = PlayerWorker()
                worker.setup_hotkeys = lambda: None
                worker.save_hotkey_settings = lambda: None
                api = JsApi(mgr, worker, defer_bootstrap=True)
                api._deferred_hotkey_init = lambda: None
                api._save_ui_settings = lambda: None
                api._save_song_prefs = lambda: None
                try:
                    res_esc_off = api.set_auto_stop_esc(False)
                    self.assertEqual(res_esc_off, {"success": True, "auto_stop_on_esc": False})
                    self.assertFalse(worker.auto_stop_on_esc)
                    self.assertFalse(api.get_engine_settings()["auto_stop_on_esc"])

                    res_esc_on = api.set_auto_stop_esc(True)
                    self.assertEqual(res_esc_on, {"success": True, "auto_stop_on_esc": True})
                    self.assertTrue(worker.auto_stop_on_esc)
                    self.assertTrue(api.get_engine_settings()["auto_stop_on_esc"])

                    res_blur_on = api.set_auto_pause_blur(True)
                    self.assertEqual(res_blur_on, {"success": True, "auto_pause_on_blur": True})
                    self.assertTrue(worker.auto_pause_on_blur)
                    self.assertTrue(api.get_engine_settings()["auto_pause_on_blur"])

                    res_blur_off = api.set_auto_pause_blur(False)
                    self.assertEqual(res_blur_off, {"success": True, "auto_pause_on_blur": False})
                    self.assertFalse(worker.auto_pause_on_blur)
                    self.assertFalse(api.get_engine_settings()["auto_pause_on_blur"])

                    # Verify Humanize hand physics does NOT implicitly enable wrong-note mistakes
                    cfg_hum = api.set_humanize(True, jitter_ms=12.0)
                    self.assertTrue(cfg_hum["enabled"])
                    self.assertFalse(cfg_hum["mistake_enabled"])

                    cfg_mis = api.set_humanize_mistake(True, error_rate=0.015)
                    self.assertTrue(cfg_mis["enabled"])
                    self.assertTrue(cfg_mis["mistake_enabled"])
                    self.assertAlmostEqual(cfg_mis["error_rate"], 0.015)

                    cfg_mis_off = api.set_humanize_mistake(False)
                    self.assertTrue(cfg_mis_off["enabled"])
                    self.assertFalse(cfg_mis_off["mistake_enabled"])
                finally:
                    api.shutdown_resources()


class TestFloatingOverlayHeadless(unittest.TestCase):
    def test_floating_overlay_headless_smoke(self):
        worker = PlayerWorker()
        worker.setup_hotkeys = lambda: None
        worker.save_hotkey_settings = lambda: None

        overlay = None
        root = tk.Tk()
        root.withdraw()
        try:
            overlay = FloatingOverlay(root, worker)
            overlay.withdraw()

            overlay.update_humanize(True)
            self.assertTrue(overlay.humanize_enabled)
            self.assertEqual(overlay.btn_humanize_badge.cget("text"), "🎭 Human: Bật")

            overlay.update_song_list([("song_1", "Song One"), {"id": "song_2", "title": "Song Two"}])
            self.assertEqual(overlay._songs_list, [("song_1", "Song One"), ("song_2", "Song Two")])

            overlay.sync_full_state(
                song_title="Test Song",
                duration_sec=95.0,
                current_sec=12.0,
                state_str="PLAYING",
                speed_val=1.25,
                hotkey_play="F8",
                hotkey_stop="F9",
                humanize_enabled=False,
                songs=[("s1", "First Song"), ("s2", "Second Song")],
            )
            self.assertFalse(overlay.humanize_enabled)
            self.assertEqual(overlay.btn_humanize_badge.cget("text"), "🎭 Human: Tắt")
            self.assertEqual(overlay._songs_list, [("s1", "First Song"), ("s2", "Second Song")])
            self.assertEqual(overlay.current_speed, 1.25)
            self.assertEqual(overlay.lbl_song_title.cget("text"), "🎵 Test Song")
            overlay.update_idletasks()
        finally:
            if overlay is not None:
                try:
                    overlay.destroy()
                except Exception:
                    pass
                overlay = None
            try:
                root.destroy()
            finally:
                root = None
                gc.collect()

    def test_neon_scrubber_pixel_threshold_redraw_optimization(self):
        worker = PlayerWorker()
        worker.setup_hotkeys = lambda: None
        worker.save_hotkey_settings = lambda: None

        overlay = None
        root = tk.Tk()
        root.withdraw()
        try:
            overlay = FloatingOverlay(root, worker)
            overlay.withdraw()
            overlay.slider.configure(to=120.0)
            overlay.slider.set(10.0)

            with patch.object(overlay.slider, "_redraw", wraps=overlay.slider._redraw) as spy_redraw:
                # Sub-pixel progress increments (< 0.45px thumb delta on 226px usable track -> < ~0.238s)
                for micro_sec in (10.03, 10.06, 10.09, 10.12, 10.15, 10.18):
                    overlay.update_progress(micro_sec, 120.0)
                self.assertEqual(spy_redraw.call_count, 0, "Sub-threshold scrubber updates should skip _redraw()")

                # Larger jump (>= 0.45px thumb delta) must trigger redraw
                overlay.update_progress(10.60, 120.0)
                self.assertEqual(spy_redraw.call_count, 1)

                # Hover state transition must force redraw immediately even without position change
                overlay.slider._set_hover(True)
                self.assertEqual(spy_redraw.call_count, 2)
                overlay.slider._set_hover(False)
                self.assertEqual(spy_redraw.call_count, 3)
        finally:
            if overlay is not None:
                try:
                    overlay.destroy()
                except Exception:
                    pass
                overlay = None
            try:
                root.destroy()
            finally:
                root = None
                gc.collect()

    def test_song_picker_active_highlight_escape_and_cleanup(self):
        worker = PlayerWorker()
        worker.setup_hotkeys = lambda: None
        worker.save_hotkey_settings = lambda: None

        overlay = None
        root = tk.Tk()
        root.withdraw()
        try:
            overlay = FloatingOverlay(root, worker)
            overlay.withdraw()
            overlay.update_song_list([
                ("s1", "First Prelude"),
                ("s2", "Active Lyre Melody"),
                ("s3", "Final Encore"),
            ])
            overlay.update_song_info("Active Lyre Melody", 90.0, 1.0)

            overlay._ensure_song_popup()
            overlay._hide_song_popup()
            self.assertIsNotNone(overlay._song_listbox)

            row0 = overlay._song_listbox.get(0)
            row1 = overlay._song_listbox.get(1)
            row2 = overlay._song_listbox.get(2)
            self.assertEqual(row0, "  01.  First Prelude")
            self.assertEqual(row1, "▶ 02.  Active Lyre Melody")
            self.assertEqual(row2, "  03.  Final Encore")
            self.assertEqual(overlay._song_listbox.itemcget(1, "fg").upper(), COLOR_CYAN.upper())

            # Updating active song refreshes highlight live
            overlay.update_song_info("Final Encore", 110.0, 1.0)
            self.assertEqual(overlay._song_listbox.get(1), "  02.  Active Lyre Melody")
            self.assertEqual(overlay._song_listbox.get(2), "▶ 03.  Final Encore")
            self.assertEqual(overlay._song_listbox.itemcget(2, "fg").upper(), COLOR_CYAN.upper())

            # hide_overlay() must destroy _song_popup cleanly with zero orphaned Toplevels
            overlay.hide_overlay()
            self.assertIsNone(overlay._song_popup)
            self.assertIsNone(overlay._song_listbox)
        finally:
            if overlay is not None:
                try:
                    overlay.destroy()
                except Exception:
                    pass
                overlay = None
            try:
                root.destroy()
            finally:
                root = None
                gc.collect()


class TestEngineParametersAndPresets(unittest.TestCase):
    def test_parameter_clamping_and_validation_helpers(self):
        self.assertEqual(clamp_key_hold_ms(5), 15)
        self.assertEqual(clamp_key_hold_ms(15), 15)
        self.assertEqual(clamp_key_hold_ms(26), 26)
        self.assertEqual(clamp_key_hold_ms(80), 80)
        self.assertEqual(clamp_key_hold_ms(250), 80)
        self.assertEqual(clamp_key_hold_ms("invalid"), 26)
        self.assertEqual(clamp_key_hold_ms(True), 26)

        self.assertEqual(clamp_humanize_strum_ms(-10), 0)
        self.assertEqual(clamp_humanize_strum_ms(0), 0)
        self.assertEqual(clamp_humanize_strum_ms(18.4), 18)
        self.assertEqual(clamp_humanize_strum_ms(35), 35)
        self.assertEqual(clamp_humanize_strum_ms(99), 35)
        self.assertEqual(clamp_humanize_strum_ms(None), 12)
        self.assertEqual(clamp_humanize_strum_ms(False), 12)

        for allowed in (0, 2, 3, 4, 6):
            self.assertEqual(validate_humanize_max_fingers(allowed), allowed)
            self.assertEqual(validate_humanize_max_fingers(str(allowed)), allowed)
        for invalid in (-1, 1, 5, 7, 10, "auto", None, True):
            self.assertEqual(validate_humanize_max_fingers(invalid), 0)

    def test_chord_pruning_respects_humanize_max_fingers(self):
        chord = TestHumanizeV2HandPhysics._make_six_note_chord()

        # Auto (0): sustained chord caps at 4
        self.assertEqual(
            PlayerWorker._prune_chord_for_human_hand(chord, 0.40, 0.40, {}, 10.0, humanize_max_fingers=0),
            ['Z', 'D', 'G', 'Q'],
        )
        # Explicit 2-finger cap: sustained chord caps at 2 (bass + top melody), fast run still 1
        self.assertEqual(
            PlayerWorker._prune_chord_for_human_hand(chord, 0.40, 0.40, {}, 10.0, humanize_max_fingers=2),
            ['Z', 'Q'],
        )
        self.assertEqual(
            PlayerWorker._prune_chord_for_human_hand(chord, 0.05, 0.05, {}, 10.0, humanize_max_fingers=2),
            ['Q'],
        )
        # Explicit 3-finger cap on sustained chord
        self.assertEqual(
            PlayerWorker._prune_chord_for_human_hand(chord, 0.40, 0.40, {}, 10.0, humanize_max_fingers=3),
            ['Z', 'G', 'Q'],
        )
        # Explicit 6-finger cap allows full 6-note sustained chord, while medium-fast run caps at min(2, 6) = 2
        self.assertEqual(
            PlayerWorker._prune_chord_for_human_hand(chord, 0.40, 0.40, {}, 10.0, humanize_max_fingers=6),
            ['Z', 'C', 'A', 'D', 'G', 'Q'],
        )
        self.assertEqual(
            PlayerWorker._prune_chord_for_human_hand(chord, 0.08, 0.08, {}, 10.0, humanize_max_fingers=6),
            ['Z', 'Q'],
        )

    def test_playback_loop_key_hold_and_strum_routing(self):
        with tempfile.TemporaryDirectory() as tmp:
            iso_settings = os.path.join(tmp, "settings.json")
            chord = PlaybackChord(
                timestamp=0.01,
                keys=['A', 'D', 'G'],
                notes=[
                    PlaybackNote(0.01, 'A', 60, 60, 0, 85),
                    PlaybackNote(0.01, 'D', 64, 64, 0, 88),
                    PlaybackNote(0.01, 'G', 67, 67, 0, 92),
                ],
            )

            # Case 1: humanize_enabled=True, humanize_strum_ms=0 -> simultaneous press_chord_keys (no strum)
            with patch('core.player_worker.press_chord_keys', return_value=[0x1E, 0x20, 0x22]) as mock_press, \
                 patch('core.player_worker.press_chord_keys_strummed', return_value=[0x1E, 0x20, 0x22]) as mock_strum, \
                 patch('core.player_worker.release_scancodes_up') as mock_rel_up, \
                 patch('core.player_worker.release_all_keys'), \
                 patch('core.player_worker.enable_high_precision_timer'), \
                 patch('core.player_worker.disable_high_precision_timer'):
                done_evt = threading.Event()
                worker = PlayerWorker(settings_file=iso_settings)
                worker.setup_hotkeys = lambda: None
                worker.humanize_enabled = True
                worker.humanize_jitter_ms = 0.0
                worker.humanize_strum_ms = 0
                worker.key_hold_ms = 20
                worker.on_finished = done_evt.set
                worker.set_chords([chord], duration=0.08)
                try:
                    worker.play(0.0)
                    self.assertTrue(done_evt.wait(timeout=2.0))
                    self.assertTrue(mock_press.called)
                    self.assertFalse(mock_strum.called)
                    self.assertTrue(mock_rel_up.called)
                finally:
                    worker.stop()

            # Case 2: humanize_enabled=True, humanize_strum_ms=18 -> strummed strike
            with patch('core.player_worker.press_chord_keys', return_value=[0x1E, 0x20, 0x22]) as mock_press2, \
                 patch('core.player_worker.press_chord_keys_strummed', return_value=[0x1E, 0x20, 0x22]) as mock_strum2, \
                 patch('core.player_worker.release_scancodes_up') as mock_rel_up2, \
                 patch('core.player_worker.release_all_keys'), \
                 patch('core.player_worker.enable_high_precision_timer'), \
                 patch('core.player_worker.disable_high_precision_timer'):
                done_evt2 = threading.Event()
                worker2 = PlayerWorker(settings_file=iso_settings)
                worker2.setup_hotkeys = lambda: None
                worker2.humanize_enabled = True
                worker2.humanize_jitter_ms = 0.0
                worker2.humanize_strum_ms = 18
                worker2.key_hold_ms = 22
                worker2.on_finished = done_evt2.set
                worker2.set_chords([chord], duration=0.08)
                try:
                    worker2.play(0.0)
                    self.assertTrue(done_evt2.wait(timeout=2.0))
                    self.assertTrue(mock_strum2.called)
                    self.assertFalse(mock_press2.called)
                    self.assertTrue(mock_rel_up2.called)
                finally:
                    worker2.stop()

    def test_js_api_engine_parameters_presets_and_isolated_hydration(self):
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        live_settings_path = os.path.join(project_root, "data", "settings.json")
        live_before = None
        if os.path.exists(live_settings_path):
            with open(live_settings_path, "rb") as f:
                live_before = f.read()

        with tempfile.TemporaryDirectory() as tmp:
            songs_dir = os.path.join(tmp, "songs")
            imp_dir = os.path.join(tmp, "imported")
            iso_settings = os.path.join(tmp, "data", "settings.json")
            os.makedirs(songs_dir)
            os.makedirs(imp_dir)

            with patch.object(LibraryManager, "_save_cache", lambda self: None):
                mgr = LibraryManager(songs_dir=songs_dir, imported_dir=imp_dir)
                worker = PlayerWorker(settings_file=iso_settings)
                worker.setup_hotkeys = lambda: None
                api = JsApi(mgr, worker, defer_bootstrap=True, settings_file=iso_settings)
                api._deferred_hotkey_init = lambda: None
                try:
                    # 1. set_key_hold_duration clamping & persistence
                    self.assertEqual(api.set_key_hold_duration(5), {"status": "ok", "key_hold_ms": 15})
                    self.assertEqual(worker.key_hold_ms, 15)
                    self.assertEqual(api.set_key_hold_duration(120), {"status": "ok", "key_hold_ms": 80})
                    self.assertEqual(worker.key_hold_ms, 80)
                    self.assertEqual(api.set_key_hold_duration(34), {"status": "ok", "key_hold_ms": 34})
                    self.assertEqual(worker.key_hold_ms, 34)

                    # 2. set_humanize_strum clamping & persistence
                    self.assertEqual(api.set_humanize_strum(-5), {"status": "ok", "humanize_strum_ms": 0})
                    self.assertEqual(worker.humanize_strum_ms, 0)
                    self.assertEqual(api.set_humanize_strum(90), {"status": "ok", "humanize_strum_ms": 35})
                    self.assertEqual(worker.humanize_strum_ms, 35)
                    self.assertEqual(api.set_humanize_strum(14), {"status": "ok", "humanize_strum_ms": 14})
                    self.assertEqual(worker.humanize_strum_ms, 14)

                    # 3. set_humanize_max_fingers validation & persistence
                    self.assertEqual(api.set_humanize_max_fingers(4), {"status": "ok", "humanize_max_fingers": 4})
                    self.assertEqual(worker.humanize_max_fingers, 4)
                    self.assertEqual(api.set_humanize_max_fingers(5), {"status": "ok", "humanize_max_fingers": 0})
                    self.assertEqual(worker.humanize_max_fingers, 0)

                    # 4. set_genshin_window_only alias
                    res_win = api.set_genshin_window_only(True)
                    self.assertEqual(res_win["status"], "ok")
                    self.assertTrue(res_win["genshin_only"])
                    self.assertTrue(res_win["genshin_window_only"])
                    self.assertTrue(worker.genshin_only)

                    # 5. apply_engine_preset: competitive, practice, natural, reset
                    res_comp = api.apply_engine_preset("competitive")
                    self.assertEqual(res_comp["status"], "ok")
                    s_comp = res_comp["settings"]
                    self.assertFalse(s_comp["humanize_enabled"])
                    self.assertEqual(s_comp["humanize_jitter_ms"], 4)
                    self.assertEqual(s_comp["humanize_strum_ms"], 0)
                    self.assertEqual(s_comp["humanize_max_fingers"], 6)
                    self.assertFalse(s_comp["humanize_mistake_enabled"])
                    self.assertEqual(s_comp["key_hold_ms"], 24)

                    res_prac = api.apply_engine_preset("practice")
                    self.assertEqual(res_prac["status"], "ok")
                    s_prac = res_prac["settings"]
                    self.assertTrue(s_prac["humanize_enabled"])
                    self.assertEqual(s_prac["humanize_jitter_ms"], 16)
                    self.assertEqual(s_prac["humanize_strum_ms"], 18)
                    self.assertEqual(s_prac["humanize_max_fingers"], 3)
                    self.assertTrue(s_prac["humanize_mistake_enabled"])
                    self.assertAlmostEqual(s_prac["humanize_error_rate"], 0.012, places=4)
                    self.assertEqual(s_prac["key_hold_ms"], 32)

                    api.set_auto_stop_esc(False)
                    api.set_auto_pause_blur(True)
                    res_nat = api.apply_engine_preset("natural")
                    self.assertEqual(res_nat["status"], "ok")
                    s_nat = res_nat["settings"]
                    self.assertTrue(s_nat["humanize_enabled"])
                    self.assertEqual(s_nat["humanize_jitter_ms"], 10)
                    self.assertEqual(s_nat["humanize_strum_ms"], 12)
                    self.assertEqual(s_nat["humanize_max_fingers"], 0)
                    self.assertFalse(s_nat["humanize_mistake_enabled"])
                    self.assertEqual(s_nat["key_hold_ms"], 26)

                    # 'reset' restores natural + safety guard defaults
                    res_rst = api.apply_engine_preset("reset")
                    self.assertEqual(res_rst["status"], "ok")
                    s_rst = res_rst["settings"]
                    self.assertTrue(s_rst["auto_stop_esc"])
                    self.assertFalse(s_rst["auto_pause_blur"])
                    self.assertFalse(s_rst["genshin_only"])
                    self.assertTrue(s_rst["humanize_enabled"])
                    self.assertEqual(s_rst["key_hold_ms"], 26)

                    # Unknown preset returns error gracefully
                    self.assertEqual(api.apply_engine_preset("nonexistent")["status"], "error")

                    # Apply practice preset, persist to isolated temp settings.json, and verify cold hydration
                    api.apply_engine_preset("practice")
                    api.set_genshin_window_only(True)
                    self.assertTrue(os.path.isfile(iso_settings))
                finally:
                    api.shutdown_resources()

                # Cold boot a second worker & JsApi from the isolated temp settings.json
                worker_boot = PlayerWorker(settings_file=iso_settings)
                worker_boot.setup_hotkeys = lambda: None
                api_boot = JsApi(mgr, worker_boot, defer_bootstrap=True, settings_file=iso_settings)
                api_boot._deferred_hotkey_init = lambda: None
                try:
                    init_state = api_boot.get_initial_state()
                    for req_field in (
                        "key_hold_ms",
                        "humanize_strum_ms",
                        "humanize_max_fingers",
                        "genshin_only",
                        "auto_stop_esc",
                        "auto_pause_blur",
                        "humanize_enabled",
                        "humanize_jitter_ms",
                        "humanize_mistake_enabled",
                        "humanize_error_rate",
                        "hotkeys",
                        "is_admin",
                        "settings",
                    ):
                        self.assertIn(req_field, init_state)
                    self.assertEqual(init_state["key_hold_ms"], 32)
                    self.assertEqual(init_state["humanize_strum_ms"], 18)
                    self.assertEqual(init_state["humanize_max_fingers"], 3)
                    self.assertTrue(init_state["genshin_only"])
                    self.assertTrue(init_state["humanize_enabled"])
                    self.assertEqual(init_state["humanize_jitter_ms"], 16)
                    self.assertTrue(init_state["humanize_mistake_enabled"])
                    self.assertAlmostEqual(init_state["humanize_error_rate"], 0.012, places=4)
                finally:
                    api_boot.shutdown_resources()

        if live_before is not None:
            with open(live_settings_path, "rb") as f:
                self.assertEqual(f.read(), live_before, "Live data/settings.json must never be mutated by tests!")


class TestZeroSubprocessGameScan(unittest.TestCase):
    def test_no_subprocess_imports_in_core_modules(self):
        import re
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        core_dir = os.path.join(project_root, "core")
        for fname in os.listdir(core_dir):
            if not fname.endswith(".py"):
                continue
            with open(os.path.join(core_dir, fname), "r", encoding="utf-8") as f:
                src = f.read()
            imports = re.findall(r"^\s*(?:import|from)\s+subprocess\b", src, re.MULTILINE)
            self.assertEqual(imports, [], f"core/{fname} must not import subprocess")

    def test_scan_game_process_win32_fast_path_and_caching(self):
        import time

        # 1. Real Win32 scan smoke & speed check (< 25ms cold scan, zero subprocess)
        t0 = time.perf_counter()
        real_res = scan_game_process(force_scan=True)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertIn("connected", real_res)
        self.assertIn("process_name", real_res)
        self.assertIn("pid", real_res)
        self.assertIn("hwnd", real_res)
        self.assertLess(elapsed_ms, 25.0, f"scan_game_process took {elapsed_ms:.2f}ms (expected sub-millisecond Win32)")

        # 2. Deterministic mocked Win32 window -> PID -> GenshinImpact.exe detection & PID cache hit
        saved_state = (
            pw_mod._CACHED_PROC_PID,
            pw_mod._CACHED_PROC_NAME,
            pw_mod._CACHED_PROC_HWND,
            pw_mod._LAST_NEG_SCAN_TS,
            pw_mod._CACHED_GAME_HWND,
        )
        try:
            pw_mod._CACHED_PROC_PID = 0
            pw_mod._CACHED_PROC_NAME = None
            pw_mod._CACHED_PROC_HWND = 0
            pw_mod._LAST_NEG_SCAN_TS = 0.0

            def _fake_get_tid_pid(hwnd, lpdw):
                if hwnd == 0xBEEF and lpdw:
                    lpdw._obj.value = 42424
                return 1

            with patch.object(pw_mod.user32, "FindWindowW", side_effect=lambda cls, title: 0xBEEF if title == "Genshin Impact" else 0), \
                 patch.object(pw_mod.user32, "GetWindowThreadProcessId", side_effect=_fake_get_tid_pid), \
                 patch.object(pw_mod.user32, "IsWindowVisible", return_value=1), \
                 patch.object(pw_mod.user32, "IsWindow", return_value=1), \
                 patch("core.player_worker._get_pid_process_name", return_value="genshinimpact.exe"), \
                 patch("core.player_worker._is_pid_alive", return_value=True):
                res = scan_game_process(force_scan=True)
                self.assertEqual(res, {
                    "connected": True,
                    "process_name": "GenshinImpact.exe",
                    "pid": 42424,
                    "hwnd": 0xBEEF,
                })
                # Cached call hits O(1) _is_pid_alive without re-scanning windows
                cached_res = scan_game_process(force_scan=False)
                self.assertTrue(cached_res["connected"])
                self.assertEqual(cached_res["pid"], 42424)
        finally:
            (
                pw_mod._CACHED_PROC_PID,
                pw_mod._CACHED_PROC_NAME,
                pw_mod._CACHED_PROC_HWND,
                pw_mod._LAST_NEG_SCAN_TS,
                pw_mod._CACHED_GAME_HWND,
            ) = saved_state


class TestWindowMaximizeWin32Sync(unittest.TestCase):
    def test_toggle_maximize_and_get_window_maximized_win32_is_zoomed_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            songs_dir = os.path.join(tmp, "songs")
            imp_dir = os.path.join(tmp, "imported")
            iso_settings = os.path.join(tmp, "data", "settings.json")
            os.makedirs(songs_dir)
            os.makedirs(imp_dir)

            with patch.object(LibraryManager, "_save_cache", lambda self: None):
                mgr = LibraryManager(songs_dir=songs_dir, imported_dir=imp_dir)
                worker = PlayerWorker(settings_file=iso_settings)
                worker.setup_hotkeys = lambda: None
                api = JsApi(mgr, worker, defer_bootstrap=True, settings_file=iso_settings)
                api._deferred_hotkey_init = lambda: None
                try:
                    # 1. No window attached -> safe False return
                    self.assertIs(api.get_window_maximized(), False)
                    self.assertIs(api.toggle_maximize_window(), False)

                    # 2. Mock pywebview window with WinForms native.Handle.ToInt64()
                    fake_win = MagicMock()
                    fake_win.native.IsHandleCreated = True
                    fake_win.native.Handle = MagicMock()
                    fake_win.native.Handle.ToInt64.return_value = 0x1234ABCD
                    api.set_window(fake_win)

                    zoomed_state = {"val": 0}

                    def _fake_is_zoomed(hwnd):
                        self.assertEqual(hwnd, 0x1234ABCD)
                        return zoomed_state["val"]

                    with patch.object(wv_mod.user32, "IsZoomed", side_effect=_fake_is_zoomed):
                        # Normal -> Maximize
                        self.assertIs(api.get_window_maximized(), False)
                        res_max = api.toggle_maximize_window()
                        self.assertIs(res_max, True)
                        fake_win.maximize.assert_called_once()
                        fake_win.restore.assert_not_called()
                        zoomed_state["val"] = 1
                        self.assertIs(api.get_window_maximized(), True)

                        # External Aero Snap Maximize while cached _is_maximized was out-of-sync (False):
                        # Single toggle_maximize_window() MUST immediately restore (not require 2 clicks!)
                        fake_win.maximize.reset_mock()
                        fake_win.restore.reset_mock()
                        api._is_maximized = False
                        zoomed_state["val"] = 1  # Windows reports window is externally maximized (Win+Up)

                        res_restore = api.toggle_maximize_window()
                        self.assertIs(res_restore, False)
                        fake_win.restore.assert_called_once()
                        fake_win.maximize.assert_not_called()
                        self.assertIs(api._is_maximized, False)

                        # External Aero Snap Restore while cached _is_maximized was out-of-sync (True):
                        # Single toggle_maximize_window() MUST immediately maximize
                        fake_win.maximize.reset_mock()
                        fake_win.restore.reset_mock()
                        api._is_maximized = True
                        zoomed_state["val"] = 0  # Windows reports window was externally restored (Win+Down)

                        res_remax = api.toggle_maximize_window()
                        self.assertIs(res_remax, True)
                        fake_win.maximize.assert_called_once()
                        fake_win.restore.assert_not_called()
                        self.assertIs(api._is_maximized, True)
                finally:
                    api.shutdown_resources()

    def test_resolve_window_hwnd_findwindow_pid_guard_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            songs_dir = os.path.join(tmp, "songs")
            imp_dir = os.path.join(tmp, "imported")
            iso_settings = os.path.join(tmp, "data", "settings.json")
            os.makedirs(songs_dir)
            os.makedirs(imp_dir)

            with patch.object(LibraryManager, "_save_cache", lambda self: None):
                mgr = LibraryManager(songs_dir=songs_dir, imported_dir=imp_dir)
                worker = PlayerWorker(settings_file=iso_settings)
                worker.setup_hotkeys = lambda: None
                api = JsApi(mgr, worker, defer_bootstrap=True, settings_file=iso_settings)
                api._deferred_hotkey_init = lambda: None
                try:
                    fake_win = MagicMock()
                    fake_win.native = None
                    fake_win.title = "GsMusicLyre Pro Studio"
                    api.set_window(fake_win)

                    # Case A: Foreign process window with same title is rejected -> falls back cleanly
                    def _foreign_pid(hwnd, lpdw):
                        if lpdw:
                            lpdw._obj.value = os.getpid() + 999
                        return 1

                    with patch.object(wv_mod.user32, "FindWindowW", return_value=0x7777), \
                         patch.object(wv_mod.user32, "GetWindowThreadProcessId", side_effect=_foreign_pid), \
                         patch.object(wv_mod.user32, "IsZoomed", return_value=1):
                        self.assertEqual(api._resolve_window_hwnd(), 0)
                        self.assertIsNone(api._query_win32_is_zoomed())
                        # Fallback uses cached _is_maximized (False -> True)
                        self.assertIs(api.toggle_maximize_window(), True)
                        fake_win.maximize.assert_called_once()

                    # Case B: Current process PID matches -> HWND accepted and IsZoomed queried
                    def _same_pid(hwnd, lpdw):
                        if hwnd == 0x8888 and lpdw:
                            lpdw._obj.value = os.getpid()
                        return 1

                    fake_win.maximize.reset_mock()
                    fake_win.restore.reset_mock()
                    api._is_maximized = False
                    with patch.object(wv_mod.user32, "FindWindowW", return_value=0x8888), \
                         patch.object(wv_mod.user32, "GetWindowThreadProcessId", side_effect=_same_pid), \
                         patch.object(wv_mod.user32, "IsZoomed", return_value=1):
                        self.assertEqual(api._resolve_window_hwnd(), 0x8888)
                        self.assertIs(api.get_window_maximized(), True)
                        self.assertIs(api.toggle_maximize_window(), False)
                        fake_win.restore.assert_called_once()
                finally:
                    api.shutdown_resources()


class TestCrossLayerHtmlCssJsContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cls.web_dir = os.path.join(project_root, "web")
        with open(os.path.join(cls.web_dir, "index.html"), "r", encoding="utf-8") as f:
            cls.html_src = f.read()
        with open(os.path.join(cls.web_dir, "css", "tailwind.min.css"), "r", encoding="utf-8") as f:
            cls.tw_src = f.read()
        with open(os.path.join(cls.web_dir, "css", "liquid_glass.css"), "r", encoding="utf-8") as f:
            cls.lg_src = f.read()
        with open(os.path.join(cls.web_dir, "js", "app.js"), "r", encoding="utf-8") as f:
            cls.app_js = f.read()
        with open(os.path.join(cls.web_dir, "js", "standalone_player.js"), "r", encoding="utf-8") as f:
            cls.sp_js = f.read()
        with open(os.path.join(cls.web_dir, "sw.js"), "r", encoding="utf-8") as f:
            cls.sw_js = f.read()

    def test_html_dom_ids_data_attributes_and_zero_duplicates(self):
        from html.parser import HTMLParser

        class _DOMContractParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.ids = set()
                self.dupes = []
                self.data_attrs = {}
                self.finger_caps = set()

            def handle_starttag(self, tag, attrs):
                ad = dict(attrs)
                el_id = ad.get("id")
                if el_id:
                    if el_id in self.ids:
                        self.dupes.append(el_id)
                    self.ids.add(el_id)
                for k, v in attrs:
                    if k.startswith("data-"):
                        self.data_attrs.setdefault(k, set()).add(v)
                cls_tokens = (ad.get("class") or "").split()
                if "btn-finger-cap" in cls_tokens and "data-fingers" in ad:
                    self.finger_caps.add(ad["data-fingers"])

        parser = _DOMContractParser()
        parser.feed(self.html_src)

        self.assertEqual(parser.dupes, [], f"Duplicate DOM IDs found: {parser.dupes}")

        required_ids = (
            "studio-titlebar",
            "btn-win-max",
            "icon-win-max",
            "studio-process-strip",
            "studio-playback-dock",
            "studio-macro-strip",
            "view-live",
            "view-library",
            "view-hotkeys",
            "view-mixer",
            "view-settings",
            "song-list-dropzone",
            "song-cards-list",
            "song-cards-list-full",
            "mixer-tracks-container",
            "waterfall-stage",
            "waterfall-canvas",
            "lyre-board",
            "chk-genshin-only",
            "chk-genshin-only-settings",
            "chk-auto-stop-esc",
            "chk-auto-pause-blur",
            "slider-key-hold",
            "val-key-hold",
            "badge-delay",
            "bar-delay-fill",
            "chk-humanize",
            "chk-humanize-mixer",
            "box-humanize-controls",
            "slider-humanize-jitter",
            "val-humanize-jitter",
            "slider-humanize-strum",
            "val-humanize-strum",
            "val-humanize-fingers",
            "chk-humanize-mistake",
            "chk-humanize-mistake-mixer",
            "box-mistake-controls",
            "slider-humanize-error",
            "val-humanize-error",
            "btn-reset-engine-settings",
            "engine-guard-summary",
            "summary-pill-esc",
            "summary-pill-window",
            "summary-pill-humanize",
        )
        for req_id in required_ids:
            self.assertIn(req_id, parser.ids, f"Missing critical DOM ID #{req_id} in web/index.html")

        self.assertEqual(
            parser.data_attrs.get("data-engine-preset"),
            {"natural", "competitive", "practice"},
        )
        self.assertEqual(parser.finger_caps, {"0", "2", "3", "4", "6"})

    def test_view_settings_and_process_strip_css_classes_all_compiled(self):
        import re
        from html.parser import HTMLParser

        class _SectionClassParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack = []
                self.targets = {"view-settings": set(), "studio-process-strip": set()}

            def handle_starttag(self, tag, attrs):
                ad = dict(attrs)
                el_id = ad.get("id")
                if tag == "section" and el_id in self.targets:
                    self.stack.append(el_id)
                elif self.stack:
                    self.stack.append(None)

                for c in (ad.get("class") or "").split():
                    for active in self.stack:
                        if active in self.targets:
                            self.targets[active].add(c)

            def handle_endtag(self, tag):
                if tag == "section" and self.stack:
                    while self.stack:
                        if self.stack.pop() is not None:
                            break

        parser = _SectionClassParser()
        parser.feed(self.html_src)

        combined_css = self.tw_src + "\n" + self.lg_src

        def _unescape_css(sel: str) -> str:
            s = re.sub(r"\\([0-9a-fA-F]{1,6})\s?", lambda m: chr(int(m.group(1), 16)), sel)
            return re.sub(r"\\(.)", r"\1", s)

        raw_matches = re.findall(r"\.((?:\\[0-9a-fA-F]{1,6}\s?|\\.|[A-Za-z0-9_-])+)", combined_css)
        defined_classes = {_unescape_css(m) for m in raw_matches}

        for section_id, used_classes in parser.targets.items():
            self.assertGreater(len(used_classes), 20)
            missing = sorted(
                c for c in used_classes
                if c not in defined_classes and c not in ("material-symbols-outlined", "dark")
            )
            self.assertEqual(
                missing,
                [],
                f"Uncompiled/missing CSS classes in #{section_id}: {missing}",
            )

    def test_js_api_rpc_signatures_sw_cache_and_js_syntax(self):
        import inspect
        import re

        # 1. Service Worker cache version check
        self.assertIn("CACHE_NAME = 'gsmusiclyre-v12-pro'", self.sw_js)

        # 2. Verify every pywebview.api.<method> / api.<method> call in app.js matches JsApi signature & arity
        for pattern in (r"pywebview\.api\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", r"\bapi\.([A-Za-z_][A-Za-z0-9_]*)\s*\("):
            for m in re.finditer(pattern, self.app_js):
                method = m.group(1)
                self.assertFalse(method.startswith("_"), f"Frontend calls private method: {method}")
                fn = getattr(JsApi, method, None)
                self.assertTrue(callable(fn), f"JsApi is missing public RPC method '{method}'")

                pos = m.end()
                depth = 1
                in_str = None
                chars = []
                while pos < len(self.app_js) and depth > 0:
                    c = self.app_js[pos]
                    if in_str:
                        chars.append(c)
                        if c == "\\":
                            pos += 2
                            continue
                        if c == in_str:
                            in_str = None
                        pos += 1
                        continue
                    if c in ("'", '"', "`"):
                        in_str = c
                        chars.append(c)
                    elif c in ("(", "[", "{"):
                        depth += 1
                        chars.append(c)
                    elif c in (")", "]", "}"):
                        depth -= 1
                        if depth > 0:
                            chars.append(c)
                    else:
                        chars.append(c)
                    pos += 1

                raw_args = "".join(chars).strip()
                if not raw_args:
                    arity = 0
                else:
                    d = 0
                    s = None
                    commas = 0
                    k = 0
                    while k < len(raw_args):
                        ch = raw_args[k]
                        if s:
                            if ch == "\\":
                                k += 2
                                continue
                            if ch == s:
                                s = None
                            k += 1
                            continue
                        if ch in ("'", '"', "`"):
                            s = ch
                        elif ch in ("(", "[", "{"):
                            d += 1
                        elif ch in (")", "]", "}"):
                            d -= 1
                        elif ch == "," and d == 0:
                            commas += 1
                        k += 1
                    arity = commas + 1

                sig = inspect.signature(fn)
                params = list(sig.parameters.values())[1:]
                pos_params = [
                    p for p in params
                    if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                min_args = sum(1 for p in pos_params if p.default is inspect.Parameter.empty)
                max_args = float("inf") if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params) else len(pos_params)
                self.assertTrue(
                    min_args <= arity <= max_args,
                    f"RPC call api.{method} passed {arity} args, expected {min_args}..{max_args}",
                )

        # 3. Balanced JS syntax & template literal check across app.js, standalone_player.js, sw.js
        for js_name, src in (
            ("app.js", self.app_js),
            ("standalone_player.js", self.sp_js),
            ("sw.js", self.sw_js),
        ):
            self._assert_balanced_js_syntax(js_name, src)

    def test_elastic_100vh_shell_titlebar_dblclick_and_waterfall_resize_contract(self):
        import re
        from html.parser import HTMLParser

        class _ElasticLayoutParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.by_id = {}
                self.all_classes = set()
                self.icon_win_max_text = ""
                self._in_icon_win_max = False
                self._btn_win_max_depth = 0
                self.icon_inside_btn_max = False

            def handle_starttag(self, tag, attrs):
                ad = dict(attrs)
                cls_set = set((ad.get("class") or "").split())
                self.all_classes.update(cls_set)
                el_id = ad.get("id")
                if self._btn_win_max_depth > 0:
                    self._btn_win_max_depth += 1
                if el_id == "btn-win-max":
                    self._btn_win_max_depth = 1
                if el_id == "icon-win-max":
                    self._in_icon_win_max = True
                    if self._btn_win_max_depth > 0:
                        self.icon_inside_btn_max = True
                if el_id:
                    self.by_id[el_id] = {"tag": tag, "classes": cls_set, "attrs": ad}

            def handle_data(self, data):
                if self._in_icon_win_max:
                    self.icon_win_max_text += data

            def handle_endtag(self, tag):
                if self._in_icon_win_max and tag == "span":
                    self._in_icon_win_max = False
                if self._btn_win_max_depth > 0:
                    self._btn_win_max_depth -= 1

        p = _ElasticLayoutParser()
        p.feed(self.html_src)

        # 1. Titlebar & maximize icon DOM contract
        self.assertEqual(p.by_id["studio-titlebar"]["tag"], "header")
        self.assertIn("pywebview-drag-region", p.by_id["studio-titlebar"]["classes"])
        self.assertTrue(p.icon_inside_btn_max, "#icon-win-max must be nested inside #btn-win-max")
        self.assertEqual(p.icon_win_max_text.strip(), "crop_square")

        # 2. Elastic shell & responsive view classes present in index.html & liquid_glass.css
        expected_elastic_classes = (
            "studio-shell-wrapper",
            "studio-main-shell",
            "studio-viewport-column",
            "live-studio-grid",
            "live-col-left",
            "live-col-right",
            "live-lyre-stage-card",
            "waterfall-stage-box",
            "library-full-card",
            "mixer-studio-grid",
            "mixer-tuning-card",
            "mixer-tracks-card",
            "studio-scrollable-card",
        )
        for cls_name in expected_elastic_classes:
            self.assertIn(cls_name, p.all_classes, f"Missing elastic shell class .{cls_name} in web/index.html")
            self.assertIn(f".{cls_name}", self.lg_src, f"Missing CSS rule .{cls_name} in web/css/liquid_glass.css")

        # 3. Artificial cramped height caps removed
        self.assertNotIn("h-28", p.by_id["waterfall-stage"]["classes"])
        self.assertNotIn("max-h-[450px]", p.by_id["song-cards-list-full"]["classes"])
        self.assertNotIn("max-h-[340px]", p.by_id["mixer-tracks-container"]["classes"])

        # 4. CSS 100vh desktop elastic rules & flex-1 active view rules present
        self.assertRegex(self.lg_src, r"\.studio-main-shell\s*\{[^}]*height:\s*100vh")
        self.assertRegex(self.lg_src, r"\.view-pane\.active\s*\{[^}]*flex:\s*1\s+1\s+0%")
        self.assertRegex(self.lg_src, r"#song-list-dropzone\s*\{[^}]*flex:\s*1\s+1\s+0%")
        self.assertRegex(self.lg_src, r"\.waterfall-stage-box\s*\{[^}]*flex:\s*1\s+1\s+0%")

        # 5. JS titlebar dblclick maximize/restore & ResizeObserver Waterfall contract
        self.assertIn("getElementById('studio-titlebar')", self.app_js)
        self.assertIn("getElementById('icon-win-max')", self.app_js)
        self.assertRegex(self.app_js, r"addEventListener\(\s*['\"]dblclick['\"]")
        self.assertIn("toggleWindowMaximize", self.app_js)
        self.assertIn("toggle_maximize_window", self.app_js)
        self.assertIn("get_window_maximized", self.app_js)
        self.assertIn("'filter_none'", self.app_js)
        self.assertIn("'crop_square'", self.app_js)
        self.assertIn("new ResizeObserver", self.app_js)
        self.assertIn("window.BUILTIN_SONGS", self.app_js)

    def _assert_balanced_js_syntax(self, name: str, src: str):
        import re

        stack = []
        i = 0
        n = len(src)
        line = 1
        while i < n:
            ch = src[i]
            if ch == "\n":
                line += 1
                i += 1
                continue
            if ch == "/" and i + 1 < n and src[i + 1] == "/":
                i += 2
                while i < n and src[i] != "\n":
                    i += 1
                continue
            if ch == "/" and i + 1 < n and src[i + 1] == "*":
                start_line = line
                i += 2
                closed = False
                while i + 1 < n:
                    if src[i] == "\n":
                        line += 1
                    if src[i] == "*" and src[i + 1] == "/":
                        i += 2
                        closed = True
                        break
                    i += 1
                self.assertTrue(closed, f"{name}: Unclosed block comment at line {start_line}")
                continue
            if ch in ("'", '"'):
                quote = ch
                start_line = line
                i += 1
                closed = False
                while i < n:
                    c = src[i]
                    if c == "\\":
                        if i + 1 < n and src[i + 1] == "\n":
                            line += 1
                        i += 2
                        continue
                    self.assertNotEqual(c, "\n", f"{name}: Unclosed string at line {start_line}")
                    if c == quote:
                        i += 1
                        closed = True
                        break
                    i += 1
                self.assertTrue(closed, f"{name}: Unclosed string at line {start_line}")
                continue
            if ch == "`":
                stack.append(("`", line))
                i += 1
                while i < n:
                    c = src[i]
                    if c == "\n":
                        line += 1
                        i += 1
                        continue
                    if c == "\\":
                        if i + 1 < n and src[i + 1] == "\n":
                            line += 1
                        i += 2
                        continue
                    if c == "`":
                        stack.pop()
                        i += 1
                        break
                    if c == "$" and i + 1 < n and src[i + 1] == "{":
                        stack.append(("${", line))
                        i += 2
                        break
                    i += 1
                continue
            if ch == "/":
                j = i - 1
                while j >= 0 and src[j] in " \t\r\n":
                    j -= 1
                prev_ch = src[j] if j >= 0 else ""
                prev_word_m = re.search(r"([A-Za-z0-9_$]+)\s*$", src[max(0, i - 20):i])
                prev_word = prev_word_m.group(1) if prev_word_m else ""
                is_regex = (
                    prev_ch in ("", "(", "[", "{", ",", ";", ":", "=", "?", "!", "&", "|", "^", "~", "+", "-", "*", "%", "<", ">")
                    or prev_word in ("return", "case", "throw", "typeof", "void", "delete", "in", "of")
                )
                if is_regex:
                    start_line = line
                    i += 1
                    in_cc = False
                    closed = False
                    while i < n:
                        rc = src[i]
                        if rc == "\\":
                            i += 2
                            continue
                        if rc == "\n":
                            break
                        if rc == "[":
                            in_cc = True
                        elif rc == "]":
                            in_cc = False
                        elif rc == "/" and not in_cc:
                            i += 1
                            while i < n and src[i].isalpha():
                                i += 1
                            closed = True
                            break
                        i += 1
                    self.assertTrue(closed, f"{name}: Unclosed regex literal at line {start_line}")
                    continue
            if ch in ("(", "[", "{"):
                stack.append((ch, line))
                i += 1
                continue
            if ch in (")", "]", "}"):
                self.assertTrue(bool(stack), f"{name}: Unexpected '{ch}' at line {line}")
                top, top_line = stack.pop()
                if ch == "}" and top == "${":
                    i += 1
                    while i < n:
                        c = src[i]
                        if c == "\n":
                            line += 1
                            i += 1
                            continue
                        if c == "\\":
                            if i + 1 < n and src[i + 1] == "\n":
                                line += 1
                            i += 2
                            continue
                        if c == "`":
                            self.assertTrue(stack and stack[-1][0] == "`", f"{name}: Mismatched template close at line {line}")
                            stack.pop()
                            i += 1
                            break
                        if c == "$" and i + 1 < n and src[i + 1] == "{":
                            stack.append(("${", line))
                            i += 2
                            break
                        i += 1
                    continue
                expected = {"(": ")", "[": "]", "{": "}"}
                self.assertEqual(expected.get(top), ch, f"{name}: Mismatched '{ch}' at line {line} for '{top}' at line {top_line}")
                i += 1
                continue
            i += 1

        self.assertEqual(stack, [], f"{name}: Unclosed syntax tokens: {stack}")


if __name__ == '__main__':
    unittest.main()
