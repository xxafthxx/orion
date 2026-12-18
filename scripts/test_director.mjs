// The body's director (ui/js/director.js) with a stand-in body: does each thing ORION does lead to the right clip?
//     node scripts/test_director.mjs
import { createDirector, CUES } from '../ui/js/director.js';

const ALL = ['idle', 'texting-while-standing', ...Object.values(CUES)];
function body() {
  const log = [];
  const nods = [], looks = [];
  const emb = { clips: ALL, base: 'idle', playing: null, mirroring: 0, play(n) { if (!ALL.includes(n)) return false; emb.playing = n; log.push(n); return true; },
    nod(times, depth) { nods.push([times, depth]); }, look(kind, seconds) { looks.push(kind); } };
  return { emb, log, nods, looks };
}
let failed = 0;
const check = (ok, what) => { console.log(`${ok ? 'PASS' : 'FAIL'} ${what}`); if (!ok) failed++; };
/** Let `seconds` pass in the given state; with `emb`, whatever was playing has finished by the end. */
const run = (d, seconds, state, emb, tasks = 0) => { for (let t = 0; t < seconds; t += 0.05) d.update(0.05, { state, formed: true, tasks }); if (emb) emb.playing = null; };

{ const { emb, log } = body(), d = createDirector(emb);
  run(d, 0.1, 'idle'); check(log[0] === 'salute', `he salutes once when his body first stands (${log[0]})`); emb.playing = null;
  run(d, 5, 'thinking'); check(emb.base === 'idle', 'thinking before an answer (5 s) does not bring the tablet out');
  run(d, 1, 'speaking'); run(d, 2, 'idle');
  run(d, 0.8, 'thinking', null, 1); check(emb.base === 'idle', 'nor does a task that is over in a moment');
  run(d, 0.6, 'thinking', null, 1); check(emb.base === 'texting-while-standing' && d.working, 'a task at work for more than a second: the tablet (the texting clip loops)');
  run(d, 0.3, 'idle'); check(emb.base === 'texting-while-standing', 'the tablet is not dropped the instant the task ends');
  run(d, 0.4, 'idle'); check(emb.base === 'idle' && !d.working, 'the task done: the tablet is put away');
  run(d, 0.6, 'thinking', null, 1); run(d, 1.0, 'thinking', null, 1); run(d, 0.7, 'speaking', null, 1); check(emb.base === 'idle', 'speaking: the tablet is put away even while a task runs');
  run(d, 2, 'idle'); run(d, 8.5, 'thinking'); check(emb.base === 'texting-while-standing', 'a long thought (over 8 s) brings it out all the same'); }

// gestures wait for the one before to finish
{ const { emb, log } = body(), d = createDirector(emb); run(d, 0.1, 'idle', emb); log.length = 0;
  check(d.cue('salute', { asked: true }) && log.length === 1, 'a gesture asked for plays');
  check(d.cue('stretch', { asked: true }) && log.length === 1 && d.waiting === 1, 'a second one asked for while it plays waits (it does not cut the first short)');
  check(!d.cue('stretch', { asked: true }) && d.waiting === 1, 'the same one asked for twice in a row waits once');
  run(d, 1, 'idle'); check(log.length === 1, 'still waiting while the first plays');
  emb.playing = null; run(d, 0.1, 'idle'); check(log[1] === 'arm-stretching' && d.waiting === 0, `the first done: the second plays (${log[1]})`);
  d.cue('no', { asked: true, timed: true }); run(d, 3, 'speaking'); emb.playing = null; run(d, 0.1, 'speaking');
  check(log.length === 2, 'a gesture timed to a word is dropped when its turn comes more than 2.5 s late');
  emb.playing = 'salute'; d.cue('no', { asked: true }); d.clear(); emb.playing = null; run(d, 0.2, 'idle'); check(log.length === 2, 'Stop: the gestures waiting are forgotten'); }

// nods and eyes
{ const { emb, log, nods, looks } = body(), d = createDirector(emb); run(d, 0.1, 'idle', emb); log.length = 0;
  d.heard('what is the weather'); check(nods.length === 1 && looks[0] === 'wide', 'the owner said something: one nod, the eyes wide for a moment');
  nods.length = 0; d.reply('Yes, it is raining in Sofia.'); check(nods.length === 1 && nods[0][0] === 2 && log.length === 0, 'a reply that begins with yes: a double nod, no clip');
  nods.length = 0; d.reply('The weather is clear.'); check(nods.length === 0, 'an ordinary reply: no nod');
  nods.length = 0; run(d, 12, 'listening'); check(nods.length >= 1 && nods.length <= 3 && nods.every(n => n[1] < 1), `listening for 12 s: a small nod now and then (${nods.length})`);
  nods.length = 0; emb.mirroring = 1; d.heard('hello'); check(nods.length === 0, 'no nod while the camera moves the body'); emb.mirroring = 0; }

{ const { emb, log } = body(), d = createDirector(emb); run(d, 0.1, 'idle', emb);
  for (const [text, want] of [['No, sir. That file does not exist.', 'thoughtful-head-shake'], ["I can't reach the server.", 'thoughtful-head-shake'], ['Unfortunately the queue is empty.', 'thoughtful-head-shake'],
    ['Right away, sir.', 'salute'], ['Yes, sir. Opening it now.', 'salute'], ['The weather is clear and there is no wind.', undefined], ["It is nine o'clock.", undefined]]) {
    run(d, 9, 'listening', emb); log.length = 0; d.reply(text);
    check(log[0] === want, `reply "${text}" -> ${want || 'nothing'} (${log[0] || 'nothing'})`); emb.playing = null;
  }
  run(d, 9, 'listening', emb); log.length = 0; d.reply('The task failed.', { error: true }); check(log[0] === 'defeat', `a reply that ended in an error -> defeat (${log[0]})`); emb.playing = null;
  run(d, 9, 'listening', emb); log.length = 0; d.task({ ok: false }); check(log[0] === 'defeat', `a failed task -> defeat (${log[0]})`); emb.playing = null;
  run(d, 9, 'listening', emb); log.length = 0; d.task({ ok: true }); check(log.length === 0, 'a task that went well -> nothing');
  d.task({ ok: false, cancelled: true }); check(log[0] === 'dismissing-gesture', `a cancelled task -> the dismissal (${log[0]})`); emb.playing = null;
  run(d, 9, 'listening', emb); log.length = 0; d.heard('never mind, forget it'); check(log[0] === 'dismissing-gesture', `"never mind" from the owner -> the dismissal (${log[0]})`); emb.playing = null;
  log.length = 0; d.heard('what is the weather'); check(log.length === 0, 'an ordinary sentence from the owner -> nothing'); }

{ const { emb, log } = body(), d = createDirector(emb); run(d, 0.1, 'idle', emb); log.length = 0;
  d.reply('No, sir.'); const first = log.length; d.reply('Right away, sir.'); check(first === 1 && log.length === 1, 'never two at once: a second cue while one plays is passed over');
  emb.playing = null; d.reply('No, sir.'); check(log.length === 1, 'nor the same one again within a few seconds');
  check(d.cue('salute', { asked: true }) && log[1] === 'salute', 'a gesture asked for by name plays at once');
  emb.playing = null; emb.mirroring = 1; check(!d.cue('salute', { asked: true }), 'nothing plays while the camera moves the body'); emb.mirroring = 0; }

{ const { emb, log } = body(), d = createDirector(emb); run(d, 0.1, 'idle', emb); log.length = 0;
  run(d, 40, 'idle'); check(log.length === 0, 'left alone for 40 s: no stretch yet');
  run(d, 70, 'idle'); check(log[0] === 'arm-stretching', `left alone for up to 110 s: he stretches (${log[0]})`); emb.playing = null; log.length = 0;
  run(d, 100, 'idle'); check(log.length === 0, 'and not again for at least two minutes');
  const b = body(), d2 = createDirector(b.emb); run(d2, 0.1, 'idle', b.emb); b.log.length = 0;
  for (let i = 0; i < 40; i++) { run(d2, 4, 'idle'); run(d2, 1, 'listening'); }
  check(b.log.length === 0, 'while he is being talked to he does not stretch'); }

console.log(failed ? `${failed} DIRECTOR CHECK(S) FAILED` : 'ALL DIRECTOR CHECKS PASSED');
process.exit(failed ? 1 : 0);
