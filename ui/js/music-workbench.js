const engineLabels = {
  kokoro: 'Kokoro',
  qwen_design: 'Qwen3-TTS VoiceDesign',
  qwen_reference: 'Qwen3-TTS Reference',
  chatterbox: 'Chatterbox',
  chatterbox_turbo: 'Chatterbox Turbo'
};

function studioSelect(options) {
  const select = element('select');
  for (const [value, name] of options) {
    const option = element('option', name);
    option.value = value;
    select.append(option);
  }
  return select;
}

function studioField(name, input, className = '') {
  const label = element('label', name);
  label.className = className;
  input.setAttribute('aria-label', name);
  label.append(input);
  return label;
}

function studioNumber(value, min, max, step) {
  const input = element('input');
  Object.assign(input, {type: 'number', value, min, max, step, required: true});
  return input;
}

function processingSelect() {
  return studioSelect([['film', 'Old film'], ['cinematic', 'Cinematic'], ['natural', 'Natural'], ['vintage', 'Vintage radio']]);
}

function dialogueEditor() {
  const editor = element('fieldset');
  editor.append(element('legend', 'Dialogue timeline'));
  const list = element('div');
  list.className = 'cue-list';
  const add = element('button', 'Add dialogue cue');
  add.type = 'button';
  const read = [];
  function insert(initial = {}) {
    if (list.childElementCount >= 24) return;
    const cue = element('fieldset');
    cue.className = 'cue-row';
    const lifetime = new AbortController();
    const seconds = studioNumber(initial.offset ?? 0, '0', '10800', 'any');
    const voice = studioSelect([['', 'Choose an approved voice'], ...approvedVoiceOptions()]);
    voice.required = true;
    if (initial.voice) voice.value = initial.voice;
    const line = element('textarea');
    Object.assign(line, {rows: 2, required: true, maxLength: 500, value: initial.text || ''});
    const emotion = element('input');
    Object.assign(emotion, {value: initial.emotion || 'underplayed', maxLength: 160});
    const processing = processingSelect();
    processing.value = initial.processing || (initial.voice ? 'vintage' : 'natural');
    const remove = element('button', 'Remove cue');
    remove.type = 'button';
    const get = () => {
      for (const field of [seconds, voice, line]) {
        if (!field.reportValidity()) throw new Error('Complete the timing, approved voice and line for each cue.');
      }
      return {seconds: Number(seconds.value), voice: voice.value, text: line.value.trim(),
        emotion: emotion.value.trim(), processing: processing.value};
    };
    remove.addEventListener('click', () => {
      read.splice(read.indexOf(get), 1);
      lifetime.abort();
      cue.remove();
      add.disabled = false;
    });
    document.addEventListener('studio-cast-changed', () => {
      if (!cue.isConnected) return;
      const current = voice.value;
      voice.replaceChildren(...studioSelect([['', 'Choose an approved voice'], ...approvedVoiceOptions()]).options);
      voice.value = [...voice.options].some(option => option.value === current) ? current : '';
    }, {signal: lifetime.signal});
    cue.append(studioField('Start (seconds)', seconds), studioField('Approved voice', voice),
      studioField('Acting direction', emotion), studioField('Processing', processing),
      studioField('Dialogue line', line, 'wide'), remove);
    list.append(cue);
    read.push(get);
    add.disabled = read.length === 24;
  }
  add.addEventListener('click', () => insert());
  editor.append(list, add);
  return {editor, cues: () => read.map(get => get()), restore(rows) {
    for (const button of list.querySelectorAll('button')) button.click();
    for (const row of rows) insert(row);
  }};
}

function auditionForm(voice) {
  const form = element('form');
  form.className = 'audition-form';
  const prior = voice.performance || {};
  const line = element('textarea');
  Object.assign(line, {required: true, rows: 2, maxLength: 500, value: prior.text || ''});
  const emotion = element('input');
  Object.assign(emotion, {maxLength: 160, value: prior.emotion || 'underplayed'});
  const intensity = studioNumber(prior.intensity ?? 0.45, '0', '1', '.05');
  const bed = studioSelect([['', 'Dry audition only']]);
  function refreshBeds() {
    const previous = bed.options.length > 1 ? bed.value : prior.jazz_track_id;
    bed.replaceChildren(...studioSelect([['', 'Dry audition only'], ...tracks
      .filter(track => track.state === 'complete' && track.review !== 'rejected')
      .map(track => [track.id, track.title])]).options);
    bed.value = [...bed.options].some(option => option.value === previous) ? previous : '';
  }
  bed.addEventListener('focus', refreshBeds);
  refreshBeds();
  const processing = processingSelect();
  processing.value = prior.processing || 'natural';
  const submit = element('button', 'Render audition');
  const status = element('output');
  status.setAttribute('role', 'status');
  form.append(studioField('Audition line', line, 'wide'), studioField('Emotion', emotion),
    studioField('Intensity', intensity), studioField('Jazz backing track', bed),
    studioField('Jazz preview processing', processing), submit, status);
  let timer;
  async function check() {
    try {
      const result = await api('/casting-auditions/' + voice.id);
      if (result.state === 'running') {
        submit.disabled = true;
        status.textContent = 'Rendering locally…';
        timer = setTimeout(check, 2500);
      } else {
        submit.disabled = false;
        status.textContent = result.error || '';
        if (result.state === 'complete' && timer) await loadCasting();
      }
    } catch (error) {
      status.textContent = error.message;
      submit.disabled = false;
    }
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      await api('/casting/' + voice.id + '/auditions', {
        text: line.value.trim(), emotion: emotion.value.trim(), intensity: Number(intensity.value),
        jazz_track_id: bed.value, processing: processing.value
      });
      timer = setTimeout(check, 1000);
    } catch (error) {
      status.textContent = error.message;
      submit.disabled = false;
    }
  });
  check();
  return form;
}

document.addEventListener('DOMContentLoaded', () => {
  const form = document.querySelector('#casting-create');
  const backend = form.elements.backend;
  const status = document.querySelector('#casting-status');
  const referenceFields = form.querySelector('#reference-fields');
  const requiresReference = () => !['kokoro', 'qwen_design'].includes(backend.value);
  function toggle() {
    const references = requiresReference();
    referenceFields.hidden = !references;
    form.elements.reference.required = references;
    form.elements.attested.required = references;
    form.elements.authorization.required = references;
    form.elements.transcript.required = backend.value === 'qwen_reference';
    form.elements.stock.closest('label').hidden = backend.value !== 'kokoro';
  }
  backend.addEventListener('change', toggle);
  toggle();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const fields = form.elements;
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      const setup = {character: fields.character.value, backend: backend.value, direction: fields.direction.value.trim()};
      const reference = fields.reference.files[0];
      let candidate;
      if (requiresReference()) {
        const query = new URLSearchParams({...setup, attested: 'true', transcript: fields.transcript.value.trim(),
          authorization: fields.authorization.value.trim()});
        const response = await fetch('/api/music/casting-import?' + query, {
          method: 'POST', headers: {'Content-Type': 'audio/wav'}, body: reference
        });
        candidate = await response.json();
        if (!response.ok) throw new Error(typeof candidate.detail === 'string' ? candidate.detail : 'Reference import failed.');
      } else {
        candidate = await api('/casting-drafts', {...setup, stock: backend.value === 'kokoro' ? fields.stock.value : null});
      }
      form.reset();
      toggle();
      await loadCasting();
      const card = document.getElementById('voice-' + candidate.id);
      card?.scrollIntoView({block: 'center'});
      card?.querySelector('textarea')?.focus({preventScroll: true});
      status.textContent = 'Candidate saved and pending approval.';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
});
