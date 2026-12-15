"""
core/library_manager.py
Manages song library, metadata indexing, search filtering, favorites persistence,
and custom MIDI file imports for GsMusicLyre.
"""

import os
import sys
import json
import shutil
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from typing import List, Dict, Optional, Set
import mido

MAX_METADATA_CACHE_ENTRIES = 500
SUPPORTED_EXTENSIONS = ('.mid', '.midi', '.txt', '.json', '.skysheet')

@dataclass(slots=True)
class SongItem:
    id: str
    title: str
    artist_or_game: str
    category: str       # 'Genshin Impact', 'Anime & OST', 'Classical', 'Pop / Meme', 'Custom'
    filepath: str
    duration_seconds: float
    bpm: float
    note_count: int
    is_favorite: bool = False
    is_custom: bool = False
    can_delete: bool = True

def get_app_dir() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def get_bundle_dir() -> str:
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        return sys._MEIPASS
    return get_app_dir()

APP_DIR = get_app_dir()
BUNDLE_DIR = get_bundle_dir()

DEFAULT_DATA_DIR = os.path.join(APP_DIR, "data")
DEFAULT_SONGS_DIR = os.path.join(APP_DIR, "songs")
DEFAULT_IMPORTED_DIR = os.path.join(APP_DIR, "imported_songs")
FAVORITES_FILE = os.path.join(DEFAULT_DATA_DIR, "favorites.json")
LIBRARY_CACHE_FILE = os.path.join(DEFAULT_DATA_DIR, "library_cache.json")


class LibraryManager:
    def __init__(self, songs_dir: str = DEFAULT_SONGS_DIR, imported_dir: str = DEFAULT_IMPORTED_DIR):
        self.songs_dir = songs_dir
        self.imported_dir = imported_dir
        self.songs: List[SongItem] = []
        self.favorites: Set[str] = set()
        self._metadata_cache: OrderedDict[str, dict] = OrderedDict()
        self._cache_dirty: bool = False
        self._lock = threading.RLock()

        is_default_songs_dir = (
            os.path.normcase(os.path.abspath(self.songs_dir))
            == os.path.normcase(os.path.abspath(DEFAULT_SONGS_DIR))
        )
        if is_default_songs_dir:
            self._data_dir = DEFAULT_DATA_DIR
            self._favorites_file = FAVORITES_FILE
            self._cache_file = LIBRARY_CACHE_FILE
        else:
            self._data_dir = os.path.join(os.path.dirname(os.path.abspath(self.songs_dir)), "data")
            self._favorites_file = os.path.join(self._data_dir, "favorites.json")
            self._cache_file = os.path.join(self._data_dir, "library_cache.json")

        os.makedirs(self._data_dir, exist_ok=True)
        os.makedirs(self.songs_dir, exist_ok=True)
        os.makedirs(self.imported_dir, exist_ok=True)

        self._load_cache()

        # Copy bundled songs ONLY on first initialization of the default app songs directory
        if is_default_songs_dir:
            init_marker = os.path.join(self._data_dir, ".initialized")
            bundled_songs = os.path.join(BUNDLE_DIR, "songs")
            if not os.path.exists(init_marker):
                if os.path.exists(bundled_songs) and bundled_songs != self.songs_dir:
                    for f in os.listdir(bundled_songs):
                        if f.lower().endswith(SUPPORTED_EXTENSIONS):
                            src = os.path.join(bundled_songs, f)
                            dst = os.path.join(self.songs_dir, f)
                            if not os.path.exists(dst):
                                try:
                                    shutil.copyfile(src, dst)
                                except Exception:
                                    pass
                try:
                    with open(init_marker, 'w', encoding='utf-8') as f:
                        f.write("ready")
                except Exception:
                    pass

        self._migrate_custom_songs()
        self.load_favorites()
        self.refresh_library()

    def _migrate_custom_songs(self):
        """Move non-sample MIDI and TXT files from songs/ to imported_songs/."""
        known_prefixes = ("genshin_", "anime_", "classic_", "meme_", "canon_", "mondstadt_", "venti_")
        if os.path.exists(self.songs_dir):
            for fname in os.listdir(self.songs_dir):
                fname_low = fname.lower()
                if fname_low.endswith(SUPPORTED_EXTENSIONS):
                    if not fname_low.startswith(known_prefixes):
                        src = os.path.join(self.songs_dir, fname)
                        dst = os.path.join(self.imported_dir, fname)
                        try:
                            shutil.move(src, dst)
                        except Exception:
                            pass

    def _load_cache(self):
        if os.path.exists(self._cache_file):
            try:
                with open(self._cache_file, 'r', encoding='utf-8') as f:
                    raw = json.load(f)
                    if isinstance(raw, dict):
                        self._metadata_cache = OrderedDict(raw)
                        # Enforce LRU bound on load
                        while len(self._metadata_cache) > MAX_METADATA_CACHE_ENTRIES:
                            self._metadata_cache.popitem(last=False)
                            self._cache_dirty = True
            except Exception:
                self._metadata_cache = OrderedDict()

    def _save_cache(self):
        if not self._cache_dirty:
            return
        try:
            os.makedirs(os.path.dirname(self._cache_file), exist_ok=True)
            with open(self._cache_file, 'w', encoding='utf-8') as f:
                json.dump(self._metadata_cache, f, indent=2, ensure_ascii=False)
            self._cache_dirty = False
        except Exception:
            pass

    def load_favorites(self):
        if os.path.exists(self._favorites_file):
            try:
                with open(self._favorites_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.favorites = set(data.get("favorites", []))
            except Exception:
                self.favorites = set()

    def save_favorites(self):
        try:
            os.makedirs(os.path.dirname(self._favorites_file), exist_ok=True)
            with open(self._favorites_file, 'w', encoding='utf-8') as f:
                json.dump({"favorites": list(self.favorites)}, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Error saving favorites: {e}")

    def toggle_favorite(self, song_id: str) -> bool:
        with self._lock:
            if song_id in self.favorites:
                self.favorites.remove(song_id)
                is_fav = False
            else:
                self.favorites.add(song_id)
                is_fav = True

            for s in self.songs:
                if s.id == song_id:
                    s.is_favorite = is_fav
                    break

            self.save_favorites()
            return is_fav

    def refresh_library(self):
        """Scan both built-in songs and imported songs directories and index metadata atomically."""
        with self._lock:
            new_songs: List[SongItem] = []
            seen_norm_paths: Set[str] = set()
            seen_raw_paths: Set[str] = set()

            # 1. Built-in songs
            if os.path.exists(self.songs_dir):
                with os.scandir(self.songs_dir) as it:
                    for entry in it:
                        if entry.is_file() and entry.name.lower().endswith(SUPPORTED_EXTENSIONS):
                            norm_p = os.path.normcase(os.path.abspath(entry.path))
                            if norm_p in seen_norm_paths:
                                continue
                            seen_norm_paths.add(norm_p)
                            seen_raw_paths.add(entry.path)
                            item = self._extract_song_info(entry.name, entry.path, is_custom=False, stat_res=entry.stat())
                            if item:
                                new_songs.append(item)

            # 2. Custom imported songs
            if os.path.exists(self.imported_dir):
                with os.scandir(self.imported_dir) as it:
                    for entry in it:
                        if entry.is_file() and entry.name.lower().endswith(SUPPORTED_EXTENSIONS):
                            norm_p = os.path.normcase(os.path.abspath(entry.path))
                            if norm_p in seen_norm_paths:
                                continue
                            seen_norm_paths.add(norm_p)
                            seen_raw_paths.add(entry.path)
                            item = self._extract_song_info(entry.name, entry.path, is_custom=True, stat_res=entry.stat())
                            if item:
                                new_songs.append(item)

            # Prune stale deleted files from LRU metadata cache to prevent memory/disk bloat
            stale_keys = [
                k for k in self._metadata_cache
                if k not in seen_raw_paths and os.path.normcase(os.path.abspath(k)) not in seen_norm_paths
            ]
            if stale_keys:
                for k in stale_keys:
                    del self._metadata_cache[k]
                self._cache_dirty = True

            # Sort: Custom/Imported first, then Genshin songs, then by title
            new_songs.sort(key=lambda s: (not s.is_custom, s.category != 'Genshin Impact', s.title))
            self.songs = new_songs
            self._save_cache()

    def delete_song(self, song_id: str) -> bool:
        """Permanently delete a song file and remove from library in O(N) without rescanning disk."""
        with self._lock:
            target = None
            for s in self.songs:
                if s.id == song_id:
                    target = s
                    break
            if not target:
                return False

            try:
                if os.path.exists(target.filepath):
                    os.remove(target.filepath)
                if target.filepath in self._metadata_cache:
                    del self._metadata_cache[target.filepath]
                    self._cache_dirty = True
                if song_id in self.favorites:
                    self.favorites.remove(song_id)
                    self.save_favorites()
                self.songs = [s for s in self.songs if s.id != song_id]
                self._save_cache()
                return True
            except Exception as e:
                print(f"Error deleting song: {e}")
                return False

    def open_imported_folder(self) -> bool:
        """Open the imported_songs directory in Windows File Explorer."""
        try:
            os.makedirs(self.imported_dir, exist_ok=True)
            os.startfile(self.imported_dir)
            return True
        except Exception as e:
            print(f"Error opening imported folder: {e}")
            return False

    def _extract_song_info(
        self,
        filename: str,
        filepath: str,
        is_custom: bool = False,
        stat_res: Optional[os.stat_result] = None
    ) -> Optional[SongItem]:
        # Fast path: Check LRU metadata cache FIRST using os.scandir stat_result (zero extra syscalls / string work)
        try:
            if stat_res is None:
                stat_res = os.stat(filepath)
            mtime = stat_res.st_mtime
            size = stat_res.st_size
            cached = self._metadata_cache.get(filepath)
            if cached and cached.get('mtime') == mtime and cached.get('size') == size:
                self._metadata_cache.move_to_end(filepath)
                c_item = cached.get('item', {})
                c_id = c_item.get('id') or unicodedata.normalize('NFC', os.path.splitext(filename)[0]).strip()
                cached_title = c_item.get('title') or c_id
                if cached_title.lower().endswith(SUPPORTED_EXTENSIONS):
                    while cached_title.lower().endswith(SUPPORTED_EXTENSIONS):
                        cached_title = os.path.splitext(cached_title)[0].strip()
                return SongItem(
                    id=c_id,
                    title=cached_title or c_id,
                    artist_or_game=c_item.get('artist_or_game', "Imported / Custom" if is_custom else "Various"),
                    category=c_item.get('category', "Custom" if is_custom else "Classic"),
                    filepath=filepath,
                    duration_seconds=float(c_item.get('duration_seconds', 30.0)),
                    bpm=float(c_item.get('bpm', 120.0)),
                    note_count=int(c_item.get('note_count', 0)),
                    is_favorite=(c_id in self.favorites),
                    is_custom=is_custom,
                    can_delete=True
                )
        except Exception:
            mtime, size = 0.0, 0

        song_id = unicodedata.normalize('NFC', os.path.splitext(filename)[0]).strip()

        category = "Custom" if is_custom else "Classic"
        raw_title = song_id
        # Strip accidental duplicate extensions like ".mid.mid" from display title while keeping song_id intact
        while raw_title.lower().endswith(SUPPORTED_EXTENSIONS):
            raw_title = os.path.splitext(raw_title)[0].strip()
        clean_title = unicodedata.normalize('NFC', raw_title.replace("_", " ")).strip() or song_id
        artist = "Imported / Custom" if is_custom else "Various"

        if not is_custom:
            clean_name = os.path.splitext(filename)[0]
            if filename.startswith("Genshin_"):
                category = "Genshin Impact"
                clean_title = clean_name.replace("Genshin_", "").replace("_", " ")
                artist = "miHoYo / Yu-Peng Chen"
            elif filename.startswith("Anime_"):
                category = "Anime & OST"
                clean_title = clean_name.replace("Anime_", "").replace("_", " ")
                artist = "Anime OST"
            elif filename.startswith("Classic_"):
                category = "Classical"
                clean_title = clean_name.replace("Classic_", "").replace("_", " ")
                artist = "Classical Masterpiece"
            elif filename.startswith("Meme_"):
                category = "Pop / Meme"
                clean_title = clean_name.replace("Meme_", "").replace("_", " ")
                artist = "Vicetone & Tony Igy"
            else:
                clean_title = clean_name.replace("_", " ")

        # Parse duration, bpm, and note count with MidiEngine (skip_transpose=True avoids 25-shift scan)
        duration = 30.0
        bpm = 120.0
        note_count = 0
        try:
            from core.midi_engine import MidiEngine
            eng = MidiEngine(filepath, skip_transpose=True)
            duration = eng.duration_seconds or 30.0
            bpm = eng.bpm or 120.0
            note_count = len(eng.raw_notes)
        except Exception:
            try:
                try:
                    mid = mido.MidiFile(filepath, clip=True)
                except Exception:
                    mid = mido.MidiFile(filepath)
                duration = mid.length
                for track in mid.tracks:
                    for msg in track:
                        if msg.type == 'set_tempo':
                            bpm = round(mido.tempo2bpm(msg.tempo), 1)
                        elif msg.type == 'note_on' and msg.velocity > 0:
                            note_count += 1
            except Exception:
                duration = 30.0
                bpm = 120.0
                note_count = 50

        item = SongItem(
            id=song_id,
            title=clean_title,
            artist_or_game=artist,
            category=category,
            filepath=filepath,
            duration_seconds=duration,
            bpm=bpm,
            note_count=note_count,
            is_favorite=(song_id in self.favorites),
            is_custom=is_custom,
            can_delete=True
        )

        try:
            self._metadata_cache[filepath] = {
                'mtime': mtime,
                'size': size,
                'item': {
                    'id': item.id,
                    'title': item.title,
                    'artist_or_game': item.artist_or_game,
                    'category': item.category,
                    'duration_seconds': item.duration_seconds,
                    'bpm': item.bpm,
                    'note_count': item.note_count
                }
            }
            self._metadata_cache.move_to_end(filepath)
            while len(self._metadata_cache) > MAX_METADATA_CACHE_ENTRIES:
                self._metadata_cache.popitem(last=False)
            self._cache_dirty = True
        except Exception:
            pass

        return item

    def search_songs(self, query: str = "", category: str = "All") -> List[SongItem]:
        """Filter songs by text query and category."""
        results = []
        q = query.strip().lower()

        for s in self.songs:
            if category == "Favorites ❤️" and not s.is_favorite:
                continue
            elif category not in ("All", "Favorites ❤️") and s.category != category:
                continue

            if q:
                if not (q in s.title.lower() or q in s.artist_or_game.lower() or q in s.category.lower()):
                    continue

            results.append(s)

        return results
