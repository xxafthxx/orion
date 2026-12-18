// Voice training panel: records the owner's wake words, normal speech and background through the same microphone
// and browser processing ORION listens with, uploads them to this PC only, and starts local training of the
// personal wake word and voiceprint. Nothing is sent anywhere else.

const WAKE_PROMPTS = [
  'Say “Orion” normally.', 'Say “Orion” quietly.', 'Say “Orion” a little louder.', 'Say “Orion” quickly.',
  'Say “Orion” slowly.', 'Lean back and say “Orion” from further away.', 'Say “Orion?” as a question.',
  'Say “Orion” as if you were busy and distracted.', 'Say “Orion” normally.', 'Turn your head away and say “Orion”.',
  'Say “Orion” in a low voice.', 'Say “Orion” in a higher voice.', 'Say “Orion” normally.', 'Say “Orion” tired.',
  'Say “Orion” quickly, twice in a row is fine.', 'Say “Orion” normally.', 'Say “Orion” quietly.',
  'Say “Orion” from further away.', 'Say “Orion” normally.', 'Say “Orion” like you would every day.',
  'If music can play now, start it and say “Orion”.', 'Say “Orion” with the music still playing.',
];
const SENTENCES = [
  'The weather looks good today, so I might go for a walk later.',
  'I need to finish the website design for my client by Friday.',
  'Can you remind me to call the accountant tomorrow morning?',
  'Play some relaxing music and turn the volume down a little.',
  'My favourite part of the project is building the dashboard.',
  'Let me think about it and I will decide after lunch.',
];
const STEPS = [
  { kind: 'background', ms: 30000, text: 'Background, 30 seconds. Stay silent and let your usual room sound continue: fan, PC, street.' },
  { kind: 'background', ms: 30000, optional: true, text: 'Background with music or people talking nearby, 30 seconds. Play music from the speakers if you can. Stay silent yourself.' },
  ...WAKE_PROMPTS.map(t => ({ kind: 'wake', ms: 2500, text: t })),
  ...SENTENCES.map(s => ({ kind: 'speech', ms: 7000, text: `Read aloud: “${s}”` })),
];

export function voiceTraining({ voice, $, alertBox }) {
  const dlg = $('#voice-train'), prompt = $('#vt-prompt'), step = $('#vt-step'), status = $('#vt-status');
  const rec = $('#vt-record'), skip = $('#vt-skip'), train = $('#vt-train');
  let i = 0, busy = false;

  async function refresh() {
    try {
      const s = await (await fetch('/api/voice/status')).json();
      const c = s.samples || {};
      const parts = [`Recorded: ${c.wake || 0} wake words, ${c.speech || 0} sentences, ${c.background || 0} background.`];
      if (s.wake_stats) parts.push(`Wake word: catches ${Math.round(s.wake_stats.recall_held_out * 100)}% of held-out tests at ${s.wake_stats.false_wakes_per_hour} false wakes per hour` +
        (s.wake_stats.own_recall !== null && s.wake_stats.own_recall !== undefined ? `, ${Math.round(s.wake_stats.own_recall * 100)}% of your held-out recordings.` : ' (synthetic voices only so far).'));
      else parts.push('No wake-word model yet: hands-free still checks transcripts for “Orion”.');
      if (s.voice_stats) parts.push(`Voiceprint: accepts ${Math.round(s.voice_stats.own_accepted * 100)}% of your recordings, ${Math.round((s.voice_stats.impostors_accepted || 0) * 100)}% of other voices.`);
      else parts.push('No voiceprint yet: every voice counts as yours.');
      if (s.job?.running) parts.push('Training: ' + s.job.text);
      else if (s.job?.error) parts.push('Last training failed: ' + s.job.error);
      status.textContent = parts.join('\n');
      train.disabled = !!s.job?.running || (c.wake || 0) < 10 || (c.background || 0) < 1;
    } catch { status.textContent = 'Voice status unavailable.'; }
  }

  function show() {
    const s = STEPS[i];
    step.textContent = i < STEPS.length ? `Step ${i + 1} of ${STEPS.length}` : 'All steps done';
    prompt.textContent = i < STEPS.length ? s.text : 'Recordings saved. Press TRAIN to build your wake word and voiceprint (a few minutes, runs on this PC).';
    rec.hidden = skip.hidden = i >= STEPS.length;
    rec.textContent = 'RECORD';
  }

  rec.addEventListener('click', async () => {
    if (busy || i >= STEPS.length) return;
    busy = true; rec.disabled = skip.disabled = true;
    const s = STEPS[i], ends = performance.now() + s.ms;
    const tick = setInterval(() => { rec.textContent = `RECORDING ${Math.max(0, (ends - performance.now()) / 1000).toFixed(1)} s`; }, 100);
    try {
      voice.stopSpeech();
      const frames = await voice.record(s.ms);
      const r = await fetch(`/api/voice/sample?kind=${s.kind}`, { method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: voice.wavOf(frames) });
      const body = await r.json();
      if (!r.ok) throw new Error(body.error || 'Upload failed');
      i++; show(); refresh();
    } catch (e) { alertBox('Voice training', e.message || String(e), true); rec.textContent = 'RECORD AGAIN'; }
    finally { clearInterval(tick); busy = false; rec.disabled = skip.disabled = false; }
  });
  skip.addEventListener('click', () => { if (!busy) { i++; show(); } });
  train.addEventListener('click', async () => {
    const r = await fetch('/api/voice/train', { method: 'POST' });
    const body = await r.json();
    if (!r.ok) alertBox('Voice training', body.error || 'Could not start training', true);
    refresh();
  });
  $('#vt-close').addEventListener('click', () => { if (!busy) dlg.close(); });
  dlg.addEventListener('cancel', e => { if (busy) e.preventDefault(); });

  return {
    open() { i = 0; show(); refresh(); dlg.showModal(); },
    event(m) { if (dlg.open) refresh(); },
  };
}
