"""
core/input_driver.py
Low-level Win32 DirectInput driver for sending hardware scancodes to Genshin Impact.
Bypasses typical anti-cheat virtual-key filters by sending KEYEVENTF_SCANCODE directly.
"""

import ctypes
import threading
import time
from ctypes import wintypes
from typing import Set, Iterable, List, Dict, Optional

# SendInput constants
INPUT_KEYBOARD = 1
KEYEVENTF_KEYDOWN = 0x0000
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

# Hardware ScanCodes (DirectInput / Set 1) for Genshin Lyre (21 keys) and Sky COTL (15 keys)
SCAN_CODES: Dict[str, int] = {
    # Top Row
    'Q': 0x10, 'W': 0x11, 'E': 0x12, 'R': 0x13, 'T': 0x14, 'Y': 0x15, 'U': 0x16, 'I': 0x17, 'O': 0x18, 'P': 0x19,
    # Middle Row
    'A': 0x1E, 'S': 0x1F, 'D': 0x20, 'F': 0x21, 'G': 0x22, 'H': 0x23, 'J': 0x24, 'K': 0x25, 'L': 0x26, ';': 0x27,
    # Bottom Row
    'Z': 0x2C, 'X': 0x2D, 'C': 0x2E, 'V': 0x2F, 'B': 0x30, 'N': 0x31, 'M': 0x32, ',': 0x33, '.': 0x34, '/': 0x35,
}

# Precomputed O(1) lookup tables (eliminates per-note .upper() / .isalpha() / .values() overhead)
_VALID_SCANCODES = frozenset(SCAN_CODES.values())
CHAR_TO_SCANCODE: Dict[str, int] = {}
for _k, _sc in SCAN_CODES.items():
    CHAR_TO_SCANCODE[_k] = _sc
    CHAR_TO_SCANCODE[_k.lower()] = _sc
_CHAR_TO_SCANCODE = CHAR_TO_SCANCODE

# Windows C struct definitions
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]

class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]

class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("mi", MOUSEINPUT),
        ("hi", HARDWAREINPUT),
    ]

class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]

_SIZEOF_INPUT = ctypes.sizeof(INPUT)

user32 = ctypes.windll.user32
SendInput = user32.SendInput
SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
SendInput.restype = wintypes.UINT

# Reverse mapping from scancode to Windows Virtual Key (VK)
PUNCT_VK = {';': 0xBA, ',': 0xBC, '.': 0xBE, '/': 0xBF}
SCAN_TO_VK = {v: (ord(k) if k.isalpha() else PUNCT_VK.get(k, 0)) for k, v in SCAN_CODES.items()}
_ACTIVE_SCANCODES: Set[int] = set()
_INPUT_LOCK = threading.RLock()
_IS_ADMIN_CACHE: Optional[bool] = None

def _create_key_input(scancode: int, flags: int) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = 0
    inp.union.ki.wScan = scancode
    inp.union.ki.dwFlags = flags | KEYEVENTF_SCANCODE
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = 0
    return inp

# Pre-allocated keydown and keyup INPUT structs & 1-element C arrays per scancode for zero-allocation dispatch
_KEYDOWN_STRUCTS: Dict[int, INPUT] = {
    sc: _create_key_input(sc, KEYEVENTF_KEYDOWN) for sc in _VALID_SCANCODES
}
_KEYUP_STRUCTS: Dict[int, INPUT] = {
    sc: _create_key_input(sc, KEYEVENTF_KEYUP) for sc in _VALID_SCANCODES
}
_SINGLE_KEYDOWN_ARR = {
    sc: (INPUT * 1)(inp) for sc, inp in _KEYDOWN_STRUCTS.items()
}
_SINGLE_KEYUP_ARR = {
    sc: (INPUT * 1)(inp) for sc, inp in _KEYUP_STRUCTS.items()
}
_ALL_KEYUP_ARRAY = (INPUT * len(_VALID_SCANCODES))(*_KEYUP_STRUCTS.values())
_ALL_KEYUP_COUNT = len(_VALID_SCANCODES)

def press_scancodes_down(scancodes: Iterable[int]) -> None:
    """Send keydown events for a set of scancodes with zero per-call struct allocation."""
    if isinstance(scancodes, (tuple, list)):
        n_raw = len(scancodes)
        if n_raw == 0:
            return
        if n_raw == 1:
            sc = scancodes[0]
            if not isinstance(sc, int):
                return
            was_active = False
            with _INPUT_LOCK:
                if sc in _ACTIVE_SCANCODES:
                    _ACTIVE_SCANCODES.discard(sc)
                    was_active = True
            if was_active:
                arr_up = _SINGLE_KEYUP_ARR.get(sc)
                if arr_up is None:
                    arr_up = (INPUT * 1)(_create_key_input(sc, KEYEVENTF_KEYUP))
                SendInput(1, arr_up, _SIZEOF_INPUT)
                time.sleep(0.002)
            arr = _SINGLE_KEYDOWN_ARR.get(sc)
            if arr is None:
                arr = (INPUT * 1)(_create_key_input(sc, KEYEVENTF_KEYDOWN))
            with _INPUT_LOCK:
                _ACTIVE_SCANCODES.add(sc)
            SendInput(1, arr, _SIZEOF_INPUT)
            return

    target_sc = [sc for sc in scancodes if sc in _VALID_SCANCODES or isinstance(sc, int)]
    n = len(target_sc)
    if n == 0:
        return

    if n == 1:
        press_scancodes_down((target_sc[0],))
        return

    with _INPUT_LOCK:
        stuck_sc = [sc for sc in target_sc if sc in _ACTIVE_SCANCODES]
    if stuck_sc:
        release_scancodes_up(stuck_sc)
        time.sleep(0.002)

    inputs = [
        (_KEYDOWN_STRUCTS.get(sc) or _create_key_input(sc, KEYEVENTF_KEYDOWN))
        for sc in target_sc
    ]
    with _INPUT_LOCK:
        _ACTIVE_SCANCODES.update(target_sc)

    arr = (INPUT * n)(*inputs)
    SendInput(n, arr, _SIZEOF_INPUT)

def release_scancodes_up(scancodes: Iterable[int]) -> None:
    """Send keyup events for a set of scancodes with fast single-key C-array path."""
    if isinstance(scancodes, (list, tuple)) and len(scancodes) == 1:
        sc = scancodes[0]
        with _INPUT_LOCK:
            _ACTIVE_SCANCODES.discard(sc)
        arr = _SINGLE_KEYUP_ARR.get(sc)
        if arr is None:
            arr = (INPUT * 1)(_create_key_input(sc, KEYEVENTF_KEYUP))
        SendInput(1, arr, _SIZEOF_INPUT)
        return

    target_sc = list(scancodes)
    n = len(target_sc)
    if n == 0:
        return
    inputs = [
        (_KEYUP_STRUCTS.get(sc) or _create_key_input(sc, KEYEVENTF_KEYUP))
        for sc in target_sc
    ]
    with _INPUT_LOCK:
        for sc in target_sc:
            _ACTIVE_SCANCODES.discard(sc)

    arr = (INPUT * n)(*inputs)
    SendInput(n, arr, _SIZEOF_INPUT)

def press_chord_keys(keys: Iterable[str]) -> List[int]:
    """
    Press down one or more keys non-blockingly and return the pressed scancodes.
    Uses O(1) precomputed lookup table.
    """
    codes = [_CHAR_TO_SCANCODE[k] for k in keys if k in _CHAR_TO_SCANCODE]
    if not codes:
        return []
    press_scancodes_down(codes)
    return codes

def press_chord_keys_strummed(keys: Iterable[str], strum_delay_ms: float = 8.0) -> List[int]:
    """
    Press chord keys with a micro-strum delay (6-12ms) between notes to simulate
    natural human hand finger rolls rather than robotic simultaneous impact.
    """
    codes = [_CHAR_TO_SCANCODE[k] for k in keys if k in _CHAR_TO_SCANCODE]
    if not codes:
        return []
    if len(codes) == 1 or strum_delay_ms <= 0:
        press_scancodes_down(codes)
        return codes
    pressed = []
    delay_sec = strum_delay_ms / 1000.0
    last_idx = len(codes) - 1
    for i, sc in enumerate(codes):
        press_scancodes_down((sc,))
        pressed.append(sc)
        if i < last_idx:
            time.sleep(delay_sec)
    return pressed

# Physical keyboard neighbor mapping for human mistype / fat-finger simulation
ADJACENT_KEYS = {
    'Q': ('W', 'A'),
    'W': ('Q', 'E', 'S'),
    'E': ('W', 'R', 'D'),
    'R': ('E', 'T', 'F'),
    'T': ('R', 'Y', 'G'),
    'Y': ('T', 'U', 'H'),
    'U': ('Y', 'J'),
    'A': ('S', 'Q', 'Z'),
    'S': ('A', 'D', 'W', 'X'),
    'D': ('S', 'F', 'E', 'C'),
    'F': ('D', 'G', 'R', 'V'),
    'G': ('F', 'H', 'T', 'B'),
    'H': ('G', 'J', 'Y', 'N'),
    'J': ('H', 'U', 'M'),
    'Z': ('X', 'A'),
    'X': ('Z', 'C', 'S'),
    'C': ('X', 'V', 'D'),
    'V': ('C', 'B', 'F'),
    'B': ('V', 'N', 'G'),
    'N': ('B', 'M', 'H'),
    'M': ('N', 'J'),
}

def play_chord_keys(keys: Iterable[str], hold_duration_ms: float = 25.0) -> None:
    """
    Play one or more keys together (chord) by pressing them down,
    waiting briefly, and releasing them.
    """
    codes = press_chord_keys(keys)
    if not codes:
        return
    if hold_duration_ms > 0:
        time.sleep(hold_duration_ms / 1000.0)
    release_scancodes_up(codes)

def release_all_keys() -> None:
    """Panic release: Thread-safely release all active keys using pre-allocated C array."""
    with _INPUT_LOCK:
        extra_sc = tuple(sc for sc in _ACTIVE_SCANCODES if sc not in _VALID_SCANCODES)
        _ACTIVE_SCANCODES.clear()
    if extra_sc:
        release_scancodes_up(extra_sc)
    SendInput(_ALL_KEYUP_COUNT, _ALL_KEYUP_ARRAY, _SIZEOF_INPUT)

def is_admin() -> bool:
    """Check if process is running with Administrator privileges (cached for process lifetime)."""
    global _IS_ADMIN_CACHE
    if _IS_ADMIN_CACHE is not None:
        return _IS_ADMIN_CACHE
    try:
        _IS_ADMIN_CACHE = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        _IS_ADMIN_CACHE = False
    return _IS_ADMIN_CACHE
