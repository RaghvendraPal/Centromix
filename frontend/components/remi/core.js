// Remi's brain, with no browser in it: the wake word, what is read aloud, and the listening state machine. The page (index.html) gives it a
// speech recogniser, a voice and a way to send a command; the tests give it fakes.
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.RemiCore = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  // "remi", "hey remi", "hi remi", "ok remi": at the start of what was said, or after hey/hi/hello/ok (so a name said in passing, mid-sentence, does not wake it).
  const WAKE = /(?:(?:^|[^a-z])(?:hi|hey|hello|okay|ok)[\s,.!]*|^[\s,.!]*)(?:remi|remy|remie|remmy|ramey|ramy|rami)(?![a-z])/i; // the small speech model spells the name several ways
  const CANCEL = /^(?:cancel|never ?mind|forget it|stop)\b/i;

  /** null when the wake word is not in `text`; otherwise what was said after it ("Hey Remi, what is on my plate" -> "what is on my plate"). */
  function wake(text) {
    const m = WAKE.exec(text || '');
    if (!m) return null;
    return { rest: text.slice(m.index + m[0].length).replace(/^[\s,.!?:;-]+/, '').trim() };
  }

  const LISTEN_MS = 10000; // how long it waits for the first question after "Hey Remi"
  const FOLLOWUP_MS = 10000; // ... for a follow-up after an answer
  const ASK_MS = 8000; // ... after it has asked "any further commands?"
  const GREET_EVERY = 30 * 60 * 1000; // after half an hour of silence Remi greets again
  const greeting = (name) => (name ? `Hi ${name}, how can I help you?` : 'Hi, how can I help you?');

  /** The first name of a user: "Mahesh Anan" -> "Mahesh"; "ann.lee@x.com" -> "Ann". */
  function firstName(user) {
    const dn = ((user && user.display_name) || '').trim();
    if (dn) return dn.split(/\s+/)[0];
    const local = (((user && user.email) || '').split('@')[0] || '').split(/[._-]/)[0];
    return local ? local.charAt(0).toUpperCase() + local.slice(1) : '';
  }

  /** An answer as it should be read aloud: no markdown, no links or code, short. */
  function speakable(text, max = 420) {
    let t = String(text || '')
      .replace(/```[\s\S]*?```/g, ' ')
      .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
      .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
      .replace(/https?:\/\/\S+/g, 'a link')
      .replace(/`([^`]*)`/g, '$1')
      .replace(/^[ \t]{0,3}#{1,6}[ \t]*/gm, '')
      .replace(/^[ \t]*[-*+][ \t]+/gm, '')
      .replace(/^[ \t]*\d+\.[ \t]+/gm, '')
      .replace(/\|/g, ', ')
      .replace(/[*_~>]+/g, '')
      .replace(/\s*\n+\s*/g, '. ')
      .replace(/\.\s*\./g, '.')
      .replace(/\s+/g, ' ')
      .trim();
    if (t.length > max) {
      const cut = t.slice(0, max);
      const end = Math.max(cut.lastIndexOf('. '), cut.lastIndexOf('! '), cut.lastIndexOf('? '));
      t = (end > 80 ? cut.slice(0, end + 1) : cut.replace(/\s+\S*$/, '')) + ' I can show the rest on screen.';
    }
    return t;
  }

  /** An answer as the panel shows it: no markdown symbols (bold, links, headings, fences), but paragraphs and bullets kept. */
  function readable(text) {
    return String(text || '')
      .replace(/```\w*\n?([\s\S]*?)```/g, '$1')
      .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
      .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
      .replace(/^[ \t]{0,3}#{1,6}[ \t]*/gm, '')
      .replace(/(\*\*|__)(.+?)\1/g, '$2')
      .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?]|$)/g, '$1$2')
      .replace(/`([^`]*)`/g, '$1')
      .replace(/^[ \t]*[-*+][ \t]+/gm, '\u2022 ')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }

  /** What a recogniser event holds: the text of the newest result(s) and whether it is final. */
  function heard(ev) {
    let text = '';
    let final = false;
    for (let i = ev.resultIndex || 0; i < ev.results.length; i += 1) {
      text += ev.results[i][0].transcript;
      final = !!ev.results[i].isFinal;
    }
    return { text: text.trim(), final };
  }

  /**
   * deps: supported(), recognizer({continuous, interim}) -> {start, stop, abort, onresult, onend, onerror}, speak(text) -> Promise (resolves when
   * done or cancelled), cancelSpeech(), send({id, text}), onState(state, info), onHeard(text), setTimeout/clearTimeout (optional).
   * States: off, unsupported, denied, idle (listening for the wake word), greeting, listening, thinking, speaking, replied (shown, not spoken).
   */
  class Remi {
    constructor(deps) {
      this.d = deps;
      this.state = 'off';
      this.on = false;
      this.name = '';
      this.seq = 0;
      this.spokenId = null;
      this.hush = false;
      this.greetedAt = -Infinity; // the greeting is said once, not at every "Hey Remi"
      this.rec = null;
      this.timers = {};
      // called as plain functions: a browser's setTimeout refuses to run as a method of another object ("Illegal invocation")
      this.st = (fn, ms) => (deps.setTimeout || setTimeout)(fn, ms);
      this.ct = (id) => (deps.clearTimeout || clearTimeout)(id);
    }

    set(state, info) {
      this.state = state;
      this.d.onState(state, info || {});
    }

    timer(name, fn, ms) {
      this.clear(name);
      this.timers[name] = this.st(fn, ms);
    }

    clear(name) {
      if (this.timers[name]) this.ct(this.timers[name]);
      delete this.timers[name];
    }

    kill() {
      const r = this.rec;
      this.rec = null;
      this.clear('wake');
      this.clear('rewake');
      this.clear('listen');
      if (r) {
        r.onresult = r.onend = r.onerror = null;
        try { r.abort ? r.abort() : r.stop(); } catch (e) { /* already stopped */ }
      }
    }

    start() {
      if (!this.d.supported()) return this.set('unsupported');
      this.on = true;
      return this.wakeLoop();
    }

    stop() {
      this.on = false;
      this.kill();
      this.clear('think');
      this.d.cancelSpeech();
      this.set('off');
    }

    // ---- listening for the wake word, for ever (the browser ends a session now and then: it is started again) ----
    wakeLoop() {
      if (!this.on) return;
      this.kill();
      this.set('idle');
      const r = this.d.recognizer({ continuous: true, interim: true });
      this.rec = r;
      let pending = null;
      const fire = () => {
        if (this.rec !== r || !pending) return;
        const w = pending;
        pending = null;
        this.woke(w.rest);
      };
      r.onresult = (ev) => {
        if (this.rec !== r) return;
        const h = heard(ev);
        const hit = wake(h.text);
        if (!hit) return;
        pending = hit;
        this.d.onHeard(h.text);
        if (h.final) { this.clear('wake'); fire(); } else this.timer('wake', fire, 1200); // a pause after "hey remi" counts as the end
      };
      r.onend = () => {
        if (this.rec !== r) return;
        this.rec = null;
        this.timer('rewake', () => this.wakeLoop(), 250);
      };
      r.onerror = (e) => {
        if (this.rec !== r) return;
        if (e && (e.error === 'not-allowed' || e.error === 'service-not-allowed')) { this.on = false; this.kill(); this.set('denied'); }
      };
      try { r.start(); } catch (e) { this.timer('rewake', () => this.wakeLoop(), 1000); }
    }

    async woke(rest) {
      this.kill();
      if (rest && rest.split(/\s+/).length >= 2) return this.command(rest); // "Hey Remi, what is on my plate": no greeting, straight to the answer
      const now = (this.d.now || Date.now)();
      const before = this.d.greetedAt ? this.d.greetedAt() : this.greetedAt; // kept by the page for the browser session, so changing page does not greet again
      if (now - before < GREET_EVERY) return this.listen(LISTEN_MS, false); // already greeted a moment ago: no need to say it again, just listen
      this.greetedAt = now;
      if (this.d.setGreetedAt) this.d.setGreetedAt(now);
      this.set('greeting');
      this.hush = false;
      if (this.d.said) this.d.said(greeting(this.name)); // shown in the chat conversation too
      await this.d.speak(greeting(this.name));
      if (!this.on) return undefined;
      if (this.hush) { this.hush = false; return this.idleBack(''); }
      return this.listen(LISTEN_MS, false);
    }

    // ---- one question (or a follow-up after an answer) ----
    listen(ms, followup, stage = 0) {
      this.kill();
      this.set('listening', { followup });
      const r = this.d.recognizer({ continuous: false, interim: true });
      this.rec = r;
      let got = false;
      r.onresult = (ev) => {
        if (this.rec !== r) return;
        const h = heard(ev);
        this.d.onHeard(h.text);
        if (h.final && h.text) { got = true; this.clear('listen'); this.command(h.text); }
      };
      r.onend = () => {
        if (this.rec !== r) return;
        this.rec = null;
        if (!got) this.quiet(followup, stage);
      };
      r.onerror = (e) => {
        if (this.rec !== r) return;
        if (e && (e.error === 'not-allowed' || e.error === 'service-not-allowed')) { this.on = false; this.kill(); this.set('denied'); }
      };
      this.timer('listen', () => { if (this.rec === r && !got) { this.kill(); this.quiet(followup, stage); } }, ms);
      try { r.start(); } catch (e) { this.idleBack("I couldn't start listening"); }
    }

    // Nobody spoke. After an answer Remi waits, asks whether there is anything else, waits again, and only then goes on standby.
    async quiet(followup, stage) {
      if (!followup) return this.idleBack("I didn't catch that");
      if (!this.on) return undefined;
      this.hush = false;
      const line = stage === 1 ? 'Do you have any further commands for me?' : 'On standby. Call me if you need anything.';
      this.set('speaking', { text: line });
      if (this.d.said) this.d.said(line);
      await this.d.speak(line);
      if (!this.on) return undefined;
      if (this.hush || stage !== 1) { this.hush = false; return this.idleBack(''); }
      return this.listen(ASK_MS, true, 2);
    }

    command(text) {
      this.kill();
      const t = (text || '').trim();
      if (!t) return this.idleBack('');
      if (CANCEL.test(t)) return this.idleBack('Cancelled');
      this.seq += 1;
      const id = Date.now() * 1000 + (this.seq % 1000); // unique even after the page is reloaded
      this.set('thinking', { text: t, id });
      this.d.send({ id, text: t });
      this.timer('think', () => this.idleBack('No answer came back'), 120000);
      return undefined;
    }

    /** A typed question from the panel: the same path as a spoken one, answered on screen (and aloud when listening is on). */
    typed(text) {
      if (this.state === 'speaking') this.stopSpeaking();
      return this.command(text);
    }

    async reply(r) {
      if (!r || r.id == null || r.id === this.spokenId) return;
      this.spokenId = r.id;
      this.clear('think');
      if (!this.on) return this.set('replied', { text: r.text });
      this.set('speaking', { text: r.text });
      this.hush = false;
      await this.d.speak(speakable(r.text));
      if (!this.on) return undefined;
      if (this.hush) { this.hush = false; return this.idleBack(''); }
      return this.listen(FOLLOWUP_MS, true, 1); // a follow-up without the wake word
    }

    /** The Stop button while it is listening or waiting for an answer: forget this question and go back to the wake word. */
    abort() {
      this.d.cancelSpeech();
      this.kill();
      this.hush = false;
      this.idleBack('Stopped');
    }

    stopSpeaking() {
      this.hush = true;
      this.d.cancelSpeech();
    }

    idleBack(note) {
      this.clear('think');
      if (this.on) { this.wakeLoop(); if (note) this.set('idle', { note }); } else this.set('off', note ? { note } : {});
    }
  }


  // Which of this device's voices to read answers with. Novelty voices (macOS ships "Bad News", "Zarvox"...) and the robotic ones are never used;
  // the high-quality ("Premium", "Enhanced", "Siri") and the well-known natural voices come first.
  const NOVELTY = /^(albert|bad news|bahh|bells|boing|bubbles|cellos|deranged|good news|hysterical|jester|organ|superstar|trinoids|whisper|wobble|zarvox|fred|junior|ralph|kathy|agnes|bruce|vicki|victoria|eddy|flo|grandma|grandpa|reed|rocko|sandy|shelley)\b/i;
  const NATURAL = /\b(ava|samantha|allison|zoe|evan|nathan|tom|susan|daniel|karen|moira|serena|tessa|kate|oliver|jenny|aria)\b/i;
  function voiceScore(v, lang) {
    const name = v.name || '';
    if (NOVELTY.test(name)) return -100;
    let score = 0;
    if (/premium|enhanced|siri|neural/i.test(name)) score += 30;
    if (NATURAL.test(name)) score += 20;
    if (/compact/i.test(name)) score -= 5;
    const l = (v.lang || '').toLowerCase().replace('_', '-');
    if (l === lang) score += 10; else if (l.slice(0, 2) !== lang.slice(0, 2)) score -= 1000;
    return score;
  }
  function bestVoice(voices, lang) {
    const want = (lang || 'en-US').toLowerCase();
    const ranked = (voices || []).filter((v) => v.localService === true).map((v) => [voiceScore(v, want), v]).filter((p) => p[0] > -50).sort((a, b) => b[0] - a[0]);
    return ranked.length ? ranked[0][1] : null;
  }

  return { bestVoice, Remi, wake, greeting, firstName, speakable, readable, heard, CANCEL };
});
