/**
 * web/js/app.js
 * GsMusicLyre Pro Studio (Obsidian Lyre Edition)
 * High-Performance Controller:
 * - Zero-leak Web Audio Synthesizer with polyphony cap & node disconnect
 * - Demand-driven, zero-reflow HTML5 Canvas Waterfall Engine
 * - Virtual Scrolling (VirtualSongList) + Event Delegation for >30 items
 * - Stale-While-Revalidate (SWR) instant library hydration
 * - Debounced search & throttled RPC sliders
 */

// ====================================================================
// 0. Performance Utilities: Debounce, Throttle & Pre-compiled Helpers
// ====================================================================
function debounce(fn, delayMs) {
  let timerId = null;
  return function (...args) {
    if (timerId !== null) clearTimeout(timerId);
    timerId = setTimeout(() => {
      timerId = null;
      fn.apply(this, args);
    }, delayMs);
  };
}

function throttle(fn, limitMs) {
  let inThrottle = false;
  let lastArgs = null;
  let lastContext = null;
  return function (...args) {
    if (!inThrottle) {
      fn.apply(this, args);
      inThrottle = true;
      setTimeout(() => {
        inThrottle = false;
        if (lastArgs !== null) {
          const pendingArgs = lastArgs;
          const pendingCtx = lastContext;
          lastArgs = null;
          lastContext = null;
          fn.apply(pendingCtx, pendingArgs);
        }
      }, limitMs);
    } else {
      lastArgs = args;
      lastContext = this;
    }
  };
}

const SWR_LIBRARY_CACHE_KEY = 'gs_library_swr_cache_v1';
const HIGH_ROW_SET = new Set(['Q', 'W', 'E', 'R', 'T', 'Y', 'U', 'I', 'O', 'P']);
const MID_ROW_SET = new Set(['A', 'S', 'D', 'F', 'G', 'H', 'J', 'K', 'L', ';']);

const _HTML_ESCAPE_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
function escapeHtml(str) {
  return String(str ?? '').replace(/[&<>"']/g, ch => _HTML_ESCAPE_MAP[ch]);
}

function setTextIfChanged(el, nextVal) {
  if (!el) return;
  const str = String(nextVal ?? '');
  if (el.textContent !== str) {
    el.textContent = str;
  }
}

function formatDurationMMSS(seconds) {
  const sec = Math.max(0, Math.floor(seconds || 0));
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`;
}

function prepareSongIndex(song) {
  if (song && song._searchKey === undefined) {
    song._searchKey = `${song.title || ''} ${song.artist_or_game || ''} ${song.category || ''}`.toLowerCase();
    song._timeStr = formatDurationMMSS(song.duration_seconds || 120);
  }
  return song;
}

// ====================================================================
// 1. Web Audio API Acoustic Lyre Synthesizer (Zero Node Leak + Soft Polyphony Cap)
// ====================================================================
class LyreAudioSynthesizer {
  constructor() {
    this.ctx = null;
    this.masterCompressor = null;
    this.masterGain = null;
    this.currentInstrument = 'genshin';
    this.activeVoices = [];
    this.maxVoices = 12;

    this.genshinFrequencies = {
      // Low Octave
      'Z': 130.81, 'X': 146.83, 'C': 164.81, 'V': 174.61, 'B': 196.00, 'N': 220.00, 'M': 246.94,
      'C3': 130.81, 'D3': 146.83, 'E3': 164.81, 'F3': 174.61, 'G3': 196.00, 'A3': 220.00, 'B3': 246.94,
      // Mid Octave
      'A': 261.63, 'S': 293.66, 'D': 329.63, 'F': 349.23, 'G': 392.00, 'H': 440.00, 'J': 493.88,
      'C4': 261.63, 'D4': 293.66, 'E4': 329.63, 'F4': 349.23, 'G4': 392.00, 'A4': 440.00, 'B4': 493.88,
      // High Octave
      'Q': 523.25, 'W': 587.33, 'E': 659.25, 'R': 698.46, 'T': 783.99, 'Y': 880.00, 'U': 987.77,
      'C5': 523.25, 'D5': 587.33, 'E5': 659.25, 'F5': 698.46, 'G5': 783.99, 'A5': 880.00, 'B5': 987.77
    };

    this.skyQwertFrequencies = {
      'Q': 261.63, 'W': 293.66, 'E': 329.63, 'R': 349.23, 'T': 392.00,
      'A': 440.00, 'S': 493.88, 'D': 523.25, 'F': 587.33, 'G': 659.25,
      'Z': 698.46, 'X': 783.99, 'C': 880.00, 'V': 987.77, 'B': 1046.50
    };

    this.skySteamFrequencies = {
      'Y': 261.63, 'U': 293.66, 'I': 329.63, 'O': 349.23, 'P': 392.00,
      'H': 440.00, 'J': 493.88, 'K': 523.25, 'L': 587.33, ';': 659.25,
      'N': 698.46, 'M': 783.99, ',': 880.00, '.': 987.77, '/': 1046.50
    };

    this.pitchFrequencies = this.genshinFrequencies;
  }

  setInstrument(instrument) {
    this.currentInstrument = instrument || 'genshin';
    if (instrument === 'sky_steam') {
      this.pitchFrequencies = this.skySteamFrequencies;
    } else if (instrument === 'sky' || instrument === 'sky_qwert') {
      this.pitchFrequencies = this.skyQwertFrequencies;
    } else {
      this.pitchFrequencies = this.genshinFrequencies;
    }
  }

  init() {
    if (!this.ctx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      this.ctx = new AudioCtx();
    }
    if (this.ctx && !this.masterCompressor) {
      this.masterCompressor = this.ctx.createDynamicsCompressor();
      this.masterCompressor.threshold.setValueAtTime(-18, this.ctx.currentTime);
      this.masterCompressor.knee.setValueAtTime(12, this.ctx.currentTime);
      this.masterCompressor.ratio.setValueAtTime(4.5, this.ctx.currentTime);
      this.masterCompressor.attack.setValueAtTime(0.002, this.ctx.currentTime);
      this.masterCompressor.release.setValueAtTime(0.18, this.ctx.currentTime);

      this.masterGain = this.ctx.createGain();
      this.masterGain.gain.setValueAtTime(0.88, this.ctx.currentTime);

      this.masterCompressor.connect(this.masterGain);
      this.masterGain.connect(this.ctx.destination);
    }
    if (this.ctx && this.ctx.state === 'suspended') {
      this.ctx.resume();
    }
  }

  stopAllVoices() {
    if (!this.activeVoices.length) return;
    const voices = this.activeVoices.slice();
    this.activeVoices.length = 0;
    for (let i = 0; i < voices.length; i++) {
      voices[i].stealSoftly();
    }
  }

  playKey(keyChar, delaySec = 0, holdMs = 26) {
    this.init();
    if (!this.ctx) return;
    const raw = String(keyChar).trim();
    const lookupKey = raw.length === 1 ? raw.toUpperCase() : raw;
    const freq = this.pitchFrequencies[lookupKey] ||
                 this.skyQwertFrequencies[lookupKey] ||
                 this.genshinFrequencies[lookupKey];
    if (!freq) return;

    // Enforce 12-voice polyphony cap with anti-click soft voice stealing
    while (this.activeVoices.length >= this.maxVoices) {
      const oldest = this.activeVoices.shift();
      if (oldest) oldest.stealSoftly();
    }

    const now = this.ctx.currentTime + Math.max(0, delaySec || 0);
    const holdOffsetSec = Math.max(0, Math.min(0.06, ((holdMs || 26) - 15) / 1000.0));
    const decayEnd = now + 1.12 + holdOffsetSec * 2.0;
    const harmonicEnd = now + 0.42 + holdOffsetSec;

    const osc = this.ctx.createOscillator();
    const osc2 = this.ctx.createOscillator();
    const gain = this.ctx.createGain();
    const gain2 = this.ctx.createGain();
    const filter = this.ctx.createBiquadFilter();

    osc.type = 'triangle';
    osc.frequency.setValueAtTime(freq, now);
    osc2.type = 'sine';
    osc2.frequency.setValueAtTime(freq * 2, now);

    filter.type = 'lowpass';
    filter.frequency.setValueAtTime(4400, now);
    filter.frequency.exponentialRampToValueAtTime(1150, now + 0.55);

    // Anti-click envelope: zero-floor attack + smooth decay + linear zero-crossing tail
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.linearRampToValueAtTime(0.21, now + 0.005);
    gain.gain.exponentialRampToValueAtTime(0.0002, decayEnd - 0.012);
    gain.gain.linearRampToValueAtTime(0.0, decayEnd);

    gain2.gain.setValueAtTime(0.0001, now);
    gain2.gain.linearRampToValueAtTime(0.045, now + 0.004);
    gain2.gain.exponentialRampToValueAtTime(0.0002, harmonicEnd - 0.010);
    gain2.gain.linearRampToValueAtTime(0.0, harmonicEnd);

    osc.connect(gain);
    osc2.connect(gain2);
    gain.connect(filter);
    gain2.connect(filter);
    filter.connect(this.masterCompressor || this.ctx.destination);

    let disconnected = false;
    let stolen = false;
    let stealCleanupTimer = null;

    const disconnectNodes = () => {
      if (disconnected) return;
      disconnected = true;
      if (stealCleanupTimer !== null) {
        clearTimeout(stealCleanupTimer);
        stealCleanupTimer = null;
      }
      const idx = this.activeVoices.indexOf(voice);
      if (idx !== -1) this.activeVoices.splice(idx, 1);
      osc.onended = null;
      osc2.onended = null;
      try { osc.disconnect(); } catch (_) {}
      try { osc2.disconnect(); } catch (_) {}
      try { gain.disconnect(); } catch (_) {}
      try { gain2.disconnect(); } catch (_) {}
      try { filter.disconnect(); } catch (_) {}
    };

    const voice = {
      cleanup: (forceStop = false) => {
        if (forceStop) {
          voice.stealSoftly();
        } else {
          disconnectNodes();
        }
      },
      stealSoftly: () => {
        if (disconnected || stolen) return;
        stolen = true;
        const idx = this.activeVoices.indexOf(voice);
        if (idx !== -1) this.activeVoices.splice(idx, 1);
        if (!this.ctx) {
          disconnectNodes();
          return;
        }
        try {
          const t = this.ctx.currentTime;
          if (t < now) {
            try { osc.stop(now); } catch (_) {}
            try { osc2.stop(now); } catch (_) {}
            disconnectNodes();
            return;
          }
          const fadeEnd = t + 0.014;
          gain.gain.cancelScheduledValues(t);
          gain.gain.setValueAtTime(Math.max(0.0001, gain.gain.value || 0.04), t);
          gain.gain.linearRampToValueAtTime(0.0, fadeEnd);

          gain2.gain.cancelScheduledValues(t);
          gain2.gain.setValueAtTime(Math.max(0.0001, gain2.gain.value || 0.01), t);
          gain2.gain.linearRampToValueAtTime(0.0, fadeEnd);

          try { osc.stop(fadeEnd + 0.003); } catch (_) {}
          try { osc2.stop(fadeEnd + 0.003); } catch (_) {}
          stealCleanupTimer = setTimeout(disconnectNodes, 35);
        } catch (_) {
          disconnectNodes();
        }
      }
    };

    this.activeVoices.push(voice);
    osc.onended = disconnectNodes;

    osc.start(now);
    osc2.start(now);
    osc.stop(decayEnd + 0.005);
    osc2.stop(harmonicEnd + 0.005);
  }
}

const synth = new LyreAudioSynthesizer();

// ====================================================================
// 2. Demand-Driven, Idle-Zero CPU HTML5 Canvas Note Waterfall Engine
// ====================================================================
class LyreWaterfallEngine {
  constructor(canvasId, viewName = 'live') {
    this.canvas = document.getElementById(canvasId);
    if (!this.canvas) return;
    this.ctx = this.canvas.getContext('2d', { alpha: true, desynchronized: true });
    this.viewName = viewName;
    this.notes = [];
    this.ripples = [];
    this.maxNotes = 96;
    this.maxRipples = 28;
    this.columns = 7;
    this.velocityPxPerSec = 240;
    this.lastFrameTs = 0;
    this.logicalWidth = 0;
    this.logicalHeight = 0;
    this.dpr = 1;
    this.isLooping = false;
    this.rafId = null;
    this.resizeRafId = null;
    this.resizeObserver = null;
    this.cachedGradients = {
      high: 'rgba(0, 242, 254, 0.85)',
      mid: 'rgba(155, 203, 255, 0.85)',
      low: 'rgba(255, 212, 145, 0.85)',
      hitBand: null
    };

    this.keyToCol = {};
    this.highSet = HIGH_ROW_SET;
    this.midSet = MID_ROW_SET;
    this.setInstrument('genshin');

    this._boundRender = this._renderFrame.bind(this);
    this._boundResize = () => this._scheduleResize();
    this._boundVisibility = () => {
      if (document.hidden) {
        this.pauseLoop();
      } else if (this.hasActiveVisuals()) {
        this.wakeLoop();
      }
    };
    document.addEventListener('visibilitychange', this._boundVisibility, { passive: true });
    this.initResize();
  }

  setInstrument(instrument = 'genshin') {
    if (instrument === 'sky_steam') {
      this.columns = 5;
      this.keyToCol = {
        'Y': 0, 'U': 1, 'I': 2, 'O': 3, 'P': 4,
        'H': 0, 'J': 1, 'K': 2, 'L': 3, ';': 4,
        'N': 0, 'M': 1, ',': 2, '.': 3, '/': 4
      };
      this.highSet = new Set(['Y', 'U', 'I', 'O', 'P']);
      this.midSet = new Set(['H', 'J', 'K', 'L', ';']);
    } else if (instrument === 'sky' || instrument === 'sky_qwert') {
      this.columns = 5;
      this.keyToCol = {
        'Q': 0, 'W': 1, 'E': 2, 'R': 3, 'T': 4,
        'A': 0, 'S': 1, 'D': 2, 'F': 3, 'G': 4,
        'Z': 0, 'X': 1, 'C': 2, 'V': 3, 'B': 4
      };
      this.highSet = new Set(['Q', 'W', 'E', 'R', 'T']);
      this.midSet = new Set(['A', 'S', 'D', 'F', 'G']);
    } else {
      this.columns = 7;
      this.keyToCol = {
        'Q': 0, 'W': 1, 'E': 2, 'R': 3, 'T': 4, 'Y': 5, 'U': 6,
        'A': 0, 'S': 1, 'D': 2, 'F': 3, 'G': 4, 'H': 5, 'J': 6,
        'Z': 0, 'X': 1, 'C': 2, 'V': 3, 'B': 4, 'N': 5, 'M': 6
      };
      this.highSet = new Set(['Q', 'W', 'E', 'R', 'T', 'Y', 'U']);
      this.midSet = new Set(['A', 'S', 'D', 'F', 'G', 'H', 'J']);
    }
  }

  _scheduleResize() {
    if (this.resizeRafId !== null) return;
    this.resizeRafId = requestAnimationFrame(() => {
      this.resizeRafId = null;
      this.updateDimensions();
    });
  }

  initResize() {
    if (!this.canvas) return;
    if (window.ResizeObserver) {
      this.resizeObserver = new ResizeObserver(this._boundResize);
      this.resizeObserver.observe(this.canvas);
      if (this.canvas.parentElement) {
        this.resizeObserver.observe(this.canvas.parentElement);
      }
    }
    window.addEventListener('resize', this._boundResize, { passive: true });
    requestAnimationFrame(() => this.updateDimensions());
  }

  updateDimensions(forceRebuild = false) {
    if (!this.canvas || !this.ctx) return;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const prevW = this.logicalWidth;
    const prevH = this.logicalHeight;
    const nextW = rect.width;
    const nextH = rect.height;
    const dpr = window.devicePixelRatio || 1;
    const targetW = Math.max(1, Math.round(nextW * dpr));
    const targetH = Math.max(1, Math.round(nextH * dpr));

    const bufferChanged = this.canvas.width !== targetW || this.canvas.height !== targetH;
    const logicalChanged = Math.abs(prevW - nextW) > 0.25 || Math.abs(prevH - nextH) > 0.25 || this.dpr !== dpr;

    this.logicalWidth = nextW;
    this.logicalHeight = nextH;
    this.dpr = dpr;

    // Rescale in-flight falling notes & hit-line ripples when container expands/restores elastically
    if (prevW > 0 && prevH > 0 && logicalChanged && (this.notes.length > 0 || this.ripples.length > 0)) {
      const colWidth = nextW / this.columns;
      const scaleX = nextW / prevW;
      const scaleY = nextH / prevH;
      for (let i = 0, len = this.notes.length; i < len; i++) {
        const n = this.notes[i];
        if (typeof n.colIdx === 'number') {
          n.x = n.colIdx * colWidth + colWidth * 0.15;
          n.width = colWidth * 0.7;
        } else {
          n.x *= scaleX;
          n.width *= scaleX;
        }
        n.y = Math.min(Math.max(0, nextH - 10), n.y * scaleY);
      }
      for (let j = 0, rLen = this.ripples.length; j < rLen; j++) {
        const r = this.ripples[j];
        r.cx *= scaleX;
        r.width *= scaleX;
      }
    }

    if (bufferChanged || logicalChanged || forceRebuild || !this.cachedGradients.hitBand) {
      if (bufferChanged) {
        this.canvas.width = targetW;
        this.canvas.height = targetH;
      }
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.cachedGradients.hitBand = null;
      this._rebuildCachedGradients();

      if (this.hasActiveVisuals() && this.isVisible()) {
        this._paintScene();
        this.wakeLoop();
      } else {
        this.ctx.clearRect(0, 0, nextW, nextH);
      }
    }
  }

  _rebuildCachedGradients() {
    if (!this.ctx || this.logicalHeight <= 0) return;
    const h = this.logicalHeight;
    const gHigh = this.ctx.createLinearGradient(0, 0, 0, h);
    gHigh.addColorStop(0, 'rgba(0, 242, 254, 0.55)');
    gHigh.addColorStop(1, 'rgba(0, 242, 254, 0.92)');

    const gMid = this.ctx.createLinearGradient(0, 0, 0, h);
    gMid.addColorStop(0, 'rgba(155, 203, 255, 0.55)');
    gMid.addColorStop(1, 'rgba(155, 203, 255, 0.92)');

    const gLow = this.ctx.createLinearGradient(0, 0, 0, h);
    gLow.addColorStop(0, 'rgba(255, 212, 145, 0.55)');
    gLow.addColorStop(1, 'rgba(255, 212, 145, 0.92)');

    const gHit = this.ctx.createLinearGradient(0, Math.max(0, h - 18), 0, h);
    gHit.addColorStop(0, 'rgba(0, 242, 254, 0)');
    gHit.addColorStop(1, 'rgba(0, 242, 254, 0.16)');

    this.cachedGradients.high = gHigh;
    this.cachedGradients.mid = gMid;
    this.cachedGradients.low = gLow;
    this.cachedGradients.hitBand = gHit;
  }

  hasActiveVisuals() {
    return this.notes.length > 0 || this.ripples.length > 0;
  }

  isVisible() {
    if (document.hidden) return false;
    if (this.viewName === 'overlay') {
      return state.currentMode === 'overlay' || state.currentView === 'overlay';
    }
    return state.currentMode !== 'overlay' && state.currentView === this.viewName;
  }

  spawnNote(keyChar) {
    if (!this.canvas || !this.isVisible()) return;
    if (this.logicalWidth <= 0) this.updateDimensions();
    if (this.logicalWidth <= 0) return;

    if (this.notes.length >= this.maxNotes) {
      this.notes.shift();
    }

    const lookup = String(keyChar || '').toUpperCase();
    const colIdx = this.keyToCol[lookup] !== undefined ? this.keyToCol[lookup] : (Math.floor(Math.random() * this.columns));
    const colWidth = this.logicalWidth / this.columns;

    let tier = 'low';
    let glowHalo = 'rgba(255, 212, 145, 0.22)';
    let rippleRgb = '255, 212, 145';
    if (this.highSet.has(lookup)) {
      tier = 'high';
      glowHalo = 'rgba(0, 242, 254, 0.22)';
      rippleRgb = '0, 242, 254';
    } else if (this.midSet.has(lookup)) {
      tier = 'mid';
      glowHalo = 'rgba(155, 203, 255, 0.22)';
      rippleRgb = '155, 203, 255';
    }

    this.notes.push({
      colIdx,
      x: colIdx * colWidth + colWidth * 0.15,
      y: 0,
      width: colWidth * 0.7,
      height: 34,
      tier,
      glowHalo,
      rippleRgb
    });

    this.wakeLoop();
  }

  pauseLoop() {
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.isLooping = false;
  }

  clearAndSleep() {
    this.pauseLoop();
    this.notes.length = 0;
    this.ripples.length = 0;
    if (this.ctx && this.logicalWidth > 0 && this.logicalHeight > 0) {
      this.ctx.clearRect(0, 0, this.logicalWidth, this.logicalHeight);
    }
  }

  wakeLoop() {
    if (!this.isLooping && this.hasActiveVisuals() && this.isVisible()) {
      this.isLooping = true;
      this.lastFrameTs = performance.now();
      this.rafId = requestAnimationFrame(this._boundRender);
    }
  }

  _paintScene() {
    const w = this.logicalWidth;
    const h = this.logicalHeight;
    const ctx = this.ctx;
    if (!ctx || w <= 0 || h <= 0) return;

    ctx.clearRect(0, 0, w, h);

    if (this.cachedGradients.hitBand) {
      ctx.fillStyle = this.cachedGradients.hitBand;
      ctx.fillRect(0, Math.max(0, h - 18), w, 18);
    }

    ctx.strokeStyle = 'rgba(255, 255, 255, 0.35)';
    ctx.lineWidth = 1;

    for (let i = 0, len = this.notes.length; i < len; i++) {
      const n = this.notes[i];
      // Fast outer glow pass (avoids expensive Gaussian shadowBlur)
      ctx.fillStyle = n.glowHalo;
      ctx.beginPath();
      ctx.roundRect(n.x - 2, n.y - 2, n.width + 4, n.height + 4, 8);
      ctx.fill();

      // Main capsule fill using cached resize-only gradient + rim
      ctx.fillStyle = this.cachedGradients[n.tier] || this.cachedGradients.high;
      ctx.beginPath();
      ctx.roundRect(n.x, n.y, n.width, n.height, 6);
      ctx.fill();
      ctx.stroke();
    }

    for (let j = 0, rLen = this.ripples.length; j < rLen; j++) {
      const r = this.ripples[j];
      ctx.fillStyle = `rgba(${r.rgb}, ${r.alpha.toFixed(2)})`;
      ctx.fillRect(r.cx - r.width * 0.5, Math.max(0, h - 5), r.width, 4);
    }
  }

  _renderFrame(nowTs) {
    if (!this.canvas || !this.isVisible() || !this.hasActiveVisuals()) {
      if (!this.hasActiveVisuals() && this.ctx && this.logicalWidth > 0 && this.logicalHeight > 0) {
        this.ctx.clearRect(0, 0, this.logicalWidth, this.logicalHeight);
      }
      this.isLooping = false;
      this.rafId = null;
      return;
    }

    if (this.logicalWidth <= 0 || this.logicalHeight <= 0) {
      this.updateDimensions();
    }

    const now = nowTs || performance.now();
    const dtSec = this.lastFrameTs > 0 ? Math.min(0.05, Math.max(0.001, (now - this.lastFrameTs) / 1000.0)) : (1 / 60);
    this.lastFrameTs = now;
    const stepPx = this.velocityPxPerSec * dtSec;

    const w = this.logicalWidth;
    const h = this.logicalHeight;
    const ctx = this.ctx;

    let writeIdx = 0;
    for (let i = 0, len = this.notes.length; i < len; i++) {
      const n = this.notes[i];
      n.y += stepPx;

      if (n.y < h - 8) {
        this.notes[writeIdx++] = n;
      } else if (this.ripples.length < this.maxRipples) {
        this.ripples.push({
          cx: n.x + n.width * 0.5,
          width: n.width,
          alpha: 0.52,
          rgb: n.rippleRgb
        });
      }
    }
    this.notes.length = writeIdx;

    // Advance hit-line ripples and fade them out smoothly
    let ripWrite = 0;
    const fadeStep = dtSec * 3.1;
    for (let j = 0, rLen = this.ripples.length; j < rLen; j++) {
      const r = this.ripples[j];
      r.alpha -= fadeStep;
      if (r.alpha > 0.02) {
        r.width += stepPx * 0.32;
        this.ripples[ripWrite++] = r;
      }
    }
    this.ripples.length = ripWrite;

    // Auto-sleep rAF loop immediately once active falling & ripple notes are empty (0% idle CPU)
    if (this.hasActiveVisuals()) {
      this._paintScene();
      this.rafId = requestAnimationFrame(this._boundRender);
    } else {
      ctx.clearRect(0, 0, w, h);
      this.isLooping = false;
      this.rafId = null;
    }
  }

  destroy() {
    this.pauseLoop();
    if (this.resizeRafId !== null) {
      cancelAnimationFrame(this.resizeRafId);
      this.resizeRafId = null;
    }
    document.removeEventListener('visibilitychange', this._boundVisibility);
    if (this.resizeObserver) {
      this.resizeObserver.disconnect();
      this.resizeObserver = null;
    }
    window.removeEventListener('resize', this._boundResize);
  }
}

let waterfallEngine = null;
let overlayWaterfallEngine = null;

// ====================================================================
// 3. UI Helpers: Toasts & Modal Dialog
// ====================================================================
function showToast(message, type = 'success', duration = 3200) {
  const container = document.getElementById('glass-toast-container');
  if (!container) return;

  const icon = type === 'danger' ? '🗑️' : (type === 'warning' ? '⚠️' : '✨');
  const safeMsg = escapeHtml(message);
  const isSpeedToast = String(message).includes('Tốc độ:');

  // Deduplicate speed toasts or identical messages in place
  const existingToasts = Array.from(container.querySelectorAll('.glass-toast'));
  for (const el of existingToasts) {
    const txt = el.textContent || '';
    if ((isSpeedToast && txt.includes('Tốc độ:')) || txt.includes(message)) {
      el.className = `glass-toast ${type} show`;
      el.innerHTML = `<span style="font-size: 16px;">${icon}</span><span>${safeMsg}</span>`;
      if (el._hideTimer) clearTimeout(el._hideTimer);
      if (el._removeTimer) clearTimeout(el._removeTimer);
      el._hideTimer = setTimeout(() => {
        el.classList.remove('show');
        el._removeTimer = setTimeout(() => {
          if (el.parentNode) el.parentNode.removeChild(el);
        }, 320);
      }, duration);
      return;
    }
  }

  // Keep at most 2 active toasts on screen so UI never floods
  while (container.children.length >= 2) {
    const oldest = container.firstElementChild;
    if (!oldest) break;
    if (oldest._hideTimer) clearTimeout(oldest._hideTimer);
    if (oldest._removeTimer) clearTimeout(oldest._removeTimer);
    container.removeChild(oldest);
  }

  const toast = document.createElement('div');
  toast.className = `glass-toast ${type}`;
  toast.innerHTML = `<span style="font-size: 16px;">${icon}</span><span>${safeMsg}</span>`;
  container.appendChild(toast);

  requestAnimationFrame(() => toast.classList.add('show'));

  toast._hideTimer = setTimeout(() => {
    toast.classList.remove('show');
    toast._removeTimer = setTimeout(() => {
      if (toast.parentNode) toast.parentNode.removeChild(toast);
    }, 320);
  }, duration);
}

function showCustomConfirm({ title, message, targetName, confirmText, cancelText }) {
  return new Promise((resolve) => {
    const modal = document.getElementById('custom-confirm-modal');
    const elTitle = document.getElementById('modal-title');
    const elMessage = document.getElementById('modal-message');
    const elTargetName = document.getElementById('modal-target-name');
    const btnConfirm = document.getElementById('btn-modal-confirm');
    const btnCancel = document.getElementById('btn-modal-cancel');
    const btnClose = document.getElementById('btn-modal-close');

    if (!modal) {
      resolve(window.confirm(`${message || ''} ${targetName || ''}`));
      return;
    }

    if (title && elTitle) elTitle.textContent = title;
    if (message && elMessage) elMessage.textContent = message;
    if (targetName && elTargetName) elTargetName.textContent = targetName;
    if (confirmText && btnConfirm) btnConfirm.querySelector('span').textContent = confirmText;
    if (cancelText && btnCancel) btnCancel.textContent = cancelText;

    const cleanup = () => {
      modal.classList.remove('active');
      modal.setAttribute('aria-hidden', 'true');
      btnConfirm.removeEventListener('click', onConfirm);
      btnCancel.removeEventListener('click', onCancel);
      if (btnClose) btnClose.removeEventListener('click', onCancel);
    };

    const onConfirm = () => { cleanup(); resolve(true); };
    const onCancel = () => { cleanup(); resolve(false); };

    btnConfirm.addEventListener('click', onConfirm);
    btnCancel.addEventListener('click', onCancel);
    if (btnClose) btnClose.addEventListener('click', onCancel);

    modal.classList.add('active');
    modal.setAttribute('aria-hidden', 'false');
  });
}

// ====================================================================
// 4. Application State
// ====================================================================
const state = {
  currentSong: null,
  songsList: [],
  filteredSongs: [],
  activeCategory: 'All',
  searchQuery: '',
  isPlaying: false,
  isSeeking: false,
  transpose: 0,
  speed: 1.0,
  keyHoldMs: 26,
  humanizeEnabled: false,
  humanizeMistakeEnabled: false,
  humanizeErrorRate: 0.005,
  humanizeJitterMs: 10.0,
  humanizeStrumMs: 12,
  humanizeMaxFingers: 0,
  genshinOnly: false,
  autoStopEsc: true,
  autoPauseBlur: false,
  activeEnginePreset: '',
  isAdmin: false,
  uipiBlocked: false,
  hotkeyPlay: '1',
  hotkeyStop: '2',
  hotkeyPause: '3',
  lastStateChangeTs: 0,
  inAppSoundEnabled: true,
  playbackMode: 'stop', // 'stop', 'loop', 'next'
  shuffleEnabled: false,
  shuffleHistory: [],
  targetInstrument: 'genshin', // 'genshin', 'sky', 'sky_steam'
  currentView: 'live',
  currentMode: 'studio',
  isWebMode: false,
  isPinned: false,
  isMaximized: false,
  libraryViewDirty: true
};

// ====================================================================
// 5. DOM Elements Mapping
// ====================================================================
const elements = {
  // Navigation & Views
  navItems: document.querySelectorAll('.nav-item'),
  viewPanes: document.querySelectorAll('.view-pane'),

  // Search & Filter
  searchInput: document.getElementById('library-search-input'),
  btnSearchClear: document.getElementById('btn-search-clear'),
  searchShortcutBadge: document.getElementById('search-shortcut-badge'),
  chips: document.querySelectorAll('.category-tab'),
  headingCatTitle: document.getElementById('heading-cat-title'),
  headingCatCount: document.getElementById('heading-cat-count'),
  countAll: document.getElementById('count-all'),
  countCustom: document.getElementById('count-custom'),
  countGenshin: document.getElementById('count-genshin'),
  countAnime: document.getElementById('count-anime'),
  countClassic: document.getElementById('count-classic'),
  countPop: document.getElementById('count-pop'),
  countFav: document.getElementById('count-fav'),
  songCardsList: document.getElementById('song-cards-list'),
  songCardsListFull: document.getElementById('song-cards-list-full'),
  btnImportMidi: document.getElementById('btn-import-midi'),
  btnImportMidiView2: document.getElementById('btn-import-midi-view2'),
  btnPasteSheet: document.getElementById('btn-paste-sheet'),
  btnPasteSheetView2: document.getElementById('btn-paste-sheet-view2'),
  btnOpenFolder: document.getElementById('btn-open-folder'),

  // Playback & Scrubber
  btnBarPlay: document.getElementById('btn-bar-play'),
  iconBarPlay: document.getElementById('icon-bar-play'),
  btnBarStop: document.getElementById('btn-bar-stop'),
  btnBarPrev: document.getElementById('btn-bar-prev'),
  btnBarNext: document.getElementById('btn-bar-next'),
  btnShuffle: document.getElementById('btn-shuffle'),
  btnPlayMode: document.getElementById('btn-play-mode'),
  btnCountdownPlay: document.getElementById('btn-countdown-play'),
  btnToggleSound: document.getElementById('btn-toggle-sound'),
  barProgressSlider: document.getElementById('bar-progress-slider'),
  barProgressFill: document.getElementById('bar-progress-fill'),
  lblBarCur: document.getElementById('lbl-bar-cur'),
  lblBarTot: document.getElementById('lbl-bar-tot'),
  btnBarRewind: document.getElementById('btn-bar-rewind'),
  btnBarForward: document.getElementById('btn-bar-forward'),
  barProgressMeasure: document.getElementById('bar-progress-measure'),
  badgeSpeed: document.getElementById('badge-speed'),
  badgeTranspose: document.getElementById('badge-transpose'),
  badgeDelay: document.getElementById('badge-delay'),
  barDelayFill: document.getElementById('bar-delay-fill'),
  btnBarOverlay: document.getElementById('btn-bar-overlay'),

  // Transpose, Speed & Upgraded Engine Settings Controls
  btnQuickTransDec: document.getElementById('btn-quick-trans-dec'),
  btnQuickTransInc: document.getElementById('btn-quick-trans-inc'),
  btnQuickTransAuto: document.getElementById('btn-quick-trans-auto'),
  sliderTranspose: document.getElementById('slider-transpose'),
  valTranspose: document.getElementById('val-transpose'),
  btnAutoKey: document.getElementById('btn-auto-key'),
  btnQuickSpeedDec: document.getElementById('btn-quick-speed-dec'),
  btnQuickSpeedInc: document.getElementById('btn-quick-speed-inc'),
  sliderSpeed: document.getElementById('slider-speed'),
  valSpeed: document.getElementById('val-speed'),
  chkGenshinOnly: document.getElementById('chk-genshin-only'),
  chkGenshinOnlySettings: document.getElementById('chk-genshin-only-settings'),
  chkAutoStopEsc: document.getElementById('chk-auto-stop-esc'),
  chkAutoPauseBlur: document.getElementById('chk-auto-pause-blur'),
  sliderKeyHold: document.getElementById('slider-key-hold'),
  valKeyHold: document.getElementById('val-key-hold'),
  chkHumanize: document.getElementById('chk-humanize'),
  chkHumanizeMixer: document.getElementById('chk-humanize-mixer'),
  chkHumanizeMistake: document.getElementById('chk-humanize-mistake'),
  chkHumanizeMistakeMixer: document.getElementById('chk-humanize-mistake-mixer'),
  sliderHumanizeError: document.getElementById('slider-humanize-error'),
  sliderHumanizeJitter: document.getElementById('slider-humanize-jitter'),
  sliderHumanizeStrum: document.getElementById('slider-humanize-strum'),
  valHumanizeError: document.getElementById('val-humanize-error'),
  valHumanizeJitter: document.getElementById('val-humanize-jitter'),
  valHumanizeStrum: document.getElementById('val-humanize-strum'),
  valHumanizeFingers: document.getElementById('val-humanize-fingers'),
  btnResetEngineSettings: document.getElementById('btn-reset-engine-settings'),
  badgeHumanizeToggle: document.getElementById('badge-humanize-toggle'),
  txtHumanizeBadge: document.getElementById('txt-humanize-badge'),
  iconHumanizeBadge: document.getElementById('icon-humanize-badge'),
  boxHumanizeControls: document.getElementById('box-humanize-controls'),
  boxMistakeControls: document.getElementById('box-mistake-controls'),
  engineGuardSummary: document.getElementById('engine-guard-summary'),
  summaryPillEsc: document.getElementById('summary-pill-esc'),
  summaryPillWindow: document.getElementById('summary-pill-window'),
  summaryPillHumanize: document.getElementById('summary-pill-humanize'),
  mixerTracksContainer: document.getElementById('mixer-tracks-container'),

  // Lyre Board & Live Recorder
  lyreBoard: document.getElementById('lyre-board'),
  lyreHeaderTitle: document.getElementById('lyre-header-title'),
  telemetryPolyphony: document.getElementById('telemetry-polyphony'),
  btnLiveRecord: document.getElementById('btn-live-record'),
  iconLiveRecord: document.getElementById('icon-live-record'),
  txtLiveRecord: document.getElementById('txt-live-record'),

  // Paste Sheet Modal
  pasteSheetModal: document.getElementById('paste-sheet-modal'),
  pasteModalHeading: document.getElementById('paste-modal-heading'),
  inputPasteTitle: document.getElementById('input-paste-title'),
  inputPasteBpm: document.getElementById('input-paste-bpm'),
  inputPasteContent: document.getElementById('input-paste-content'),
  btnPasteClipboard: document.getElementById('btn-paste-clipboard'),
  btnPasteModalClose: document.getElementById('btn-paste-modal-close'),
  btnPasteModalCancel: document.getElementById('btn-paste-modal-cancel'),
  btnPasteModalSave: document.getElementById('btn-paste-modal-save'),

  // Titlebar & Window Controls
  studioTitlebar: document.getElementById('studio-titlebar') || document.querySelector('header.pywebview-drag-region'),
  btnWinMin: document.getElementById('btn-win-min'),
  btnWinMax: document.getElementById('btn-win-max'),
  iconWinMax: document.getElementById('icon-win-max'),
  btnWinClose: document.getElementById('btn-win-close'),
  btnWinPin: document.getElementById('btn-win-pin'),
  btnModeStudio: document.getElementById('btn-mode-studio'),
  btnModeOverlay: document.getElementById('btn-mode-overlay'),
  stripBtnModeStudio: document.getElementById('strip-btn-mode-studio'),
  stripBtnModeOverlay: document.getElementById('strip-btn-mode-overlay'),

  // Game Process Status
  headerGameStatus: document.getElementById('header-game-status'),
  headerStatusDot: document.getElementById('header-status-dot'),
  headerStatusText: document.getElementById('header-status-text'),
  gameProcessText: document.getElementById('game-process-text'),
  gameProcessStatusDot: document.getElementById('game-process-status-dot'),
  btnRescanProcess: document.getElementById('btn-rescan-process'),

  // Instrument Dropdown
  instrumentDropdown: document.getElementById('instrument-dropdown'),
  dropdownTriggerInstrument: document.getElementById('dropdown-trigger-instrument'),
  instrumentDropdownMenu: document.getElementById('instrument-dropdown-menu'),
  triggerInstIcon: document.getElementById('trigger-inst-icon'),
  triggerInstTitle: document.getElementById('trigger-inst-title'),
  triggerInstSub: document.getElementById('trigger-inst-sub'),
  footerInstrumentTarget: document.getElementById('footer-instrument-target'),

  // Admin & Discord
  adminStatusBadge: document.getElementById('admin-status-badge'),
  adminText: document.getElementById('admin-text'),
  adminStatusActivePill: document.getElementById('admin-status-active-pill'),
  btnElevateAdmin: document.getElementById('btn-elevate-admin'),
  discordCurrentSongLbl: document.getElementById('discord-current-song-lbl'),
  btnPwaInstall: document.getElementById('btn-pwa-install'),

  // Liquid Glass Mini Overlay HUD Elements
  hudWindow: document.getElementById('hud-window'),
  hudCapsule: document.getElementById('hud-capsule'),
  hudMinimizeToggle: document.getElementById('hud-minimize-toggle'),
  hudExpandToggle: document.getElementById('hud-expand-toggle'),
  btnHudExpandStudio: document.getElementById('btn-hud-expand-studio'),
  btnHudPin: document.getElementById('btn-hud-pin'),
  overlayOpacitySlider: document.getElementById('overlay-opacity-slider'),
  overlayOpacityLabel: document.getElementById('overlay-opacity-label'),
  hudStatusDot: document.getElementById('hud-status-dot'),
  hudGameStatusText: document.getElementById('hud-game-status-text'),

  // Overlay Track & Transport Elements
  overlaySongTitle: document.getElementById('overlay-song-title'),
  overlaySongSub: document.getElementById('overlay-song-sub'),
  overlaySongBadge: document.getElementById('overlay-song-badge'),
  overlayPlayStatus: document.getElementById('overlay-play-status'),
  overlaySongBpm: document.getElementById('overlay-song-bpm'),
  overlaySongKey: document.getElementById('overlay-song-key'),
  btnOverlayTransDec: document.getElementById('btn-overlay-trans-dec'),
  btnOverlayTransInc: document.getElementById('btn-overlay-trans-inc'),
  overlayValTrans: document.getElementById('overlay-val-trans'),
  btnOverlaySpeedDec: document.getElementById('btn-overlay-speed-dec'),
  btnOverlaySpeed: document.getElementById('btn-overlay-speed'),
  btnOverlaySpeedInc: document.getElementById('btn-overlay-speed-inc'),
  btnOverlayStop: document.getElementById('btn-overlay-stop'),
  btnOverlayPlay: document.getElementById('btn-overlay-play'),
  iconOverlayPlay: document.getElementById('icon-overlay-play'),
  btnOverlayNext: document.getElementById('btn-overlay-next'),
  lblOverlayCur: document.getElementById('lbl-overlay-cur'),
  lblOverlayTot: document.getElementById('lbl-overlay-tot'),
  overlayProgressSlider: document.getElementById('overlay-progress-slider'),
  overlayProgressFill: document.getElementById('overlay-progress-fill'),
  btnOverlayPanic: document.getElementById('btn-overlay-panic'),
  hudCapsuleSongTitle: document.getElementById('hud-capsule-song-title'),
  hudCapsuleStatus: document.getElementById('hud-capsule-status'),
  hudCapsulePlay: document.getElementById('hud-capsule-play'),
  hudCapsulePlayIcon: document.getElementById('hud-capsule-play-icon')
};

// ====================================================================
// 6. Navigation View & Studio/Overlay Mode Switching
// ====================================================================
function switchView(targetView) {
  state.currentView = targetView;
  elements.navItems.forEach(item => {
    const v = item.getAttribute('data-view');
    if (v === targetView) {
      item.classList.add('liquid-glass-active', 'text-primary-container', 'shadow-[0_0_15px_rgba(0,242,254,0.25)]', 'active');
      item.classList.remove('text-on-surface-variant');
    } else {
      item.classList.remove('liquid-glass-active', 'text-primary-container', 'shadow-[0_0_15px_rgba(0,242,254,0.25)]', 'active');
      item.classList.add('text-on-surface-variant');
    }
  });

  elements.viewPanes.forEach(pane => {
    if (pane.id === `view-${targetView}`) {
      pane.classList.add('active');
    } else {
      pane.classList.remove('active');
    }
  });

  // Lazy-render full library list only when user opens the Library tab
  if (targetView === 'library' && state.libraryViewDirty && virtualListFull) {
    state.libraryViewDirty = false;
    virtualListFull.setItems(state.filteredSongs);
  }
  if (targetView === 'live' && waterfallEngine) {
    requestAnimationFrame(() => waterfallEngine.updateDimensions());
  } else if (targetView === 'overlay' && overlayWaterfallEngine) {
    requestAnimationFrame(() => overlayWaterfallEngine.updateDimensions());
  }
}

function switchMode(mode) {
  if (mode === 'overlay') {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.launch_floating_overlay) {
      window.pywebview.api.launch_floating_overlay();
    }
    showToast('✨ Đã bật thanh điều khiển nổi trên màn hình (F11)', 'info', 2500);
    return;
  }
  state.currentMode = 'studio';
  switchView('live');
}
window.switchMode = switchMode;

function setupNavigation() {
  elements.navItems.forEach(item => {
    item.addEventListener('click', (e) => {
      e.preventDefault();
      const v = item.getAttribute('data-view');
      if (v) {
        switchView(v);
      }
    });
  });

  const triggerOverlay = () => {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.launch_floating_overlay) {
      window.pywebview.api.launch_floating_overlay();
    }
    showToast('✨ Đã bật thanh điều khiển nổi trên màn hình (F11)', 'info', 2500);
  };

  if (elements.btnModeStudio) elements.btnModeStudio.addEventListener('click', () => switchView('live'));
  if (elements.stripBtnModeStudio) elements.stripBtnModeStudio.addEventListener('click', () => switchView('live'));
  if (elements.btnModeOverlay) elements.btnModeOverlay.addEventListener('click', triggerOverlay);
  if (elements.stripBtnModeOverlay) elements.stripBtnModeOverlay.addEventListener('click', triggerOverlay);
}

// ====================================================================
// 7. Virtualized Song List (Virtual Scrolling + Event Delegation)
// ====================================================================
const VIRTUAL_THRESHOLD = 30;
const VIRTUAL_ROW_HEIGHT = 58;
const VIRTUAL_OVERSCAN = 6;

function buildSongCardElement(song) {
  const isCurrent = state.currentSong && state.currentSong.id === song.id;
  const timeStr = song._timeStr || formatDurationMMSS(song.duration_seconds);
  const favIcon = song.is_favorite ? 'favorite' : 'favorite_border';
  const favColor = song.is_favorite ? 'text-rose-400 drop-shadow-[0_0_6px_rgba(244,63,94,0.5)]' : 'text-outline hover:text-rose-400';
  const safeTitle = escapeHtml(song.title);
  const safeArtist = escapeHtml(song.artist_or_game || 'Nhạc cụ');
  const safeCategory = escapeHtml(song.category || '');
  const rangeLabel = state.targetInstrument.startsWith('sky') ? 'C4 - C6' : 'C3 - B5';

  const card = document.createElement('div');
  card.setAttribute('data-song-id', song.id);

  if (isCurrent) {
    card.className = "song-card-item liquid-glass-active rounded-xl p-2.5 relative overflow-hidden group transition-colors cursor-pointer shadow-lg";
    card.innerHTML = `
      <div class="absolute left-0 top-0 bottom-0 w-1 bg-gradient-to-b from-primary-container via-teal-300 to-secondary shadow-[0_0_12px_#00f2fe]"></div>
      <div class="flex items-start justify-between gap-2 pl-1.5">
        <div class="flex items-center gap-2.5 min-w-0">
          <button class="w-8 h-8 rounded-lg bg-gradient-to-tr from-primary-container to-teal-200 text-[#00373a] flex items-center justify-center shadow-[0_0_12px_rgba(0,242,254,0.6)] shrink-0 border border-white/50 btn-track-play" title="Phát / Tạm dừng" type="button">
            <span class="material-symbols-outlined text-[17px] active-card-play-icon">${state.isPlaying ? 'equalizer' : 'play_arrow'}</span>
          </button>
          <div class="flex flex-col min-w-0">
            <div class="flex items-center gap-1.5">
              <span class="text-[12.5px] text-primary font-bold truncate drop-shadow-[0_0_8px_rgba(0,242,254,0.3)]">${safeTitle}</span>
              <span class="px-1.5 py-0.5 rounded-full text-[9px] bg-primary-container/25 text-primary-container border border-primary-container/40 font-bold tracking-wider shrink-0">ĐANG CHỌN</span>
            </div>
            <span class="text-[11px] text-on-surface-variant truncate">${safeArtist} · ${safeCategory}</span>
          </div>
        </div>
        <div class="flex items-center gap-1 shrink-0">
          <span class="text-[10.5px] text-amber-300 drop-shadow-[0_0_6px_rgba(252,211,77,0.5)]">★★★★☆</span>
          <button class="btn-track-fav ${favColor} p-1 rounded-lg hover:bg-white/10 transition-colors" title="Yêu thích" type="button">
            <span class="material-symbols-outlined text-[16px]">${favIcon}</span>
          </button>
          <button class="btn-track-del text-outline hover:text-rose-400 p-1 rounded-lg hover:bg-white/10 transition-colors" title="Xóa bài hát" type="button">
            <span class="material-symbols-outlined text-[16px]">delete</span>
          </button>
        </div>
      </div>

      <div class="grid grid-cols-4 gap-1.5 mt-2 liquid-glass-subtle rounded-lg py-1.5 px-2 text-center border border-white/10">
        <div class="flex flex-col">
          <span class="text-[9px] text-outline font-semibold">NHỊP ĐỘ</span>
          <span class="text-[11px] font-mono text-primary font-semibold">${song.bpm || 120} BPM</span>
        </div>
        <div class="flex flex-col">
          <span class="text-[9px] text-outline font-semibold">NỐT NHẠC</span>
          <span class="text-[11px] font-mono text-white font-semibold">${song.note_count || 120}</span>
        </div>
        <div class="flex flex-col">
          <span class="text-[9px] text-outline font-semibold">DẢI ÂM</span>
          <span class="text-[11px] font-mono text-secondary font-semibold">${rangeLabel}</span>
        </div>
        <div class="flex flex-col">
          <span class="text-[9px] text-outline font-semibold">THỜI LƯỢNG</span>
          <span class="text-[11px] font-mono text-white font-semibold">${timeStr}</span>
        </div>
      </div>

      <div class="w-full bg-white/10 h-1 rounded-full overflow-hidden mt-2">
        <div class="bg-gradient-to-r from-primary-container via-teal-300 to-secondary h-full rounded-full w-[0%] card-active-progress"></div>
      </div>
    `;
  } else {
    card.className = "song-card-item liquid-glass-subtle hover:bg-white/[0.08] hover:border-white/20 rounded-xl p-2 transition-colors flex items-center justify-between group cursor-pointer";
    card.innerHTML = `
      <div class="flex items-center gap-2.5 min-w-0">
        <button class="w-7 h-7 rounded-lg bg-white/5 border border-white/10 group-hover:bg-primary-container group-hover:text-[#00373a] text-on-surface-variant flex items-center justify-center transition-all shrink-0 group-hover:shadow-[0_0_10px_rgba(0,242,254,0.5)] btn-track-play" title="Phát ngay bài này" type="button">
          <span class="material-symbols-outlined text-[16px]">play_arrow</span>
        </button>
        <div class="flex flex-col min-w-0">
          <span class="text-[12px] text-on-surface font-semibold truncate group-hover:text-primary transition-colors">${safeTitle}</span>
          <span class="text-[10.5px] text-outline truncate">${safeArtist} · ${song.bpm || 120} BPM</span>
        </div>
      </div>
      <div class="flex items-center gap-2 shrink-0">
        <span class="text-[11px] text-on-surface-variant font-mono">${timeStr}</span>
        <button class="btn-track-fav ${favColor} p-1 rounded-lg hover:bg-white/10 transition-colors" title="Thêm vào yêu thích" type="button">
          <span class="material-symbols-outlined text-[16px]">${favIcon}</span>
        </button>
        <button class="btn-track-del text-outline hover:text-rose-400 p-1 rounded-lg hover:bg-white/10 transition-colors" title="Xóa bài hát" type="button">
          <span class="material-symbols-outlined text-[16px]">delete</span>
        </button>
      </div>
    `;
  }

  return card;
}

class VirtualSongList {
  constructor(container) {
    this.container = container;
    this.items = [];
    this.lastStartIdx = -1;
    this.lastEndIdx = -1;
    this.scrollScheduled = false;
    this.resizeObserver = null;

    if (this.container) {
      this._setupDelegation();
      this._setupScrollListener();
      this._setupResizeListener();
    }
  }

  _setupDelegation() {
    // Single delegated click listener for the entire container (zero per-card closures)
    this.container.addEventListener('click', async (e) => {
      const card = e.target.closest('[data-song-id]');
      if (!card) return;
      const songId = card.getAttribute('data-song-id');
      const song = state.songsList.find(s => s.id === songId);
      if (!song) return;

      if (e.target.closest('.btn-track-fav')) {
        e.stopPropagation();
        toggleFavorite(song.id);
        return;
      }

      if (e.target.closest('.btn-track-del')) {
        e.stopPropagation();
        const confirmed = await showCustomConfirm({
          title: "Xóa bài hát",
          message: "Bạn có chắc chắn muốn xóa bản nhạc này khỏi thư viện?",
          targetName: song.title,
          confirmText: "Xóa vĩnh viễn",
          cancelText: "Hủy bỏ"
        });
        if (confirmed) {
          deleteSong(song.id);
        }
        return;
      }

      if (e.target.closest('.btn-track-play')) {
        e.stopPropagation();
        synth.init();
        if (state.currentSong && state.currentSong.id === song.id) {
          if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.toggle_play_pause();
          } else if (standalonePlayer) {
            standalonePlayer.togglePlayPause();
          }
        } else {
          selectSong(song, true);
        }
        return;
      }

      selectSong(song, false);
    });

    this.container.addEventListener('dblclick', (e) => {
      const card = e.target.closest('[data-song-id]');
      if (!card || e.target.closest('button')) return;
      const songId = card.getAttribute('data-song-id');
      const song = state.songsList.find(s => s.id === songId);
      if (song) {
        synth.init();
        selectSong(song, true);
      }
    });
  }

  _setupScrollListener() {
    this.container.addEventListener('scroll', () => {
      if (this.items.length <= VIRTUAL_THRESHOLD) return;
      if (!this.scrollScheduled) {
        this.scrollScheduled = true;
        requestAnimationFrame(() => {
          this.scrollScheduled = false;
          this.renderViewport(false);
        });
      }
    }, { passive: true });
  }

  _setupResizeListener() {
    if (!window.ResizeObserver || !this.container) return;
    this.resizeObserver = new ResizeObserver(() => {
      if (this.items.length <= VIRTUAL_THRESHOLD) return;
      if (!this.scrollScheduled) {
        this.scrollScheduled = true;
        requestAnimationFrame(() => {
          this.scrollScheduled = false;
          this.renderViewport(false);
        });
      }
    });
    this.resizeObserver.observe(this.container);
  }

  destroy() {
    if (this.resizeObserver) {
      this.resizeObserver.disconnect();
      this.resizeObserver = null;
    }
  }

  setItems(items) {
    this.items = items || [];
    this.lastStartIdx = -1;
    this.lastEndIdx = -1;
    this.renderViewport(true);
  }

  renderViewport(force = false) {
    if (!this.container) return;
    const total = this.items.length;

    if (total === 0) {
      this.container.innerHTML = `
        <div class="liquid-glass-subtle rounded-2xl p-8 text-center text-outline">
          <span class="material-symbols-outlined text-[32px] text-primary/40 mb-2">music_off</span>
          <p>Không tìm thấy bản nhạc nào phù hợp trong danh mục này.</p>
        </div>`;
      return;
    }

    // Small list fast path
    if (total <= VIRTUAL_THRESHOLD) {
      const frag = document.createDocumentFragment();
      for (let i = 0; i < total; i++) {
        frag.appendChild(buildSongCardElement(this.items[i]));
      }
      this.container.replaceChildren(frag);
      return;
    }

    // Virtual Scrolling path for >30 items
    const scrollTop = this.container.scrollTop || 0;
    const viewHeight = this.container.clientHeight || 520;
    const startIdx = Math.max(0, Math.floor(scrollTop / VIRTUAL_ROW_HEIGHT) - VIRTUAL_OVERSCAN);
    const visibleCount = Math.ceil(viewHeight / VIRTUAL_ROW_HEIGHT) + VIRTUAL_OVERSCAN * 2;
    const endIdx = Math.min(total, startIdx + visibleCount);

    if (!force && startIdx === this.lastStartIdx && endIdx === this.lastEndIdx) {
      return;
    }
    this.lastStartIdx = startIdx;
    this.lastEndIdx = endIdx;

    const frag = document.createDocumentFragment();
    const topPad = startIdx * VIRTUAL_ROW_HEIGHT;
    const bottomPad = Math.max(0, (total - endIdx) * VIRTUAL_ROW_HEIGHT);

    if (topPad > 0) {
      const topSpacer = document.createElement('div');
      topSpacer.style.height = `${topPad}px`;
      topSpacer.style.flexShrink = '0';
      frag.appendChild(topSpacer);
    }

    for (let i = startIdx; i < endIdx; i++) {
      frag.appendChild(buildSongCardElement(this.items[i]));
    }

    if (bottomPad > 0) {
      const bottomSpacer = document.createElement('div');
      bottomSpacer.style.height = `${bottomPad}px`;
      bottomSpacer.style.flexShrink = '0';
      frag.appendChild(bottomSpacer);
    }

    this.container.replaceChildren(frag);
  }
}

let virtualListPrimary = null;
let virtualListFull = null;

// Single-pass O(N) category counter (replaces 7 separate O(N) filter passes)
function updateCategoryBadges(filteredCount = 0) {
  let cCustom = 0, cGenshin = 0, cAnime = 0, cClassic = 0, cPop = 0, cFav = 0;
  const list = state.songsList;
  const total = list.length;

  for (let i = 0; i < total; i++) {
    const s = list[i];
    const cat = s.category;
    if (cat === 'Custom' || s.is_custom) cCustom++;
    if (cat === 'Genshin Impact') cGenshin++;
    else if (cat === 'Anime & OST') cAnime++;
    else if (cat === 'Classical') cClassic++;
    else if (cat === 'Pop / Meme') cPop++;
    if (s.is_favorite) cFav++;
  }

  if (elements.countAll) elements.countAll.textContent = total;
  if (elements.countCustom) elements.countCustom.textContent = cCustom;
  if (elements.countGenshin) elements.countGenshin.textContent = cGenshin;
  if (elements.countAnime) elements.countAnime.textContent = cAnime;
  if (elements.countClassic) elements.countClassic.textContent = cClassic;
  if (elements.countPop) elements.countPop.textContent = cPop;
  if (elements.countFav) elements.countFav.textContent = cFav;

  if (elements.headingCatCount) {
    elements.headingCatCount.textContent = `${filteredCount} bài`;
  }
}

function renderSongCards() {
  const activeCat = state.activeCategory;
  const query = state.searchQuery;
  const filtered = [];

  for (let i = 0, len = state.songsList.length; i < len; i++) {
    const song = prepareSongIndex(state.songsList[i]);
    if (activeCat === 'Favorites ❤️' && !song.is_favorite) continue;
    if (activeCat !== 'All' && activeCat !== 'Favorites ❤️' && song.category !== activeCat) continue;
    if (query && !song._searchKey.includes(query)) continue;
    filtered.push(song);
  }

  state.filteredSongs = filtered;
  updateCategoryBadges(filtered.length);

  if (!virtualListPrimary && elements.songCardsList) {
    virtualListPrimary = new VirtualSongList(elements.songCardsList);
  }
  if (!virtualListFull && elements.songCardsListFull) {
    virtualListFull = new VirtualSongList(elements.songCardsListFull);
  }

  if (virtualListPrimary) {
    virtualListPrimary.setItems(filtered);
  }

  // Only render the second full-page library container if that view is currently visible
  if (state.currentView === 'library' && virtualListFull) {
    state.libraryViewDirty = false;
    virtualListFull.setItems(filtered);
  } else {
    state.libraryViewDirty = true;
  }
}

// Targeted O(1) update for play/pause icon on the active card without rebuilding the list
function updateActiveCardPlaybackUI() {
  const iconName = state.isPlaying ? 'equalizer' : 'play_arrow';
  document.querySelectorAll('.active-card-play-icon').forEach(el => {
    if (el.textContent !== iconName) el.textContent = iconName;
  });
}

function selectSong(song, autoPlay = false) {
  if (!song) return;
  state.currentSong = song;

  const dur = song.duration_seconds || 120;
  if (elements.lblBarTot) elements.lblBarTot.textContent = formatDurationMMSS(dur);
  if (elements.barProgressSlider) {
    elements.barProgressSlider.max = dur;
    elements.barProgressSlider.value = 0;
  }
  if (elements.barProgressFill) elements.barProgressFill.style.width = '0%';
  if (elements.lblBarCur) elements.lblBarCur.textContent = '00:00';
  if (elements.discordCurrentSongLbl) {
    elements.discordCurrentSongLbl.textContent = `"Đang chơi ${song.title} trên Đàn Lyre"`;
  }

  renderSongCards();
  syncOverlaySongData();

  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.load_song(song.id, autoPlay).then(info => {
      if (info) {
        state.transpose = info.recommended_transpose || 0;
        const tStr = `${state.transpose > 0 ? '+' : ''}${state.transpose} st`;
        if (elements.sliderTranspose) elements.sliderTranspose.value = state.transpose;
        if (elements.valTranspose) elements.valTranspose.textContent = tStr;
        if (elements.badgeTranspose) elements.badgeTranspose.textContent = tStr;
        if (info.speed !== undefined) {
          setSpeed(info.speed, false);
        }
        renderTracksList(info.tracks || []);
      }
    });
  } else if (window.StandaloneWebPlayer && standalonePlayer) {
    const webPref = loadWebSongPref(song.id);
    const info = standalonePlayer.loadSong(song, autoPlay);
    const savedTrans = (webPref && webPref.transpose !== undefined) ? webPref.transpose : ((info && info.recommended_transpose) || 0);
    state.transpose = savedTrans;
    standalonePlayer.setTranspose(savedTrans);
    if (webPref && webPref.speed !== undefined) {
      setSpeed(webPref.speed, true);
    }
    const tStr = `${state.transpose > 0 ? '+' : ''}${state.transpose} st`;
    if (elements.sliderTranspose) elements.sliderTranspose.value = state.transpose;
    if (elements.valTranspose) elements.valTranspose.textContent = tStr;
    if (elements.badgeTranspose) elements.badgeTranspose.textContent = tStr;
  }
}

function toggleFavorite(songId) {
  const song = state.songsList.find(s => s.id === songId);
  if (!song) return;
  song.is_favorite = !song.is_favorite;

  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.toggle_favorite(songId);
  } else {
    let favs = [];
    try { favs = JSON.parse(localStorage.getItem('gs_favorites') || '[]'); } catch (_) {}
    if (song.is_favorite) favs.push(songId);
    else favs = favs.filter(id => id !== songId);
    try { localStorage.setItem('gs_favorites', JSON.stringify(favs)); } catch (_) {}
  }
  renderSongCards();
}

function deleteSong(songId) {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.delete_song(songId).then(res => {
      if (res && res.success) {
        showToast('Đã xóa bài hát thành công!', 'danger');
        refreshLibraryFromBackend();
      }
    });
  } else {
    state.songsList = state.songsList.filter(s => s.id !== songId);
    renderSongCards();
    showToast('Đã xóa bài hát!', 'danger');
  }
}

function setupSearchAndFilters() {
  if (elements.searchInput) {
    const debouncedRender = debounce(() => renderSongCards(), 150);

    elements.searchInput.addEventListener('input', (e) => {
      state.searchQuery = e.target.value.toLowerCase().trim();
      const hasText = e.target.value.length > 0;
      if (elements.btnSearchClear) elements.btnSearchClear.style.display = hasText ? 'block' : 'none';
      if (elements.searchShortcutBadge) elements.searchShortcutBadge.style.display = hasText ? 'none' : 'block';
      debouncedRender();
    });

    elements.searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        elements.searchInput.value = '';
        state.searchQuery = '';
        if (elements.btnSearchClear) elements.btnSearchClear.style.display = 'none';
        if (elements.searchShortcutBadge) elements.searchShortcutBadge.style.display = 'block';
        elements.searchInput.blur();
        renderSongCards();
      }
    });
  }

  if (elements.btnSearchClear) {
    elements.btnSearchClear.addEventListener('click', () => {
      elements.searchInput.value = '';
      state.searchQuery = '';
      elements.btnSearchClear.style.display = 'none';
      if (elements.searchShortcutBadge) elements.searchShortcutBadge.style.display = 'block';
      renderSongCards();
    });
  }

  window.addEventListener('keydown', (e) => {
    if (((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') || e.key === '/') {
      if (document.activeElement !== elements.searchInput) {
        e.preventDefault();
        if (elements.searchInput) {
          elements.searchInput.focus();
          elements.searchInput.select();
        }
      }
    }
  });

  elements.chips.forEach(chip => {
    chip.addEventListener('click', () => {
      elements.chips.forEach(c => {
        c.classList.remove('bg-gradient-to-r', 'from-primary-container', 'to-[#00c4cc]', 'text-[#002b2e]', 'font-bold', 'active');
        c.classList.add('liquid-glass-subtle', 'text-on-surface-variant');
      });
      chip.classList.add('bg-gradient-to-r', 'from-primary-container', 'to-[#00c4cc]', 'text-[#002b2e]', 'font-bold', 'active');
      chip.classList.remove('liquid-glass-subtle', 'text-on-surface-variant');

      state.activeCategory = chip.getAttribute('data-category');
      renderSongCards();
    });
  });

  const onImportClicked = () => {
    if (window.pywebview && window.pywebview.api) {
      window.pywebview.api.import_midi_file().then(res => {
        if (res && res.success) {
          showToast(`Đã import thành công "${res.filename}"!`, 'success');
          refreshLibraryFromBackend(res.song_id || res.filename);
        }
      });
    } else {
      let hiddenInput = document.getElementById('hidden-midi-file-input');
      if (!hiddenInput) {
        hiddenInput = document.createElement('input');
        hiddenInput.type = 'file';
        hiddenInput.id = 'hidden-midi-file-input';
        hiddenInput.accept = '.mid,.midi,.txt,.json,.skysheet';
        hiddenInput.style.display = 'none';
        document.body.appendChild(hiddenInput);
        hiddenInput.addEventListener('change', (e) => {
          if (e.target.files && e.target.files[0]) handleFileImport(e.target.files[0]);
        });
      }
      hiddenInput.click();
    }
  };

  if (elements.btnImportMidi) elements.btnImportMidi.addEventListener('click', onImportClicked);
  if (elements.btnImportMidiView2) elements.btnImportMidiView2.addEventListener('click', onImportClicked);

  // Drag & drop files onto the song list (replaces the old bulky dropzone card)
  const dropZone = document.getElementById('song-list-dropzone');
  if (dropZone) {
    let dragDepth = 0;
    const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
    dropZone.addEventListener('dragenter', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth++;
      dropZone.classList.add('drag-over');
    });
    dropZone.addEventListener('dragover', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
    });
    dropZone.addEventListener('dragleave', () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) dropZone.classList.remove('drag-over');
    });
    dropZone.addEventListener('drop', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth = 0;
      dropZone.classList.remove('drag-over');
      const files = Array.from(e.dataTransfer.files || []).filter(f => /\.(mid|midi|txt|json|skysheet)$/i.test(f.name));
      if (files.length === 0) {
        showToast('Chỉ hỗ trợ tệp .mid / .midi / .txt / .json', 'danger');
        return;
      }
      files.forEach(handleFileImport);
    });
  }

  if (elements.btnOpenFolder) {
    elements.btnOpenFolder.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.open_imported_folder();
      }
    });
  }
}

function handleFileImport(file) {
  if (!file) return;
  if (window.pywebview && window.pywebview.api) {
    const reader = new FileReader();
    reader.onload = function(e) {
      const dataUrl = e.target.result;
      const base64Data = dataUrl.split(',')[1];
      window.pywebview.api.import_midi_base64(file.name, base64Data).then(res => {
        if (res && res.success) {
          showToast(`Đã import thành công "${file.name}"!`, 'success');
          refreshLibraryFromBackend(res.song_id || file.name);
        } else {
          showToast(`Lỗi: ${(res && res.error) || 'Tệp không hợp lệ'}`, 'danger');
        }
      });
    };
    reader.readAsDataURL(file);
    return;
  }

  // Standalone Web / Mobile PWA import via ClientSheetParser
  const isMidi = /\.(mid|midi)$/i.test(file.name);
  const reader = new FileReader();
  reader.onload = async function(e) {
    try {
      if (!window.ClientSheetParser) {
        await initStandaloneWebFallback();
      }
      if (!window.ClientSheetParser) {
        showToast('Không thể khởi tạo bộ giải mã MIDI trên trình duyệt', 'danger');
        return;
      }
      const parsed = isMidi
        ? window.ClientSheetParser.parseMidiBuffer(e.target.result, file.name, state.targetInstrument)
        : window.ClientSheetParser.parseTextSheet(String(e.target.result || ''), file.name);
      prepareSongIndex(parsed);
      const existIdx = state.songsList.findIndex(s => s.id === parsed.id);
      if (existIdx >= 0) state.songsList[existIdx] = parsed;
      else state.songsList.unshift(parsed);
      selectSong(parsed, false);
      showToast(`Đã import "${parsed.title}" (${parsed.note_count} nốt)!`, 'success');
    } catch (err) {
      showToast(`Lỗi đọc tệp: ${err.message || 'Định dạng không hợp lệ'}`, 'danger');
    }
  };
  if (isMidi) reader.readAsArrayBuffer(file);
  else reader.readAsText(file);
}

// Stale-While-Revalidate (SWR): Hydrate immediately from localStorage for 0ms First Contentful Paint
function hydrateLibraryFromSWRCache() {
  try {
    const raw = localStorage.getItem(SWR_LIBRARY_CACHE_KEY);
    if (!raw) return false;
    const cachedSongs = JSON.parse(raw);
    if (Array.isArray(cachedSongs) && cachedSongs.length > 0) {
      state.songsList = cachedSongs.map(prepareSongIndex);
      state.currentSong = state.songsList[0];
      const dur = state.currentSong.duration_seconds || 120;
      if (elements.lblBarTot) elements.lblBarTot.textContent = formatDurationMMSS(dur);
      if (elements.barProgressSlider) {
        elements.barProgressSlider.max = dur;
        elements.barProgressSlider.value = 0;
      }
      renderSongCards();
      syncOverlaySongData();
      return true;
    }
  } catch (_) {}
  return false;
}

function refreshLibraryFromBackend(targetSongId = null) {
  if (!window.pywebview || !window.pywebview.api) return;
  window.pywebview.api.get_library_data().then(data => {
    const incomingSongs = (data.songs || []).map(prepareSongIndex);
    state.songsList = incomingSongs;
    state.isAdmin = data.is_admin || false;

    // Persist lightweight metadata to SWR localStorage cache
    try {
      const compactCache = incomingSongs.map(s => ({
        id: s.id,
        title: s.title,
        artist_or_game: s.artist_or_game,
        category: s.category,
        duration_seconds: s.duration_seconds,
        bpm: s.bpm,
        note_count: s.note_count,
        is_favorite: s.is_favorite,
        is_custom: s.is_custom
      }));
      localStorage.setItem(SWR_LIBRARY_CACHE_KEY, JSON.stringify(compactCache));
    } catch (_) {}

    if (elements.adminStatusBadge) {
      elements.adminStatusBadge.style.display = 'none';
    }
    if (elements.adminStatusActivePill) {
      elements.adminStatusActivePill.style.display = 'none';
    }
    if (elements.btnElevateAdmin) {
      elements.btnElevateAdmin.style.display = 'none';
    }

    if (targetSongId) {
      const match = state.songsList.find(s => s.id === targetSongId || s.title.includes(targetSongId));
      if (match) selectSong(match, false);
    } else if (state.songsList.length > 0 && !state.currentSong) {
      selectSong(state.songsList[0], false);
    } else if (state.currentSong) {
      // Ensure backend also loads the SWR-selected initial song
      const currentMatch = state.songsList.find(s => s.id === state.currentSong.id) || state.songsList[0];
      selectSong(currentMatch, false);
    } else {
      renderSongCards();
    }
  });
}

// ====================================================================
// 8. 21-Key Virtual Lyre Board & Instrument Layouts
// ====================================================================
const INSTRUMENT_LAYOUTS = {
  genshin: {
    title: 'Bàn phím Đàn 21 Phím Chuẩn Diatonic',
    targetLabel: 'Đàn Lyre 21 Phím',
    rows: [
      {
        tag: 'QUÃNG CAO (Nốt cao · C5-B5)',
        octaveNote: 'Hàng 1: [Q] -> [U]',
        glowClass: 'glass-keycap-glowing-cyan',
        colorTag: 'text-primary',
        keys: [
          { key: 'Q', solfège: 'Đố', pitch: 'C5' },
          { key: 'W', solfège: 'Rế', pitch: 'D5' },
          { key: 'E', solfège: 'Mí', pitch: 'E5' },
          { key: 'R', solfège: 'Fá', pitch: 'F5' },
          { key: 'T', solfège: 'Sól', pitch: 'G5' },
          { key: 'Y', solfège: 'Lá', pitch: 'A5' },
          { key: 'U', solfège: 'Sí', pitch: 'B5' }
        ]
      },
      {
        tag: 'QUÃNG TRUNG (Nốt trung · C4-B4)',
        octaveNote: 'Hàng 2: [A] -> [J]',
        glowClass: 'glass-keycap-glowing-secondary',
        colorTag: 'text-secondary',
        keys: [
          { key: 'A', solfège: 'Đo', pitch: 'C4' },
          { key: 'S', solfège: 'Re', pitch: 'D4' },
          { key: 'D', solfège: 'Mi', pitch: 'E4' },
          { key: 'F', solfège: 'Fa', pitch: 'F4' },
          { key: 'G', solfège: 'Sol', pitch: 'G4' },
          { key: 'H', solfège: 'La', pitch: 'A4' },
          { key: 'J', solfège: 'Si', pitch: 'B4' }
        ]
      },
      {
        tag: 'QUÃNG TRẦM (Nốt trầm · C3-B3)',
        octaveNote: 'Hàng 3: [Z] -> [M]',
        glowClass: 'glass-keycap-glowing-amber',
        colorTag: 'text-amber-300',
        keys: [
          { key: 'Z', solfège: 'Đồ', pitch: 'C3' },
          { key: 'X', solfège: 'Rề', pitch: 'D3' },
          { key: 'C', solfège: 'Mì', pitch: 'E3' },
          { key: 'V', solfège: 'Fà', pitch: 'F3' },
          { key: 'B', solfège: 'Sòl', pitch: 'G3' },
          { key: 'N', solfège: 'Là', pitch: 'A3' },
          { key: 'M', solfège: 'Sì', pitch: 'B3' }
        ]
      }
    ]
  },
  sky: {
    title: 'Sky COTL • 15 Phím (Q-T, A-G, Z-B)',
    targetLabel: 'Sky COTL 15 Phím',
    rows: [
      {
        tag: 'HÀNG CAO (Nốt C5-C6)',
        octaveNote: 'Hàng 1: [Q] -> [T]',
        glowClass: 'glass-keycap-glowing-cyan',
        colorTag: 'text-primary',
        keys: [
          { key: 'Q', solfège: 'Do', pitch: 'C5' },
          { key: 'W', solfège: 'Re', pitch: 'D5' },
          { key: 'E', solfège: 'Mi', pitch: 'E5' },
          { key: 'R', solfège: 'Fa', pitch: 'F5' },
          { key: 'T', solfège: 'Sol', pitch: 'G5' }
        ]
      },
      {
        tag: 'HÀNG TRUNG (Nốt F4-B4)',
        octaveNote: 'Hàng 2: [A] -> [G]',
        glowClass: 'glass-keycap-glowing-secondary',
        colorTag: 'text-secondary',
        keys: [
          { key: 'A', solfège: 'La', pitch: 'A4' },
          { key: 'S', solfège: 'Si', pitch: 'B4' },
          { key: 'D', solfège: 'Do', pitch: 'C5' },
          { key: 'F', solfège: 'Re', pitch: 'D5' },
          { key: 'G', solfège: 'Mi', pitch: 'E5' }
        ]
      },
      {
        tag: 'HÀNG TRẦM (Nốt C4-G4)',
        octaveNote: 'Hàng 3: [Z] -> [B]',
        glowClass: 'glass-keycap-glowing-amber',
        colorTag: 'text-amber-300',
        keys: [
          { key: 'Z', solfège: 'Fa', pitch: 'F5' },
          { key: 'X', solfège: 'Sol', pitch: 'G5' },
          { key: 'C', solfège: 'La', pitch: 'A5' },
          { key: 'V', solfège: 'Si', pitch: 'B5' },
          { key: 'B', solfège: 'Do', pitch: 'C6' }
        ]
      }
    ]
  },
  sky_steam: {
    title: 'Sky COTL Steam • 15 Phím (Y-P, H-;, N-/)',
    targetLabel: 'Sky Steam 15 Phím',
    rows: [
      {
        tag: 'HÀNG CAO (Y-P)',
        octaveNote: 'Hàng 1: [Y] -> [P]',
        glowClass: 'glass-keycap-glowing-cyan',
        colorTag: 'text-primary',
        keys: [
          { key: 'Y', solfège: 'Do', pitch: 'C4' },
          { key: 'U', solfège: 'Re', pitch: 'D4' },
          { key: 'I', solfège: 'Mi', pitch: 'E4' },
          { key: 'O', solfège: 'Fa', pitch: 'F4' },
          { key: 'P', solfège: 'Sol', pitch: 'G4' }
        ]
      },
      {
        tag: 'HÀNG TRUNG (H-;)',
        octaveNote: 'Hàng 2: [H] -> [;]',
        glowClass: 'glass-keycap-glowing-secondary',
        colorTag: 'text-secondary',
        keys: [
          { key: 'H', solfège: 'La', pitch: 'A4' },
          { key: 'J', solfège: 'Si', pitch: 'B4' },
          { key: 'K', solfège: 'Do', pitch: 'C5' },
          { key: 'L', solfège: 'Re', pitch: 'D5' },
          { key: ';', solfège: 'Mi', pitch: 'E5' }
        ]
      },
      {
        tag: 'HÀNG TRẦM (N-/)',
        octaveNote: 'Hàng 3: [N] -> [/]',
        glowClass: 'glass-keycap-glowing-amber',
        colorTag: 'text-amber-300',
        keys: [
          { key: 'N', solfège: 'Fa', pitch: 'F5' },
          { key: 'M', solfège: 'Sol', pitch: 'G5' },
          { key: ',', solfège: 'La', pitch: 'A5' },
          { key: '.', solfège: 'Si', pitch: 'B5' },
          { key: '/', solfège: 'Do', pitch: 'C6' }
        ]
      }
    ]
  }
};

const glassKeyMap = new Map();
const hudKeyMap = new Map();
const keyVisualTimers = new Map();
const hudVisualTimers = new Map();
let lyreDelegationBound = false;

function setupGlassKeys(instrument = 'genshin') {
  if (!elements.lyreBoard) return;
  glassKeyMap.clear();
  keyVisualTimers.forEach(t => clearTimeout(t));
  keyVisualTimers.clear();

  const layout = INSTRUMENT_LAYOUTS[instrument] || INSTRUMENT_LAYOUTS['genshin'];
  setTextIfChanged(elements.lyreHeaderTitle, layout.title);
  setTextIfChanged(elements.footerInstrumentTarget, layout.targetLabel);

  const frag = document.createDocumentFragment();

  layout.rows.forEach(row => {
    const rowEl = document.createElement('div');
    rowEl.className = 'flex flex-col gap-1';

    rowEl.innerHTML = `
      <div class="flex items-center justify-between px-1">
        <span class="text-[11px] ${row.colorTag} font-semibold flex items-center gap-1.5">
          <span class="w-1.5 h-1.5 rounded-full bg-current shadow-[0_0_8px_currentColor]"></span>
          ${row.tag}
        </span>
        <span class="text-[10px] text-white/50 font-mono">${row.octaveNote}</span>
      </div>
      <div class="grid grid-cols-${row.keys.length} gap-1.5 row-keys-grid"></div>
    `;

    const keysGrid = rowEl.querySelector('.row-keys-grid');

    row.keys.forEach(kData => {
      const keyBtn = document.createElement('button');
      keyBtn.className = 'glass-keycap group flex flex-col items-center justify-center py-1.5 px-1.5 rounded-xl cursor-pointer';
      keyBtn.setAttribute('data-key', kData.key);
      keyBtn.setAttribute('type', 'button');

      keyBtn.innerHTML = `
        <span class="text-[10.5px] ${row.colorTag} font-bold leading-tight">${kData.solfège}</span>
        <span class="text-[13.5px] text-white font-mono font-bold leading-tight group-hover:text-primary transition-colors">${kData.key}</span>
        <span class="text-[9px] text-white/40 font-mono leading-tight">${kData.pitch}</span>
      `;

      keysGrid.appendChild(keyBtn);
      glassKeyMap.set(kData.key.toUpperCase(), keyBtn);
    });

    frag.appendChild(rowEl);
  });

  elements.lyreBoard.replaceChildren(frag);

  if (!lyreDelegationBound) {
    lyreDelegationBound = true;
    elements.lyreBoard.addEventListener('click', (e) => {
      const btn = e.target.closest('.glass-keycap[data-key]');
      if (!btn) return;
      e.preventDefault();
      const key = btn.getAttribute('data-key');
      synth.init();
      triggerKeyVisual(key);
      synth.playKey(key, 0, state.keyHoldMs);
      if (waterfallEngine) waterfallEngine.spawnNote(key);
      recordLiveNoteIfActive(key);
      if (window.pywebview && window.pywebview.api && !liveRecorder.isRecording) {
        window.pywebview.api.press_key_manually(key);
      }
    });
  }
}

const renderVisualLyre = setupGlassKeys;

function triggerKeyVisual(keyChar) {
  const lookup = String(keyChar || '').toUpperCase();
  const el = glassKeyMap.get(lookup);
  if (el) {
    const prevTimer = keyVisualTimers.get(lookup);
    if (prevTimer) clearTimeout(prevTimer);
    el.classList.add('active-strike');
    keyVisualTimers.set(lookup, setTimeout(() => {
      el.classList.remove('active-strike');
      keyVisualTimers.delete(lookup);
    }, Math.max(120, Math.min(240, (state.keyHoldMs || 26) * 5))));
  }

  const hudEl = hudKeyMap.get(lookup);
  if (hudEl) {
    const activeClass = HIGH_ROW_SET.has(lookup)
      ? 'crystal-keycap-active-cyan'
      : (MID_ROW_SET.has(lookup) ? 'crystal-keycap-active-secondary' : 'crystal-keycap-active-amber');
    const prevHudTimer = hudVisualTimers.get(lookup);
    if (prevHudTimer) clearTimeout(prevHudTimer);
    hudEl.classList.add(activeClass);
    hudVisualTimers.set(lookup, setTimeout(() => {
      hudEl.classList.remove(activeClass);
      hudVisualTimers.delete(lookup);
    }, 160));
  }
}

function applyInstrumentSelection(inst, syncBackend = true, notify = true) {
  if (!inst || !INSTRUMENT_LAYOUTS[inst]) return;
  state.targetInstrument = inst;
  synth.setInstrument(inst);
  renderVisualLyre(inst);
  if (waterfallEngine) waterfallEngine.setInstrument(inst);
  if (overlayWaterfallEngine) overlayWaterfallEngine.setInstrument(inst);
  if (standalonePlayer) standalonePlayer.setInstrument(inst);

  const icons = { 'genshin': '🪕', 'sky': '🕊️', 'sky_steam': '🎮' };
  const titles = { 'genshin': 'Genshin Lyre', 'sky': 'Sky COTL (QWERT)', 'sky_steam': 'Sky COTL (Steam)' };
  const subs = { 'genshin': '21 Phím: Q-U, A-J, Z-M', 'sky': '15 Phím: Q-T, A-G, Z-B', 'sky_steam': '15 Phím: Y-P, H-;, N-/' };

  if (elements.triggerInstIcon) elements.triggerInstIcon.textContent = icons[inst];
  if (elements.triggerInstTitle) elements.triggerInstTitle.textContent = titles[inst];
  if (elements.triggerInstSub) elements.triggerInstSub.textContent = subs[inst];

  if (elements.instrumentDropdownMenu) {
    elements.instrumentDropdownMenu.querySelectorAll('.custom-dropdown-item').forEach(it => {
      const match = it.getAttribute('data-value') === inst;
      it.classList.toggle('active', match);
      it.setAttribute('aria-selected', match ? 'true' : 'false');
    });
    elements.instrumentDropdownMenu.classList.remove('show');
  }

  if (syncBackend && window.pywebview && window.pywebview.api) {
    window.pywebview.api.set_target_instrument(inst).then(res => {
      if (res && res.recommended_transpose !== undefined) {
        state.transpose = res.recommended_transpose;
        const tStr = `${res.recommended_transpose > 0 ? '+' : ''}${res.recommended_transpose} st`;
        if (elements.sliderTranspose) elements.sliderTranspose.value = res.recommended_transpose;
        if (elements.valTranspose) elements.valTranspose.textContent = tStr;
        if (elements.badgeTranspose) elements.badgeTranspose.textContent = tStr;
      }
    });
  }
  if (notify) {
    showToast(`Đã chuyển sang: ${titles[inst]}`, 'success');
  }
}

function setupInstrumentDropdown() {
  if (elements.dropdownTriggerInstrument && elements.instrumentDropdownMenu) {
    elements.dropdownTriggerInstrument.addEventListener('click', (e) => {
      e.stopPropagation();
      elements.instrumentDropdownMenu.classList.toggle('show');
    });

    document.addEventListener('click', (e) => {
      if (!elements.instrumentDropdown.contains(e.target)) {
        elements.instrumentDropdownMenu.classList.remove('show');
      }
    });

    const items = elements.instrumentDropdownMenu.querySelectorAll('.custom-dropdown-item');
    items.forEach(item => {
      item.addEventListener('click', (e) => {
        e.stopPropagation();
        const inst = item.getAttribute('data-value');
        applyInstrumentSelection(inst, true, true);
      });
    });
  }
}

// ====================================================================
// 9. Playback Controls & Transport Dock
// ====================================================================
let standalonePlayer = null;

function playNextSong() {
  const len = state.songsList.length;
  if (!len) return;
  const idx = state.currentSong ? state.songsList.findIndex(s => s.id === state.currentSong.id) : -1;
  if (state.shuffleEnabled && state.currentSong) {
    state.shuffleHistory.push(state.currentSong.id);
    if (state.shuffleHistory.length > 50) state.shuffleHistory.shift();
  }
  let nextIdx;
  if (state.shuffleEnabled && len > 1) {
    const candidates = [];
    for (let i = 0; i < len; i++) {
      if (i !== idx) candidates.push(i);
    }
    nextIdx = candidates[Math.floor(Math.random() * candidates.length)];
  } else {
    nextIdx = (idx + 1) % len;
  }
  selectSong(state.songsList[nextIdx], true);
}

function playPrevSong() {
  const len = state.songsList.length;
  if (!len) return;
  if (state.shuffleEnabled && state.shuffleHistory.length > 0) {
    while (state.shuffleHistory.length > 0) {
      const prevId = state.shuffleHistory.pop();
      const found = state.songsList.find(s => s.id === prevId);
      if (found) {
        selectSong(found, true);
        return;
      }
    }
  }
  const idx = state.currentSong ? state.songsList.findIndex(s => s.id === state.currentSong.id) : 0;
  const prevIdx = (idx - 1 + len) % len;
  selectSong(state.songsList[prevIdx], true);
}

function updateShuffleUI(enabled) {
  state.shuffleEnabled = !!enabled;
  if (!elements.btnShuffle) return;
  elements.btnShuffle.classList.toggle('text-primary-container', state.shuffleEnabled);
  elements.btnShuffle.classList.toggle('border', state.shuffleEnabled);
  elements.btnShuffle.classList.toggle('border-primary-container/50', state.shuffleEnabled);
  elements.btnShuffle.classList.toggle('shadow-[0_0_12px_rgba(0,242,254,0.35)]', state.shuffleEnabled);
  elements.btnShuffle.classList.toggle('text-on-surface-variant', !state.shuffleEnabled);
  elements.btnShuffle.title = state.shuffleEnabled ? 'Xáo bài ngẫu nhiên: ĐANG BẬT' : 'Xáo bài ngẫu nhiên: ĐANG TẮT';
}

function applyPlaybackModeUI(mode) {
  if (!['stop', 'loop', 'next'].includes(mode)) return;
  state.playbackMode = mode;
  if (!elements.btnPlayMode) return;
  const icon = elements.btnPlayMode.querySelector('.material-symbols-outlined');
  const icons = { 'stop': 'repeat', 'loop': 'repeat_one', 'next': 'skip_next' };
  const titles = { 'stop': 'Dừng sau hết bài (Mặc định)', 'loop': 'Lặp lại bài này liên tục', 'next': 'Tự động phát bài tiếp theo' };
  if (icon) icon.textContent = icons[mode];
  elements.btnPlayMode.title = `Chế độ: ${titles[mode]}`;
}

const throttledRpcSetSpeed = throttle((clamped) => {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.set_speed(clamped);
    if (state.isPlaying && window.pywebview.api.refocus_game) {
      window.pywebview.api.refocus_game();
    }
  } else if (standalonePlayer) {
    standalonePlayer.setSpeed(clamped);
  }
}, 60);

const throttledRpcSetTranspose = throttle((val) => {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.set_transpose(val);
  } else if (standalonePlayer) {
    standalonePlayer.setTranspose(val);
  }
}, 60);

function setupPlaybackControls() {
  if (elements.btnBarPlay) {
    elements.btnBarPlay.addEventListener('click', () => {
      synth.init();
      if (state.uipiBlocked && !state.isPlaying) {
        showToast('⚠️ Genshin đang chạy Admin nên Windows chặn phím từ app thường. Bấm vào thông báo đỏ ở trên để mở Admin!', 'warning', 4500);
      }
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.toggle_play_pause();
      } else if (window.StandaloneWebPlayer && standalonePlayer) {
        standalonePlayer.togglePlayPause();
      }
    });
  }

  if (elements.btnShuffle) {
    elements.btnShuffle.addEventListener('click', () => {
      const next = !state.shuffleEnabled;
      updateShuffleUI(next);
      if (!next) state.shuffleHistory.length = 0;
      if (window.pywebview && window.pywebview.api && window.pywebview.api.set_shuffle) {
        window.pywebview.api.set_shuffle(next);
      }
      showToast(next ? '🔀 Đã BẬT phát ngẫu nhiên (Shuffle)' : 'Đã TẮT phát ngẫu nhiên', 'info');
    });
  }

  if (elements.btnBarStop) {
    elements.btnBarStop.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.stop_playback();
      } else if (standalonePlayer) {
        standalonePlayer.stop();
      }
    });
  }

  if (elements.btnBarNext) {
    elements.btnBarNext.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.play_next_song();
      } else {
        playNextSong();
      }
    });
  }

  if (elements.btnBarPrev) {
    elements.btnBarPrev.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.play_prev_song();
      } else {
        playPrevSong();
      }
    });
  }

  if (elements.btnCountdownPlay) {
    let countdownTimer = null;
    elements.btnCountdownPlay.addEventListener('click', () => {
      synth.init();
      let count = 3;
      elements.btnCountdownPlay.textContent = `⏱️ ${count}s...`;
      elements.btnCountdownPlay.classList.add('bg-primary-container', 'text-[#002f33]');

      clearInterval(countdownTimer);
      countdownTimer = setInterval(() => {
        count--;
        if (count > 0) {
          elements.btnCountdownPlay.textContent = `⏱️ ${count}s...`;
        } else {
          clearInterval(countdownTimer);
          elements.btnCountdownPlay.textContent = '⏱️ 3s';
          elements.btnCountdownPlay.classList.remove('bg-primary-container', 'text-[#002f33]');
          if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.toggle_play_pause();
          } else if (standalonePlayer) {
            standalonePlayer.play(0);
          }
        }
      }, 1000);
    });
  }

  if (elements.btnToggleSound) {
    elements.btnToggleSound.addEventListener('click', () => {
      synth.init();
      state.inAppSoundEnabled = !state.inAppSoundEnabled;
      const icon = elements.btnToggleSound.querySelector('.material-symbols-outlined');
      if (icon) icon.textContent = state.inAppSoundEnabled ? 'volume_up' : 'volume_off';
      elements.btnToggleSound.classList.toggle('text-primary', state.inAppSoundEnabled);
      elements.btnToggleSound.classList.toggle('text-outline', !state.inAppSoundEnabled);
      showToast(state.inAppSoundEnabled ? 'Đã bật âm thanh trong app' : 'Đã tắt âm thanh trong app (chỉ gõ vào game)', 'info');
    });
  }

  if (elements.btnPlayMode) {
    elements.btnPlayMode.addEventListener('click', () => {
      let nextMode = 'stop';
      if (state.playbackMode === 'stop') nextMode = 'loop';
      else if (state.playbackMode === 'loop') nextMode = 'next';

      applyPlaybackModeUI(nextMode);
      const titles = { 'stop': 'Dừng sau hết bài (Mặc định)', 'loop': 'Lặp lại bài này liên tục', 'next': 'Tự động phát bài tiếp theo' };

      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.set_playback_mode(nextMode);
      }
      showToast(`Chế độ phát: ${titles[nextMode]}`, 'success');
    });
  }

  const commitSeek = (val) => {
    state.isSeeking = false;
    const target = parseFloat(val) || 0;
    if (window.pywebview && window.pywebview.api) {
      window.pywebview.api.seek(target);
    } else if (standalonePlayer) {
      standalonePlayer.seek(target);
    }
  };

  const seekRelative = (deltaSec) => {
    const curVal = elements.barProgressSlider ? (parseFloat(elements.barProgressSlider.value) || 0) : 0;
    const maxVal = elements.barProgressSlider ? (parseFloat(elements.barProgressSlider.max) || (state.currentSong ? state.currentSong.duration_seconds : 120)) : 120;
    const target = Math.max(0, Math.min(maxVal, curVal + deltaSec));
    updateScrubberUI(target, maxVal);
    commitSeek(target);
  };

  if (elements.barProgressSlider) {
    elements.barProgressSlider.addEventListener('pointerdown', () => {
      state.isSeeking = true;
    });

    elements.barProgressSlider.addEventListener('input', (e) => {
      state.isSeeking = true;
      const val = parseFloat(e.target.value) || 0;
      updateScrubberUI(val);
    });

    elements.barProgressSlider.addEventListener('change', (e) => {
      commitSeek(e.target.value);
    });
  }

  // Window pointerup safeguard so state.isSeeking is never trapped true
  window.addEventListener('pointerup', () => {
    if (state.isSeeking && elements.barProgressSlider) {
      commitSeek(elements.barProgressSlider.value);
    }
  });

  if (elements.btnBarRewind) {
    elements.btnBarRewind.addEventListener('click', (e) => {
      e.stopPropagation();
      seekRelative(-5);
    });
  }

  if (elements.btnBarForward) {
    elements.btnBarForward.addEventListener('click', (e) => {
      e.stopPropagation();
      seekRelative(5);
    });
  }

  // Keyboard arrow seeking (-5s / +5s) + In-app Play/Stop hotkey fallback (if OS hook missed)
  window.addEventListener('keydown', (e) => {
    const activeEl = document.activeElement;
    const tag = activeEl ? (activeEl.tagName || '').toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea' || (activeEl && activeEl.isContentEditable)) return;

    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      seekRelative(-5);
      return;
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      seekRelative(5);
      return;
    }

    const pressed = (e.key || '').toLowerCase();
    const playHk = (state.hotkeyPlay || '1').toLowerCase();
    const stopHk = (state.hotkeyStop || '2').toLowerCase();

    if (pressed === playHk || pressed === 'f8') {
      const beforeTs = state.lastStateChangeTs;
      setTimeout(() => {
        if (state.lastStateChangeTs === beforeTs) {
          synth.init();
          if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.toggle_play_pause();
          } else if (window.StandaloneWebPlayer && standalonePlayer) {
            standalonePlayer.togglePlayPause();
          }
        }
      }, 90);
    } else if (pressed === stopHk || pressed === 'f9') {
      const beforeTs = state.lastStateChangeTs;
      setTimeout(() => {
        if (state.lastStateChangeTs === beforeTs && state.isPlaying) {
          if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.stop_playback();
          } else if (standalonePlayer) {
            standalonePlayer.stop();
          }
        }
      }, 90);
    }
  });

  if (elements.sliderSpeed) {
    elements.sliderSpeed.addEventListener('input', (e) => {
      const spd = parseFloat(e.target.value) || 1.0;
      setSpeed(spd);
    });
  }

  if (elements.sliderTranspose) {
    elements.sliderTranspose.addEventListener('input', (e) => {
      const val = parseInt(e.target.value, 10) || 0;
      setTranspose(val);
    });
  }

  if (elements.btnQuickSpeedDec) {
    elements.btnQuickSpeedDec.addEventListener('click', () => {
      setSpeed(Math.round((state.speed - 0.05) * 100) / 100);
    });
  }
  if (elements.btnQuickSpeedInc) {
    elements.btnQuickSpeedInc.addEventListener('click', () => {
      setSpeed(Math.round((state.speed + 0.05) * 100) / 100);
    });
  }

  document.querySelectorAll('.btn-quick-speed').forEach(btn => {
    btn.addEventListener('click', () => {
      const spd = parseFloat(btn.getAttribute('data-speed')) || 1.0;
      setSpeed(spd);
    });
  });

  if (elements.btnQuickTransDec) {
    elements.btnQuickTransDec.addEventListener('click', () => setTranspose(state.transpose - 1));
  }
  if (elements.btnQuickTransInc) {
    elements.btnQuickTransInc.addEventListener('click', () => setTranspose(state.transpose + 1));
  }
  if (elements.btnQuickTransAuto) {
    elements.btnQuickTransAuto.addEventListener('click', autoTranspose);
  }
  if (elements.btnAutoKey) {
    elements.btnAutoKey.addEventListener('click', autoTranspose);
  }
  const onGenshinOnlyChanged = (e) => {
    setGenshinWindowOnly(!!e.target.checked, true, true);
  };
  if (elements.chkGenshinOnly) {
    elements.chkGenshinOnly.addEventListener('change', onGenshinOnlyChanged);
  }
  const chkGenshinSettingsEl = elements.chkGenshinOnlySettings || document.getElementById('chk-genshin-only-settings');
  if (chkGenshinSettingsEl) {
    elements.chkGenshinOnlySettings = chkGenshinSettingsEl;
    chkGenshinSettingsEl.addEventListener('change', onGenshinOnlyChanged);
  }

  if (elements.btnBarOverlay) {
    elements.btnBarOverlay.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.launch_floating_overlay) {
        window.pywebview.api.launch_floating_overlay();
      }
      showToast('✨ Đã bật thanh điều khiển nổi trên màn hình (F11)', 'info', 2500);
    });
  }
}

let _lastScrubberTimeStr = '';
let _lastScrubberPctStr = '';

function updateScrubberUI(currentSec, totalSec) {
  const tot = totalSec !== undefined ? totalSec : (state.currentSong ? state.currentSong.duration_seconds : 120);
  const curStr = formatDurationMMSS(currentSec);
  const pct = tot > 0 ? (currentSec / tot) * 100 : 0;
  const pctStr = `${pct.toFixed(1)}%`;

  if (curStr !== _lastScrubberTimeStr) {
    _lastScrubberTimeStr = curStr;
    setTextIfChanged(elements.lblBarCur, curStr);
    setTextIfChanged(elements.lblOverlayCur, curStr);
    setTextIfChanged(elements.hudCapsuleStatus, `${state.isPlaying ? 'Đang phát' : 'Đang dừng'} · ${curStr}`);
  }

  if (pctStr !== _lastScrubberPctStr) {
    _lastScrubberPctStr = pctStr;
    if (elements.barProgressFill) elements.barProgressFill.style.width = pctStr;
    setTextIfChanged(elements.barProgressMeasure, `Tiến độ: ${pctStr}`);
    if (elements.overlayProgressFill) elements.overlayProgressFill.style.width = pctStr;
    const activeBars = elements.songCardsList ? elements.songCardsList.getElementsByClassName('card-active-progress') : null;
    if (activeBars) for (let i = 0; i < activeBars.length; i++) activeBars[i].style.width = pctStr;
    if (state.currentView === 'library' && elements.songCardsListFull) {
      const fullBars = elements.songCardsListFull.getElementsByClassName('card-active-progress');
      for (let i = 0; i < fullBars.length; i++) fullBars[i].style.width = pctStr;
    }
  }

  if (elements.barProgressSlider && !state.isSeeking) {
    if (tot > 0) elements.barProgressSlider.max = tot;
    elements.barProgressSlider.value = currentSec;
  }
  if (elements.overlayProgressSlider && !state.isSeeking) {
    elements.overlayProgressSlider.value = currentSec;
  }
}

function setSpeed(spd, syncBackend = true) {
  const parsed = parseFloat(spd);
  if (isNaN(parsed)) return;
  const clamped = Math.max(0.1, Math.min(4.0, Math.round(parsed * 100) / 100));
  state.speed = clamped;
  const str = `${clamped.toFixed(2)}x`;

  if (elements.badgeSpeed) elements.badgeSpeed.textContent = str;
  if (elements.valSpeed) elements.valSpeed.textContent = str;
  if (elements.sliderSpeed) elements.sliderSpeed.value = clamped;
  if (elements.btnOverlaySpeed) elements.btnOverlaySpeed.textContent = str;

  document.querySelectorAll('.btn-quick-speed').forEach(b => {
    const bSpeed = parseFloat(b.getAttribute('data-speed'));
    const isActive = Math.abs(bSpeed - clamped) < 0.02;
    b.classList.toggle('bg-primary-container', isActive);
    b.classList.toggle('text-[#002f33]', isActive);
    b.classList.toggle('font-bold', isActive);
    b.classList.toggle('shadow-[0_0_8px_rgba(0,242,254,0.5)]', isActive);
    b.classList.toggle('active', isActive);
    b.classList.toggle('bg-white/5', !isActive);
    b.classList.toggle('text-outline', !isActive);
  });

  if (syncBackend) {
    saveWebSongPref('speed', clamped);
    throttledRpcSetSpeed(clamped);
  }
}

window.onSpeedChangedFromHotkey = function(newSpeed) {
  setSpeed(newSpeed, false);
  showToast(`⚡ Tốc độ: ${newSpeed.toFixed(2)}x (Phím [ / ])`, 'info', 1400);
};

window.onSpeedChangedFromOverlay = function(newSpeed) {
  setSpeed(newSpeed, false);
};

function setTranspose(val) {
  state.transpose = val;
  const str = `${val > 0 ? '+' : ''}${val} st`;
  if (elements.badgeTranspose) elements.badgeTranspose.textContent = str;
  if (elements.valTranspose) elements.valTranspose.textContent = str;
  if (elements.sliderTranspose) elements.sliderTranspose.value = val;
  if (elements.overlayValTrans) elements.overlayValTrans.textContent = str;
  saveWebSongPref('transpose', val);
  throttledRpcSetTranspose(val);
}

function autoTranspose() {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.auto_transpose().then(val => {
      setTranspose(val);
      showToast(`Tự động tối ưu tông: ${val > 0 ? '+' : ''}${val} st`, 'success');
    });
  } else if (standalonePlayer) {
    const val = standalonePlayer.autoTranspose();
    setTranspose(val);
    showToast(`Tự động tối ưu tông: ${val > 0 ? '+' : ''}${val} st`, 'success');
  }
}

// ====================================================================
// 10. Process Monitoring & Windows API
// ====================================================================
let _lastProcessSig = '';

function checkGameProcessStatus(force = false) {
  if (!force && document.hidden) return;
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_game_status) return;

  window.pywebview.api.get_game_status().then(info => {
    if (!info) return;
    state.uipiBlocked = !!info.uipi_blocked;
    if (info.is_admin !== undefined) state.isAdmin = !!info.is_admin;

    const sig = `${info.connected}:${info.pid}:${info.process_name}:${info.uipi_blocked}`;
    if (!force && sig === _lastProcessSig) return;
    _lastProcessSig = sig;

    if (info.connected) {
      if (info.uipi_blocked) {
        if (elements.headerStatusDot) {
          elements.headerStatusDot.className = 'w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse shadow-[0_0_8px_#fb7185] shrink-0';
        }
        if (elements.headerStatusText) {
          elements.headerStatusText.textContent = `⚠️ ${info.process_name} chạy Admin — Bấm để bật quyền Admin`;
          elements.headerStatusText.className = 'text-[11px] font-semibold text-rose-300 whitespace-nowrap underline cursor-pointer';
        }
        if (elements.headerGameStatus) {
          elements.headerGameStatus.style.cursor = 'pointer';
          elements.headerGameStatus.title = 'Genshin chạy Admin nên Windows chặn phím từ app thường. Bấm để khởi động lại app với quyền Admin!';
        }
        if (elements.gameProcessText) {
          elements.gameProcessText.innerHTML = `${info.process_name} <span class="text-rose-400 font-semibold">[Cần Admin để gõ phím]</span>`;
        }
        if (elements.gameProcessStatusDot) {
          elements.gameProcessStatusDot.className = 'relative w-2 h-2 rounded-full bg-rose-400 shadow-[0_0_6px_#fb7185]';
        }
      } else {
        if (elements.headerStatusDot) {
          elements.headerStatusDot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse shadow-[0_0_8px_#34d399] shrink-0';
        }
        if (elements.headerStatusText) {
          elements.headerStatusText.textContent = `● Đã kết nối: ${info.process_name} [PID: ${info.pid}]`;
          elements.headerStatusText.className = 'text-[11px] font-medium text-emerald-300 whitespace-nowrap';
        }
        if (elements.headerGameStatus) {
          elements.headerGameStatus.style.cursor = 'default';
          elements.headerGameStatus.title = '';
        }
        if (elements.hudStatusDot) {
          elements.hudStatusDot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse shadow-[0_0_8px_#34d399]';
        }
        if (elements.hudGameStatusText) {
          elements.hudGameStatusText.textContent = `● ${info.process_name} (Đang liên kết trực tiếp)`;
        }
        if (elements.gameProcessText) {
          elements.gameProcessText.innerHTML = `${info.process_name} <span class="text-white/40 font-normal">[PID: ${info.pid}]</span>`;
        }
        if (elements.gameProcessStatusDot) {
          elements.gameProcessStatusDot.className = 'relative w-2 h-2 rounded-full bg-emerald-400 shadow-[0_0_6px_#34d399]';
        }
      }
    } else {
      if (elements.headerStatusDot) {
        elements.headerStatusDot.className = 'w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0';
      }
      if (elements.headerStatusText) {
        elements.headerStatusText.textContent = `○ Đang chờ Game (Mở Genshin / Sky)...`;
        elements.headerStatusText.className = 'text-[11px] font-medium text-amber-300 whitespace-nowrap';
      }
      if (elements.headerGameStatus) {
        elements.headerGameStatus.style.cursor = 'default';
        elements.headerGameStatus.title = '';
      }
      if (elements.hudStatusDot) {
        elements.hudStatusDot.className = 'w-1.5 h-1.5 rounded-full bg-amber-400';
      }
      if (elements.hudGameStatusText) {
        elements.hudGameStatusText.textContent = `○ Đang chờ Game (Mở Genshin / Sky)...`;
      }
      if (elements.gameProcessText) {
        elements.gameProcessText.innerHTML = `Chưa mở game <span class="text-white/40 font-normal">[Nhấn 🔄 để quét]</span>`;
      }
      if (elements.gameProcessStatusDot) {
        elements.gameProcessStatusDot.className = 'relative w-2 h-2 rounded-full bg-amber-400 shadow-[0_0_6px_#fbbf24]';
      }
    }
  }).catch(() => {});
}

let _maximizeToggleInFlight = false;

function updateMaximizeButtonUI(isMax) {
  const maximized = Boolean(isMax);
  state.isMaximized = maximized;
  if (document.body) {
    document.body.classList.toggle('window-maximized', maximized);
  }

  const btnMax = elements.btnWinMax || document.getElementById('btn-win-max');
  const iconMax = elements.iconWinMax
    || document.getElementById('icon-win-max')
    || (btnMax ? btnMax.querySelector('.material-symbols-outlined') : null);

  if (iconMax && !elements.iconWinMax) {
    elements.iconWinMax = iconMax;
  }

  const nextIcon = maximized ? 'filter_none' : 'crop_square';
  const nextTitle = maximized
    ? 'Thu nhỏ về cửa sổ (Restore)'
    : 'Phóng to toàn màn hình (Maximize)';

  setTextIfChanged(iconMax, nextIcon);
  if (btnMax) {
    btnMax.title = nextTitle;
    btnMax.setAttribute('aria-label', nextTitle);
  }

  requestAnimationFrame(() => {
    if (waterfallEngine) waterfallEngine.updateDimensions(true);
    if (overlayWaterfallEngine) overlayWaterfallEngine.updateDimensions(true);
    if (virtualListPrimary) virtualListPrimary.renderViewport(false);
    if (state.currentView === 'library' && virtualListFull) {
      virtualListFull.renderViewport(false);
    }
  });
}

async function toggleWindowMaximize() {
  if (_maximizeToggleInFlight) return;
  _maximizeToggleInFlight = true;
  try {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.toggle_maximize_window) {
      const isMax = await window.pywebview.api.toggle_maximize_window();
      updateMaximizeButtonUI(Boolean(isMax));
      return;
    }

    // Pure Web / PWA fallback: toggle Fullscreen API safely
    if (document.fullscreenElement) {
      if (typeof document.exitFullscreen === 'function') {
        await document.exitFullscreen();
      }
      updateMaximizeButtonUI(false);
    } else if (document.documentElement && typeof document.documentElement.requestFullscreen === 'function') {
      await document.documentElement.requestFullscreen();
      updateMaximizeButtonUI(true);
    }
  } catch (_) {
    // Safely ignore Fullscreen API rejections in restricted browser contexts
  } finally {
    _maximizeToggleInFlight = false;
  }
}

async function syncWindowMaximizedState() {
  try {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.get_window_maximized) {
      const isMax = await window.pywebview.api.get_window_maximized();
      updateMaximizeButtonUI(Boolean(isMax));
      return;
    }
  } catch (_) {}

  const heuristicMax = Boolean(
    document.fullscreenElement || (
      typeof screen !== 'undefined' &&
      screen.availWidth > 0 &&
      screen.availHeight > 0 &&
      window.outerWidth >= screen.availWidth - 8 &&
      window.outerHeight >= screen.availHeight - 8
    )
  );
  updateMaximizeButtonUI(heuristicMax);
}

function setupTitlebarControls() {
  const titlebarEl = document.getElementById('studio-titlebar')
    || document.querySelector('header.pywebview-drag-region');
  if (titlebarEl) {
    elements.studioTitlebar = titlebarEl;

    // Prevent interactive controls or 2nd click of a double-click from starting a pywebview window drag
    titlebarEl.addEventListener('mousedown', (e) => {
      if (e.target && typeof e.target.closest === 'function' && e.target.closest('button, a, input, select, [role="button"]')) {
        e.stopPropagation();
        return;
      }
      if (e.detail >= 2) {
        e.stopPropagation();
      }
    });

    // Double-click anywhere on top titlebar (glass bar, brand logo/title, status pill) except buttons -> Maximize / Restore
    titlebarEl.addEventListener('dblclick', (e) => {
      if (e.target && typeof e.target.closest === 'function' && e.target.closest('button, a, input, select, [role="button"]')) return;
      e.preventDefault();
      toggleWindowMaximize();
    });
  }

  // Prevent mousedown on window & header control buttons from bubbling into pywebview's document.body drag handler
  [
    elements.btnWinMin,
    elements.btnWinMax,
    elements.btnWinClose,
    elements.btnWinPin,
    elements.btnModeOverlay,
    elements.btnModeStudio
  ].forEach(btn => {
    if (!btn) return;
    btn.addEventListener('mousedown', (e) => {
      e.stopPropagation();
    });
    btn.addEventListener('dblclick', (e) => {
      e.stopPropagation();
    });
  });

  if (elements.btnWinMin) {
    elements.btnWinMin.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) window.pywebview.api.minimize_window();
    });
  }
  if (elements.btnWinMax) {
    elements.btnWinMax.addEventListener('click', () => {
      toggleWindowMaximize();
    });
  }
  if (elements.btnWinClose) {
    elements.btnWinClose.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) window.pywebview.api.close_window();
    });
  }
  if (elements.btnWinPin) {
    elements.btnWinPin.addEventListener('click', async () => {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.toggle_pin_window) {
        const res = await window.pywebview.api.toggle_pin_window();
        state.isPinned = res.on_top;
        elements.btnWinPin.classList.toggle('text-white', state.isPinned);
        elements.btnWinPin.classList.toggle('bg-primary-container/20', state.isPinned);
        showToast(state.isPinned ? '📌 Đã ghim cửa sổ luôn trên cùng' : 'Đã bỏ ghim cửa sổ', 'info');
      }
    });
  }
  if (elements.btnRescanProcess) {
    elements.btnRescanProcess.addEventListener('click', () => {
      checkGameProcessStatus(true);
      showToast('Đang quét lại tiến trình game...', 'info');
    });
  }

  // Sync maximize icon & Waterfall canvas dimensions on Win+Up / Aero Snap / browser fullscreen resize
  const debouncedSyncMaxState = debounce(() => {
    syncWindowMaximizedState();
  }, 120);

  window.addEventListener('resize', debouncedSyncMaxState, { passive: true });
  document.addEventListener('fullscreenchange', () => {
    syncWindowMaximizedState();
  });
  updateMaximizeButtonUI(false);
}

// ====================================================================
// 11. Backend Event Callbacks (Dispatched from Python)
// ====================================================================
let _lastProgressPingTime = Date.now();

window.onPlaybackProgress = function(currentSec, totalSec, chordKeys) {
  _lastProgressPingTime = Date.now();
  if (!state.isSeeking) {
    updateScrubberUI(currentSec, totalSec);
  }

  if (chordKeys && chordKeys.length > 0) {
    setTextIfChanged(elements.telemetryPolyphony, `${chordKeys.length} / 8`);

    const isHumanize = state.humanizeEnabled;
    const strumStepSec = (isHumanize && chordKeys.length > 1 && state.humanizeStrumMs > 0)
      ? (state.humanizeStrumMs / 1000.0)
      : 0;
    const holdMs = state.keyHoldMs || 26;

    for (let i = 0, len = chordKeys.length; i < len; i++) {
      const k = chordKeys[i];
      const delaySec = i * strumStepSec;

      if (delaySec > 0) {
        setTimeout(() => {
          triggerKeyVisual(k);
          if (waterfallEngine) waterfallEngine.spawnNote(k);
          if (overlayWaterfallEngine) overlayWaterfallEngine.spawnNote(k);
        }, Math.round(delaySec * 1000));
      } else {
        triggerKeyVisual(k);
        if (waterfallEngine) waterfallEngine.spawnNote(k);
        if (overlayWaterfallEngine) overlayWaterfallEngine.spawnNote(k);
      }

      if (state.inAppSoundEnabled) {
        synth.playKey(k, delaySec, holdMs);
      }
    }
  }
};

window.onStateChange = function(newState) {
  state.lastStateChangeTs = Date.now();
  if (newState === 'PLAYING') {
    state.isPlaying = true;
    setTextIfChanged(elements.iconBarPlay, 'pause');
    setTextIfChanged(elements.iconOverlayPlay, 'pause');
    setTextIfChanged(elements.hudCapsulePlayIcon, 'pause');
    if (elements.overlayPlayStatus) {
      elements.overlayPlayStatus.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-primary-container animate-pulse shadow-[0_0_6px_#00f2fe]"></span> Đang phát';
    }
    if (waterfallEngine) waterfallEngine.wakeLoop();
    if (overlayWaterfallEngine) overlayWaterfallEngine.wakeLoop();
  } else {
    state.isPlaying = false;
    setTextIfChanged(elements.iconBarPlay, 'play_arrow');
    setTextIfChanged(elements.iconOverlayPlay, 'play_arrow');
    setTextIfChanged(elements.hudCapsulePlayIcon, 'play_arrow');
    if (elements.overlayPlayStatus) {
      elements.overlayPlayStatus.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-amber-400"></span> Đang dừng';
    }
    if (newState === 'STOPPED') {
      setTextIfChanged(elements.telemetryPolyphony, '0 / 8');
      if (waterfallEngine) waterfallEngine.clearAndSleep();
      if (overlayWaterfallEngine) overlayWaterfallEngine.clearAndSleep();
    }
  }
  if (_lastScrubberTimeStr) {
    setTextIfChanged(elements.hudCapsuleStatus, `${state.isPlaying ? 'Đang phát' : 'Đang dừng'} · ${_lastScrubberTimeStr}`);
  }
  // Targeted O(1) DOM update instead of rebuilding the entire song card list
  updateActiveCardPlaybackUI();
};

window.onPlaybackFinished = function() {
  if (state.isWebMode && standalonePlayer) {
    if (state.playbackMode === 'loop') {
      standalonePlayer.play(0);
      return;
    }
    if (state.playbackMode === 'next' || state.shuffleEnabled) {
      playNextSong();
      return;
    }
  }
  state.isPlaying = false;
  setTextIfChanged(elements.iconBarPlay, 'play_arrow');
  setTextIfChanged(elements.iconOverlayPlay, 'play_arrow');
  setTextIfChanged(elements.hudCapsulePlayIcon, 'play_arrow');
  setTextIfChanged(elements.telemetryPolyphony, '0 / 8');
  if (elements.overlayPlayStatus) {
    elements.overlayPlayStatus.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-amber-400"></span> Đang dừng';
  }
  if (waterfallEngine) waterfallEngine.clearAndSleep();
  if (overlayWaterfallEngine) overlayWaterfallEngine.clearAndSleep();
  updateScrubberUI(0);
  updateActiveCardPlaybackUI();
  showToast('Đã phát xong bản nhạc 🎵', 'success');
};

// Polling fallback to guarantee the progress bar never freezes during active playback
setInterval(() => {
  if (state.isPlaying && (Date.now() - _lastProgressPingTime > 400) && window.pywebview && window.pywebview.api && window.pywebview.api.get_playback_state) {
    window.pywebview.api.get_playback_state().then(st => {
      if (st && st.is_playing) {
        if (!state.isSeeking) {
          updateScrubberUI(st.current_time, st.total_duration || st.duration);
        }
      }
    }).catch(() => {});
  }
}, 300);

window.onSongLoadedFromPython = function(songData) {
  state.currentSong = prepareSongIndex(songData);
  if (songData.recommended_transpose !== undefined) {
    state.transpose = songData.recommended_transpose;
    const tStr = `${state.transpose > 0 ? '+' : ''}${state.transpose} st`;
    if (elements.sliderTranspose) elements.sliderTranspose.value = state.transpose;
    if (elements.valTranspose) elements.valTranspose.textContent = tStr;
    if (elements.badgeTranspose) elements.badgeTranspose.textContent = tStr;
  }
  if (songData.speed !== undefined) {
    setSpeed(songData.speed, false);
  }
  if (Array.isArray(songData.tracks)) {
    renderTracksList(songData.tracks);
  }
  renderSongCards();
  syncOverlaySongData();
};

window.onHumanizeChangedFromOverlay = function(cfg) {
  if (!cfg) return;
  hydrateEngineSettingsState(cfg, false);
  showToast(cfg.enabled ? '🎭 Overlay: Đã BẬT Mô Phỏng Tay Thật (Chuẩn nốt 100%)' : 'Overlay: Đã TẮT Mô Phỏng Tay Thật', 'info', 2000);
};

window.onSafetyTriggered = function(reason) {
  if (reason === 'esc') {
    showToast('🛡️ Đã tự dừng nhạc ngay khi nhấn ESC thoát đàn', 'warning', 3200);
  } else {
    showToast('⏸️ Đã tự tạm dừng nhạc khi rời cửa sổ Game (Alt+Tab)', 'info', 3000);
  }
};

// ====================================================================
// 11b. Web Per-Song Prefs, Paste Text Sheet Modal & Live Recorder
// ====================================================================
const WEB_SONG_PREFS_KEY = 'gs_web_song_prefs_v1';

function loadWebSongPref(songId) {
  if (!songId) return null;
  try {
    const map = JSON.parse(localStorage.getItem(WEB_SONG_PREFS_KEY) || '{}');
    return map[songId] || null;
  } catch (_) {
    return null;
  }
}

function saveWebSongPref(field, value) {
  if (!state.isWebMode || !state.currentSong || !state.currentSong.id) return;
  try {
    const map = JSON.parse(localStorage.getItem(WEB_SONG_PREFS_KEY) || '{}');
    const cur = map[state.currentSong.id] || {};
    cur[field] = value;
    map[state.currentSong.id] = cur;
    localStorage.setItem(WEB_SONG_PREFS_KEY, JSON.stringify(map));
  } catch (_) {}
}

function openPasteSheetModal({ heading = 'Dán Sheet Nhạc Chữ / JSON', defaultTitle = '', defaultBpm = 120, defaultContent = '' } = {}) {
  if (!elements.pasteSheetModal) return;
  if (elements.pasteModalHeading) elements.pasteModalHeading.textContent = heading;
  if (elements.inputPasteTitle) elements.inputPasteTitle.value = defaultTitle;
  if (elements.inputPasteBpm) elements.inputPasteBpm.value = defaultBpm;
  if (elements.inputPasteContent) elements.inputPasteContent.value = defaultContent;
  elements.pasteSheetModal.classList.add('active');
  elements.pasteSheetModal.setAttribute('aria-hidden', 'false');
  setTimeout(() => {
    if (defaultContent && elements.inputPasteTitle) {
      elements.inputPasteTitle.focus();
      elements.inputPasteTitle.select();
    } else if (elements.inputPasteContent) {
      elements.inputPasteContent.focus();
    }
  }, 50);
}

function closePasteSheetModal() {
  if (!elements.pasteSheetModal) return;
  elements.pasteSheetModal.classList.remove('active');
  elements.pasteSheetModal.setAttribute('aria-hidden', 'true');
}

function autoDetectMetadataFromSheetText(raw) {
  const txt = (raw || '').trim();
  if (!txt) return;
  if (txt.startsWith('{') || txt.startsWith('[')) {
    try {
      const parsed = JSON.parse(txt);
      const obj = Array.isArray(parsed) ? parsed[0] : parsed;
      if (obj) {
        if (obj.name && elements.inputPasteTitle && !elements.inputPasteTitle.value.trim()) {
          elements.inputPasteTitle.value = String(obj.name).trim();
        }
        if (obj.bpm && elements.inputPasteBpm) {
          const b = Math.round(parseFloat(obj.bpm));
          if (b >= 20 && b <= 600) elements.inputPasteBpm.value = b;
        }
      }
      return;
    } catch (_) {}
  }
  const titleMatch = txt.match(/^(?:title|name|tên bài)\s*[:=]\s*(.+)$/im);
  if (titleMatch && elements.inputPasteTitle && !elements.inputPasteTitle.value.trim()) {
    elements.inputPasteTitle.value = titleMatch[1].trim();
  }
  const bpmMatch = txt.match(/(?:bpm|tempo|nhịp|tốc độ)\s*[:=]\s*(\d+(?:\.\d+)?)/i);
  if (bpmMatch && elements.inputPasteBpm) {
    const b = Math.round(parseFloat(bpmMatch[1]));
    if (b >= 20 && b <= 600) elements.inputPasteBpm.value = b;
  }
}

function setupPasteSheetModal() {
  const triggerOpen = () => openPasteSheetModal();
  if (elements.btnPasteSheet) elements.btnPasteSheet.addEventListener('click', triggerOpen);
  if (elements.btnPasteSheetView2) elements.btnPasteSheetView2.addEventListener('click', triggerOpen);
  if (elements.btnPasteModalClose) elements.btnPasteModalClose.addEventListener('click', closePasteSheetModal);
  if (elements.btnPasteModalCancel) elements.btnPasteModalCancel.addEventListener('click', closePasteSheetModal);

  if (elements.inputPasteContent) {
    elements.inputPasteContent.addEventListener('input', (e) => {
      autoDetectMetadataFromSheetText(e.target.value);
    });
  }

  if (elements.btnPasteClipboard) {
    elements.btnPasteClipboard.addEventListener('click', async () => {
      try {
        const clip = await navigator.clipboard.readText();
        if (clip && elements.inputPasteContent) {
          elements.inputPasteContent.value = clip;
          autoDetectMetadataFromSheetText(clip);
          showToast('📋 Đã dán nội dung từ Clipboard', 'info', 1800);
        } else {
          showToast('Clipboard hiện đang trống', 'warning', 2000);
        }
      } catch (_) {
        showToast('Hãy nhấn Ctrl+V trực tiếp vào ô nội dung', 'info', 2200);
        if (elements.inputPasteContent) elements.inputPasteContent.focus();
      }
    });
  }

  if (elements.btnPasteModalSave) {
    elements.btnPasteModalSave.addEventListener('click', async () => {
      const content = elements.inputPasteContent ? elements.inputPasteContent.value.trim() : '';
      if (!content) {
        showToast('Vui lòng nhập hoặc dán nội dung Sheet nhạc!', 'warning');
        if (elements.inputPasteContent) elements.inputPasteContent.focus();
        return;
      }
      let title = elements.inputPasteTitle ? elements.inputPasteTitle.value.trim() : '';
      if (!title) {
        const now = new Date();
        const hh = String(now.getHours()).padStart(2, '0');
        const mm = String(now.getMinutes()).padStart(2, '0');
        title = `Sheet Nhạc ${hh}-${mm}`;
      }
      const bpm = elements.inputPasteBpm ? (parseFloat(elements.inputPasteBpm.value) || 120) : 120;

      if (window.pywebview && window.pywebview.api && window.pywebview.api.save_text_sheet) {
        const res = await window.pywebview.api.save_text_sheet(title, content, bpm);
        if (res && res.success) {
          closePasteSheetModal();
          showToast(`✨ Đã lưu "${title}" (${res.note_count} nốt) vào thư viện!`, 'success');
          refreshLibraryFromBackend(res.song_id);
        } else {
          showToast(`Lỗi: ${(res && res.error) || 'Không nhận diện được nốt nhạc'}`, 'danger');
        }
      } else {
        if (!window.ClientSheetParser) {
          await initStandaloneWebFallback();
        }
        if (window.ClientSheetParser) {
          const textWithBpm = (!content.startsWith('{') && !content.startsWith('[') && !/bpm\s*:/i.test(content))
            ? `BPM: ${Math.round(bpm)}\n${content}`
            : content;
          const parsed = window.ClientSheetParser.parseTextSheet(textWithBpm, title);
          if (!parsed.note_count) {
            showToast('Không tìm thấy nốt nhạc hợp lệ trong nội dung đã dán', 'danger');
            return;
          }
          prepareSongIndex(parsed);
          const existIdx = state.songsList.findIndex(s => s.id === parsed.id);
          if (existIdx >= 0) state.songsList[existIdx] = parsed;
          else state.songsList.unshift(parsed);
          closePasteSheetModal();
          selectSong(parsed, false);
          showToast(`✨ Đã lưu "${parsed.title}" (${parsed.note_count} nốt)!`, 'success');
        }
      }
    });
  }
}

const liveRecorder = {
  isRecording: false,
  firstNotePerfMs: 0,
  events: []
};

function recordLiveNoteIfActive(keyChar) {
  if (!liveRecorder.isRecording || !keyChar) return;
  const now = performance.now();
  if (liveRecorder.events.length === 0) {
    liveRecorder.firstNotePerfMs = now;
  }
  const relMs = Math.max(0, Math.round(now - liveRecorder.firstNotePerfMs));
  liveRecorder.events.push({ time: relMs, key: String(keyChar).toUpperCase() });
  if (elements.txtLiveRecord) {
    elements.txtLiveRecord.textContent = `Lưu (${liveRecorder.events.length} nốt)`;
  }
}

function setupLiveRecorder() {
  if (!elements.btnLiveRecord) return;

  elements.btnLiveRecord.addEventListener('click', () => {
    synth.init();
    if (!liveRecorder.isRecording) {
      liveRecorder.isRecording = true;
      liveRecorder.events = [];
      liveRecorder.firstNotePerfMs = 0;
      elements.btnLiveRecord.classList.add('recording');
      if (elements.iconLiveRecord) elements.iconLiveRecord.textContent = 'stop_circle';
      if (elements.txtLiveRecord) elements.txtLiveRecord.textContent = 'Đang thu (0 nốt)';
      showToast('⏺ Đang thu âm! Hãy gõ phím đàn trên bàn phím PC hoặc bấm trên màn hình', 'info', 3000);
    } else {
      liveRecorder.isRecording = false;
      elements.btnLiveRecord.classList.remove('recording');
      if (elements.iconLiveRecord) elements.iconLiveRecord.textContent = 'fiber_manual_record';
      if (elements.txtLiveRecord) elements.txtLiveRecord.textContent = 'Thu âm';

      if (liveRecorder.events.length === 0) {
        showToast('Đã dừng thu âm (chưa có nốt nào được gõ)', 'info', 2000);
        return;
      }

      const now = new Date();
      const hh = String(now.getHours()).padStart(2, '0');
      const mm = String(now.getMinutes()).padStart(2, '0');
      const defTitle = `Bản thu Live ${hh}-${mm}`;
      const sheetObj = {
        name: defTitle,
        type: state.targetInstrument,
        bpm: 120,
        songNotes: liveRecorder.events
      };
      openPasteSheetModal({
        heading: `Lưu Bản Thu Âm (${liveRecorder.events.length} nốt)`,
        defaultTitle: defTitle,
        defaultBpm: 120,
        defaultContent: JSON.stringify(sheetObj, null, 2)
      });
    }
  });

  // Physical PC keyboard playing & recording on the active virtual lyre
  window.addEventListener('keydown', (e) => {
    if (!liveRecorder.isRecording || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
    const activeEl = document.activeElement;
    const tag = activeEl ? (activeEl.tagName || '').toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea' || (activeEl && activeEl.isContentEditable)) return;

    const k = String(e.key || '').toUpperCase();
    if (glassKeyMap.has(k)) {
      e.preventDefault();
      synth.init();
      triggerKeyVisual(k);
      synth.playKey(k, 0, state.keyHoldMs);
      if (waterfallEngine) waterfallEngine.spawnNote(k);
      recordLiveNoteIfActive(k);
    }
  });
}

function setupSafetyGuards() {
  if (elements.chkAutoStopEsc) {
    elements.chkAutoStopEsc.addEventListener('change', (e) => {
      setAutoStopEsc(!!e.target.checked, true, true);
    });
  }

  if (elements.chkAutoPauseBlur) {
    elements.chkAutoPauseBlur.addEventListener('change', (e) => {
      setAutoPauseBlur(!!e.target.checked, true, true);
    });
  }
}

// ====================================================================
// 12. Hotkey Mapper & Settings Setup
// ====================================================================
function loadHotkeysFromBackend() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_hotkeys) return;
  const inputPlay = document.getElementById('hotkey-key-play');
  const inputStop = document.getElementById('hotkey-key-stop');
  const inputPause = document.getElementById('hotkey-key-pause');
  const inputSpeedDown = document.getElementById('hotkey-key-speed-down');
  const inputSpeedUp = document.getElementById('hotkey-key-speed-up');

  window.pywebview.api.get_hotkeys().then(hk => {
    if (!hk) return;
    if (hk.play) state.hotkeyPlay = hk.play;
    if (hk.stop) state.hotkeyStop = hk.stop;
    if (hk.pause) state.hotkeyPause = hk.pause;
    if (inputPlay && hk.play) inputPlay.value = hk.play;
    if (inputStop && hk.stop) inputStop.value = hk.stop;
    if (inputPause && hk.pause) inputPause.value = hk.pause;
    if (inputSpeedDown && hk.speed_down) inputSpeedDown.value = hk.speed_down;
    if (inputSpeedUp && hk.speed_up) inputSpeedUp.value = hk.speed_up;
  });
}

function setupHotkeySettings() {
  const inputPlay = document.getElementById('hotkey-key-play');
  const inputStop = document.getElementById('hotkey-key-stop');
  const inputPause = document.getElementById('hotkey-key-pause');
  const inputSpeedDown = document.getElementById('hotkey-key-speed-down');
  const inputSpeedUp = document.getElementById('hotkey-key-speed-up');
  const btnSave = document.getElementById('btn-save-hotkeys');
  const statusMsg = document.getElementById('hotkey-status-msg');

  let activeTarget = null;
  document.querySelectorAll('.btn-change-key').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const targetId = btn.getAttribute('data-target');
      activeTarget = document.getElementById(targetId);
      if (activeTarget) {
        activeTarget.classList.add('recording');
        btn.textContent = 'Gõ phím...';
      }
    });
  });

  window.addEventListener('keydown', (e) => {
    if (!activeTarget) return;
    e.preventDefault();
    e.stopPropagation();

    if (e.key === 'Escape') {
      activeTarget.classList.remove('recording');
      activeTarget = null;
      return;
    }

    let keyName = e.key.toLowerCase();
    if (e.code && e.code.startsWith('Numpad')) keyName = `num ${e.code.replace('Numpad', '').toLowerCase()}`;
    if (e.key.startsWith('F') && !isNaN(e.key.slice(1))) keyName = e.key.toLowerCase();

    activeTarget.value = keyName;
    activeTarget.classList.remove('recording');
    activeTarget = null;
    document.querySelectorAll('.btn-change-key').forEach(b => b.textContent = 'Đổi phím');
  }, true);

  if (btnSave) {
    btnSave.addEventListener('click', () => {
      const playK = inputPlay ? inputPlay.value : '1';
      const stopK = inputStop ? inputStop.value : '2';
      const pauseK = inputPause ? inputPause.value : '3';
      const spdDownK = inputSpeedDown ? inputSpeedDown.value : '[';
      const spdUpK = inputSpeedUp ? inputSpeedUp.value : ']';
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.save_hotkeys(playK, stopK, pauseK, spdDownK, spdUpK).then(res => {
          if (res && res.success) {
            state.hotkeyPlay = res.hotkey_play || playK;
            state.hotkeyStop = res.hotkey_stop || stopK;
            state.hotkeyPause = res.hotkey_pause || pauseK;
            showToast('Đã lưu cấu hình phím nóng thành công!', 'success');
            if (statusMsg) {
              statusMsg.textContent = '✅ Đã lưu cấu hình!';
              setTimeout(() => statusMsg.textContent = '', 3000);
            }
          }
        });
      }
    });
  }

  document.querySelectorAll('.btn-preset-pill').forEach(pill => {
    pill.addEventListener('click', () => {
      document.querySelectorAll('.btn-preset-pill').forEach(p => p.classList.remove('active'));
      pill.classList.add('active');
      if (inputPlay) inputPlay.value = pill.getAttribute('data-play');
      if (inputStop) inputStop.value = pill.getAttribute('data-stop');
      if (inputPause) inputPause.value = pill.getAttribute('data-pause');
      if (btnSave) btnSave.click();
    });
  });
}

let mixerDelegationBound = false;

function renderTracksList(tracks) {
  if (!elements.mixerTracksContainer) return;
  if (!tracks || tracks.length === 0) {
    elements.mixerTracksContainer.innerHTML = '<div class="text-outline text-sm p-4">Không tìm thấy track MIDI.</div>';
    return;
  }

  const frag = document.createDocumentFragment();
  tracks.forEach(trk => {
    const item = document.createElement('div');
    const safeTrkName = escapeHtml(trk.name || `Track ${trk.index + 1}`);
    item.className = 'liquid-glass-subtle rounded-xl p-2.5 flex items-center justify-between border border-white/10';
    item.innerHTML = `
      <div class="flex items-center gap-2">
        <input type="checkbox" id="trk-${trk.index}" data-track-idx="${trk.index}" ${trk.enabled ? 'checked' : ''} class="w-4 h-4 rounded bg-white/10 border-white/20 text-primary-container focus:ring-0 cursor-pointer"/>
        <label for="trk-${trk.index}" class="cursor-pointer font-label-md text-white font-medium">${safeTrkName}</label>
      </div>
      <span class="font-label-sm text-outline font-mono">${trk.note_count} nốt · Ch ${trk.channel || 0}</span>
    `;
    frag.appendChild(item);
  });

  elements.mixerTracksContainer.replaceChildren(frag);

  if (!mixerDelegationBound) {
    mixerDelegationBound = true;
    elements.mixerTracksContainer.addEventListener('change', (e) => {
      const input = e.target.closest('input[data-track-idx]');
      if (!input) return;
      const trackIdx = parseInt(input.getAttribute('data-track-idx'), 10);
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.toggle_track(trackIdx, input.checked);
      }
    });
  }
}

// ====================================================================
// 12b. Liquid Glass Mini Overlay HUD Handlers
// ====================================================================
function syncOverlaySongData() {
  const song = state.currentSong;
  if (!song) return;
  const dur = song.duration_seconds || 120;
  const timeStr = song._timeStr || formatDurationMMSS(dur);

  if (elements.overlaySongTitle) elements.overlaySongTitle.textContent = song.title;
  if (elements.overlaySongSub) elements.overlaySongSub.textContent = `(${song.artist_or_game || 'Nhạc RPG Cổ Điển'})`;
  if (elements.overlaySongBadge) elements.overlaySongBadge.textContent = song.category || 'Genshin Lyre';
  if (elements.overlaySongBpm) elements.overlaySongBpm.textContent = `${song.bpm || 120} BPM`;
  if (elements.overlaySongKey) elements.overlaySongKey.textContent = `Tông: ${song.key || 'C Maj'}`;
  if (elements.lblOverlayTot) elements.lblOverlayTot.textContent = timeStr;
  if (elements.overlayProgressSlider) elements.overlayProgressSlider.max = dur;
  if (elements.overlayValTrans) elements.overlayValTrans.textContent = `${state.transpose > 0 ? '+' : ''}${state.transpose} st`;
  if (elements.btnOverlaySpeed) elements.btnOverlaySpeed.textContent = `${state.speed.toFixed(2)}x`;
  if (elements.hudCapsuleSongTitle) elements.hudCapsuleSongTitle.textContent = song.title;
}

function setupOverlayInteractions() {
  hudKeyMap.clear();
  document.querySelectorAll('.crystal-keycap[data-hud-key]').forEach(btn => {
    const k = btn.getAttribute('data-hud-key');
    if (k) {
      hudKeyMap.set(k.toUpperCase(), btn);
    }
  });

  if (elements.hudWindow) {
    elements.hudWindow.addEventListener('click', (e) => {
      const btn = e.target.closest('.crystal-keycap[data-hud-key]');
      if (!btn) return;
      e.preventDefault();
      const k = btn.getAttribute('data-hud-key');
      synth.init();
      triggerKeyVisual(k);
      synth.playKey(k, 0, state.keyHoldMs);
      if (waterfallEngine) waterfallEngine.spawnNote(k);
      if (overlayWaterfallEngine) overlayWaterfallEngine.spawnNote(k);
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.press_key_manually(k);
      }
    });
  }

  if (elements.hudMinimizeToggle && elements.hudWindow && elements.hudCapsule) {
    elements.hudMinimizeToggle.addEventListener('click', () => {
      elements.hudWindow.classList.add('hidden');
      elements.hudCapsule.classList.remove('hidden');
      elements.hudCapsule.classList.add('flex');
    });
  }

  if (elements.hudExpandToggle && elements.hudWindow && elements.hudCapsule) {
    elements.hudExpandToggle.addEventListener('click', () => {
      elements.hudCapsule.classList.add('hidden');
      elements.hudCapsule.classList.remove('flex');
      elements.hudWindow.classList.remove('hidden');
    });
  }

  if (elements.overlayOpacitySlider && elements.hudWindow) {
    const applyOpacity = throttle((val) => {
      elements.hudWindow.style.opacity = (val / 100).toFixed(2);
      if (elements.overlayOpacityLabel) {
        elements.overlayOpacityLabel.textContent = `Độ mờ: ${val}%`;
      }
    }, 32);

    elements.overlayOpacitySlider.addEventListener('input', (e) => {
      applyOpacity(parseInt(e.target.value, 10) || 85);
    });
  }

  if (elements.btnHudPin) {
    elements.btnHudPin.addEventListener('click', async () => {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.toggle_pin_window) {
        const res = await window.pywebview.api.toggle_pin_window();
        state.isPinned = res.on_top;
        elements.btnHudPin.classList.toggle('text-white', state.isPinned);
        elements.btnHudPin.classList.toggle('bg-primary-container/40', state.isPinned);
        showToast(state.isPinned ? '📌 Đã ghim HUD luôn trên cùng' : 'Đã bỏ ghim HUD', 'info');
      }
    });
  }

  if (elements.btnHudExpandStudio) {
    elements.btnHudExpandStudio.addEventListener('click', () => switchMode('studio'));
  }

  if (elements.btnOverlayPlay) {
    elements.btnOverlayPlay.addEventListener('click', () => {
      synth.init();
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.toggle_play_pause();
      } else if (standalonePlayer) {
        standalonePlayer.togglePlayPause();
      }
    });
  }

  if (elements.hudCapsulePlay) {
    elements.hudCapsulePlay.addEventListener('click', () => {
      synth.init();
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.toggle_play_pause();
      } else if (standalonePlayer) {
        standalonePlayer.togglePlayPause();
      }
    });
  }

  if (elements.btnOverlayStop) {
    elements.btnOverlayStop.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.stop_playback();
      } else if (standalonePlayer) {
        standalonePlayer.stop();
      }
    });
  }

  if (elements.btnOverlayNext) {
    elements.btnOverlayNext.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.play_next_song();
      } else {
        playNextSong();
      }
    });
  }

  if (elements.btnOverlayTransDec) {
    elements.btnOverlayTransDec.addEventListener('click', () => setTranspose(state.transpose - 1));
  }

  if (elements.btnOverlayTransInc) {
    elements.btnOverlayTransInc.addEventListener('click', () => setTranspose(state.transpose + 1));
  }

  if (elements.btnOverlaySpeedDec) {
    elements.btnOverlaySpeedDec.addEventListener('click', () => {
      setSpeed(Math.round((state.speed - 0.05) * 100) / 100);
    });
  }

  if (elements.btnOverlaySpeedInc) {
    elements.btnOverlaySpeedInc.addEventListener('click', () => {
      setSpeed(Math.round((state.speed + 0.05) * 100) / 100);
    });
  }

  if (elements.btnOverlaySpeed) {
    const speeds = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0];
    elements.btnOverlaySpeed.addEventListener('click', () => {
      let idx = speeds.findIndex(s => Math.abs(s - state.speed) < 0.08);
      if (idx === -1) {
        idx = speeds.findIndex(s => s > state.speed);
        if (idx === -1) idx = 0;
      } else {
        idx = (idx + 1) % speeds.length;
      }
      const nextSpd = speeds[idx];
      setSpeed(nextSpd);
      showToast(`Tốc độ: ${nextSpd.toFixed(2)}x`, 'info');
    });
  }

  if (elements.btnOverlayPanic) {
    elements.btnOverlayPanic.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.panic_kill) {
        window.pywebview.api.panic_kill();
      } else if (standalonePlayer) {
        standalonePlayer.stop();
      }
      showToast('⚡ ĐÃ KÍCH HOẠT NGẮT KHẨN CẤP (PANIC KILL)!', 'danger');
    });
  }

  if (elements.overlayProgressSlider) {
    elements.overlayProgressSlider.addEventListener('input', (e) => {
      state.isSeeking = true;
      const val = parseFloat(e.target.value) || 0;
      updateScrubberUI(val);
    });

    elements.overlayProgressSlider.addEventListener('change', (e) => {
      state.isSeeking = false;
      const val = parseFloat(e.target.value) || 0;
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.seek(val);
      } else if (standalonePlayer) {
        standalonePlayer.seek(val);
      }
    });
  }
}

// ====================================================================
// 12c. Upgraded Engine Settings, Presets, Humanization & Summary Pills
// ====================================================================
const ENGINE_SETTINGS_STORAGE_KEY = 'gs_engine_settings_v2';
const ALLOWED_FINGER_CAPS = [0, 2, 3, 4, 6];

const ENGINE_PRESET_DEFINITIONS = {
  natural: {
    humanize_enabled: true,
    humanize_jitter_ms: 10,
    humanize_strum_ms: 12,
    humanize_max_fingers: 0,
    humanize_mistake_enabled: false,
    key_hold_ms: 26
  },
  competitive: {
    humanize_enabled: false,
    humanize_jitter_ms: 4,
    humanize_strum_ms: 0,
    humanize_max_fingers: 6,
    humanize_mistake_enabled: false,
    key_hold_ms: 24
  },
  practice: {
    humanize_enabled: true,
    humanize_jitter_ms: 16,
    humanize_strum_ms: 18,
    humanize_max_fingers: 3,
    humanize_mistake_enabled: true,
    humanize_error_rate: 0.012,
    key_hold_ms: 32
  },
  reset: {
    humanize_enabled: true,
    humanize_jitter_ms: 10,
    humanize_strum_ms: 12,
    humanize_max_fingers: 0,
    humanize_mistake_enabled: false,
    humanize_error_rate: 0.005,
    key_hold_ms: 26,
    auto_stop_esc: true,
    auto_pause_blur: false,
    genshin_only: false
  }
};

function persistLocalEngineSettings() {
  try {
    const payload = {
      key_hold_ms: state.keyHoldMs,
      humanize_strum_ms: state.humanizeStrumMs,
      humanize_max_fingers: state.humanizeMaxFingers,
      genshin_only: state.genshinOnly,
      auto_stop_esc: state.autoStopEsc,
      auto_pause_blur: state.autoPauseBlur,
      humanize_enabled: state.humanizeEnabled,
      humanize_jitter_ms: state.humanizeJitterMs,
      humanize_mistake_enabled: state.humanizeMistakeEnabled,
      humanize_error_rate: state.humanizeErrorRate
    };
    localStorage.setItem(ENGINE_SETTINGS_STORAGE_KEY, JSON.stringify(payload));
    localStorage.setItem('gs_key_hold_ms', String(state.keyHoldMs));
  } catch (_) {}
}

function syncStandalonePlayerEngineState() {
  if (!standalonePlayer) return;
  if (standalonePlayer.setKeyHoldDuration) standalonePlayer.setKeyHoldDuration(state.keyHoldMs);
  if (standalonePlayer.setHumanizeStrum) standalonePlayer.setHumanizeStrum(state.humanizeStrumMs);
  if (standalonePlayer.setHumanizeMaxFingers) standalonePlayer.setHumanizeMaxFingers(state.humanizeMaxFingers);
  if (standalonePlayer.setHumanize) {
    standalonePlayer.setHumanize(
      state.humanizeEnabled,
      state.humanizeErrorRate,
      state.humanizeJitterMs,
      state.humanizeMistakeEnabled
    );
  }
  if (standalonePlayer.setInstrument) standalonePlayer.setInstrument(state.targetInstrument);
}

function setControlGroupDisabled(containerEl, isDisabled) {
  if (!containerEl) return;
  const disabled = !!isDisabled;
  containerEl.classList.toggle('is-disabled-group', disabled);
  containerEl.setAttribute('aria-disabled', disabled ? 'true' : 'false');
  containerEl.style.opacity = '';
  containerEl.style.pointerEvents = '';
  containerEl.querySelectorAll('input, button, select').forEach(ctrl => {
    ctrl.disabled = disabled;
  });
}

function updateSummaryPillContent(pillEl, isActive, labelText) {
  if (!pillEl) return;
  pillEl.classList.toggle('active', !!isActive);
  pillEl.classList.toggle('is-active', !!isActive);
  pillEl.classList.toggle('is-off', !isActive);
  pillEl.setAttribute('data-active', isActive ? 'true' : 'false');

  const dedicatedTextEl = Array.from(pillEl.children).find(
    ch => !ch.classList.contains('material-symbols-outlined') && !ch.classList.contains('summary-dot')
  );
  if (dedicatedTextEl) {
    setTextIfChanged(dedicatedTextEl, labelText);
    return;
  }

  const hasIconOrDot = pillEl.querySelector('.material-symbols-outlined, .summary-dot');
  if (hasIconOrDot) {
    let trailingTextNode = null;
    for (let i = pillEl.childNodes.length - 1; i >= 0; i--) {
      const node = pillEl.childNodes[i];
      if (node.nodeType === Node.TEXT_NODE && node.nodeValue.trim().length > 0) {
        trailingTextNode = node;
        break;
      }
    }
    if (trailingTextNode) {
      const nextStr = ` ${labelText}`;
      if (trailingTextNode.nodeValue !== nextStr) trailingTextNode.nodeValue = nextStr;
    } else {
      const span = document.createElement('span');
      span.textContent = labelText;
      pillEl.appendChild(span);
    }
  } else {
    setTextIfChanged(pillEl, labelText);
  }
}

function updateEngineSummaryPills() {
  const pillEsc = elements.summaryPillEsc || document.getElementById('summary-pill-esc');
  const pillWin = elements.summaryPillWindow || document.getElementById('summary-pill-window');
  const pillHum = elements.summaryPillHumanize || document.getElementById('summary-pill-humanize');

  if (pillWin) pillWin.classList.toggle('pill-emerald', state.genshinOnly);

  updateSummaryPillContent(
    pillEsc,
    state.autoStopEsc,
    state.autoStopEsc ? 'ESC Ngắt: Bật' : 'ESC Ngắt: Tắt'
  );
  updateSummaryPillContent(
    pillWin,
    state.genshinOnly,
    state.genshinOnly ? 'Window Guard: Bật' : 'Window Guard: Tắt'
  );

  const fingerShort = state.humanizeMaxFingers === 0 ? '1–4 ngón' : `${state.humanizeMaxFingers} ngón`;
  const humLabel = state.humanizeEnabled
    ? `Tay Thật: Bật (±${Math.round(state.humanizeJitterMs)}ms · ${fingerShort})`
    : 'Tay Thật: Tắt';
  updateSummaryPillContent(pillHum, state.humanizeEnabled, humLabel);
}

function detectMatchingEnginePreset() {
  const jit = Math.round(state.humanizeJitterMs);
  const strum = Math.round(state.humanizeStrumMs);
  const hold = Math.round(state.keyHoldMs);
  const fingers = state.humanizeMaxFingers;
  const hum = !!state.humanizeEnabled;
  const mis = !!state.humanizeMistakeEnabled;

  if (hum && jit === 10 && strum === 12 && fingers === 0 && !mis && hold === 26) {
    return 'natural';
  }
  if (!hum && jit === 4 && strum === 0 && fingers === 6 && !mis && hold === 24) {
    return 'competitive';
  }
  if (hum && jit === 16 && strum === 18 && fingers === 3 && mis && hold === 32 && Math.abs(state.humanizeErrorRate - 0.012) < 0.0015) {
    return 'practice';
  }
  return '';
}

function syncActiveEnginePresetHighlight(forcedPreset = null) {
  const activeKey = forcedPreset !== null ? forcedPreset : detectMatchingEnginePreset();
  state.activeEnginePreset = activeKey;
  document.querySelectorAll('[data-engine-preset]').forEach(btn => {
    const p = btn.getAttribute('data-engine-preset');
    const isMatch = !!activeKey && p === activeKey;
    btn.classList.toggle('active', isMatch);
    btn.setAttribute('aria-pressed', isMatch ? 'true' : 'false');
  });
}

const throttledRpcSetHumanize = throttle((en, er, jit, mistakeEn) => {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.set_humanize) {
    window.pywebview.api.set_humanize(en, er, jit, mistakeEn);
  } else if (standalonePlayer && standalonePlayer.setHumanize) {
    standalonePlayer.setHumanize(en, er, jit, mistakeEn);
  }
}, 60);

const throttledRpcSetMistake = throttle((mistakeEn, er) => {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.set_humanize_mistake) {
    window.pywebview.api.set_humanize_mistake(mistakeEn, er);
  } else if (standalonePlayer && standalonePlayer.setMistakeSimulation) {
    standalonePlayer.setMistakeSimulation(mistakeEn, er);
  }
}, 60);

const debouncedRpcSetKeyHold = debounce((ms) => {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.set_key_hold_duration) {
    window.pywebview.api.set_key_hold_duration(ms);
  }
}, 90);

const debouncedRpcSetHumanizeStrum = debounce((ms) => {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.set_humanize_strum) {
    window.pywebview.api.set_humanize_strum(ms);
  }
}, 90);

function formatKeyHoldLabel(ms) {
  if (ms === 26) return '26ms (Chuẩn Lyre)';
  if (ms < 22) return `${ms}ms (Nhả cực nhanh)`;
  if (ms <= 30) return `${ms}ms (Chuẩn Lyre)`;
  if (ms <= 48) return `${ms}ms (Giữ êm)`;
  return `${ms}ms (Ngân dài)`;
}

function updateKeyHoldUI(ms) {
  const parsed = Number(ms);
  const clamped = Number.isFinite(parsed) ? Math.max(15, Math.min(80, Math.round(parsed))) : 26;
  state.keyHoldMs = clamped;

  const sliderEl = elements.sliderKeyHold || document.getElementById('slider-key-hold');
  const valEl = elements.valKeyHold || document.getElementById('val-key-hold');
  const fillEl = elements.barDelayFill || document.getElementById('bar-delay-fill');

  if (sliderEl) sliderEl.value = clamped;
  setTextIfChanged(valEl, formatKeyHoldLabel(clamped));
  setTextIfChanged(elements.badgeDelay, `${clamped}ms`);
  if (fillEl) {
    const pct = Math.max(0, Math.min(100, Math.round(((clamped - 15) / 65) * 100)));
    fillEl.style.width = `${pct}%`;
  }
}

function setKeyHoldDuration(ms, syncBackend = true) {
  updateKeyHoldUI(ms);
  if (standalonePlayer && standalonePlayer.setKeyHoldDuration) {
    standalonePlayer.setKeyHoldDuration(state.keyHoldMs);
  }
  persistLocalEngineSettings();
  syncActiveEnginePresetHighlight();
  if (syncBackend) {
    debouncedRpcSetKeyHold(state.keyHoldMs);
  }
}

function updateHumanizeStrumUI(ms) {
  const parsed = Number(ms);
  const clamped = Number.isFinite(parsed) ? Math.max(0, Math.min(35, Math.round(parsed))) : 12;
  state.humanizeStrumMs = clamped;

  const sliderEl = elements.sliderHumanizeStrum || document.getElementById('slider-humanize-strum');
  const valEl = elements.valHumanizeStrum || document.getElementById('val-humanize-strum');

  if (sliderEl) sliderEl.value = clamped;
  setTextIfChanged(valEl, clamped === 0 ? '0ms (Đồng thời)' : `${clamped}ms (Rải tự nhiên)`);
}

function setHumanizeStrum(ms, syncBackend = true) {
  updateHumanizeStrumUI(ms);
  if (standalonePlayer && standalonePlayer.setHumanizeStrum) {
    standalonePlayer.setHumanizeStrum(state.humanizeStrumMs);
  }
  persistLocalEngineSettings();
  syncActiveEnginePresetHighlight();
  if (syncBackend) {
    debouncedRpcSetHumanizeStrum(state.humanizeStrumMs);
  }
}

function updateHumanizeMaxFingersUI(maxFingers) {
  const parsed = parseInt(maxFingers, 10);
  const valid = ALLOWED_FINGER_CAPS.includes(parsed) ? parsed : 0;
  state.humanizeMaxFingers = valid;

  const valEl = elements.valHumanizeFingers || document.getElementById('val-humanize-fingers');
  setTextIfChanged(valEl, valid === 0 ? 'Tự động 1–4 ngón' : `Tối đa ${valid} ngón`);

  document.querySelectorAll('.btn-finger-cap').forEach(btn => {
    const btnVal = parseInt(btn.getAttribute('data-fingers'), 10);
    const isMatch = btnVal === valid;
    btn.classList.toggle('active', isMatch);
    btn.setAttribute('aria-pressed', isMatch ? 'true' : 'false');
  });
}

function setHumanizeMaxFingers(maxFingers, syncBackend = true, showNotification = false) {
  updateHumanizeMaxFingersUI(maxFingers);
  if (standalonePlayer && standalonePlayer.setHumanizeMaxFingers) {
    standalonePlayer.setHumanizeMaxFingers(state.humanizeMaxFingers);
  }
  updateEngineSummaryPills();
  persistLocalEngineSettings();
  syncActiveEnginePresetHighlight();

  if (syncBackend && window.pywebview && window.pywebview.api && window.pywebview.api.set_humanize_max_fingers) {
    window.pywebview.api.set_humanize_max_fingers(state.humanizeMaxFingers);
  }
  if (showNotification) {
    const desc = state.humanizeMaxFingers === 0 ? 'Tự động 1–4 ngón theo nhịp' : `Tối đa ${state.humanizeMaxFingers} ngón`;
    showToast(`🖐️ Giới hạn bàn tay: ${desc}`, 'info', 2000);
  }
}

function setGenshinWindowOnly(checked, syncBackend = true, showNotification = false) {
  state.genshinOnly = !!checked;
  const chkMixer = elements.chkGenshinOnly || document.getElementById('chk-genshin-only');
  const chkSettings = elements.chkGenshinOnlySettings || document.getElementById('chk-genshin-only-settings');
  if (chkMixer) chkMixer.checked = state.genshinOnly;
  if (chkSettings) chkSettings.checked = state.genshinOnly;

  updateEngineSummaryPills();
  persistLocalEngineSettings();

  if (syncBackend && window.pywebview && window.pywebview.api) {
    if (window.pywebview.api.set_genshin_window_only) {
      window.pywebview.api.set_genshin_window_only(state.genshinOnly);
    } else if (window.pywebview.api.set_genshin_only) {
      window.pywebview.api.set_genshin_only(state.genshinOnly);
    }
  }

  if (showNotification) {
    showToast(
      state.genshinOnly
        ? '🛡️ Đã BẬT Window Guard: Chỉ gõ phím khi cửa sổ Game đang mở'
        : 'Đã TẮT Window Guard (gõ phím mọi cửa sổ)',
      'info'
    );
  }
}

function setAutoStopEsc(checked, syncBackend = true, showNotification = false) {
  state.autoStopEsc = !!checked;
  const chk = elements.chkAutoStopEsc || document.getElementById('chk-auto-stop-esc');
  if (chk) chk.checked = state.autoStopEsc;

  updateEngineSummaryPills();
  persistLocalEngineSettings();

  if (syncBackend && window.pywebview && window.pywebview.api && window.pywebview.api.set_auto_stop_esc) {
    window.pywebview.api.set_auto_stop_esc(state.autoStopEsc);
  }
  if (showNotification) {
    showToast(
      state.autoStopEsc
        ? '🛡️ Đã BẬT tự động dừng nhạc khi bấm ESC thoát đàn'
        : 'Đã TẮT tự động dừng nhạc khi bấm ESC',
      'info'
    );
  }
}

function setAutoPauseBlur(checked, syncBackend = true, showNotification = false) {
  state.autoPauseBlur = !!checked;
  const chk = elements.chkAutoPauseBlur || document.getElementById('chk-auto-pause-blur');
  if (chk) chk.checked = state.autoPauseBlur;

  persistLocalEngineSettings();

  if (syncBackend && window.pywebview && window.pywebview.api && window.pywebview.api.set_auto_pause_blur) {
    window.pywebview.api.set_auto_pause_blur(state.autoPauseBlur);
  }
  if (showNotification) {
    showToast(
      state.autoPauseBlur
        ? '⏸️ Đã BẬT tự tạm dừng khi rời cửa sổ Game (Alt+Tab)'
        : 'Đã TẮT tự tạm dừng khi rời cửa sổ Game',
      'info'
    );
  }
}

function updateHumanizeUI(enabled, errorRate, jitterMs, mistakeEnabled) {
  if (enabled !== undefined) state.humanizeEnabled = !!enabled;
  if (mistakeEnabled !== undefined) state.humanizeMistakeEnabled = !!mistakeEnabled;
  if (errorRate !== undefined && Number.isFinite(Number(errorRate))) {
    state.humanizeErrorRate = Number(errorRate);
  }
  if (jitterMs !== undefined && Number.isFinite(Number(jitterMs))) {
    state.humanizeJitterMs = Number(jitterMs);
  }

  if (elements.chkHumanize) elements.chkHumanize.checked = state.humanizeEnabled;
  if (elements.chkHumanizeMixer) elements.chkHumanizeMixer.checked = state.humanizeEnabled;
  if (elements.chkHumanizeMistake) elements.chkHumanizeMistake.checked = state.humanizeMistakeEnabled;
  if (elements.chkHumanizeMistakeMixer) elements.chkHumanizeMistakeMixer.checked = state.humanizeMistakeEnabled;

  if (elements.txtHumanizeBadge) {
    setTextIfChanged(
      elements.txtHumanizeBadge,
      state.humanizeEnabled ? `Bật (±${Math.round(state.humanizeJitterMs)}ms)` : 'Tắt'
    );
    elements.txtHumanizeBadge.className = state.humanizeEnabled ? 'text-[11px] text-amber-300 font-bold' : 'text-[11px] text-outline font-medium';
  }

  if (elements.iconHumanizeBadge) {
    elements.iconHumanizeBadge.className = state.humanizeEnabled
      ? 'material-symbols-outlined text-amber-300 text-[14px] drop-shadow-[0_0_8px_rgba(251,191,36,0.8)]'
      : 'material-symbols-outlined text-outline text-[14px]';
  }

  const boxHum = elements.boxHumanizeControls || document.getElementById('box-humanize-controls');
  const boxMis = elements.boxMistakeControls || document.getElementById('box-mistake-controls');
  setControlGroupDisabled(boxHum, !state.humanizeEnabled);
  setControlGroupDisabled(boxMis, !state.humanizeMistakeEnabled);

  if (elements.sliderHumanizeError) elements.sliderHumanizeError.value = (state.humanizeErrorRate * 100).toFixed(1);
  if (elements.sliderHumanizeJitter) elements.sliderHumanizeJitter.value = Math.round(state.humanizeJitterMs);

  if (elements.valHumanizeError) {
    const pct = (state.humanizeErrorRate * 100).toFixed(1);
    const approx = Math.max(1, Math.round(100 / Math.max(0.1, state.humanizeErrorRate * 100)));
    setTextIfChanged(elements.valHumanizeError, `${pct}% (~1/${approx} nốt trượt phím)`);
  }
  if (elements.valHumanizeJitter) {
    const jit = Math.round(state.humanizeJitterMs);
    const desc = jit <= 8 ? 'Rất nhẹ' : (jit <= 18 ? 'Tự nhiên' : 'Rõ rệt');
    setTextIfChanged(elements.valHumanizeJitter, `±${jit}ms (${desc})`);
  }

  updateEngineSummaryPills();
  syncActiveEnginePresetHighlight();
}

function setHumanize(enabled, errorRate, jitterMs, showNotification = true) {
  const en = enabled !== undefined ? !!enabled : state.humanizeEnabled;
  const er = errorRate !== undefined ? errorRate : state.humanizeErrorRate;
  const jit = jitterMs !== undefined ? jitterMs : state.humanizeJitterMs;

  updateHumanizeUI(en, er, jit, state.humanizeMistakeEnabled);
  if (standalonePlayer && standalonePlayer.setHumanize) {
    standalonePlayer.setHumanize(en, er, jit, state.humanizeMistakeEnabled);
  }
  persistLocalEngineSettings();
  throttledRpcSetHumanize(en, er, jit, state.humanizeMistakeEnabled);

  if (showNotification) {
    if (en) {
      showToast(`🎭 Đã BẬT Mô phỏng tay người thật: Tỉa 1–4 ngón, nhịp ±${Math.round(jit)}ms (Chuẩn 100% nốt)`, 'info');
    } else {
      showToast('Đã TẮT Mô phỏng tay người thật (Đánh full nốt MIDI gốc)', 'info');
    }
  }
}

function setMistakeSimulation(mistakeEnabled, errorRate, showNotification = true) {
  const mEn = mistakeEnabled !== undefined ? !!mistakeEnabled : state.humanizeMistakeEnabled;
  const er = errorRate !== undefined ? errorRate : state.humanizeErrorRate;

  updateHumanizeUI(state.humanizeEnabled, er, state.humanizeJitterMs, mEn);
  if (standalonePlayer && standalonePlayer.setMistakeSimulation) {
    standalonePlayer.setMistakeSimulation(mEn, er);
  }
  persistLocalEngineSettings();
  throttledRpcSetMistake(mEn, er);

  if (showNotification) {
    if (mEn) {
      showToast(`🎲 Đã BẬT giả lập trượt nốt ngẫu nhiên (Tỉ lệ ${(er * 100).toFixed(1)}%)`, 'warning');
    } else {
      showToast('Đã TẮT giả lập đánh sai nốt (Đảm bảo đúng 100% nốt)', 'info');
    }
  }
}

function hydrateEngineSettingsState(cfg, persistLocal = true) {
  if (!cfg || typeof cfg !== 'object') return;

  const holdVal = cfg.key_hold_ms;
  if (holdVal !== undefined) updateKeyHoldUI(holdVal);

  const strumVal = cfg.humanize_strum_ms ?? cfg.strum_ms;
  if (strumVal !== undefined) updateHumanizeStrumUI(strumVal);

  const fingersVal = cfg.humanize_max_fingers ?? cfg.max_fingers;
  if (fingersVal !== undefined) updateHumanizeMaxFingersUI(fingersVal);

  const winOnlyVal = cfg.genshin_only ?? cfg.genshin_window_only;
  if (winOnlyVal !== undefined) setGenshinWindowOnly(!!winOnlyVal, false, false);

  const escVal = cfg.auto_stop_esc ?? cfg.auto_stop_on_esc;
  if (escVal !== undefined) setAutoStopEsc(!!escVal, false, false);

  const blurVal = cfg.auto_pause_blur ?? cfg.auto_pause_on_blur;
  if (blurVal !== undefined) setAutoPauseBlur(!!blurVal, false, false);

  const humEn = cfg.humanize_enabled ?? cfg.enabled;
  const jitMs = cfg.humanize_jitter_ms ?? cfg.jitter_ms;
  const misEn = cfg.humanize_mistake_enabled ?? cfg.mistake_enabled;
  const errRate = cfg.humanize_error_rate ?? cfg.error_rate;
  if (humEn !== undefined || jitMs !== undefined || misEn !== undefined || errRate !== undefined) {
    updateHumanizeUI(humEn, errRate, jitMs, misEn);
  } else {
    updateHumanizeUI(state.humanizeEnabled, state.humanizeErrorRate, state.humanizeJitterMs, state.humanizeMistakeEnabled);
  }

  if (cfg.is_admin !== undefined) state.isAdmin = !!cfg.is_admin;
  if (cfg.hotkeys && typeof cfg.hotkeys === 'object') {
    const hk = cfg.hotkeys;
    if (hk.play) state.hotkeyPlay = hk.play;
    if (hk.stop) state.hotkeyStop = hk.stop;
    if (hk.pause) state.hotkeyPause = hk.pause;
    const inPlay = document.getElementById('hotkey-key-play');
    const inStop = document.getElementById('hotkey-key-stop');
    const inPause = document.getElementById('hotkey-key-pause');
    const inDown = document.getElementById('hotkey-key-speed-down');
    const inUp = document.getElementById('hotkey-key-speed-up');
    if (inPlay && hk.play) inPlay.value = hk.play;
    if (inStop && hk.stop) inStop.value = hk.stop;
    if (inPause && hk.pause) inPause.value = hk.pause;
    if (inDown && hk.speed_down) inDown.value = hk.speed_down;
    if (inUp && hk.speed_up) inUp.value = hk.speed_up;
  }
  if (cfg.playback_mode) applyPlaybackModeUI(cfg.playback_mode);
  if (cfg.shuffle_enabled !== undefined) updateShuffleUI(cfg.shuffle_enabled);
  if (cfg.target_instrument && cfg.target_instrument !== state.targetInstrument) {
    applyInstrumentSelection(cfg.target_instrument, false, false);
  }
  if (cfg.speed !== undefined) setSpeed(cfg.speed, false);

  syncStandalonePlayerEngineState();
  updateEngineSummaryPills();
  syncActiveEnginePresetHighlight();
  if (persistLocal) persistLocalEngineSettings();
}

function hydrateEngineSettingsFromLocalStorage() {
  try {
    const raw = localStorage.getItem(ENGINE_SETTINGS_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        hydrateEngineSettingsState(parsed, false);
        return true;
      }
    }
    const legacyHold = localStorage.getItem('gs_key_hold_ms');
    if (legacyHold !== null) {
      updateKeyHoldUI(Number(legacyHold));
    }
  } catch (_) {}

  // Ensure initial visual state (disabled sub-control groups, delay bar, finger pills, summary pills) is crisp on boot
  updateKeyHoldUI(state.keyHoldMs);
  updateHumanizeStrumUI(state.humanizeStrumMs);
  updateHumanizeMaxFingersUI(state.humanizeMaxFingers);
  updateHumanizeUI(state.humanizeEnabled, state.humanizeErrorRate, state.humanizeJitterMs, state.humanizeMistakeEnabled);
  return false;
}

function applyEnginePresetSelection(presetName, syncBackend = true, showNotification = true) {
  const key = String(presetName || '').toLowerCase();
  const fallbackDef = ENGINE_PRESET_DEFINITIONS[key];
  if (!fallbackDef) return;

  // Instant optimistic UI + StandaloneWebPlayer update
  hydrateEngineSettingsState(fallbackDef, true);
  if (standalonePlayer && standalonePlayer.applyEnginePreset) {
    standalonePlayer.applyEnginePreset(key);
  }
  syncActiveEnginePresetHighlight(key === 'reset' ? 'natural' : key);

  if (syncBackend && window.pywebview && window.pywebview.api && window.pywebview.api.apply_engine_preset) {
    window.pywebview.api.apply_engine_preset(key).then(res => {
      const serverCfg = res && (res.settings || res);
      if (serverCfg && typeof serverCfg === 'object') {
        hydrateEngineSettingsState(serverCfg, true);
      }
    }).catch(() => {});
  }

  if (showNotification) {
    const toastMessages = {
      natural: '🎭 Đã áp dụng cấu hình: Người Thật Tự Nhiên (Chuẩn 100% nốt)',
      competitive: '⚡ Đã áp dụng cấu hình: Chuẩn Tuyệt Đối 100% (Studio Precision)',
      practice: '🎲 Đã áp dụng cấu hình: Tập Đàn Ngẫu Hứng (Rải hợp âm & trượt phím nhẹ)',
      reset: '🔄 Đã khôi phục toàn bộ cấu hình động cơ về mặc định chuẩn'
    };
    showToast(toastMessages[key] || 'Đã cập nhật cấu hình động cơ', 'success', 2600);
  }
}

function setupHumanizeControls() {
  if (elements.chkHumanize) {
    elements.chkHumanize.addEventListener('change', (e) => {
      setHumanize(e.target.checked);
    });
  }

  if (elements.chkHumanizeMixer) {
    elements.chkHumanizeMixer.addEventListener('change', (e) => {
      setHumanize(e.target.checked);
    });
  }

  if (elements.badgeHumanizeToggle) {
    elements.badgeHumanizeToggle.addEventListener('click', () => {
      setHumanize(!state.humanizeEnabled);
    });
  }

  if (elements.chkHumanizeMistake) {
    elements.chkHumanizeMistake.addEventListener('change', (e) => {
      setMistakeSimulation(e.target.checked);
    });
  }

  if (elements.chkHumanizeMistakeMixer) {
    elements.chkHumanizeMistakeMixer.addEventListener('change', (e) => {
      setMistakeSimulation(e.target.checked);
    });
  }

  if (elements.sliderHumanizeError) {
    elements.sliderHumanizeError.addEventListener('input', (e) => {
      const rate = parseFloat(e.target.value) / 100.0;
      setMistakeSimulation(state.humanizeMistakeEnabled, rate, false);
    });
  }

  if (elements.sliderHumanizeJitter) {
    elements.sliderHumanizeJitter.addEventListener('input', (e) => {
      const jit = parseFloat(e.target.value);
      setHumanize(state.humanizeEnabled, state.humanizeErrorRate, jit, false);
    });
  }

  const sliderHoldEl = elements.sliderKeyHold || document.getElementById('slider-key-hold');
  if (sliderHoldEl) {
    elements.sliderKeyHold = sliderHoldEl;
    sliderHoldEl.addEventListener('input', (e) => {
      setKeyHoldDuration(parseInt(e.target.value, 10), true);
    });
  }

  const sliderStrumEl = elements.sliderHumanizeStrum || document.getElementById('slider-humanize-strum');
  if (sliderStrumEl) {
    elements.sliderHumanizeStrum = sliderStrumEl;
    sliderStrumEl.addEventListener('input', (e) => {
      setHumanizeStrum(parseInt(e.target.value, 10), true);
    });
  }

  document.querySelectorAll('.btn-finger-cap').forEach(btn => {
    btn.addEventListener('click', () => {
      const fingers = parseInt(btn.getAttribute('data-fingers'), 10);
      setHumanizeMaxFingers(isNaN(fingers) ? 0 : fingers, true, true);
    });
  });

  document.querySelectorAll('[data-engine-preset]').forEach(btn => {
    btn.addEventListener('click', () => {
      const preset = btn.getAttribute('data-engine-preset');
      if (preset) applyEnginePresetSelection(preset, true, true);
    });
  });

  const btnResetEl = elements.btnResetEngineSettings || document.getElementById('btn-reset-engine-settings');
  if (btnResetEl) {
    elements.btnResetEngineSettings = btnResetEl;
    btnResetEl.addEventListener('click', () => {
      applyEnginePresetSelection('reset', true, true);
    });
  }
}

function setupAdminControls() {
  if (elements.headerGameStatus) {
    elements.headerGameStatus.addEventListener('click', () => {
      if (state.uipiBlocked && window.pywebview && window.pywebview.api && window.pywebview.api.restart_as_admin) {
        showToast('Đang mở lại app với quyền Administrator cho Genshin Impact...', 'info', 3000);
        window.pywebview.api.restart_as_admin();
      }
    });
  }
}

// ====================================================================
// 13. Lazy Loader for Standalone Browser Mode (Dynamic Code Splitting)
// ====================================================================
function loadScriptAsync(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src;
    s.async = true;
    s.onload = resolve;
    s.onerror = reject;
    document.head.appendChild(s);
  });
}

async function initStandaloneWebFallback() {
  if (state.isWebMode || (window.pywebview && window.pywebview.api)) return;
  state.isWebMode = true;
  hydrateEngineSettingsFromLocalStorage();
  try {
    await Promise.all([
      loadScriptAsync('js/builtin_songs.js'),
      loadScriptAsync('js/standalone_player.js')
    ]);
    if (window.StandaloneWebPlayer) {
      standalonePlayer = new window.StandaloneWebPlayer(
        (cur, tot, keys) => window.onPlaybackProgress(cur, tot, keys),
        (st) => window.onStateChange(st),
        () => window.onPlaybackFinished()
      );
      syncStandalonePlayerEngineState();
    }
    const builtinList = Array.isArray(window.BUILTIN_SONGS)
      ? window.BUILTIN_SONGS
      : window.BUILTIN_WEB_SONGS;
    if (Array.isArray(builtinList) && builtinList.length > 0 && state.songsList.length === 0) {
      state.songsList = builtinList.map(prepareSongIndex);
      selectSong(state.songsList[0], false);
    }
  } catch (_) {}
}

// ====================================================================
// 14. Initialization & Lifecycle Cleanup
// ====================================================================
let bridgeInitialized = false;
let processPollTimer = null;

document.addEventListener('DOMContentLoaded', () => {
  setupNavigation();
  try {
    const initView = new URLSearchParams(window.location.search).get('view');
    if (initView && ['live', 'library', 'hotkeys', 'mixer', 'settings'].includes(initView)) {
      switchView(initView);
    }
  } catch (_) {}
  setupInstrumentDropdown();
  setupGlassKeys(state.targetInstrument);
  setupSearchAndFilters();
  setupPasteSheetModal();
  setupLiveRecorder();
  setupSafetyGuards();
  setupPlaybackControls();
  setupHotkeySettings();
  setupHumanizeControls();
  setupAdminControls();
  setupTitlebarControls();
  setupOverlayInteractions();
  hydrateEngineSettingsFromLocalStorage();

  // Demand-driven Waterfall Canvases (0% CPU when idle)
  waterfallEngine = new LyreWaterfallEngine('waterfall-canvas', 'live');
  overlayWaterfallEngine = new LyreWaterfallEngine('overlay-waterfall-canvas', 'overlay');

  // Instant 0ms First Contentful Paint via SWR Cache
  hydrateLibraryFromSWRCache();

  // Pause CSS animations when window loses focus or is hidden (saves GPU during gameplay)
  const syncWindowActivityClass = () => {
    const inactive = document.hidden || !document.hasFocus();
    document.body.classList.toggle('window-inactive', inactive);
  };
  window.addEventListener('blur', syncWindowActivityClass, { passive: true });
  window.addEventListener('focus', syncWindowActivityClass, { passive: true });
  document.addEventListener('visibilitychange', syncWindowActivityClass, { passive: true });

  // Register PWA Service Worker when running over HTTP/HTTPS (Mobile & GitHub Pages)
  if ('serviceWorker' in navigator && (location.protocol === 'http:' || location.protocol === 'https:')) {
    navigator.serviceWorker.register('./sw.js').catch(() => {});
  }

  const isPureWebBrowser = !(window.chrome && window.chrome.webview) && !window.pywebview;
  const maxBridgeRetries = isPureWebBrowser ? 2 : 120;

  // Guarded bridge bootstrap: fast 240ms fallback on pure Web/Mobile PWA, full 14.4s budget on Desktop WebView2
  const hydrateFromBackendApi = () => {
    if (!window.pywebview || !window.pywebview.api) return;
    const api = window.pywebview.api;
    syncWindowMaximizedState();
    if (api.get_initial_state) {
      api.get_initial_state().then(initCfg => {
        if (initCfg) {
          const settingsObj = (initCfg.settings && typeof initCfg.settings === 'object')
            ? Object.assign({}, initCfg, initCfg.settings)
            : initCfg;
          hydrateEngineSettingsState(settingsObj, true);
        }
      }).catch(() => {});
    } else {
      if (api.get_engine_settings) {
        api.get_engine_settings().then(cfg => {
          if (cfg) hydrateEngineSettingsState(cfg, true);
        }).catch(() => {});
      }
      if (api.get_humanize_settings) {
        api.get_humanize_settings().then(cfg => {
          if (cfg) hydrateEngineSettingsState(cfg, true);
        }).catch(() => {});
      }
    }
  };

  let retryCount = 0;
  const initBridge = () => {
    if (bridgeInitialized) return;
    if (window.pywebview && window.pywebview.api) {
      bridgeInitialized = true;
      state.isWebMode = false;
      hydrateFromBackendApi();
      refreshLibraryFromBackend();
      checkGameProcessStatus(true);
      loadHotkeysFromBackend();
      if (processPollTimer) clearInterval(processPollTimer);
      processPollTimer = setInterval(() => checkGameProcessStatus(false), 3500);
    } else if (retryCount < maxBridgeRetries) {
      retryCount++;
      setTimeout(initBridge, 120);
    } else {
      initStandaloneWebFallback();
    }
  };

  window.addEventListener('pywebviewready', () => {
    initBridge();
    // Safety: always refresh library & settings on pywebviewready even if fallback started
    if (window.pywebview && window.pywebview.api) {
      bridgeInitialized = true;
      state.isWebMode = false;
      hydrateFromBackendApi();
      refreshLibraryFromBackend();
    }
  }, { once: true });
  initBridge();

  // Zero-leak teardown on window unload
  window.addEventListener('beforeunload', () => {
    if (processPollTimer) {
      clearInterval(processPollTimer);
      processPollTimer = null;
    }
    synth.stopAllVoices();
    if (waterfallEngine) waterfallEngine.destroy();
    if (overlayWaterfallEngine) overlayWaterfallEngine.destroy();
    if (virtualListPrimary) virtualListPrimary.destroy();
    if (virtualListFull) virtualListFull.destroy();
  }, { once: true });
});
