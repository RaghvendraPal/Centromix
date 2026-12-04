// Remi's face: an animated vector character that changes expression with what is happening. Pure SVG + CSS (see avatar.css), so it is
// sharp at any size, tiny, and works offline. `face(uid)` returns the markup; set `data-mood` on the <svg> to change the expression.
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.RemiAvatar = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  const MOODS = ['idle', 'greeting', 'listening', 'thinking', 'speaking', 'happy', 'confused', 'alert', 'sad', 'sleep'];

  /** Which expression goes with which state of the voice assistant. */
  function moodFor(state, info) {
    const i = info || {};
    if (state === 'greeting') return 'greeting';
    if (state === 'listening') return 'listening';
    if (state === 'thinking') return 'thinking';
    if (state === 'speaking') return /approv/i.test(i.text || '') ? 'alert' : 'speaking';
    if (state === 'replied') return /approv/i.test(i.text || '') ? 'alert' : 'happy';
    if (state === 'denied') return 'sad';
    if (state === 'idle') return /catch|came back|couldn't/i.test(i.note || '') ? 'confused' : 'idle';
    return 'sleep'; // off, or voice not set up
  }

  function face(uid) {
    const u = String(uid);
    return `<svg class="face" viewBox="0 0 100 100" role="img" aria-label="Remi" data-mood="idle">
<defs>
<radialGradient id="hg${u}" cx="35%" cy="28%" r="80%"><stop offset="0" stop-color="#6FD6F7"/><stop offset=".45" stop-color="#0B8FD9"/><stop offset="1" stop-color="#0D274D"/></radialGradient>
<linearGradient id="vg${u}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#10264A"/><stop offset="1" stop-color="#07142B"/></linearGradient>
<filter id="gl${u}" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="1.4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
</defs>
<circle class="halo" cx="50" cy="50" r="47" fill="none" stroke="#7FDCF5" stroke-width="1.6"/>
<g class="head">
<circle cx="50" cy="50" r="40" fill="url(#hg${u})"/>
<ellipse cx="38" cy="29" rx="16" ry="9" fill="#fff" opacity=".22" transform="rotate(-25 38 29)"/>
<rect x="22" y="33" width="56" height="37" rx="18" fill="url(#vg${u})"/>
<g class="ears" fill="none" stroke="#7FDCF5" stroke-width="2" stroke-linecap="round"><path class="e1" d="M15 42 Q11 51 15 60"/><path class="e2" d="M85 42 Q89 51 85 60"/></g>
<g class="eyes" fill="#7FDCF5" filter="url(#gl${u})"><rect class="eye l" x="33" y="42" width="9" height="13" rx="4.5"/><rect class="eye r" x="58" y="42" width="9" height="13" rx="4.5"/></g>
<g class="arcs" fill="none" stroke="#7FDCF5" stroke-width="3.4" stroke-linecap="round" filter="url(#gl${u})"><path class="arc-happy" d="M33 52 Q37.5 43 42 52 M58 52 Q62.5 43 67 52"/><path class="arc-sleep" d="M33 48 Q37.5 55 42 48 M58 48 Q62.5 55 67 48"/></g>
<g class="brows" stroke="#7FDCF5" stroke-width="2.6" stroke-linecap="round"><line class="brow l" x1="33" y1="38" x2="42" y2="38"/><line class="brow r" x1="58" y1="38" x2="67" y2="38"/></g>
<g class="mouths" fill="none" stroke="#7FDCF5" stroke-width="3" stroke-linecap="round" filter="url(#gl${u})">
<path class="m m-soft" d="M43 61 Q50 65 57 61"/><path class="m m-smile" d="M40 60 Q50 71 60 60"/><ellipse class="m m-o" cx="50" cy="62" rx="3.2" ry="3.6"/>
<ellipse class="m m-talk" cx="50" cy="62" rx="5.2" ry="4.6" fill="#7FDCF5" stroke="none"/><path class="m m-frown" d="M43 65 Q50 58 57 65"/><path class="m m-side" d="M43 62 Q47 58.5 51 62 T58 60.5"/><ellipse class="m m-gasp" cx="50" cy="63" rx="4.5" ry="5.6"/>
</g>
</g>
<g class="extras" fill="#7FDCF5">
<g class="thought"><circle cx="78" cy="21" r="2.4"/><circle cx="85" cy="14" r="3.1"/><circle cx="92" cy="7" r="3.9"/></g>
<text class="mark qm" x="79" y="24" font-size="20" font-weight="700" font-family="Helvetica,Arial,sans-serif">?</text>
<text class="mark ex" x="82" y="24" font-size="20" font-weight="700" font-family="Helvetica,Arial,sans-serif" fill="#FFC857">!</text>
<text class="mark zz" x="76" y="22" font-size="14" font-weight="700" font-family="Helvetica,Arial,sans-serif">z</text>
<g class="spark"><path class="s1" d="M84 16 l1.6 4 4 1.6 -4 1.6 -1.6 4 -1.6 -4 -4 -1.6 4 -1.6z"/><path class="s2" d="M14 20 l1.2 3 3 1.2 -3 1.2 -1.2 3 -1.2 -3 -3 -1.2 3 -1.2z"/><path class="s3" d="M88 66 l1 2.4 2.4 1 -2.4 1 -1 2.4 -1 -2.4 -2.4 -1 2.4 -1z"/></g>
</g></svg>`;
  }

  return { MOODS, moodFor, face };
});
