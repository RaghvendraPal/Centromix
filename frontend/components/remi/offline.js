/*
 * Remi on-device speech recogniser (optional).
 *
 * Nothing third-party ships with the hub. If an administrator places a vosk-browser build at ./vendor/vosk.js and a
 * Vosk model archive (tar.gz) at ./vendor/model.tar.gz, Remi can listen. Audio is decoded by WebAssembly inside this
 * page: it is never sent to Google, Microsoft or any other service. Without those files `ready` stays false and Remi
 * is typing-only.
 *
 * Exposes window.RemiOffline: { ready, init(), recognizer({continuous, interim}), source, aliases, state }
 * The recogniser has the shape core.js expects: start/stop/abort and onresult/onend/onerror (Web-Speech-like events).
 */
(function (root) {
  'use strict';

  const LIB = 'vendor/vosk.js';
  const MODEL = 'vendor/model.tar.gz';
  const SILENCE_MS = 30000; // safety net only: the assistant decides how long to wait (it stops the recogniser itself)

  const Off = {
    ready: false,
    state: 'idle', // idle | loading | ready | missing | failed
    model: null,
    // [[RegExp, replacement]] applied to transcripts to fix systematic mishearings of "remi"
    aliases: [
      [/^pi(?= (?:remi|remy|ramey))/i, 'hi'], // "hi" is often heard as "pi"
    ],
    // Audio source: async () => ({ sampleRate, subscribe(cb(Float32Array)), close() }). The default is the microphone.
    source: null,
    onchange: null,
  };

  function set(state) {
    Off.state = state;
    Off.ready = state === 'ready';
    if (Off.onchange) { try { Off.onchange(Off); } catch (e) { /* listener failed */ } }
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const s = root.document.createElement('script');
      s.src = src;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error('missing ' + src));
      root.document.head.appendChild(s);
    });
  }

  async function exists(url) {
    try { return (await root.fetch(url, { method: 'HEAD' })).ok; } catch (e) { return false; }
  }

  let loading = null;
  Off.init = function init(opts) {
    if (loading) return loading;
    const o = opts || {};
    loading = (async () => {
      if (o.model) { Off.model = o.model; set('ready'); return true; } // injected (tests)
      if (!(await exists(MODEL)) || !(await exists(LIB))) { set('missing'); return false; }
      set('loading');
      try {
        if (!root.Vosk) await loadScript(LIB);
        Off.model = await root.Vosk.createModel(new URL(MODEL, root.document.baseURI).href); // absolute: the engine runs in a blob: worker
        set('ready');
        return true;
      } catch (e) {
        set('failed');
        return false;
      }
    })();
    return loading;
  };

  // Opens one input and says whether it carries any signal. A Bluetooth headset that is connected but not "talking" yields digital silence.
  async function openInput(deviceId) {
    const audio = { channelCount: 1, echoCancellation: true, noiseSuppression: true };
    if (deviceId) audio.deviceId = { exact: deviceId };
    const stream = await root.navigator.mediaDevices.getUserMedia({ audio });
    const ctx = new (root.AudioContext || root.webkitAudioContext)();
    if (ctx.state === 'suspended') ctx.resume().catch(() => {}); // started without a click: the browser may hold it until the page is used
    const src = ctx.createMediaStreamSource(stream);
    const an = ctx.createAnalyser();
    src.connect(an);
    const buf = new Float32Array(an.fftSize);
    let peak = 0;
    for (let i = 0; i < 8; i += 1) { // about 0.8 s
      await new Promise((r) => setTimeout(r, 100));
      an.getFloatTimeDomainData(buf);
      for (let k = 0; k < buf.length; k += 1) peak = Math.max(peak, Math.abs(buf[k]));
    }
    src.disconnect(an);
    return { stream, ctx, src, peak };
  }

  // The model is trained on 16 kHz audio: whatever the device delivers is averaged down to that before it is handed over.
  const RATE = 16000;
  function resample(samples, from) {
    if (from === RATE) return samples;
    const ratio = from / RATE;
    const out = new Float32Array(Math.floor(samples.length / ratio));
    for (let i = 0; i < out.length; i += 1) {
      const a = Math.floor(i * ratio);
      const b = Math.max(a + 1, Math.min(samples.length, Math.floor((i + 1) * ratio)));
      let sum = 0;
      for (let k = a; k < b; k += 1) sum += samples[k];
      out[i] = sum / (b - a);
    }
    return out;
  }

  let goodInput = ''; // deviceId of the input that worked last time
  async function micSource() {
    let found = await openInput(goodInput);
    if (found.peak === 0) { // silent: try the other inputs (the default may be a headset that is not sending sound)
      const all = (await root.navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default' && d.deviceId !== 'communications');
      for (const d of all) {
        found.stream.getTracks().forEach((t) => t.stop());
        found.ctx.close();
        try { found = await openInput(d.deviceId); } catch (e) { continue; }
        if (found.peak > 0) break;
      }
    }
    Off.input = { label: found.stream.getAudioTracks()[0].label, peak: found.peak, rate: found.ctx.sampleRate }; // for diagnostics
    goodInput = found.peak > 0 ? (found.stream.getAudioTracks()[0].getSettings().deviceId || '') : '';
    const { stream, ctx, src } = found;
    const node = ctx.createScriptProcessor(4096, 1, 1);
    src.connect(node);
    node.connect(ctx.destination);
    return {
      sampleRate: ctx.sampleRate,
      subscribe(cb) { node.onaudioprocess = (e) => cb(new Float32Array(e.inputBuffer.getChannelData(0))); },
      close() {
        try { node.onaudioprocess = null; node.disconnect(); src.disconnect(); } catch (e) { /* closed */ }
        stream.getTracks().forEach((t) => t.stop());
        ctx.close();
      },
    };
  }

  function fix(text) {
    let t = text || '';
    Off.aliases.forEach((a) => { t = t.replace(a[0], a[1]); });
    return t;
  }

  Off.recognizer = function recognizer(opts) {
    const o = opts || {};
    const r = { onresult: null, onend: null, onerror: null };
    let rec = null;
    let src = null;
    let done = false;
    let timer = null;
    let idx = 0; // index of the next final result, so each event carries a growing results list like Web Speech

    const emit = (text, isFinal) => {
      if (done || !r.onresult) return;
      const results = [];
      results[idx] = [{ transcript: fix(text) }];
      results[idx].isFinal = isFinal;
      r.onresult({ resultIndex: idx, results });
      if (isFinal) idx += 1;
    };
    const finish = () => {
      if (done) return;
      done = true;
      if (timer) clearTimeout(timer);
      try { if (src) src.close(); } catch (e) { /* closed */ }
      try { if (rec) rec.remove(); } catch (e) { /* removed */ }
      if (r.onend) r.onend();
    };

    r.start = function start() {
      if (!Off.ready) throw new Error('on-device speech model is not loaded');
      (Off.source || micSource)().then((s) => {
        if (done) { s.close(); return; }
        src = s;
        rec = new Off.model.KaldiRecognizer(RATE);
        rec.on('partialresult', (m) => { if (o.interim && m.result && m.result.partial) emit(m.result.partial, false); });
        rec.on('result', (m) => {
          const text = ((m.result && m.result.text) || '').trim();
          if (!text) return;
          emit(text, true);
          if (!o.continuous) finish();
        });
        s.subscribe((samples) => { if (!done) { try { rec.acceptWaveformFloat(resample(samples, s.sampleRate), RATE); } catch (e) { /* recogniser closed */ } } });
        if (!o.continuous) timer = setTimeout(finish, SILENCE_MS);
      }).catch((e) => {
        if (r.onerror) r.onerror({ error: e && (e.name === 'NotAllowedError' || e.name === 'SecurityError') ? 'not-allowed' : 'audio-capture' });
        finish();
      });
    };
    r.stop = function stop() {
      if (rec && !done) { try { rec.retrieveFinalResult(); } catch (e) { /* nothing to flush */ } }
      setTimeout(finish, 200);
    };
    r.abort = function abort() { finish(); };
    return r;
  };

  root.RemiOffline = Off;
}(typeof window !== 'undefined' ? window : globalThis));
