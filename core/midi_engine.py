"""
core/midi_engine.py
High-precision MIDI parser, transposer, and schedule optimizer for Genshin Impact lyre.
Maps MIDI pitches to the 21 natural keys (Q-U, A-J, Z-M) with octave wrapping and auto-transposition.
"""

import ctypes
import os
import re
import json
from dataclasses import dataclass
from typing import List, Dict, Tuple, Optional, Set, Any
import mido

# WinMM multimedia timer for 1ms Windows sleep precision
winmm = ctypes.windll.winmm

def enable_high_precision_timer():
    """Request 1ms timer resolution on Windows."""
    try:
        winmm.timeBeginPeriod(1)
    except Exception:
        pass

def disable_high_precision_timer():
    """Restore normal timer resolution on Windows."""
    try:
        winmm.timeEndPeriod(1)
    except Exception:
        pass


# Natural pitch classes (0=C, 2=D, 4=E, 5=F, 7=G, 9=A, 11=B)
NATURAL_PITCH_CLASSES = frozenset({0, 2, 4, 5, 7, 9, 11})

# Genshin Impact: 21 keys (C3 to B5, 3 complete octaves)
GENSHIN_NOTE_TO_KEY: Dict[int, str] = {
    # Low Octave (C3 - B3)
    48: 'Z', 50: 'X', 52: 'C', 53: 'V', 55: 'B', 57: 'N', 59: 'M',
    # Mid Octave (C4 - B4)
    60: 'A', 62: 'S', 64: 'D', 65: 'F', 67: 'G', 69: 'H', 71: 'J',
    # High Octave (C5 - B5)
    72: 'Q', 74: 'W', 76: 'E', 77: 'R', 79: 'T', 81: 'Y', 83: 'U',
}

# Sky: Children of the Light (15 keys) - Standard PC Macro / Specy Layout
SKY_NOTE_TO_KEY_QWERT: Dict[int, str] = {
    60: 'Q', 62: 'W', 64: 'E', 65: 'R', 67: 'T',
    69: 'A', 71: 'S', 72: 'D', 74: 'F', 76: 'G',
    77: 'Z', 79: 'X', 81: 'C', 83: 'V', 84: 'B',
}

# Sky: Children of the Light (15 keys) - Steam Official Default Layout
SKY_NOTE_TO_KEY_STEAM: Dict[int, str] = {
    60: 'Y', 62: 'U', 64: 'I', 65: 'O', 67: 'P',
    69: 'H', 71: 'J', 72: 'K', 74: 'L', 76: ';',
    77: 'N', 79: 'M', 81: ',', 83: '.', 84: '/',
}

# Key to Note lookup dictionaries
GENSHIN_KEY_TO_NOTE = {v: k for k, v in GENSHIN_NOTE_TO_KEY.items()}
SKY_KEY_TO_NOTE_QWERT = {v: k for k, v in SKY_NOTE_TO_KEY_QWERT.items()}
SKY_KEY_TO_NOTE_STEAM = {v: k for k, v in SKY_NOTE_TO_KEY_STEAM.items()}

# Default alias for backwards compatibility
NOTE_TO_KEY = GENSHIN_NOTE_TO_KEY
KEY_TO_NOTE = GENSHIN_KEY_TO_NOTE

# Nearest natural pitch class lookup for accidentals
NEAREST_NATURAL_CLASS = {
    1: 0,   # C# -> C
    3: 4,   # D# -> E
    6: 7,   # F# -> G
    8: 9,   # G# -> A
    10: 9,  # A# -> A
}

# Sky: Children of the Light (15 keys) - Standard ABC Notation (A1-A5, B1-B5, C1-C5)
SKY_ABC_TO_NOTE: Dict[str, int] = {
    'A1': 60, 'A2': 62, 'A3': 64, 'A4': 65, 'A5': 67,
    'B1': 69, 'B2': 71, 'B3': 72, 'B4': 74, 'B5': 76,
    'C1': 77, 'C2': 79, 'C3': 81, 'C4': 83, 'C5': 84,
}

# Genshin Impact numeric key indices (0 to 20)
GENSHIN_INDEX_TO_NOTE: Dict[int, int] = {
    0: 48, 1: 50, 2: 52, 3: 53, 4: 55, 5: 57, 6: 59,
    7: 60, 8: 62, 9: 64, 10: 65, 11: 67, 12: 69, 13: 71,
    14: 72, 15: 74, 16: 76, 17: 77, 18: 79, 19: 81, 20: 83,
}

# Sky Cotl numeric key indices (0 to 14)
SKY_INDEX_TO_NOTE: Dict[int, int] = {
    0: 60, 1: 62, 2: 64, 3: 65, 4: 67,
    5: 69, 6: 71, 7: 72, 8: 74, 9: 76,
    10: 77, 11: 79, 12: 81, 13: 83, 14: 84,
}

# Sky: Children of the Light (15 keys) - 1-based Numeric notation (1 to 15)
SKY_15_INDEX_TO_NOTE: Dict[int, int] = {
    1: 60, 2: 62, 3: 64, 4: 65, 5: 67,
    6: 69, 7: 71, 8: 72, 9: 74, 10: 76,
    11: 77, 12: 79, 13: 81, 14: 83, 15: 84,
}

# Precompiled module-level regular expressions (eliminates repeated regex compilation inside loops)
_RE_KEY_INDEX = re.compile(r'(\d+)?Key(\d+)', re.IGNORECASE)
_RE_KEY_NUM_ONLY = re.compile(r'Key(\d+)', re.IGNORECASE)
_RE_SKY_15_TOKENS = re.compile(r'\b(1[0-5]|[1-9])\b')
_RE_SKY_ABC = re.compile(r'[ABC][1-5]', re.IGNORECASE)
_RE_SKY_ABC_WORD = re.compile(r'\b[ABC][1-5]\b', re.IGNORECASE)
_RE_HAS_NUMBERED = re.compile(r'[\+\-\'\.\^\_]?[1-7]')
_RE_HAS_ALPHA = re.compile(r'[A-Za-z]')
_RE_NUMBERED_ITER = re.compile(r'([\+\-\'\.\^\_]?)([1-7])([\+\-\'\.\^\_]*)')
_RE_NOTE_NAME = re.compile(r'([A-Ga-g]|do|re|mi|fa|sol|la|si|ti)([#b])?(\d)', re.IGNORECASE)
_RE_SECTION_HEADER = re.compile(
    r'^(?:\[|\()(?:verse|chorus|intro|outro|bridge|hook|pre-chorus|part|track|melody|chord|right hand|left hand|rh|lh|piano|lyre|guitar|interlude|section|break)[^\]\)]*(?:\]|\))$',
    re.IGNORECASE
)
_RE_META_LINE = re.compile(
    r'^(?:bpm|tempo|speed|title|name|author|artist|instrument|octave|key|transposition|nhịp|tốc độ)\s*[:=]',
    re.IGNORECASE
)
_RE_BPM_DECL = re.compile(r'(?:bpm|tempo|speed|nhịp|tốc độ)[\s:=]+(\d+(?:\.\d+)?)', re.IGNORECASE)
_RE_COMMENT_SPLIT = re.compile(r'//|#|;')
_RE_COMMENT_SPLIT_STEAM = re.compile(r'//|#')
_RE_INST_SKY = re.compile(r'instrument[\s:=]+sky', re.IGNORECASE)
_RE_INST_GENSHIN = re.compile(r'instrument[\s:=]+genshin', re.IGNORECASE)
_RE_SKY_8_TO_15 = re.compile(r'(?:\b|[\[\(])(?:[8-9]|1[0-5])(?:\b|[\]\)])')
_RE_ALL_NUMBERS = re.compile(r'\b\d+\b')
_RE_NOTE_TOKENS = re.compile(r'\[[^\]]+\]|\([^\)]+\)|\b[A-Za-z]{1,2}\b')
_RE_STEAM_PUNCT = re.compile(r'(?:\[[^\]]*[;,][^\]]*\])|(?:\b[;,]\b)')
_RE_WHITESPACE = re.compile(r'\s+')
_RE_MEASURE_BARS = re.compile(r'(?<=\s)\|(?=\s)|(?:^\|\s*)|(?:\s*\|$)')
_RE_TOKENIZE = re.compile(r'(\[[^\]]+\]|\([^\)]+\)|\{[^\}]+\}|[^\s\[\(\{\]\)\}]+)')
_RE_MS_DELAY = re.compile(r'^(\d+(?:\.\d+)?)(ms|s)?$', re.IGNORECASE)
_RE_COLON_SLASH = re.compile(r'[:/]')
_RE_STANDALONE_MS = re.compile(r'^(\d+(?:\.\d+)?)ms$', re.IGNORECASE)
_RE_REST_ONLY = re.compile(r'[-_~.]+')
_RE_TRAILING_DASH_STEAM = re.compile(r'([-_~]+)$')
_RE_TRAILING_DASH = re.compile(r'([-_~.]+)$')
_RE_MD_FENCE_START = re.compile(r'^```(?:json|txt|midi)?\s*', re.MULTILINE)
_RE_MD_FENCE_END = re.compile(r'```\s*$', re.MULTILINE)
_RE_LINE_COMMENT = re.compile(r'//[^\n\r]*')
_RE_BLOCK_COMMENT = re.compile(r'/\*.*?\*/', re.DOTALL)
_RE_TRAILING_COMMA = re.compile(r',\s*([\]}])')

_FULLWIDTH_TRANS_TABLE = str.maketrans({
    '【': '[', '】': ']', '〔': '[', '〕': ']', '［': '[', '］': ']',
    '（': '(', '）': ')', '｛': '{', '｝': '}',
    '～': '~', '—': '-', '–': '-', '一': '-', '―': '-',
    '。': '.', '　': ' ', '│': '|', '丨': '|', '¦': '|'
})

_NUM_MAP = {1: 60, 2: 62, 3: 64, 4: 65, 5: 67, 6: 69, 7: 71}
_BASE_NOTE_MAP = {
    'c': 0, 'd': 2, 'e': 4, 'f': 5, 'g': 7, 'a': 9, 'b': 11,
    'do': 0, 're': 2, 'mi': 4, 'fa': 5, 'sol': 7, 'la': 9, 'si': 11, 'ti': 11
}


@dataclass(slots=True)
class TrackInfo:
    index: int
    name: str
    channel: int
    note_count: int
    enabled: bool = True

@dataclass(slots=True)
class RawMidiNote:
    start_time: float  # in seconds
    duration: float
    pitch: int         # 0-127
    velocity: int
    channel: int
    track_index: int

@dataclass(slots=True)
class PlaybackNote:
    timestamp: float   # in seconds
    key: str           # 'Q', 'A', 'Z', etc.
    original_pitch: int
    transposed_pitch: int
    track_index: int
    velocity: int = 90
    duration: float = 0.0

@dataclass(slots=True)
class PlaybackChord:
    timestamp: float
    keys: List[str]
    notes: List[PlaybackNote]


class MidiEngine:
    def __init__(
        self,
        filepath: Optional[str] = None,
        target_instrument: str = 'genshin',
        skip_transpose: bool = False
    ):
        self.filepath: Optional[str] = filepath
        self.target_instrument: str = target_instrument
        self.filename: str = ""
        self.raw_notes: List[RawMidiNote] = []
        self.tracks: List[TrackInfo] = []
        self.duration_seconds: float = 0.0
        self.bpm: float = 120.0
        self.recommended_transpose: int = 0

        if filepath and os.path.exists(filepath):
            self.load_file(filepath, target_instrument=target_instrument, skip_transpose=skip_transpose)

    def load_file(self, filepath: str, target_instrument: str = 'genshin', skip_transpose: bool = False):
        """Parse MIDI or TXT sheet file, extract metadata, tracks, and note events."""
        self.filepath = filepath
        self.target_instrument = target_instrument
        self.filename = os.path.basename(filepath)
        self.raw_notes.clear()
        self.tracks.clear()

        # Magic byte detection for binary MIDI files (MThd) vs text/JSON sheets (even if saved with .mid extension)
        is_binary_midi = False
        try:
            with open(filepath, 'rb') as f:
                if f.read(4) == b'MThd':
                    is_binary_midi = True
        except Exception:
            pass

        if not is_binary_midi:
            self._load_text_file(filepath, target_instrument=target_instrument)
            return

        try:
            mid = mido.MidiFile(filepath, clip=True)
        except Exception:
            try:
                mid = mido.MidiFile(filepath)
            except Exception:
                return

        ticks_per_beat = getattr(mid, 'ticks_per_beat', 480) or 480
        messages_with_track = []

        for trk_idx, track in enumerate(mid.tracks):
            track_name = f"Track {trk_idx + 1}"
            channel_used = 0
            note_cnt = 0
            melodic_notes = 0
            abs_tick = 0

            for msg in track:
                abs_tick += msg.time
                msg_type = msg.type
                if msg_type == 'track_name':
                    track_name = msg.name.strip() or track_name
                elif msg_type in ('note_on', 'note_off'):
                    ch = getattr(msg, 'channel', 0)
                    channel_used = ch
                    if msg_type == 'note_on' and msg.velocity > 0:
                        note_cnt += 1
                        if ch != 9:
                            melodic_notes += 1
                        messages_with_track.append((abs_tick, trk_idx, 1, msg))
                    else:
                        messages_with_track.append((abs_tick, trk_idx, 2, msg))
                elif msg_type == 'set_tempo':
                    messages_with_track.append((abs_tick, trk_idx, 0, msg))

            self.tracks.append(TrackInfo(
                index=trk_idx,
                name=track_name,
                channel=channel_used,
                note_count=note_cnt,
                enabled=(melodic_notes > 0)
            ))

        if not any(t.enabled for t in self.tracks):
            for t in self.tracks:
                if t.note_count > 0:
                    t.enabled = True

        # Sort messages by tick, ordering set_tempo (0) -> note_on (1) -> note_off (2)
        messages_with_track.sort(key=lambda x: (x[0], x[2]))

        current_tick = 0
        current_sec = 0.0
        tempo = 500000  # Default 120 BPM
        inv_tpb_us = 1e-6 / ticks_per_beat
        sec_per_tick = tempo * inv_tpb_us
        tempo_last_sec = 0.0
        tempo_durations: Dict[int, float] = {}
        active_notes: Dict[Tuple[int, int, int], List[RawMidiNote]] = {}
        max_end_sec = 0.0

        for abs_tick, trk_idx, evt_order, msg in messages_with_track:
            delta_ticks = abs_tick - current_tick
            if delta_ticks > 0:
                current_sec += delta_ticks * sec_per_tick
                current_tick = abs_tick

            if evt_order == 0:  # set_tempo
                seg_dur = current_sec - tempo_last_sec
                if seg_dur > 0:
                    tempo_durations[tempo] = tempo_durations.get(tempo, 0.0) + seg_dur
                tempo = msg.tempo
                sec_per_tick = tempo * inv_tpb_us
                tempo_last_sec = current_sec
            elif evt_order == 1:  # note_on (velocity > 0)
                ch = getattr(msg, 'channel', 0)
                rn = RawMidiNote(
                    start_time=current_sec,
                    duration=0.12,
                    pitch=msg.note,
                    velocity=msg.velocity,
                    channel=ch,
                    track_index=trk_idx
                )
                self.raw_notes.append(rn)
                key_tuple = (trk_idx, ch, msg.note)
                bucket = active_notes.get(key_tuple)
                if bucket is None:
                    active_notes[key_tuple] = [rn]
                else:
                    bucket.append(rn)
                if current_sec + 0.12 > max_end_sec:
                    max_end_sec = current_sec + 0.12
            else:  # note_off or note_on with velocity == 0
                ch = getattr(msg, 'channel', 0)
                bucket = active_notes.get((trk_idx, ch, msg.note))
                if bucket:
                    rn = bucket.pop() if len(bucket) == 1 else bucket.pop(0)
                    dur = max(0.05, current_sec - rn.start_time)
                    rn.duration = dur
                    end_t = rn.start_time + dur
                    if end_t > max_end_sec:
                        max_end_sec = end_t

        tail_seg = max(current_sec, max_end_sec) - tempo_last_sec
        if tail_seg > 0:
            tempo_durations[tempo] = tempo_durations.get(tempo, 0.0) + tail_seg

        if tempo_durations:
            dominant_tempo = max(tempo_durations.items(), key=lambda kv: kv[1])[0]
            self.bpm = round(mido.tempo2bpm(dominant_tempo), 1)
        else:
            self.bpm = round(mido.tempo2bpm(tempo), 1)

        self.duration_seconds = max(current_sec, max_end_sec)
        self.recommended_transpose = 0 if skip_transpose else self.calculate_best_transpose(instrument=self.target_instrument)

    def calculate_best_transpose(self, instrument: str = 'genshin') -> int:
        """
        Analyze note pitch distribution using O(U) pitch histogram (where U <= 128 unique MIDI pitches)
        instead of iterating over all N raw_notes 25 times!
        """
        if not self.raw_notes:
            return 0

        # Build frequency histogram of melodic pitches (at most 128 unique values)
        pitch_counts: Dict[int, int] = {}
        for n in self.raw_notes:
            if n.channel != 9:
                pitch_counts[n.pitch] = pitch_counts.get(n.pitch, 0) + 1

        if not pitch_counts:
            for n in self.raw_notes:
                pitch_counts[n.pitch] = pitch_counts.get(n.pitch, 0) + 1
        if not pitch_counts:
            return 0

        min_range, max_range = (60, 84) if instrument.startswith('sky') else (48, 83)
        best_shift = 0
        best_score = -1e9
        pitch_items = list(pitch_counts.items())

        for shift in range(-12, 13):
            natural_count = 0
            in_range_count = 0
            folded_down_count = 0

            for pitch, cnt in pitch_items:
                shifted = pitch + shift
                if (shifted % 12) in NATURAL_PITCH_CLASSES:
                    natural_count += cnt
                if min_range <= shifted <= max_range:
                    in_range_count += cnt
                elif shifted > max_range:
                    folded_down_count += cnt

            score = (
                natural_count * 1000
                - folded_down_count * 30
                + in_range_count * 2
                - abs(shift) * 3
                + (50 if shift == 0 else 0)
            )

            if score > best_score:
                best_score = score
                best_shift = shift

        return best_shift

    def _resolve_json_key(self, raw_key: Any, is_genshin: bool, is_sky: bool = False, is_sky_steam: bool = False) -> List[int]:
        """Convert a raw JSON key representation into target MIDI pitch(es)."""
        pitches: List[int] = []
        if raw_key is None:
            return pitches

        if isinstance(raw_key, int):
            if is_genshin:
                p = GENSHIN_INDEX_TO_NOTE.get(raw_key % 21, 60)
            elif raw_key in SKY_15_INDEX_TO_NOTE:
                p = SKY_15_INDEX_TO_NOTE[raw_key]
            else:
                p = SKY_INDEX_TO_NOTE.get(raw_key % 15, 60)
            pitches.append(p)
        elif isinstance(raw_key, str):
            key_clean = raw_key.strip()
            m = _RE_KEY_INDEX.search(key_clean)
            if m:
                idx = int(m.group(2))
                p = GENSHIN_INDEX_TO_NOTE.get(idx % 21, 60) if is_genshin else SKY_INDEX_TO_NOTE.get(idx % 15, 60)
                pitches.append(p)
            elif key_clean.isdigit():
                idx = int(key_clean)
                if is_genshin:
                    p = GENSHIN_INDEX_TO_NOTE.get(idx % 21, 60)
                elif idx in SKY_15_INDEX_TO_NOTE:
                    p = SKY_15_INDEX_TO_NOTE[idx]
                else:
                    p = SKY_INDEX_TO_NOTE.get(idx % 15, 60)
                pitches.append(p)
            else:
                up = key_clean.upper()
                if up in SKY_ABC_TO_NOTE:
                    pitches.append(SKY_ABC_TO_NOTE[up])
                elif is_sky:
                    if is_sky_steam and up in SKY_KEY_TO_NOTE_STEAM:
                        pitches.append(SKY_KEY_TO_NOTE_STEAM[up])
                    elif up in SKY_KEY_TO_NOTE_QWERT:
                        pitches.append(SKY_KEY_TO_NOTE_QWERT[up])
                    elif up in SKY_KEY_TO_NOTE_STEAM:
                        pitches.append(SKY_KEY_TO_NOTE_STEAM[up])
                    elif up in GENSHIN_KEY_TO_NOTE:
                        pitches.append(GENSHIN_KEY_TO_NOTE[up])
                else:
                    if up in GENSHIN_KEY_TO_NOTE:
                        pitches.append(GENSHIN_KEY_TO_NOTE[up])
                    elif up in SKY_KEY_TO_NOTE_QWERT:
                        pitches.append(SKY_KEY_TO_NOTE_QWERT[up])
        elif isinstance(raw_key, (list, tuple)):
            for sub in raw_key:
                pitches.extend(self._resolve_json_key(sub, is_genshin, is_sky=is_sky, is_sky_steam=is_sky_steam))
        return pitches

    def _parse_json_notes(self, notes_list: list, data: dict, target_instrument: str = 'genshin') -> bool:
        """Parse structured notes list from Sky Studio / Specy JSON with exact timestamp precision."""
        if not notes_list:
            return False

        target_is_sky = target_instrument.startswith('sky')
        is_sky_steam = (target_instrument == 'sky_steam')

        meta_str = (str(data.get('type', '')) + " " + str(data.get('name', '')) + " " + self.filename).lower()
        if "genshin" in meta_str:
            is_genshin = True
            is_sky = False
        elif "sky" in meta_str or "cotl" in meta_str or target_is_sky:
            is_genshin = False
            is_sky = True
        else:
            is_genshin = False
            is_sky = True
            for item in notes_list:
                if isinstance(item, dict):
                    k = str(item.get('key', ''))
                    m = _RE_KEY_NUM_ONLY.search(k)
                    if m and int(m.group(1)) > 14:
                        is_genshin = True
                        is_sky = False
                        break
                    elif k.upper() in ('Y', 'U', 'H', 'J', 'N', 'M'):
                        is_genshin = True
                        is_sky = False
                        break

        max_t = 0.0
        min_non_zero = float('inf')
        for item in notes_list:
            if isinstance(item, dict):
                t = item.get('time')
                if t is None:
                    t = item.get('timestamp')
                if t is not None:
                    try:
                        val = float(t)
                        if val > max_t:
                            max_t = val
                        if 0 < val < min_non_zero:
                            min_non_zero = val
                    except Exception:
                        pass

        if min_non_zero == float('inf'):
            min_non_zero = 0.0
        is_ms = (max_t >= 500.0 or min_non_zero >= 10.0)
        time_scale = (1.0 / 1000.0) if is_ms else 1.0

        found_any = False
        for item in notes_list:
            if not isinstance(item, dict):
                continue

            raw_time = item.get('time')
            if raw_time is None:
                raw_time = item.get('timestamp') or 0
            try:
                t_sec = float(raw_time) * time_scale
            except Exception:
                t_sec = 0.0

            raw_key = item.get('key')
            if raw_key is None:
                raw_key = item.get('note') if item.get('note') is not None else item.get('pitch')
            if raw_key is None:
                continue

            pitches = self._resolve_json_key(raw_key, is_genshin, is_sky=is_sky, is_sky_steam=is_sky_steam)
            for p in pitches:
                self.raw_notes.append(RawMidiNote(
                    start_time=t_sec,
                    duration=0.15,
                    pitch=p,
                    velocity=90,
                    channel=0,
                    track_index=0
                ))
                found_any = True

        return found_any

    def _parse_json_columns(self, data: dict, target_instrument: str = 'genshin') -> bool:
        """Parse Specy V2/V3 JSON sheets with column timelines."""
        columns = data.get('columns')
        if not isinstance(columns, list) or not columns:
            return False

        bpm = float(data.get('bpm', self.bpm or 120.0))
        self.bpm = bpm
        column_step = (60.0 / bpm) * 0.25

        target_is_sky = target_instrument.startswith('sky')
        is_sky_steam = (target_instrument == 'sky_steam')

        meta_str = (str(data.get('type', '')) + " " + str(data.get('name', '')) + " " + self.filename).lower()
        if "genshin" in meta_str:
            is_genshin = True
            is_sky = False
        else:
            is_genshin = False
            is_sky = True

        found_any = False
        for col_idx, col in enumerate(columns):
            t_sec = col_idx * column_step
            notes = []
            if isinstance(col, list):
                if len(col) >= 2 and isinstance(col[1], list):
                    notes = col[1]
                elif len(col) > 0 and isinstance(col[0], list):
                    notes = col[0]
                else:
                    notes = col
            elif isinstance(col, dict):
                notes = col.get('notes', [])

            for n in notes:
                raw_key = n.get('key') if isinstance(n, dict) else n
                pitches = self._resolve_json_key(raw_key, is_genshin, is_sky=is_sky, is_sky_steam=is_sky_steam)
                for p in pitches:
                    self.raw_notes.append(RawMidiNote(
                        start_time=t_sec,
                        duration=0.15,
                        pitch=p,
                        velocity=90,
                        channel=0,
                        track_index=0
                    ))
                    found_any = True

        return found_any

    @staticmethod
    def _extract_sheet_pitches(
        token: str,
        is_sky: bool = False,
        is_sky_15: bool = False,
        is_sky_steam: bool = False,
        sheet_format: Optional[str] = None
    ) -> List[int]:
        """Convert a sheet token into MIDI pitches using precompiled regexes."""
        token = token.strip()
        if not token:
            return []

        if (token.startswith('[') and token.endswith(']')) or \
           (token.startswith('(') and token.endswith(')')) or \
           (token.startswith('{') and token.endswith('}')):
            inner = token[1:-1].strip()
        else:
            inner = token

        if not inner:
            return []

        if sheet_format is None:
            if is_sky_15:
                sheet_format = 'sky_15'
            elif is_sky_steam:
                sheet_format = 'sky_steam'
            elif is_sky:
                sheet_format = 'sky_qwert'
            else:
                sheet_format = 'genshin'

        pitches: List[int] = []

        # 1. Sky 1-15 numeric notation
        if sheet_format == 'sky_15' or is_sky_15:
            num_tokens = _RE_SKY_15_TOKENS.findall(inner)
            if num_tokens:
                for n_str in num_tokens:
                    val = int(n_str)
                    if val in SKY_15_INDEX_TO_NOTE:
                        pitches.append(SKY_15_INDEX_TO_NOTE[val])
                if pitches:
                    return pitches

        # 2. Sky ABC notation
        sky_abc_matches = _RE_SKY_ABC.findall(inner)
        if sky_abc_matches and (len(''.join(sky_abc_matches)) >= len(inner.replace(' ', '')) * 0.7 or sheet_format == 'sky_abc'):
            for m in sky_abc_matches:
                k = m.upper()
                if k in SKY_ABC_TO_NOTE:
                    pitches.append(SKY_ABC_TO_NOTE[k])
            if pitches:
                return pitches

        # 3. Numbered notation (1 to 7) with octave modifiers
        if sheet_format != 'sky_15' and _RE_HAS_NUMBERED.search(inner) and not _RE_HAS_ALPHA.search(inner):
            for m in _RE_NUMBERED_ITER.finditer(inner):
                prefix, digit_str, suffix = m.groups()
                digit = int(digit_str)
                base_p = _NUM_MAP.get(digit, 60)
                if '+' in prefix or "'" in prefix or '^' in prefix or '+' in suffix or "'" in suffix or '^' in suffix:
                    base_p += 12
                elif '-' in prefix or '-' in suffix:
                    base_p -= 12
                elif ('.' in prefix or '.' in suffix) and not ('..' in prefix or '..' in suffix):
                    base_p -= 12
                pitches.append(base_p)
            if pitches:
                return pitches

        # 4. Explicit Piano note names WITH octave numbers
        matches = list(_RE_NOTE_NAME.finditer(inner))
        if matches and len(''.join(m.group(0) for m in matches)) >= len(inner.replace(' ', '')) * 0.7:
            for m in matches:
                name = m.group(1).lower()
                acc = m.group(2)
                octave = int(m.group(3))
                pitch_class = _BASE_NOTE_MAP.get(name, 0)
                if acc == '#':
                    pitch_class += 1
                elif acc == 'b':
                    pitch_class -= 1
                pitch = (octave + 1) * 12 + pitch_class
                if 21 <= pitch <= 108:
                    pitches.append(pitch)
            if pitches:
                return pitches

        # 5. Keyboard keys according to exact detected sheet format
        for ch in inner:
            up = ch.upper()
            if sheet_format == 'sky_steam':
                if up in SKY_KEY_TO_NOTE_STEAM:
                    pitches.append(SKY_KEY_TO_NOTE_STEAM[up])
                elif ch in (';', ',', '.', '/'):
                    pitches.append(SKY_KEY_TO_NOTE_STEAM.get(ch, 60))
            elif sheet_format == 'sky_qwert':
                if up in SKY_KEY_TO_NOTE_QWERT:
                    pitches.append(SKY_KEY_TO_NOTE_QWERT[up])
            elif sheet_format == 'genshin':
                if up in GENSHIN_KEY_TO_NOTE:
                    pitches.append(GENSHIN_KEY_TO_NOTE[up])
            else:
                if is_sky_steam and (up in SKY_KEY_TO_NOTE_STEAM or ch in (';', ',', '.', '/')):
                    pitches.append(SKY_KEY_TO_NOTE_STEAM.get(up if up in SKY_KEY_TO_NOTE_STEAM else ch, 60))
                elif is_sky and up in SKY_KEY_TO_NOTE_QWERT:
                    pitches.append(SKY_KEY_TO_NOTE_QWERT[up])
                elif up in GENSHIN_KEY_TO_NOTE:
                    pitches.append(GENSHIN_KEY_TO_NOTE[up])

        return pitches

    _extract_pitches_from_token = _extract_sheet_pitches

    def _parse_plain_text_sheet(self, content: str, target_instrument: str = 'genshin'):
        """Parse human-written text sheets with beat step delays or explicit ms timings."""
        lines = content.splitlines()
        content_lower = content.lower()

        target_is_sky = target_instrument.startswith('sky')
        target_is_steam = (target_instrument == 'sky_steam')

        body_lines = []
        for line in lines:
            l = line.strip()
            if not l or l.startswith(('//', '#', '--')):
                continue
            if not target_is_steam and l.startswith(';'):
                continue
            if _RE_META_LINE.match(l) or _RE_SECTION_HEADER.match(l):
                continue
            l = (_RE_COMMENT_SPLIT_STEAM if target_is_steam else _RE_COMMENT_SPLIT).split(l)[0].strip()
            if l:
                body_lines.append(l)

        music_body = ' '.join(body_lines)
        fname_lower = self.filename.lower()
        has_sky_keyword = (
            'sky' in fname_lower
            or 'cotl' in fname_lower
            or bool(_RE_INST_SKY.search(content_lower))
            or target_is_sky
        )
        has_genshin_keyword = (
            'genshin' in fname_lower
            or bool(_RE_INST_GENSHIN.search(content_lower))
        )

        sky_abc_count = len(_RE_SKY_ABC_WORD.findall(music_body))
        has_sky_8_to_15 = bool(_RE_SKY_8_TO_15.search(music_body))
        all_numbers = _RE_ALL_NUMBERS.findall(music_body)
        is_only_numbers = len(all_numbers) >= 5 and not bool(_RE_HAS_ALPHA.search(music_body))

        note_tokens = _RE_NOTE_TOKENS.findall(music_body)
        all_alpha = ''.join(c for tok in note_tokens for c in tok if c.isalpha()).upper()
        steam_exclusive_chars = sum(1 for c in all_alpha if c in ('O', 'P', 'K', 'L'))
        has_steam_punct = bool(_RE_STEAM_PUNCT.search(music_body))

        if sky_abc_count >= 3:
            sheet_format = 'sky_abc'
        elif has_sky_8_to_15 or (is_only_numbers and any(int(x) > 7 for x in all_numbers if x.isdigit())):
            sheet_format = 'sky_15'
        elif is_only_numbers and target_is_sky:
            sheet_format = 'sky_15'
        elif target_is_steam:
            sheet_format = 'sky_steam'
        elif target_is_sky:
            sheet_format = 'sky_steam' if (steam_exclusive_chars >= 2 or has_steam_punct) else 'sky_qwert'
        elif steam_exclusive_chars >= 2 or (steam_exclusive_chars >= 1 and has_steam_punct):
            sheet_format = 'sky_steam'
        elif has_sky_keyword and not has_genshin_keyword:
            sheet_format = 'sky_qwert'
        elif has_genshin_keyword:
            sheet_format = 'genshin'
        else:
            sheet_format = 'sky_steam' if target_is_steam else ('sky_qwert' if target_is_sky else 'genshin')

        is_sky_15 = (sheet_format == 'sky_15')
        is_sky_abc = (sheet_format == 'sky_abc')
        valid_key_map = (
            SKY_KEY_TO_NOTE_STEAM if sheet_format == 'sky_steam'
            else (SKY_KEY_TO_NOTE_QWERT if sheet_format == 'sky_qwert' else GENSHIN_KEY_TO_NOTE)
        )

        beat_step = 60.0 / max(20.0, min(600.0, self.bpm))
        current_time = 0.0

        for line in lines:
            line_str = line.strip()
            if not line_str:
                continue

            if line_str.startswith(('//', '#', '--')) or (sheet_format != 'sky_steam' and line_str.startswith(';')):
                bpm_m = _RE_BPM_DECL.search(line_str)
                if bpm_m:
                    try:
                        self.bpm = float(bpm_m.group(1))
                        beat_step = 60.0 / max(20.0, min(600.0, self.bpm))
                    except Exception:
                        pass
                continue

            if _RE_SECTION_HEADER.match(line_str):
                continue

            line_str = (_RE_COMMENT_SPLIT_STEAM if sheet_format == 'sky_steam' else _RE_COMMENT_SPLIT).split(line_str)[0].strip()
            if not line_str:
                continue

            if _RE_META_LINE.match(line_str):
                bpm_m = _RE_BPM_DECL.search(line_str)
                if bpm_m:
                    try:
                        self.bpm = float(bpm_m.group(1))
                        beat_step = 60.0 / max(20.0, min(600.0, self.bpm))
                    except Exception:
                        pass
                continue

            if sheet_format == 'genshin':
                words = [w for w in _RE_WHITESPACE.split(line_str) if len(w) > 1 and not w.startswith(('[', '(', '{'))]
                if len(words) >= 3:
                    non_music_chars = sum(1 for c in line_str if c.upper() in ('O', 'P', 'K', 'L') or ord(c) > 127)
                    if non_music_chars >= 4:
                        continue

            line_str = _RE_MEASURE_BARS.sub(' ', line_str).strip()
            if not line_str:
                continue

            tokens = _RE_TOKENIZE.findall(line_str)
            i = 0
            n_tokens = len(tokens)
            line_is_sky15_digits: Optional[bool] = None
            while i < n_tokens:
                tok = tokens[i].strip()
                i += 1
                if not tok:
                    continue

                delay_sec = None
                if i < n_tokens:
                    next_tok = tokens[i].strip()
                    ms_match = _RE_MS_DELAY.match(next_tok)
                    if ms_match:
                        val = float(ms_match.group(1))
                        unit = (ms_match.group(2) or '').lower()
                        is_delay = False
                        if unit == 'ms':
                            delay_sec = val / 1000.0
                            is_delay = True
                        elif unit == 's':
                            delay_sec = val
                            is_delay = True
                        elif '.' in ms_match.group(1) and 0.05 <= val <= 10.0:
                            delay_sec = val
                            is_delay = True
                        elif 20.0 <= val <= 10000.0:
                            if line_is_sky15_digits is None:
                                line_is_sky15_digits = (
                                    n_tokens > 5 and all(int(t) <= 15 for t in tokens if t.isdigit())
                                )
                            if not line_is_sky15_digits:
                                delay_sec = val / 1000.0
                                is_delay = True

                        if is_delay:
                            i += 1

                if (':' in tok or '/' in tok) and not (tok.startswith('[') or tok.startswith('(')):
                    parts = _RE_COLON_SLASH.split(tok)
                    if len(parts) == 2:
                        val_str = parts[1].rstrip('ms').rstrip('s')
                        try:
                            val = float(val_str)
                            tok = parts[0]
                            delay_sec = val / 1000.0 if val >= 10.0 else val
                        except Exception:
                            pass

                standalone_ms = _RE_STANDALONE_MS.match(tok)
                if standalone_ms:
                    current_time += float(standalone_ms.group(1)) / 1000.0
                    continue

                step_mult = 1.0
                if not (tok.startswith('[') and tok.endswith(']')) and not (tok.startswith('(') and tok.endswith(')')):
                    if tok.endswith('__'):
                        step_mult = 0.25
                        tok = tok[:-2]
                    elif tok.endswith('_'):
                        step_mult = 0.5
                        tok = tok[:-1]
                    elif tok.endswith('.') and not tok.endswith('..') and len(tok) > 1 and tok[:-1].isdigit():
                        step_mult = 1.5
                        tok = tok[:-1]

                effective_step = (delay_sec if delay_sec is not None else beat_step) * step_mult

                if _RE_REST_ONLY.fullmatch(tok):
                    if sheet_format == 'sky_steam' and tok == '.':
                        pass
                    else:
                        current_time += len(tok) * effective_step
                        continue

                if sheet_format == 'sky_steam' and tok == '/':
                    pass
                elif tok in ('|', '/', '//', '||'):
                    continue

                if _RE_SECTION_HEADER.match(tok):
                    continue

                if tok == '0':
                    current_time += effective_step
                    continue

                extra_rest = 0.0
                trailing_dash_m = (
                    _RE_TRAILING_DASH_STEAM.search(tok) if sheet_format == 'sky_steam'
                    else _RE_TRAILING_DASH.search(tok)
                )
                if trailing_dash_m and not (tok.startswith('[') and tok.endswith(']')) and not (tok.startswith('(') and tok.endswith(')')):
                    dash_str = trailing_dash_m.group(1)
                    extra_rest = len(dash_str) * beat_step
                    tok = tok[:-len(dash_str)]
                    if not tok:
                        current_time += extra_rest
                        continue

                if '-' in tok and not (tok.startswith('[') and tok.endswith(']')) and not (tok.startswith('(') and tok.endswith(')')):
                    sub_parts = [p.strip() for p in tok.split('-') if p.strip()]
                    if len(sub_parts) > 1:
                        sub_pitches = [self._extract_sheet_pitches(p, sheet_format=sheet_format) for p in sub_parts]
                        if all(sp for sp in sub_pitches):
                            sub_step = effective_step / len(sub_parts)
                            for idx, sp in enumerate(sub_pitches):
                                t_sub = current_time + idx * sub_step
                                for p in sp:
                                    self.raw_notes.append(RawMidiNote(
                                        start_time=t_sub,
                                        duration=0.15,
                                        pitch=p,
                                        velocity=90,
                                        channel=0,
                                        track_index=0
                                    ))
                            current_time += effective_step + extra_rest
                            continue

                if (tok.startswith('[') and tok.endswith(']')) or \
                   (tok.startswith('(') and tok.endswith(')')) or \
                   (tok.startswith('{') and tok.endswith('}')):
                    pitches = self._extract_sheet_pitches(tok, sheet_format=sheet_format)
                    for p in pitches:
                        self.raw_notes.append(RawMidiNote(
                            start_time=current_time,
                            duration=0.15,
                            pitch=p,
                            velocity=90,
                            channel=0,
                            track_index=0
                        ))
                    if pitches:
                        current_time += effective_step + extra_rest

                elif is_sky_abc and _RE_SKY_ABC.findall(tok):
                    pitches = self._extract_sheet_pitches(tok, sheet_format='sky_abc')
                    for p in pitches:
                        self.raw_notes.append(RawMidiNote(
                            start_time=current_time,
                            duration=0.15,
                            pitch=p,
                            velocity=90,
                            channel=0,
                            track_index=0
                        ))
                    if pitches:
                        current_time += effective_step + extra_rest

                elif (
                    len(tok) > 1
                    and delay_sec is None
                    and not is_sky_abc
                    and not is_sky_15
                    and all(c.upper() in valid_key_map for c in tok)
                ):
                    sub_step = effective_step / len(tok)
                    for ch in tok:
                        pitches = self._extract_sheet_pitches(ch, sheet_format=sheet_format)
                        for p in pitches:
                            self.raw_notes.append(RawMidiNote(
                                start_time=current_time,
                                duration=0.15,
                                pitch=p,
                                velocity=90,
                                channel=0,
                                track_index=0
                            ))
                        current_time += sub_step
                    current_time += extra_rest
                else:
                    pitches = self._extract_sheet_pitches(tok, sheet_format=sheet_format)
                    for p in pitches:
                        self.raw_notes.append(RawMidiNote(
                            start_time=current_time,
                            duration=0.15,
                            pitch=p,
                            velocity=90,
                            channel=0,
                            track_index=0
                        ))
                    if pitches:
                        current_time += effective_step + extra_rest

        if self.raw_notes:
            max_note_end = max(n.start_time + n.duration for n in self.raw_notes)
            self.duration_seconds = max(current_time, max_note_end)

    def _load_text_file(self, filepath: str, target_instrument: str = 'genshin'):
        """Parse human-readable or structured TXT sheet music into RawMidiNotes."""
        content = ""
        for enc in ('utf-8', 'utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be', 'gb18030', 'gbk', 'shift-jis', 'cp1252', 'cp1258', 'latin-1'):
            try:
                with open(filepath, 'r', encoding=enc) as f:
                    content = f.read()
                break
            except Exception:
                continue

        if not content:
            return

        content = _RE_MD_FENCE_START.sub('', content.strip())
        content = _RE_MD_FENCE_END.sub('', content).strip()
        content = content.translate(_FULLWIDTH_TRANS_TABLE).replace('…', '...')

        self.bpm = 120.0
        bpm_match = _RE_BPM_DECL.search(content)
        if bpm_match:
            try:
                val = float(bpm_match.group(1))
                if 20 <= val <= 600:
                    self.bpm = val
            except Exception:
                pass

        parsed_as_json = False
        trimmed = content.strip()

        # Fast guard: every supported JSON sheet format contains at least one JSON object '{'
        if '{' in trimmed:
            clean = trimmed.lstrip('\ufeff')
            clean = _RE_LINE_COMMENT.sub('', clean)
            clean = _RE_BLOCK_COMMENT.sub('', clean)
            clean = _RE_TRAILING_COMMA.sub(r'\1', clean).strip()
            f_curly = clean.find('{')
            f_sq = clean.find('[')
            if f_curly != -1 and f_sq != -1:
                first_idx = min(f_curly, f_sq)
            elif f_curly != -1:
                first_idx = f_curly
            else:
                first_idx = f_sq
            last_idx = max(clean.rfind('}'), clean.rfind(']'))
            sanitized_json = clean[first_idx:last_idx + 1].strip() if (first_idx != -1 and last_idx > first_idx) else clean
        else:
            sanitized_json = ""

        if (sanitized_json.startswith('[') and sanitized_json.endswith(']')) or (sanitized_json.startswith('{') and sanitized_json.endswith('}')):
            try:
                data = json.loads(sanitized_json)
                if isinstance(data, dict):
                    if 'bpm' in data:
                        self.bpm = float(data.get('bpm', 120))
                    notes_list = data.get('songNotes') or data.get('notes') or data.get('score') or []
                    if notes_list:
                        parsed_as_json = self._parse_json_notes(notes_list, data, target_instrument=target_instrument)
                    elif 'columns' in data:
                        parsed_as_json = self._parse_json_columns(data, target_instrument=target_instrument)
                elif isinstance(data, list):
                    if len(data) > 0 and isinstance(data[0], dict):
                        if 'songNotes' in data[0]:
                            self.bpm = float(data[0].get('bpm', 120))
                            parsed_as_json = self._parse_json_notes(data[0].get('songNotes', []), data[0], target_instrument=target_instrument)
                        elif 'columns' in data[0]:
                            self.bpm = float(data[0].get('bpm', 120))
                            parsed_as_json = self._parse_json_columns(data[0], target_instrument=target_instrument)
                        else:
                            parsed_as_json = self._parse_json_notes(data, {}, target_instrument=target_instrument)
                    else:
                        parsed_as_json = self._parse_json_notes(data, {}, target_instrument=target_instrument)
            except Exception:
                parsed_as_json = False

        if not parsed_as_json:
            self._parse_plain_text_sheet(content, target_instrument=target_instrument)

        if self.raw_notes:
            self.raw_notes.sort(key=lambda n: n.start_time)
            max_time = max(n.start_time + n.duration for n in self.raw_notes)
            self.duration_seconds = max_time
            self.tracks.append(TrackInfo(
                index=0,
                name="Sheet Text Melody",
                channel=0,
                note_count=len(self.raw_notes),
                enabled=True
            ))
            self.recommended_transpose = 0
        else:
            self.duration_seconds = 0.0
            self.recommended_transpose = 0

    def get_playable_chords(
        self,
        transpose_semitones: int = 0,
        handle_accidentals: str = 'nearest',
        enabled_tracks: Optional[Set[int]] = None,
        chord_tolerance_sec: float = 0.028,
        speed_factor: float = 1.0,
        instrument: str = 'genshin'
    ) -> List[PlaybackChord]:
        """Process raw notes into sorted, time-aligned chords of playable keys."""
        if not self.raw_notes:
            return []

        if instrument == 'sky_steam':
            note_map = SKY_NOTE_TO_KEY_STEAM
            min_pitch, max_pitch = 60, 84
        elif instrument in ('sky', 'sky_qwert'):
            note_map = SKY_NOTE_TO_KEY_QWERT
            min_pitch, max_pitch = 60, 84
        else:
            note_map = GENSHIN_NOTE_TO_KEY
            min_pitch, max_pitch = 48, 83

        all_channel_9 = all(rn.channel == 9 for rn in self.raw_notes)

        if enabled_tracks is not None:
            has_matching = any(rn.track_index in enabled_tracks for rn in self.raw_notes if (rn.channel != 9 or all_channel_9))
            if not has_matching:
                enabled_tracks = None

        speed_factor = max(0.1, min(4.0, speed_factor))
        inv_speed = 1.0 / speed_factor
        notes_to_play: List[PlaybackNote] = []

        # Precompute pitch -> (transposed_pitch, key) lookup table for all 128 MIDI pitches (O(1) per note)
        pitch_lookup: Dict[int, Optional[Tuple[int, str]]] = {}
        for p in range(128):
            tp = p + transpose_semitones
            pc = tp % 12
            if pc not in NATURAL_PITCH_CLASSES:
                if handle_accidentals == 'drop':
                    pitch_lookup[p] = None
                    continue
                target_class = NEAREST_NATURAL_CLASS.get(pc, pc)
                tp += (target_class - pc)
            while tp < min_pitch:
                tp += 12
            while tp > max_pitch:
                tp -= 12
            k = note_map.get(tp)
            pitch_lookup[p] = (tp, k) if k else None

        for rn in self.raw_notes:
            if rn.channel == 9 and not all_channel_9:
                continue
            if enabled_tracks is not None and rn.track_index not in enabled_tracks:
                continue

            mapped = pitch_lookup.get(rn.pitch)
            if mapped:
                tp, key = mapped
                notes_to_play.append(PlaybackNote(
                    timestamp=rn.start_time * inv_speed,
                    key=key,
                    original_pitch=rn.pitch,
                    transposed_pitch=tp,
                    track_index=rn.track_index,
                    velocity=rn.velocity,
                    duration=rn.duration * inv_speed
                ))

        notes_to_play.sort(key=lambda x: x.timestamp)
        max_keys = 3 if instrument.startswith('sky') else 6
        is_sky_inst = instrument.startswith('sky')

        def build_chord(ts: float, keys_set: Set[str], notes_list: List[PlaybackNote]) -> PlaybackChord:
            # Deduplicate by key keeping the strongest velocity note per key
            best_by_key: Dict[str, PlaybackNote] = {}
            for n in notes_list:
                if n.key in keys_set:
                    prev = best_by_key.get(n.key)
                    if prev is None or n.velocity > prev.velocity:
                        best_by_key[n.key] = n
            sorted_notes = sorted(best_by_key.values(), key=lambda n: n.transposed_pitch)
            if len(sorted_notes) > max_keys:
                # Keep top melody + bottom bass + strongest velocity inner notes
                top_note = sorted_notes[-1]
                bot_note = sorted_notes[0]
                middle = sorted(sorted_notes[1:-1], key=lambda n: n.velocity, reverse=True)
                keep_cnt = max(0, max_keys - 2)
                kept = [bot_note] + middle[:keep_cnt] + [top_note]
                kept.sort(key=lambda n: n.transposed_pitch)
                sorted_notes = kept
            ordered_keys = [n.key for n in sorted_notes]
            return PlaybackChord(timestamp=ts, keys=ordered_keys, notes=sorted_notes)

        chords: List[PlaybackChord] = []
        if not notes_to_play:
            return chords

        current_chord_time = notes_to_play[0].timestamp
        current_keys: Set[str] = set()
        current_notes: List[PlaybackNote] = []

        for p_note in notes_to_play:
            if abs(p_note.timestamp - current_chord_time) <= chord_tolerance_sec:
                current_keys.add(p_note.key)
                current_notes.append(p_note)
            else:
                if current_keys:
                    chords.append(build_chord(current_chord_time, current_keys, current_notes))
                current_chord_time = p_note.timestamp
                current_keys = {p_note.key}
                current_notes = [p_note]

        if current_keys:
            chords.append(build_chord(current_chord_time, current_keys, current_notes))

        return chords
