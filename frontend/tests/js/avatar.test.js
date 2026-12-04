const test = require('node:test');
const assert = require('node:assert');
const { MOODS, moodFor, face } = require('../../components/remi/avatar.js');
const fs = require('fs');
const path = require('path');
const css = fs.readFileSync(path.join(__dirname, '../../components/remi/avatar.css'), 'utf8');

test('each state of the voice assistant has its own expression', () => {
  assert.strictEqual(moodFor('off'), 'sleep');
  assert.strictEqual(moodFor('idle'), 'idle');
  assert.strictEqual(moodFor('greeting'), 'greeting');
  assert.strictEqual(moodFor('listening'), 'listening');
  assert.strictEqual(moodFor('thinking'), 'thinking');
  assert.strictEqual(moodFor('speaking', { text: 'Here you go' }), 'speaking');
  assert.strictEqual(moodFor('replied', { text: 'Done' }), 'happy');
  assert.strictEqual(moodFor('denied'), 'sad');
  assert.strictEqual(moodFor('unsupported'), 'sleep'); // voice not set up: asleep, typing still works
});

test('something that needs a decision looks alert, and a missed question looks puzzled for a moment', () => {
  assert.strictEqual(moodFor('speaking', { text: 'I need your approval to move ABC-1' }), 'alert');
  assert.strictEqual(moodFor('replied', { text: 'I need your approval to move ABC-1' }), 'alert');
  assert.strictEqual(moodFor('idle', { note: "I didn't catch that" }), 'confused');
  assert.strictEqual(moodFor('idle', { note: 'No answer came back' }), 'confused');
  assert.strictEqual(moodFor('idle', { note: 'Cancelled' }), 'idle');
});

test('every expression the code can ask for exists in the stylesheet and in the list', () => {
  for (const state of ['off', 'idle', 'greeting', 'listening', 'thinking', 'speaking', 'replied', 'denied', 'unsupported']) assert.ok(MOODS.includes(moodFor(state, {})), state);
  for (const m of MOODS) assert.ok(css.includes(`[data-mood=${m}]`), `${m} has no style`);
});

test('the face is one svg that can be used twice on a page without clashing ids', () => {
  const a = face('a');
  const b = face('b');
  assert.ok(a.startsWith('<svg') && a.includes('data-mood="idle"'));
  assert.ok(a.includes('id="hga"') && b.includes('id="hgb"') && !b.includes('id="hga"'));
  for (const part of ['eye l', 'eye r', 'm-soft', 'm-smile', 'm-o', 'm-talk', 'm-frown', 'm-side', 'm-gasp', 'arc-happy', 'arc-sleep', 'thought', 'qm', 'ex', 'zz', 'spark', 'ears', 'brow l']) assert.ok(a.includes(part), part);
});

test('people who prefer less motion get a still face', () => {
  assert.ok(css.includes('prefers-reduced-motion') && css.includes('animation:none'));
});
