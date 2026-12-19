// Tchiko RC — Live Mode Hold-to-Talk 16kHz WAV Recorder & Neural TTS Queue Player.
// Zero external dependencies; works across iOS Safari, Android Chrome, Desktop Chrome/Firefox, and Node tests.

export const TARGET_SAMPLE_RATE = 16000;

/**
 * Downsample mono Float32 PCM samples from `inputRate` (e.g. 48000 / 44100 Hz)
 * to 16000 Hz 16-bit signed PCM (`Int16Array`) with anti-aliasing box averaging.
 */
export function downsampleTo16kPcm16(float32Samples, inputRate, targetRate = TARGET_SAMPLE_RATE) {
  if (!float32Samples || float32Samples.length === 0) return new Int16Array(0);
  const srcRate = Number(inputRate) || targetRate;
  if (srcRate === targetRate) {
    const out = new Int16Array(float32Samples.length);
    for (let i = 0; i < float32Samples.length; i++) {
      const s = Math.max(-1, Math.min(1, float32Samples[i]));
      out[i] = s < 0 ? Math.round(s * 0x8000) : Math.round(s * 0x7fff);
    }
    return out;
  }
  const ratio = srcRate / targetRate;
  const outLength = Math.max(1, Math.floor(float32Samples.length / ratio));
  const result = new Int16Array(outLength);
  let offsetBuffer = 0;
  for (let i = 0; i < outLength; i++) {
    const nextOffset = Math.min(float32Samples.length, Math.round((i + 1) * ratio));
    let accum = 0;
    let count = 0;
    for (let j = offsetBuffer; j < nextOffset; j++) {
      accum += float32Samples[j];
      count++;
    }
    const sample = count > 0 ? accum / count : float32Samples[Math.min(offsetBuffer, float32Samples.length - 1)];
    const clamped = Math.max(-1, Math.min(1, sample));
    result[i] = clamped < 0 ? Math.round(clamped * 0x8000) : Math.round(clamped * 0x7fff);
    offsetBuffer = nextOffset;
  }
  return result;
}

/**
 * Encode an array of `Int16Array` mono PCM chunks into a standard 44-byte RIFF `audio/wav` `Uint8Array`.
 */
export function encodePcm16Wav(int16Chunks, sampleRate = TARGET_SAMPLE_RATE) {
  let totalSamples = 0;
  for (const c of int16Chunks || []) totalSamples += c.length;
  const dataBytes = totalSamples * 2;
  const buffer = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buffer);

  const writeAscii = (offset, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
  };

  writeAscii(0, 'RIFF');
  view.setUint32(4, 36 + dataBytes, true);
  writeAscii(8, 'WAVE');
  writeAscii(12, 'fmt ');
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // format = 1 (PCM)
  view.setUint16(22, 1, true); // channels = 1 (mono)
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeAscii(36, 'data');
  view.setUint32(40, dataBytes, true);

  let byteOffset = 44;
  for (const chunk of int16Chunks || []) {
    for (let i = 0; i < chunk.length; i++) {
      view.setInt16(byteOffset, chunk[i], true);
      byteOffset += 2;
    }
  }
  return new Uint8Array(buffer);
}

/** Safe chunked `Uint8Array` -> standard base64 string. */
export function uint8ToBase64(bytes) {
  if (!bytes || bytes.length === 0) return '';
  if (typeof btoa !== 'function' && typeof Buffer !== 'undefined') {
    return Buffer.from(bytes).toString('base64');
  }
  let binary = '';
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    const slice = bytes.subarray(i, Math.min(bytes.length, i + step));
    binary += String.fromCharCode.apply(null, slice);
  }
  return btoa(binary);
}

/** Decode standard base64 string -> `Uint8Array`. */
export function base64ToUint8(b64) {
  if (!b64) return new Uint8Array(0);
  if (typeof atob !== 'function' && typeof Buffer !== 'undefined') {
    return new Uint8Array(Buffer.from(b64, 'base64'));
  }
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/**
 * Low-latency Push-to-Talk microphone recorder producing 16kHz mono PCM16 WAV
 * plus live RMS level callbacks and optional browser SpeechRecognition fallback text.
 */
export class HoldToTalkRecorder {
  constructor({ onLevel, onError } = {}) {
    this.onLevel = onLevel || (() => {});
    this.onError = onError || (() => {});
    this._stream = null;
    this._ctx = null;
    this._source = null;
    this._processor = null;
    this._silentGain = null;
    this._chunks = [];
    this._recording = false;
    this._startedAt = 0;
    this._speechRec = null;
    this._fallbackText = '';
  }

  get isRecording() {
    return this._recording;
  }

  async _ensureAudioGraph() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error('Microphone access requires HTTPS or localhost.');
    }
    if (!this._stream || this._stream.getTracks().every((t) => t.readyState === 'ended')) {
      this._stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
    }
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) throw new Error('WebAudio is unavailable in this browser.');
    if (!this._ctx || this._ctx.state === 'closed') {
      this._ctx = new AudioCtx();
    }
    if (this._ctx.state === 'suspended') {
      await this._ctx.resume();
    }
    if (!this._source) {
      this._source = this._ctx.createMediaStreamSource(this._stream);
      this._processor = this._ctx.createScriptProcessor(2048, 1, 1);
      this._silentGain = this._ctx.createGain();
      this._silentGain.gain.value = 0;
      this._processor.onaudioprocess = (ev) => {
        if (!this._recording) return;
        const chan = ev.inputBuffer.getChannelData(0);
        let sumSq = 0;
        for (let i = 0; i < chan.length; i++) sumSq += chan[i] * chan[i];
        const rms = Math.sqrt(sumSq / Math.max(1, chan.length));
        const level = Math.min(1, Math.pow(rms * 5.2, 0.72));
        this.onLevel(level);
        const pcm16 = downsampleTo16kPcm16(chan, this._ctx.sampleRate, TARGET_SAMPLE_RATE);
        if (pcm16.length > 0) this._chunks.push(pcm16);
      };
      this._source.connect(this._processor);
      this._processor.connect(this._silentGain);
      this._silentGain.connect(this._ctx.destination);
    }
  }

  _startFallbackSpeechRec() {
    this._fallbackText = '';
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) return;
    try {
      const rec = new SpeechRec();
      rec.lang = navigator.language || 'en-US';
      rec.interimResults = true;
      rec.continuous = true;
      rec.onresult = (ev) => {
        let txt = '';
        for (let i = 0; i < ev.results.length; i++) {
          txt += ev.results[i][0].transcript + ' ';
        }
        this._fallbackText = txt.trim();
      };
      rec.onerror = () => {};
      rec.start();
      this._speechRec = rec;
    } catch {
      this._speechRec = null;
    }
  }

  _stopFallbackSpeechRec() {
    if (!this._speechRec) return;
    try {
      this._speechRec.stop();
    } catch {}
    this._speechRec = null;
  }

  /**
   * Begin capturing audio while user holds the center orb.
   * Returns `{ started: boolean, permissionPrompted: boolean }`.
   */
  async startHold() {
    const t0 = performance.now();
    const hadStream = Boolean(this._stream && this._stream.getTracks().some((t) => t.readyState === 'live'));
    try {
      await this._ensureAudioGraph();
    } catch (err) {
      this._recording = false;
      this.onError(err.message || 'Microphone permission denied.');
      return { started: false, permissionPrompted: !hadStream };
    }
    const elapsed = performance.now() - t0;
    this._chunks = [];
    this._recording = true;
    this._startedAt = performance.now();
    this._startFallbackSpeechRec();
    return { started: true, permissionPrompted: !hadStream && elapsed > 320 };
  }

  /**
   * Finish capturing when user releases the center orb.
   * Returns `{ durationMs, wavB64, fallbackTranscript, sampleCount }`.
   */
  stopHold() {
    const wasRec = this._recording;
    this._recording = false;
    this._stopFallbackSpeechRec();
    this.onLevel(0);
    if (!wasRec) {
      return { durationMs: 0, wavB64: '', fallbackTranscript: '', sampleCount: 0 };
    }
    const durationMs = Math.max(0, Math.round(performance.now() - this._startedAt));
    const chunks = this._chunks;
    this._chunks = [];
    let sampleCount = 0;
    for (const c of chunks) sampleCount += c.length;
    if (sampleCount < 1600) {
      return { durationMs, wavB64: '', fallbackTranscript: this._fallbackText, sampleCount };
    }
    const wavBytes = encodePcm16Wav(chunks, TARGET_SAMPLE_RATE);
    return {
      durationMs,
      wavB64: uint8ToBase64(wavBytes),
      fallbackTranscript: this._fallbackText,
      sampleCount,
    };
  }

  cancelHold() {
    this._recording = false;
    this._chunks = [];
    this._stopFallbackSpeechRec();
    this.onLevel(0);
  }

  /** Release hardware microphone tracks when leaving Live tab or disconnecting. */
  release() {
    this.cancelHold();
    if (this._processor) {
      try { this._processor.disconnect(); } catch {}
      this._processor = null;
    }
    if (this._source) {
      try { this._source.disconnect(); } catch {}
      this._source = null;
    }
    if (this._silentGain) {
      try { this._silentGain.disconnect(); } catch {}
      this._silentGain = null;
    }
    if (this._stream) {
      for (const t of this._stream.getTracks()) {
        try { t.stop(); } catch {}
      }
      this._stream = null;
    }
    if (this._ctx && this._ctx.state !== 'closed') {
      try { this._ctx.close(); } catch {}
    }
    this._ctx = null;
  }
}

/**
 * Sequential neural TTS player for `live_tts_chunk` frames with WebAudio playback
 * and seamless `speechSynthesis` fallback when host neural TTS is offline.
 */
export class LiveTtsPlayer {
  constructor({ onSpeakingChange } = {}) {
    this.onSpeakingChange = onSpeakingChange || (() => {});
    this.muted = false;
    this._ctx = null;
    this._queue = [];
    this._playing = false;
    this._activeSource = null;
    this._activeAudioEl = null;
    this._epoch = 0;
  }

  get isSpeaking() {
    return this._playing;
  }

  /** Unlock WebAudio output during a user gesture (iOS Safari requirement). */
  unlock() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!this._ctx || this._ctx.state === 'closed') {
      this._ctx = new AudioCtx();
    }
    if (this._ctx.state === 'suspended') {
      this._ctx.resume().catch(() => {});
    }
  }

  enqueue({ wavB64, text }) {
    if (this.muted) return;
    if (!wavB64 && !text) return;
    this._queue.push({ wavB64: wavB64 || '', text: text || '', epoch: this._epoch });
    if (!this._playing) {
      this._drain();
    }
  }

  stop() {
    this._epoch += 1;
    this._queue = [];
    if (this._activeSource) {
      try { this._activeSource.stop(); } catch {}
      this._activeSource = null;
    }
    if (this._activeAudioEl) {
      try {
        this._activeAudioEl.pause();
        this._activeAudioEl.src = '';
      } catch {}
      this._activeAudioEl = null;
    }
    if (typeof window !== 'undefined' && window.speechSynthesis) {
      try { window.speechSynthesis.cancel(); } catch {}
    }
    if (this._playing) {
      this._playing = false;
      this.onSpeakingChange(false);
    }
  }

  async _drain() {
    if (this._playing) return;
    this._playing = true;
    this.onSpeakingChange(true);
    const myEpoch = this._epoch;
    try {
      while (this._queue.length > 0 && myEpoch === this._epoch && !this.muted) {
        const item = this._queue.shift();
        if (!item || item.epoch !== this._epoch) continue;
        let playedWav = false;
        if (item.wavB64) {
          playedWav = await this._playWavB64(item.wavB64, myEpoch);
        }
        if (!playedWav && item.text && myEpoch === this._epoch && !this.muted) {
          await this._playBrowserSpeech(item.text, myEpoch);
        }
      }
    } finally {
      if (myEpoch === this._epoch) {
        this._playing = false;
        this.onSpeakingChange(false);
      }
    }
  }

  async _playWavB64(wavB64, myEpoch) {
    const bytes = base64ToUint8(wavB64);
    if (bytes.length <= 44) return false;

    // 1. Prefer WebAudio AudioContext (unlocked by push-to-talk touch gesture on iOS/Android)
    const AudioCtx = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext);
    if (AudioCtx) {
      try {
        if (!this._ctx || this._ctx.state === 'closed') this._ctx = new AudioCtx();
        if (this._ctx.state === 'suspended') await this._ctx.resume();
        const copyBuf = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
        const audioBuf = await this._ctx.decodeAudioData(copyBuf);
        if (myEpoch !== this._epoch) return true;
        await new Promise((resolve) => {
          const src = this._ctx.createBufferSource();
          src.buffer = audioBuf;
          src.connect(this._ctx.destination);
          this._activeSource = src;
          src.onended = () => {
            if (this._activeSource === src) this._activeSource = null;
            resolve();
          };
          src.start(0);
        });
        return true;
      } catch {}
    }

    // 2. HTMLAudioElement Blob fallback
    try {
      const blob = new Blob([bytes], { type: 'audio/wav' });
      const url = URL.createObjectURL(blob);
      await new Promise((resolve, reject) => {
        const audio = new Audio(url);
        this._activeAudioEl = audio;
        const done = () => {
          URL.revokeObjectURL(url);
          if (this._activeAudioEl === audio) this._activeAudioEl = null;
        };
        audio.onended = () => { done(); resolve(); };
        audio.onerror = (e) => { done(); reject(e); };
        audio.play().catch((e) => { done(); reject(e); });
      });
      return true;
    } catch {
      return false;
    }
  }

  _playBrowserSpeech(rawText, myEpoch) {
    if (typeof window === 'undefined' || !window.speechSynthesis || typeof SpeechSynthesisUtterance === 'undefined') {
      return Promise.resolve(false);
    }
    const clean = String(rawText || '').trim();
    if (!clean) return Promise.resolve(false);
    return new Promise((resolve) => {
      try {
        window.speechSynthesis.cancel();
        const utt = new SpeechSynthesisUtterance(clean);
        utt.rate = 1.04;
        const timer = setTimeout(() => resolve(true), Math.max(4000, clean.length * 95));
        utt.onend = () => { clearTimeout(timer); resolve(true); };
        utt.onerror = () => { clearTimeout(timer); resolve(false); };
        if (myEpoch === this._epoch) window.speechSynthesis.speak(utt);
        else { clearTimeout(timer); resolve(false); }
      } catch {
        resolve(false);
      }
    });
  }
}
