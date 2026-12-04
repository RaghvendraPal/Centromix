const test = require('node:test');
const assert = require('node:assert');
const { Remi, wake, greeting, firstName, speakable, readable, heard, bestVoice } = require('../../components/remi/core.js');

// ---- fakes: a recogniser we can speak into, a voice, and a clock we can move ----
function world() {
  const log = { states: [], heard: [], sent: [], said: [], recs: [], cancelled: 0 };
  let now = 0; let nextId = 1; const pending = new Map();
  const clock = {
    setTimeout: (fn, ms) => { const id = nextId++; pending.set(id, { fn, at: now + ms }); return id; },
    clearTimeout: (id) => pending.delete(id),
    now: () => now,
    advance(ms) { const end = now + ms; for (;;) { const due = [...pending.entries()].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0]; if (!due) break; pending.delete(due[0]); now = due[1].at; due[1].fn(); } now = end; },
  };
  let speakDone = null;
  const deps = {
    supported: () => true,
    recognizer: (opts) => { const r = { opts, started: false, stopped: false, start() { this.started = true; }, stop() { this.stopped = true; }, abort() { this.stopped = true; } }; log.recs.push(r); return r; },
    speak: (t) => new Promise((res) => { log.said.push(t); speakDone = res; }),
    cancelSpeech: () => { log.cancelled += 1; if (speakDone) speakDone(); },
    send: (c) => log.sent.push(c),
    onState: (s, i) => log.states.push([s, i]),
    onHeard: (t) => log.heard.push(t),
    setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout, now: clock.now,
  };
  const remi = new Remi(deps);
  remi.setName = (n) => { remi.name = n; };
  const say = (rec, text, final = true) => rec.onresult({ resultIndex: 0, results: [{ 0: { transcript: text }, isFinal: final, length: 1 }] });
  const last = () => log.recs[log.recs.length - 1];
  const states = () => log.states.map((s) => s[0]);
  const done = () => { const f = speakDone; speakDone = null; if (f) f(); return new Promise((r) => setImmediate(r)); };
  return { remi, log, clock, say, last, states, done };
}

test('the wake word: remi, hey remi, hi remi, ok remi, in any case, at the start or after a greeting, but not a mid-sentence mention', () => {
  for (const t of ['remi', 'Remi', 'hey remi', 'Hey, Remi!', 'hi remi', 'hello remi', 'okay remi', 'OK Remi', 'well hey remi there', 'remi what is up', 'hey remy', 'okay ramey', 'ramey what is on my plate']) assert.ok(wake(t), t);
  for (const t of ['remix', 'remind me later', 'what is on my plate', '', 'I asked remi yesterday', 'tell remi to wait']) assert.strictEqual(wake(t), null, t);
  assert.strictEqual(wake('Hey Remi').rest, '');
  assert.strictEqual(wake('Hey Remi, what is on my plate today?').rest, 'what is on my plate today?');
});

test('the greeting carries the first name', () => {
  assert.strictEqual(greeting('Mahesh'), 'Hi Mahesh, how can I help you?');
  assert.strictEqual(greeting(''), 'Hi, how can I help you?');
  assert.strictEqual(firstName({ display_name: 'Mahesh Anan', email: 'm@x.com' }), 'Mahesh');
  assert.strictEqual(firstName({ display_name: '', email: 'ann.lee@x.com' }), 'Ann');
  assert.strictEqual(firstName({ email: 'bo_k@x.com' }), 'Bo');
  assert.strictEqual(firstName({}), '');
});

test('what is read aloud has no markdown, links or code, and is kept short', () => {
  const md = '## Summary\n\n- **Two** issues are due\n- see [the board](https://x.example/b)\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```js\nsecret()\n```\nDone `now`.';
  const out = speakable(md);
  for (const bad of ['#', '**', 'https://', '```', 'secret()', '`', '](']) assert.ok(!out.includes(bad), bad);
  assert.ok(out.includes('Two issues are due') && out.includes('the board') && out.includes('Done now.'));
  const long = Array.from({ length: 40 }, (_, i) => `Sentence number ${i} is here.`).join(' ');
  const cut = speakable(long);
  assert.ok(cut.length < 520 && cut.endsWith('I can show the rest on screen.'));
  assert.strictEqual(speakable('a bare link https://x.example/very/long here'), 'a bare link a link here');
});

test('heard reads the newest result of a recogniser event', () => {
  assert.deepStrictEqual(heard({ resultIndex: 1, results: [{ 0: { transcript: 'old' }, isFinal: true }, { 0: { transcript: ' hey remi ' }, isFinal: false }] }), { text: 'hey remi', final: false });
});

test('hey remi -> greeting by name -> question -> answer read aloud -> follow-up -> back to listening for the wake word', async () => {
  const w = world();
  w.remi.setName('Mahesh');
  w.remi.start();
  assert.deepStrictEqual(w.states(), ['idle']);
  assert.deepStrictEqual(w.last().opts, { continuous: true, interim: true });
  w.say(w.last(), 'hey remi', true);
  assert.strictEqual(w.states().at(-1), 'greeting');
  assert.deepStrictEqual(w.log.said, ['Hi Mahesh, how can I help you?']);
  await w.done();
  assert.strictEqual(w.states().at(-1), 'listening');
  assert.deepStrictEqual(w.last().opts, { continuous: false, interim: true });
  w.say(w.last(), 'what needs my attention', true);
  assert.strictEqual(w.states().at(-1), 'thinking');
  assert.strictEqual(w.log.sent.length, 1);
  assert.strictEqual(w.log.sent[0].text, 'what needs my attention');
  const answer = w.remi.reply({ id: w.log.sent[0].id, text: '**Three** things need you.' });
  assert.deepStrictEqual(w.log.said.at(-1), 'Three things need you.');
  await w.done();
  await answer;
  assert.deepStrictEqual(w.log.states.at(-1), ['listening', { followup: true }]); // a follow-up without the wake word
  w.clock.advance(5000);
  assert.strictEqual(w.states().at(-1), 'listening'); // it waits: a few seconds of silence do not end the conversation
});

test('after an answer, silence: it asks for further commands, waits, then goes on standby', async () => {
  const w = world();
  w.remi.setName('Mahesh');
  w.remi.start();
  w.say(w.last(), 'hey remi what needs my attention', true);
  const answer = w.remi.reply({ id: w.log.sent[0].id, text: 'Three things.' });
  await w.done(); await answer;
  assert.deepStrictEqual(w.log.states.at(-1), ['listening', { followup: true }]);
  w.clock.advance(10100); // nobody says anything
  assert.strictEqual(w.log.said.at(-1), 'Do you have any further commands for me?');
  await w.done();
  assert.deepStrictEqual(w.log.states.at(-1), ['listening', { followup: true }]); // still waiting, no wake word needed
  w.say(w.last(), 'and my meetings', true); // a reply to the question continues the conversation
  assert.strictEqual(w.states().at(-1), 'thinking');
});

test('silence after "any further commands?" ends with standby and the wake word again', async () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'remi what is on my plate', true);
  const answer = w.remi.reply({ id: w.log.sent[0].id, text: 'Nothing.' });
  await w.done(); await answer;
  w.clock.advance(10100);
  await w.done();
  w.clock.advance(8100);
  assert.strictEqual(w.log.said.at(-1), 'On standby. Call me if you need anything.');
  await w.done();
  assert.strictEqual(w.states().at(-1), 'idle');
  assert.deepStrictEqual(w.last().opts, { continuous: true, interim: true }); // "Hey Remi" wakes it again
});

test('a command said with the wake word skips the greeting', () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'hey remi what is on my plate', true);
  assert.deepStrictEqual(w.log.said, []);
  assert.strictEqual(w.log.sent[0].text, 'what is on my plate');
  assert.strictEqual(w.states().at(-1), 'thinking');
});

test('a pause after "hey remi" counts as the end, and an interim guess does not fire on its own', () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'hey remi', false);
  assert.strictEqual(w.states().at(-1), 'idle'); // not yet: maybe more is coming
  w.clock.advance(1300);
  assert.strictEqual(w.states().at(-1), 'greeting');
});

test('the browser ending a listening session just starts a new one', () => {
  const w = world();
  w.remi.start();
  const first = w.last();
  first.onend();
  w.clock.advance(300);
  assert.strictEqual(w.log.recs.length, 2);
  assert.notStrictEqual(w.last(), first);
  assert.ok(w.last().started);
});

test('nobody speaks after the greeting: it says so and goes back to the wake word', async () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'remi', true);
  await w.done();
  w.clock.advance(10100);
  assert.deepStrictEqual(w.log.states.at(-1), ['idle', { note: "I didn't catch that" }]);
});

test('cancel, never mind and stop end the conversation without asking anything', async () => {
  for (const word of ['cancel', 'never mind', 'Stop', 'forget it please']) {
    const w = world();
    w.remi.start();
    w.say(w.last(), 'remi', true);
    await w.done();
    w.say(w.last(), word, true);
    assert.strictEqual(w.log.sent.length, 0, word);
    assert.deepStrictEqual(w.log.states.at(-1), ['idle', { note: 'Cancelled' }]);
  }
});

test('a refused microphone is reported once and nothing keeps retrying', () => {
  const w = world();
  w.remi.start();
  w.last().onerror({ error: 'not-allowed' });
  assert.strictEqual(w.states().at(-1), 'denied');
  const n = w.log.recs.length;
  w.clock.advance(5000);
  assert.strictEqual(w.log.recs.length, n);
});

test('stop switches everything off, silences the voice and ignores a late answer', async () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'hey remi what time is it', true);
  w.remi.stop();
  assert.strictEqual(w.states().at(-1), 'off');
  assert.strictEqual(w.log.cancelled, 1);
  await w.remi.reply({ id: 5, text: 'late' });
  assert.deepStrictEqual(w.log.said, []); // listening is off: the text is shown but not spoken
  assert.deepStrictEqual(w.log.states.at(-1), ['replied', { text: 'late' }]);
});

test('a browser without speech recognition says so', () => {
  const w = world();
  w.remi.d.supported = () => false;
  w.remi.start();
  assert.strictEqual(w.states().at(-1), 'unsupported');
});

test('the same answer is never read twice, and ids stay unique across reloads', async () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'hey remi one two', true);
  const a = w.log.sent[0].id;
  const first = w.remi.reply({ id: a, text: 'First.' });
  await w.done();
  await first;
  await w.remi.reply({ id: a, text: 'First.' }); // the same id again: ignored, so it returns at once
  assert.strictEqual(w.log.said.filter((t) => t === 'First.').length, 1);
  const w2 = world();
  w2.remi.start();
  w2.say(w2.last(), 'hey remi one two', true);
  assert.ok(w2.log.sent[0].id > 1e12); // time based: a reloaded page never repeats an id the server has seen
});

test('stopping the voice while it answers returns to the wake word without a follow-up', async () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'hey remi what is up', true);
  const p = w.remi.reply({ id: 7, text: 'A long answer.' });
  w.remi.stopSpeaking();
  await p;
  assert.strictEqual(w.states().at(-1), 'idle');
  assert.deepStrictEqual(w.last().opts, { continuous: true, interim: true });
});

test('a typed question works with the microphone off and is answered on screen', async () => {
  const w = world();
  w.remi.typed('how many issues are open');
  assert.strictEqual(w.log.sent[0].text, 'how many issues are open');
  await w.remi.reply({ id: w.log.sent[0].id, text: 'Seven.' });
  assert.deepStrictEqual(w.log.said, []);
  assert.deepStrictEqual(w.log.states.at(-1), ['replied', { text: 'Seven.' }]);
});

test('no answer within two minutes: it gives up and says so', () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'hey remi what is up', true);
  w.clock.advance(121000);
  assert.deepStrictEqual(w.log.states.at(-1), ['idle', { note: 'No answer came back' }]);
});

test('the Stop button while listening forgets the question and returns to the wake word', () => {
  const w = world();
  w.remi.start();
  w.say(w.last(), 'remi', true);
  w.remi.abort();
  assert.deepStrictEqual(w.log.states.at(-1), ['idle', { note: 'Stopped' }]);
  assert.deepStrictEqual(w.last().opts, { continuous: true, interim: true });
  assert.strictEqual(w.log.sent.length, 0);
});

test('with the real global timers (no fake clock) it still works: the browser needs them called as plain functions', async () => {
  const states = [];
  const recs = [];
  const remi = new Remi({
    supported: () => true, recognizer: () => { const r = { start() {}, stop() {}, abort() {} }; recs.push(r); return r; },
    speak: () => Promise.resolve(), cancelSpeech() {}, send() {}, onState: (s) => states.push(s), onHeard() {},
  });
  remi.start();
  recs[0].onresult({ resultIndex: 0, results: [{ 0: { transcript: 'hey remi what is up' }, isFinal: true }] }); // sets a timer and clears others
  recs[recs.length - 1].onend && recs[recs.length - 1].onend();
  remi.stop(); // clears every timer
  assert.strictEqual(states.at(-1), 'off');
  const orig = global.setTimeout;
  global.setTimeout = function (fn, ms) { if (this !== undefined && this !== global && this !== globalThis) throw new TypeError('Illegal invocation'); return orig(fn, ms); };
  try {
    const o2 = new Remi({ supported: () => true, recognizer: () => ({ start() {}, stop() {}, abort() {} }), speak: () => Promise.resolve(), cancelSpeech() {}, send() {}, onState() {}, onHeard() {} });
    o2.timer('x', () => {}, 10);
    o2.clear('x');
  } finally { global.setTimeout = orig; }
});

test('the panel shows an answer without markdown symbols but keeps its paragraphs and bullets', () => {
  const md = '## Today\n\nYou have **three** things: see [org/alpha#7](https://x/y).\n\n\n\n- first *point*\n- second `code`\n\n```\nraw\n```';
  const out = readable(md);
  assert.strictEqual(out, 'Today\n\nYou have three things: see org/alpha#7.\n\n\u2022 first point\n\u2022 second code\n\nraw');
  assert.strictEqual(readable(null), '');
  assert.strictEqual(readable('a snake_case_name and 2 * 3 stay'), 'a snake_case_name and 2 * 3 stay');
});

test('the best local voice is chosen: natural ones first, novelty and online voices never', () => {
  const v = (name, lang, local = true) => ({ name, lang, localService: local });
  const voices = [v('Zarvox', 'en-US'), v('Albert', 'en-US'), v('Alex', 'en-US'), v('Samantha', 'en-US'), v('Ava (Premium)', 'en-US'), v('Google US English', 'en-US', false), v('Daniel', 'en-GB'), v('Amelie', 'fr-CA')];
  assert.equal(bestVoice(voices, 'en-US').name, 'Ava (Premium)');
  assert.equal(bestVoice(voices.filter((x) => !/Ava/.test(x.name)), 'en-US').name, 'Samantha');
  assert.equal(bestVoice([v('Zarvox', 'en-US'), v('Google US English', 'en-US', false)], 'en-US'), null);
  assert.equal(bestVoice(voices, 'fr-CA').name, 'Amelie');
});

test('the greeting is said once: a second "Hey Remi" soon after just listens, and half an hour later it greets again', async () => {
  const w = world();
  w.remi.setName('Mahesh');
  w.remi.start();
  w.say(w.last(), 'hey remi', true);
  await w.done();
  assert.strictEqual(w.log.said.length, 1);
  w.clock.advance(20000); // back to the wake word
  w.say(w.last(), 'hey remi', true);
  assert.strictEqual(w.log.said.length, 1); // not greeted again
  assert.strictEqual(w.states().at(-1), 'listening');
  w.clock.advance(31 * 60 * 1000);
  w.say(w.last(), 'hey remi', true);
  assert.strictEqual(w.log.said.length, 2);
  assert.strictEqual(w.states().at(-1), 'greeting');
});

test('the greeting time can be kept by the page, so a page change does not greet again', async () => {
  const w = world();
  let kept = -Infinity;
  w.remi.d.greetedAt = () => kept;
  w.remi.d.setGreetedAt = (t) => { kept = t; };
  w.remi.start();
  w.say(w.last(), 'hey remi', true);
  await w.done();
  assert.strictEqual(w.log.said.length, 1);
  const again = world(); // a new page: a new Remi, but the same browser session
  again.remi.d.greetedAt = () => kept;
  again.remi.d.setGreetedAt = (t) => { kept = t; };
  again.remi.start();
  again.say(again.last(), 'hey remi', true);
  assert.strictEqual(again.log.said.length, 0);
  assert.strictEqual(again.states().at(-1), 'listening');
});
