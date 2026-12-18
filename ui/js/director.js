// Which clip ORION's body plays, and when: the one place that decides it.
//
// The body has one looping clip (animator.js "base") and clips played once over it. This file chooses them from what
// ORION is doing, so the movement means something:
//
//   working     Only for real work: while a task of his runs in the foreground for more than a moment (a tool at work,
//               the satellite in the HUD), or when he has been thinking for a long while, he takes out his tablet and
//               types on it (the texting clip, with the tablet of ui/js/tablet.js in his hands); when he starts to
//               speak, or is done, he puts it away. Ordinary thinking before an answer does NOT bring it out: the
//               owner found the tablet coming out after everything he said tiresome (26 Nov 2026).
//   nod         A nod of the head (the animator's own, added over whatever he is doing): once when the owner has said
//               something, as "heard"; small ones now and then while the owner is still talking; twice with a reply
//               that begins with a yes.
//   eyes        Narrowed while he thinks, wide for a moment when he is spoken to or surprised (embodiment.js `look`);
//               the body narrows and widens them a little by itself the rest of the time.
//   stretch     Left alone for a while he stretches his arms, at a time of his own choosing (never while busy).
//   no          A reply that says no ("I can't", "No, sir", "unfortunately ...") comes with a slow shake of the head.
//   dismiss     Something waved away: Stop pressed, a task cancelled, the owner saying "never mind" / "forget it".
//   defeat      A task that failed, or a reply that ended in an error: hands to his head.
//   salute      An order taken ("Right away, sir", "Yes, sir"), and once when his body first stands.
//
// Any of them can also be asked for by name (ORION's hud_gesture tool, "salute", "stretch your arms"), and a reply
// brings its own (gesture tags timed to its words, core3d.js cueAt). A gesture that is asked for while another is
// still under way WAITS for it to finish: they are played one after the other, never one cutting the other short. A
// gesture timed to a word is dropped instead if its turn comes more than LATE seconds after the word. The ones ORION
// comes up with himself never queue: never two at once, never the same one twice within a few seconds. While the
// camera moves the body (mirror mode) nothing here plays.
const WORK = 'texting-while-standing', IDLE = 'idle';
const TASK_SHOWS = 1.2;          // seconds a foreground task must have run before the tablet comes out
const LONG_THOUGHT = 8;          // seconds of thinking with no task that bring it out all the same
const LATE = 2.5;                // seconds a gesture timed to a word may wait for the one before it
const WAITS = 20;                // ... and one asked for by name
// the eyes that go with a gesture: [look, seconds]
const LOOKS = { 'surprised-finding': ['wide', 2.6], thinking: ['narrow', 3.4], 'thoughtful-head-shake': ['narrow', 2.2], defeat: ['narrow', 2.6],
  'talking-asking-two-hands': ['wide', 1.6], greeting: ['wide', 1.4], 'shaking-head-no': ['narrow', 1.5] };
export const CUES = { no: 'thoughtful-head-shake', dismiss: 'dismissing-gesture', salute: 'salute', defeat: 'defeat', stretch: 'arm-stretching' };

// What a reply's first words say about it. Tested against the start of the reply only: "no" in the middle of a
// sentence is not a refusal.
const SAYS_NO = /^\s*(no[,.! ]|i can(?:no|')t\b|i cannot\b|i'?m afraid\b|i am afraid\b|unfortunately\b|i'?m unable\b|i am unable\b|that(?:'s| is) not possible|i do not have|i don'?t have|sorry,? (?:sir,? )?(?:but )?i can)/i;
const TAKES_ORDER = /^\s*(yes,? sir|right away|at once|on it\b|certainly,? sir|of course,? sir|understood|as you wish|consider it done|very well,? sir)/i;
const SAYS_YES = /^\s*(yes\b|yeah\b|sure\b|certainly\b|of course\b|indeed\b|exactly\b|correct\b|absolutely\b|right[,.!]|okay\b|ok\b|got it\b|that(?:'s| is) (?:right|correct)|i agree\b|good (?:idea|point|question))/i;
const WAVES_AWAY = /\b(never ?mind|forget (?:it|that|about it)|cancel (?:that|it)|drop it|not now|leave it|scratch that)\b/i;

export function createDirector(emb) {
  let clock = 0, thinking = 0, calm = 9, busy = 0, alone = 0, listening = 0, nextNod = 3, nextStretch = 45 + Math.random() * 60, greeted = false;
  const last = {}, queue = [];
  const has = clip => emb.clips.includes(clip);
  const start = (clip, name) => {
    if (!emb.play(clip)) return false;
    last[name] = clock; alone = 0;
    if (LOOKS[clip]) emb.look?.(...LOOKS[clip]);                    // the face goes with the gesture
    return true;
  };
  /**
   * Play the clip of a cue (or a clip by its own name). asked = the owner or ORION asked for it by name; timed = it
   * belongs to a word being spoken. True when it plays now or will, after the gesture under way.
   */
  function cue(name, { asked = false, timed = false } = {}) {
    const clip = CUES[name] || name;
    if (!has(clip) || emb.mirroring) return false;
    if (!asked && (emb.playing || queue.length || clock - (last[name] ?? -99) < 8)) return false;
    if (!emb.playing && !queue.length) return start(clip, name);
    // one is under way: this one waits its turn (the same gesture asked for twice in a row waits once)
    if ((queue.length ? queue.at(-1).clip : emb.playing) === clip || queue.length >= 4) return false;
    queue.push({ clip, name, until: clock + (timed ? LATE : WAITS) });
    return true;
  }
  const nod = (times, depth) => { if (!emb.mirroring) emb.nod?.(times, depth); };
  return {
    cue,
    /** Every frame. state = idle | listening | thinking | speaking | error; formed = the body stands fully formed; tasks = his foreground tasks running now. */
    update(dt, { state, formed, tasks = 0 }) {
      clock += dt;
      if (!formed) return;
      if (!greeted) { greeted = true; cue('salute'); }
      // the gestures waiting: the next one starts when the one before has finished (those whose moment has passed are dropped)
      while (queue.length && (queue[0].until < clock || emb.mirroring)) queue.shift();
      if (queue.length && !emb.playing) { const q = queue.shift(); start(q.clip, q.name); }
      thinking = state === 'thinking' ? thinking + dt : 0;
      busy = tasks > 0 ? busy + dt : 0;
      const work = state !== 'speaking' && (busy > TASK_SHOWS || thinking > LONG_THOUGHT);
      calm = work ? 0 : calm + dt;
      if (work && emb.base !== WORK && has(WORK) && !emb.mirroring) emb.base = WORK;
      else if (calm > 0.5 && emb.base === WORK) emb.base = IDLE;
      // while the owner is talking: a small nod now and then, as someone listening does
      listening = state === 'listening' ? listening + dt : 0;
      if (listening > nextNod) { nod(1, 0.5); nextNod = listening + 4 + Math.random() * 4; }
      if (state !== 'listening') nextNod = 3 + Math.random() * 1.5;
      alone = state === 'idle' && emb.base === IDLE && !emb.playing && !emb.mirroring ? alone + dt : 0;
      if (alone > nextStretch) { cue('stretch'); nextStretch = 120 + Math.random() * 180; }
    },
    /** ORION's reply as it comes in (called once per reply, when its first words are there). */
    reply(text, { error = false } = {}) {
      if (error) return cue('defeat');
      if (SAYS_NO.test(text)) return cue('no');
      if (TAKES_ORDER.test(text)) return cue('salute');
      if (SAYS_YES.test(text)) { nod(2, 1); return true; }
      return false;
    },
    /** What the owner said or typed: waved away, or simply heard (a nod, the eyes wide for a moment). */
    heard(text) {
      if (WAVES_AWAY.test(text || '')) return cue('dismiss');
      nod(1, 1); emb.look?.('wide', 0.9);
      return false;
    },
    /** A task ended. */
    task({ ok, cancelled }) { return cancelled ? cue('dismiss') : ok ? false : cue('defeat'); },
    /** Stop pressed, speech cut off: the gestures still waiting are forgotten. */
    clear() { queue.length = 0; },
    /** How many gestures are waiting their turn. */
    get waiting() { return queue.length; },
    /** True while he holds his tablet (the texting clip is the looping one). */
    get working() { return emb.base === WORK; },
  };
}
