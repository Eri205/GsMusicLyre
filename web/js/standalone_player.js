/**
 * web/js/standalone_player.js
 * Standalone Web Audio Player & Client-side MIDI/Sheet Parser for GsMusicLyre Mobile & PWA.
 * Enables 100% offline playback, multi-tempo MIDI decoding, auto-transposition,
 * and live instrument layout switching without Python backend.
 */

const STANDALONE_ADJ_KEYS = {
  'Q': ['W', 'A'], 'W': ['Q', 'E', 'S'], 'E': ['W', 'R', 'D'], 'R': ['E', 'T', 'F'], 'T': ['R', 'Y', 'G'], 'Y': ['T', 'U', 'H'], 'U': ['Y', 'J'],
  'A': ['S', 'Q', 'Z'], 'S': ['A', 'D', 'W', 'X'], 'D': ['S', 'F', 'E', 'C'], 'F': ['D', 'G', 'R', 'V'], 'G': ['F', 'H', 'T', 'B'], 'H': ['G', 'J', 'Y', 'N'], 'J': ['H', 'U', 'M'],
  'Z': ['X', 'A'], 'X': ['Z', 'C', 'S'], 'C': ['X', 'V', 'D'], 'V': ['C', 'B', 'F'], 'B': ['V', 'N', 'G'], 'N': ['B', 'M', 'H'], 'M': ['N', 'J']
};

const NATURAL_PITCH_SET = new Set([0, 2, 4, 5, 7, 9, 11]);
const NEAREST_NATURAL_PITCH = { 1: 0, 3: 4, 6: 7, 8: 9, 10: 9 };

const MIDI_TO_GENSHIN_KEY = {
  48: 'Z', 50: 'X', 52: 'C', 53: 'V', 55: 'B', 57: 'N', 59: 'M',
  60: 'A', 62: 'S', 64: 'D', 65: 'F', 67: 'G', 69: 'H', 71: 'J',
  72: 'Q', 74: 'W', 76: 'E', 77: 'R', 79: 'T', 81: 'Y', 83: 'U'
};

const MIDI_TO_SKY_QWERT_KEY = {
  60: 'Q', 62: 'W', 64: 'E', 65: 'R', 67: 'T',
  69: 'A', 71: 'S', 72: 'D', 74: 'F', 76: 'G',
  77: 'Z', 79: 'X', 81: 'C', 83: 'V', 84: 'B'
};

const MIDI_TO_SKY_STEAM_KEY = {
  60: 'Y', 62: 'U', 64: 'I', 65: 'O', 67: 'P',
  69: 'H', 71: 'J', 72: 'K', 74: 'L', 76: ';',
  77: 'N', 79: 'M', 81: ',', 83: '.', 84: '/'
};

const GENSHIN_KEY_TO_MIDI = Object.fromEntries(
  Object.entries(MIDI_TO_GENSHIN_KEY).map(([p, k]) => [k, Number(p)])
);
const SKY_QWERT_KEY_TO_MIDI = Object.fromEntries(
  Object.entries(MIDI_TO_SKY_QWERT_KEY).map(([p, k]) => [k, Number(p)])
);

function compileNotesToChords(rawNotes, transpose = 0, instrument = 'genshin') {
  if (!Array.isArray(rawNotes) || rawNotes.length === 0) return [];

  let noteMap = MIDI_TO_GENSHIN_KEY;
  let minPitch = 48;
  let maxPitch = 83;
  let maxPolyphony = 6;

  if (instrument === 'sky_steam') {
    noteMap = MIDI_TO_SKY_STEAM_KEY;
    minPitch = 60;
    maxPitch = 84;
    maxPolyphony = 3;
  } else if (instrument === 'sky' || instrument === 'sky_qwert') {
    noteMap = MIDI_TO_SKY_QWERT_KEY;
    minPitch = 60;
    maxPitch = 84;
    maxPolyphony = 3;
  }

  // O(1) pitch lookup table for all 128 MIDI notes
  const pitchLookup = new Array(128);
  for (let p = 0; p < 128; p++) {
    let tp = p + transpose;
    const pc = ((tp % 12) + 12) % 12;
    if (!NATURAL_PITCH_SET.has(pc)) {
      const targetPc = NEAREST_NATURAL_PITCH[pc] !== undefined ? NEAREST_NATURAL_PITCH[pc] : pc;
      tp += (targetPc - pc);
    }
    while (tp < minPitch) tp += 12;
    while (tp > maxPitch) tp -= 12;
    pitchLookup[p] = noteMap[tp] || null;
  }

  const chords = [];
  let curTime = rawNotes[0].time;
  let curSet = new Set();

  for (let i = 0, len = rawNotes.length; i < len; i++) {
    const rn = rawNotes[i];
    const key = pitchLookup[rn.pitch];
    if (!key) continue;

    if (Math.abs(rn.time - curTime) <= 0.028) {
      if (curSet.size < maxPolyphony) curSet.add(key);
    } else {
      if (curSet.size > 0) {
        chords.push([Math.round(curTime * 1000) / 1000, Array.from(curSet)]);
      }
      curTime = rn.time;
      curSet = new Set([key]);
    }
  }
  if (curSet.size > 0) {
    chords.push([Math.round(curTime * 1000) / 1000, Array.from(curSet)]);
  }
  return chords;
}

function calculateBestTransposeHistogram(rawNotes, instrument = 'genshin') {
  if (!Array.isArray(rawNotes) || rawNotes.length === 0) return 0;
  const counts = new Map();
  for (let i = 0; i < rawNotes.length; i++) {
    const p = rawNotes[i].pitch;
    counts.set(p, (counts.get(p) || 0) + 1);
  }
  const isSky = String(instrument).startsWith('sky');
  const minRange = isSky ? 60 : 48;
  const maxRange = isSky ? 84 : 83;

  let bestShift = 0;
  let bestScore = -1e12;

  for (let shift = -12; shift <= 12; shift++) {
    let naturalCnt = 0;
    let inRangeCnt = 0;
    let foldedDownCnt = 0;

    counts.forEach((cnt, pitch) => {
      const shifted = pitch + shift;
      const pc = ((shifted % 12) + 12) % 12;
      if (NATURAL_PITCH_SET.has(pc)) naturalCnt += cnt;
      if (shifted >= minRange && shifted <= maxRange) inRangeCnt += cnt;
      else if (shifted > maxRange) foldedDownCnt += cnt;
    });

    const score = naturalCnt * 1000 - foldedDownCnt * 30 + inRangeCnt * 2 - Math.abs(shift) * 3 + (shift === 0 ? 50 : 0);
    if (score > bestScore) {
      bestScore = score;
      bestShift = shift;
    }
  }
  return bestShift;
}

class StandaloneWebPlayer {
  /**
   * Supports both:
   * - new StandaloneWebPlayer(onProgress, onStateChange, onFinished)  [delegates audio to onProgress]
   * - new StandaloneWebPlayer(synthesizer, { onProgress, onStateChange, onFinished })
   */
  constructor(synthOrOnProgress, onStateOrOpts = null, onFinished = null) {
    if (typeof synthOrOnProgress === 'function') {
      this.synth = null;
      this.onProgress = synthOrOnProgress;
      this.onStateChange = typeof onStateOrOpts === 'function' ? onStateOrOpts : null;
      this.onFinished = typeof onFinished === 'function' ? onFinished : null;
    } else {
      this.synth = (synthOrOnProgress && typeof synthOrOnProgress.playKey === 'function') ? synthOrOnProgress : null;
      const opts = (onStateOrOpts && typeof onStateOrOpts === 'object') ? onStateOrOpts : {};
      this.onProgress = opts.onProgress || null;
      this.onStateChange = opts.onStateChange || null;
      this.onFinished = opts.onFinished || null;
    }

    this.currentSong = null;
    this.baseChords = [];
    this.rawNotes = null;
    this.chords = [];
    this.duration = 0;
    this.currentTime = 0;
    this.speed = 1.0;
    this.transpose = 0;
    this.instrument = 'genshin';
    this.humanizeEnabled = false;
    this.mistakeEnabled = false;
    this.humanizeErrorRate = 0.005;
    this.humanizeJitterMs = 10.0;
    this.humanizeStrumMs = 12;
    this.humanizeMaxFingers = 0;
    this.keyHoldMs = 26;
    this.state = 'STOPPED'; // 'STOPPED', 'PLAYING', 'PAUSED'

    this.timerId = null;
    this.lastTickTime = 0;
    this.currentIndex = 0;
    this._lastKeyWallMs = {};
    this._lastChordWallMs = 0;
  }

  loadSong(songItem, autoPlay = false) {
    this.stop();
    this.currentSong = songItem;
    this.duration = songItem.duration_seconds || 60;
    this.baseChords = (songItem.chords || []).slice().sort((a, b) => a[0] - b[0]);
    this.rawNotes = Array.isArray(songItem.rawNotes) ? songItem.rawNotes : null;
    this.transpose = songItem.recommended_transpose || 0;
    this._recompileChords();
    this.currentTime = 0;
    this.currentIndex = 0;

    if (autoPlay) {
      this.play(0);
    }

    return {
      duration: this.duration,
      recommended_transpose: this.transpose
    };
  }

  _recompileChords() {
    if (this.rawNotes && this.rawNotes.length > 0) {
      this.chords = compileNotesToChords(this.rawNotes, this.transpose, this.instrument);
    } else if (this.baseChords.length > 0 && (this.transpose !== 0 || this.instrument !== 'genshin')) {
      // Derive virtual raw notes from built-in Genshin chords so transpose & Sky layout switching work on built-in songs
      const derived = [];
      for (let i = 0; i < this.baseChords.length; i++) {
        const [t, keys] = this.baseChords[i];
        if (!Array.isArray(keys)) continue;
        for (let j = 0; j < keys.length; j++) {
          const k = String(keys[j]).toUpperCase();
          const p = GENSHIN_KEY_TO_MIDI[k] || SKY_QWERT_KEY_TO_MIDI[k] || 60;
          derived.push({ time: t, pitch: p });
        }
      }
      this.chords = compileNotesToChords(derived, this.transpose, this.instrument);
    } else {
      this.chords = this.baseChords.slice();
    }
    this._recomputeJitters();
    this.currentIndex = this._findChordIndex(this.currentTime);
  }

  togglePlayPause() {
    if (this.state === 'PLAYING') {
      this.pause();
    } else if (this.state === 'PAUSED') {
      this.resume();
    } else {
      this.play(this.currentTime >= this.duration ? 0 : this.currentTime);
    }
  }

  play(startTime = null) {
    if (!this.currentSong || this.chords.length === 0) return;

    if (this.state === 'PAUSED' && startTime === null) {
      return this.resume();
    }

    this.stopPlaybackTimer();

    if (startTime !== null) {
      this.currentTime = Math.max(0, Math.min(this.duration, parseFloat(startTime)));
    } else if (this.currentTime >= this.duration) {
      this.currentTime = 0;
    }

    // O(log N) Binary Search for starting chord index
    this.currentIndex = this._findChordIndex(this.currentTime);

    this.state = 'PLAYING';
    if (this.onStateChange) this.onStateChange('PLAYING');

    this.lastTickTime = performance.now();
    this.startPlaybackLoop();
  }

  _findChordIndex(targetSec) {
    let lo = 0;
    let hi = this.chords.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      const t = (this.scheduledTimes && this.scheduledTimes[mid] !== undefined)
        ? this.scheduledTimes[mid]
        : this.chords[mid][0];
      if (t < targetSec) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }
    return lo;
  }

  pause() {
    if (this.state !== 'PLAYING') return;
    this.state = 'PAUSED';
    this.stopPlaybackTimer();
    if (this.onStateChange) this.onStateChange('PAUSED');
  }

  resume() {
    if (this.state !== 'PAUSED') return;
    this.state = 'PLAYING';
    this.lastTickTime = performance.now();
    this.startPlaybackLoop();
    if (this.onStateChange) this.onStateChange('PLAYING');
  }

  stop() {
    this.state = 'STOPPED';
    this.stopPlaybackTimer();
    this.currentTime = 0;
    this.currentIndex = 0;
    if (this.onStateChange) this.onStateChange('STOPPED');
    if (this.onProgress) this.onProgress(0, this.duration, []);
  }

  seek(seconds) {
    const target = Math.max(0, Math.min(this.duration, parseFloat(seconds) || 0));
    this.currentTime = target;
    this.currentIndex = this._findChordIndex(target);

    if (this.onProgress) {
      this.onProgress(this.currentTime, this.duration, []);
    }
  }

  setSpeed(speedVal) {
    this.speed = Math.max(0.1, Math.min(4.0, parseFloat(speedVal) || 1.0));
  }

  setTranspose(semitones) {
    const next = parseInt(semitones, 10) || 0;
    if (next === this.transpose) return;
    this.transpose = next;
    if (this.currentSong) this._recompileChords();
  }

  autoTranspose() {
    if (this.rawNotes && this.rawNotes.length > 0) {
      const best = calculateBestTransposeHistogram(this.rawNotes, this.instrument);
      this.setTranspose(best);
      return best;
    }
    this.setTranspose(0);
    return 0;
  }

  setInstrument(inst) {
    const next = inst || 'genshin';
    if (next === this.instrument) return;
    this.instrument = next;
    if (this.currentSong) this._recompileChords();
  }

  setHumanize(enabled, errorRate = null, jitterMs = null, mistakeEnabled = null) {
    this.humanizeEnabled = !!enabled;
    if (mistakeEnabled !== null && mistakeEnabled !== undefined) {
      this.mistakeEnabled = !!mistakeEnabled;
    }
    if (errorRate !== null && errorRate !== undefined) {
      const parsedErr = Number(errorRate);
      if (Number.isFinite(parsedErr)) this.humanizeErrorRate = Math.max(0, Math.min(0.1, parsedErr));
    }
    if (jitterMs !== null && jitterMs !== undefined) {
      const parsedJit = Number(jitterMs);
      if (Number.isFinite(parsedJit)) this.humanizeJitterMs = Math.max(0, Math.min(60, parsedJit));
    }
    this._recomputeJitters();
  }

  setMistakeSimulation(enabled, errorRate = null) {
    this.mistakeEnabled = !!enabled;
    if (errorRate !== null && errorRate !== undefined) {
      const parsedErr = Number(errorRate);
      if (Number.isFinite(parsedErr)) this.humanizeErrorRate = Math.max(0, Math.min(0.1, parsedErr));
    }
  }

  setKeyHoldDuration(ms) {
    const parsed = Number(ms);
    this.keyHoldMs = Number.isFinite(parsed)
      ? Math.max(15, Math.min(80, Math.round(parsed)))
      : 26;
    return this.keyHoldMs;
  }

  setHumanizeStrum(ms) {
    const parsed = Number(ms);
    this.humanizeStrumMs = Number.isFinite(parsed)
      ? Math.max(0, Math.min(35, Math.round(parsed)))
      : 12;
    return this.humanizeStrumMs;
  }

  setHumanizeMaxFingers(maxFingers) {
    const parsed = parseInt(maxFingers, 10);
    this.humanizeMaxFingers = [0, 2, 3, 4, 6].includes(parsed) ? parsed : 0;
    return this.humanizeMaxFingers;
  }

  applyEnginePreset(presetName) {
    const key = String(presetName || 'natural').toLowerCase();
    if (key === 'competitive') {
      this.humanizeEnabled = false;
      this.humanizeJitterMs = 4;
      this.humanizeStrumMs = 0;
      this.humanizeMaxFingers = 6;
      this.mistakeEnabled = false;
      this.keyHoldMs = 24;
    } else if (key === 'practice') {
      this.humanizeEnabled = true;
      this.humanizeJitterMs = 16;
      this.humanizeStrumMs = 18;
      this.humanizeMaxFingers = 3;
      this.mistakeEnabled = true;
      this.humanizeErrorRate = 0.012;
      this.keyHoldMs = 32;
    } else {
      // 'natural' or 'reset'
      this.humanizeEnabled = true;
      this.humanizeJitterMs = 10;
      this.humanizeStrumMs = 12;
      this.humanizeMaxFingers = 0;
      this.mistakeEnabled = false;
      if (key === 'reset') this.humanizeErrorRate = 0.005;
      this.keyHoldMs = 26;
    }
    this._recomputeJitters();
    return {
      humanize_enabled: this.humanizeEnabled,
      humanize_jitter_ms: this.humanizeJitterMs,
      humanize_strum_ms: this.humanizeStrumMs,
      humanize_max_fingers: this.humanizeMaxFingers,
      humanize_mistake_enabled: this.mistakeEnabled,
      humanize_error_rate: this.humanizeErrorRate,
      key_hold_ms: this.keyHoldMs
    };
  }

  getChordStrumDelaySec(fingerIdx, chordLen) {
    if (!this.humanizeEnabled || chordLen <= 1 || this.humanizeStrumMs <= 0 || fingerIdx <= 0) {
      return 0;
    }
    return fingerIdx * (this.humanizeStrumMs / 1000.0);
  }

  _pruneKeysToFingerCap(keys, cap) {
    if (!Array.isArray(keys) || keys.length <= cap || cap <= 0) return keys;
    if (cap === 1) return [keys[keys.length - 1]];
    const top = keys[keys.length - 1];
    const bot = keys[0];
    const innerNeeded = Math.max(0, cap - 2);
    const innerPool = keys.slice(1, -1);
    const mid = innerNeeded > 0 ? innerPool.slice(Math.max(0, innerPool.length - innerNeeded)) : [];
    return [bot, ...mid, top];
  }

  _recomputeJitters() {
    this.scheduledTimes = [];
    if (!this.chords || this.chords.length === 0) return;
    const len = this.chords.length;
    let lastTime = -1;
    const maxJit = (this.humanizeJitterMs || 18) / 1000.0;
    for (let i = 0; i < len; i++) {
      const baseTime = this.chords[i][0];
      if (this.humanizeEnabled && maxJit > 0) {
        const u1 = Math.max(0.0001, Math.random());
        const u2 = Math.random();
        const randStd = Math.sqrt(-2.0 * Math.log(u1)) * Math.cos(2.0 * Math.PI * u2);
        const jitter = Math.max(-maxJit, Math.min(maxJit, randStd * maxJit * 0.55));
        const target = Math.max(lastTime + 0.020, baseTime + jitter);
        this.scheduledTimes.push(target);
        lastTime = target;
      } else {
        this.scheduledTimes.push(baseTime);
        lastTime = baseTime;
      }
    }
  }

  startPlaybackLoop() {
    const tick = () => {
      if (this.state !== 'PLAYING') return;

      const now = performance.now();
      const dt = Math.min(0.1, (now - this.lastTickTime) / 1000.0);
      this.lastTickTime = now;

      this.currentTime += dt * this.speed;

      if (this.currentTime >= this.duration) {
        this.currentTime = this.duration;
        this.stop();
        if (this.onFinished) this.onFinished();
        return;
      }

      let activeKeys = [];
      const nowWallMs = performance.now();
      while (this.currentIndex < this.chords.length) {
        const chord = this.chords[this.currentIndex];
        const chordTime = (this.scheduledTimes && this.scheduledTimes[this.currentIndex] !== undefined)
          ? this.scheduledTimes[this.currentIndex]
          : chord[0];
        const chordKeys = chord[1];

        if (chordTime <= this.currentTime) {
          if (chordKeys && chordKeys.length > 0) {
            let keysToPlay = chordKeys.slice();
            const minRepeatGapMs = Math.max(45, Math.min(70, this.keyHoldMs + 16));
            if (this.humanizeEnabled) {
              // 1. Physical repeat reflex filter per key (respects key hold duration)
              keysToPlay = keysToPlay.filter(k => (nowWallMs - (this._lastKeyWallMs[k] || -1000)) >= minRepeatGapMs);
              // 2. Dynamic 1-4 finger limit by inter-chord gap, capped/configured by humanizeMaxFingers
              if (keysToPlay.length > 1) {
                const gapPrevSec = Math.max(0, (nowWallMs - this._lastChordWallMs) / 1000.0);
                const nextTime = (this.currentIndex + 1 < this.chords.length) ? this.chords[this.currentIndex + 1][0] : (chordTime + 0.5);
                const gapNextSec = Math.max(0, (nextTime - chordTime) / Math.max(0.1, this.speed));
                const minGap = Math.min(gapPrevSec, gapNextSec);
                const sustainedCap = this.humanizeMaxFingers > 0 ? Math.max(4, this.humanizeMaxFingers) : 4;
                const dynamicCap = minGap < 0.065 ? 1 : (minGap < 0.115 ? 2 : (minGap < 0.250 ? 3 : sustainedCap));
                const maxFingers = this.humanizeMaxFingers > 0
                  ? Math.min(dynamicCap, this.humanizeMaxFingers)
                  : dynamicCap;
                if (keysToPlay.length > maxFingers) {
                  keysToPlay = this._pruneKeysToFingerCap(keysToPlay, maxFingers);
                }
              }
            } else if (this.humanizeMaxFingers > 0 && keysToPlay.length > this.humanizeMaxFingers) {
              keysToPlay = this._pruneKeysToFingerCap(keysToPlay, this.humanizeMaxFingers);
            }

            if (keysToPlay.length > 0) {
              if (this.mistakeEnabled && this.humanizeErrorRate > 0 && Math.random() < this.humanizeErrorRate) {
                const randIdx = Math.floor(Math.random() * keysToPlay.length);
                const orig = String(keysToPlay[randIdx]).toUpperCase();
                const adjs = STANDALONE_ADJ_KEYS[orig];
                if (adjs && adjs.length > 0) {
                  keysToPlay[randIdx] = adjs[Math.floor(Math.random() * adjs.length)];
                }
              }

              this._lastChordWallMs = nowWallMs;
              for (let ki = 0; ki < keysToPlay.length; ki++) {
                this._lastKeyWallMs[keysToPlay[ki]] = nowWallMs;
              }

              if (this.synth) {
                keysToPlay.forEach((keyChar, idx) => {
                  const delaySec = this.getChordStrumDelaySec(idx, keysToPlay.length);
                  this.synth.playKey(keyChar, delaySec, this.keyHoldMs);
                });
              }
              activeKeys = activeKeys.concat(keysToPlay);
            }
          }
          this.currentIndex++;
        } else {
          break;
        }
      }

      if (this.onProgress) {
        this.onProgress(this.currentTime, this.duration, activeKeys);
      }

      this.timerId = requestAnimationFrame(tick);
    };

    this.timerId = requestAnimationFrame(tick);
  }

  stopPlaybackTimer() {
    if (this.timerId) {
      cancelAnimationFrame(this.timerId);
      this.timerId = null;
    }
  }
}

// ------------------------------------------------------------------
// Multi-Tempo In-Browser MIDI & Text Sheet Parser
// ------------------------------------------------------------------
class ClientSheetParser {
  static parseTextSheet(text, title = 'Custom Sheet') {
    const trimmedRaw = text.trim();

    // 1. Check if JSON (Sky Studio / Specy sheet format)
    if (trimmedRaw.startsWith('{') || trimmedRaw.startsWith('[')) {
      try {
        const parsed = JSON.parse(trimmedRaw);
        const obj = Array.isArray(parsed) ? parsed[0] : parsed;
        if (obj && (obj.songNotes || obj.notes)) {
          const notesArr = obj.songNotes || obj.notes;
          const bpm = obj.bpm || 120;
          const chordsMap = new Map();
          const skyKeyMap = ['Q', 'W', 'E', 'R', 'T', 'A', 'S', 'D', 'F', 'G', 'Z', 'X', 'C', 'V', 'B'];

          for (const item of notesArr) {
            const tMs = item.time ?? item.timestamp ?? 0;
            const tSec = Math.round((tMs / 1000.0) * 1000) / 1000;
            let key = String(item.key || '');
            const m = key.match(/Key(\d+)/i);
            if (m) {
              const idx = parseInt(m[1], 10);
              key = skyKeyMap[idx % 15] || 'Q';
            } else if (key.match(/^[ABC][1-5]$/i)) {
              const abcIdx = ('ABC'.indexOf(key[0].toUpperCase()) * 5) + (parseInt(key[1], 10) - 1);
              key = skyKeyMap[abcIdx % 15] || 'Q';
            } else if (key.match(/^\d+$/)) {
              const num = parseInt(key, 10);
              key = skyKeyMap[(num - 1) % 15] || 'Q';
            }
            if (!chordsMap.has(tSec)) chordsMap.set(tSec, []);
            chordsMap.get(tSec).push(key);
          }
          const chords = Array.from(chordsMap.entries()).sort((a, b) => a[0] - b[0]);
          const duration = chords.length > 0 ? chords[chords.length - 1][0] + 1.2 : 10.0;
          const cleanName = (obj.name || title).replace(/(\.(mid|midi|txt|json|skysheet))+$/i, '');
          return {
            id: cleanName,
            title: cleanName,
            artist_or_game: 'Sky Studio',
            category: 'Custom',
            is_custom: true,
            bpm: Math.round(bpm),
            duration_seconds: Math.round(duration * 10) / 10,
            note_count: chords.reduce((acc, c) => acc + c[1].length, 0),
            recommended_transpose: 0,
            chords
          };
        }
      } catch (_) {
        // Fall back to plain text parsing
      }
    }

    // 2. Parse Plain Text / ABC / Jianpu / Macro sheet
    const lines = text.split('\n');
    let bpm = 120;
    const cleanLines = [];

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      if (line.toLowerCase().startsWith('bpm:') || line.toLowerCase().startsWith('tempo:')) {
        const parsedBpm = parseFloat(line.split(':')[1]);
        if (!isNaN(parsedBpm) && parsedBpm > 20) bpm = parsedBpm;
      } else if (!line.startsWith('#') && !line.startsWith('//')) {
        cleanLines.push(line);
      }
    }

    const fullContent = cleanLines.join(' ');
    const tokens = fullContent.match(/\[[^\]]+\]|[A-C][1-5]|\b(?:1[0-5]|[1-9])\b|[A-Za-z]|-|\s+/g) || [];
    const chords = [];
    const secondsPerBeat = 60.0 / bpm;
    const stepDuration = secondsPerBeat / 2.0;
    let curTime = 0.0;
    const skyNumToKey = ['Q', 'W', 'E', 'R', 'T', 'A', 'S', 'D', 'F', 'G', 'Z', 'X', 'C', 'V', 'B'];

    for (const token of tokens) {
      const trimmed = token.trim();
      if (!trimmed || trimmed === '-') {
        curTime += stepDuration;
        continue;
      }

      let keys = [];
      if (trimmed.startsWith('[') && trimmed.endsWith(']')) {
        const inner = trimmed.slice(1, -1).trim();
        const subTokens = inner.split(/\s+/);
        keys = subTokens.length > 1
          ? subTokens.map(s => s.toUpperCase())
          : inner.toUpperCase().split('');
      } else if (trimmed.match(/^[A-C][1-5]$/i)) {
        const abcIdx = ('ABC'.indexOf(trimmed[0].toUpperCase()) * 5) + (parseInt(trimmed[1], 10) - 1);
        keys = [skyNumToKey[abcIdx % 15] || 'Q'];
      } else if (trimmed.match(/^\d+$/)) {
        const n = parseInt(trimmed, 10);
        keys = [skyNumToKey[(n - 1) % 15] || 'Q'];
      } else {
        keys = trimmed.toUpperCase().split('');
      }

      if (keys.length > 0) {
        chords.push([Math.round(curTime * 1000) / 1000, keys]);
      }
      curTime += stepDuration;
    }

    const duration = Math.max(2.0, curTime);
    const cleanName = title.replace(/(\.(mid|midi|txt|json|skysheet))+$/i, '');
    return {
      id: cleanName,
      title: cleanName,
      artist_or_game: 'Custom Sheet',
      category: 'Custom',
      is_custom: true,
      bpm: Math.round(bpm),
      duration_seconds: Math.round(duration * 10) / 10,
      note_count: chords.reduce((acc, c) => acc + c[1].length, 0),
      recommended_transpose: 0,
      chords
    };
  }

  static parseMidiBuffer(arrayBuffer, filename = 'Imported_MIDI', instrument = 'genshin') {
    const data = new DataView(arrayBuffer);
    let offset = 0;

    function readStr(len) {
      let str = '';
      for (let i = 0; i < len; i++) {
        str += String.fromCharCode(data.getUint8(offset++));
      }
      return str;
    }

    if (readStr(4) !== 'MThd') {
      throw new Error('Not a valid MIDI file header');
    }

    const hdrLen = data.getUint32(offset); offset += 4;
    offset += 2; // format
    const numTracks = data.getUint16(offset); offset += 2;
    const timeDivision = data.getUint16(offset); offset += 2;
    if (hdrLen > 6) offset += (hdrLen - 6);

    const isDivisionInTicks = (timeDivision & 0x8000) === 0;
    const ticksPerBeat = (isDivisionInTicks && timeDivision > 0) ? timeDivision : 480;

    // Collect unified timeline events across all tracks for exact multi-tempo integration
    const events = []; // { ticks, order: 0=tempo | 1=note, micros?, pitch?, channel? }

    for (let t = 0; t < numTracks; t++) {
      if (offset + 8 > data.byteLength) break;
      const chunkType = readStr(4);
      const chunkLen = data.getUint32(offset); offset += 4;
      const trackEnd = Math.min(data.byteLength, offset + chunkLen);
      if (chunkType !== 'MTrk') {
        offset = trackEnd;
        continue;
      }

      let trackTicks = 0;
      let runningStatus = 0;

      while (offset < trackEnd) {
        let delta = 0;
        let byte = 0;
        do {
          if (offset >= trackEnd) break;
          byte = data.getUint8(offset++);
          delta = (delta << 7) | (byte & 0x7f);
        } while (byte & 0x80);

        trackTicks += delta;
        if (offset >= trackEnd) break;

        let statusByte = data.getUint8(offset);
        if (statusByte >= 0x80) {
          offset++;
          if (statusByte < 0xF0) runningStatus = statusByte;
        } else {
          statusByte = runningStatus;
        }

        const eventType = statusByte >> 4;
        const channel = statusByte & 0x0f;

        if (eventType === 0x9) {
          const note = data.getUint8(offset++);
          const velocity = data.getUint8(offset++);
          if (velocity > 0) {
            events.push({ ticks: trackTicks, order: 1, pitch: note, channel });
          }
        } else if (eventType === 0x8 || eventType === 0xA || eventType === 0xB || eventType === 0xE) {
          offset += 2;
        } else if (eventType === 0xC || eventType === 0xD) {
          offset += 1;
        } else if (statusByte === 0xFF) {
          const metaType = data.getUint8(offset++);
          let metaLen = 0;
          let mByte = 0;
          do {
            if (offset >= trackEnd) break;
            mByte = data.getUint8(offset++);
            metaLen = (metaLen << 7) | (mByte & 0x7f);
          } while (mByte & 0x80);

          if (metaType === 0x51 && metaLen === 3 && offset + 3 <= trackEnd) {
            const micros = (data.getUint8(offset) << 16) | (data.getUint8(offset + 1) << 8) | data.getUint8(offset + 2);
            if (micros > 0) {
              events.push({ ticks: trackTicks, order: 0, micros });
            }
          }
          offset += metaLen;
        } else if (statusByte === 0xF0 || statusByte === 0xF7) {
          let sysLen = 0;
          let sByte = 0;
          do {
            if (offset >= trackEnd) break;
            sByte = data.getUint8(offset++);
            sysLen = (sysLen << 7) | (sByte & 0x7f);
          } while (sByte & 0x80);
          offset += sysLen;
        } else {
          break;
        }
      }
      offset = trackEnd;
    }

    events.sort((a, b) => (a.ticks - b.ticks) || (a.order - b.order));

    let curTick = 0;
    let curSec = 0.0;
    let tempoMicros = 500000;
    let tempoStartSec = 0.0;
    const tempoDurations = new Map();
    const allTimedNotes = [];
    let hasNonDrum = false;

    for (let i = 0, len = events.length; i < len; i++) {
      const ev = events[i];
      const dTicks = ev.ticks - curTick;
      if (dTicks > 0) {
        curSec += (dTicks * (tempoMicros / 1000000.0)) / ticksPerBeat;
        curTick = ev.ticks;
      }
      if (ev.order === 0) {
        const seg = curSec - tempoStartSec;
        if (seg > 0) tempoDurations.set(tempoMicros, (tempoDurations.get(tempoMicros) || 0) + seg);
        tempoMicros = ev.micros;
        tempoStartSec = curSec;
      } else {
        if (ev.channel !== 9) hasNonDrum = true;
        allTimedNotes.push({ time: curSec, pitch: ev.pitch, channel: ev.channel });
      }
    }

    const tailSeg = curSec - tempoStartSec;
    if (tailSeg > 0) tempoDurations.set(tempoMicros, (tempoDurations.get(tempoMicros) || 0) + tailSeg);

    let dominantMicros = tempoMicros;
    let bestDur = -1;
    tempoDurations.forEach((dur, mic) => {
      if (dur > bestDur) {
        bestDur = dur;
        dominantMicros = mic;
      }
    });
    const bpm = Math.round(60000000 / (dominantMicros || 500000));

    const melodicNotes = hasNonDrum
      ? allTimedNotes.filter(n => n.channel !== 9)
      : allTimedNotes;

    const bestTranspose = calculateBestTransposeHistogram(melodicNotes, instrument);
    const chords = compileNotesToChords(melodicNotes, bestTranspose, instrument);
    const duration = chords.length > 0 ? chords[chords.length - 1][0] + 1.2 : 10.0;
    const cleanTitle = filename.replace(/(\.(mid|midi|txt|json|skysheet))+$/i, '');

    return {
      id: cleanTitle,
      title: cleanTitle,
      artist_or_game: 'Imported MIDI',
      category: 'Custom',
      is_custom: true,
      bpm: bpm || 120,
      duration_seconds: Math.round(duration * 10) / 10,
      note_count: melodicNotes.length,
      recommended_transpose: bestTranspose,
      rawNotes: melodicNotes,
      chords
    };
  }
}

window.StandaloneWebPlayer = StandaloneWebPlayer;
window.ClientSheetParser = ClientSheetParser;
