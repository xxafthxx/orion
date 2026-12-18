// Music Studio shell (one section at a time) and the Voices page: cards, previews, designer, live jobs.

/* ---------- sections ---------- */
function showSection() {
  const wanted = document.querySelector(location.hash || '#casting');
  const target = wanted?.classList.contains('panel') ? wanted : document.querySelector('#casting');
  for (const panel of document.querySelectorAll('section.panel')) panel.hidden = panel !== target;
  for (const link of document.querySelectorAll('.rail nav a')) {
    link.classList.toggle('active', link.getAttribute('href') === '#' + target.id);
  }
  window.scrollTo(0, 0);
}
window.addEventListener('hashchange', showSection);
showSection();

/* ---------- one player for the whole page ---------- */
const player = new Audio();
let playing = null;            // {button, bar}
function stopPlaying() {
  player.pause();
  if (playing) {
    playing.button.classList.remove('is-playing');
    playing.button.setAttribute('aria-label', 'Play');
    playing.bar.style.width = '0%';
  }
  playing = null;
}
player.addEventListener('timeupdate', () => {
  if (playing && player.duration) playing.bar.style.width = (100 * player.currentTime / player.duration) + '%';
});
player.addEventListener('ended', stopPlaying);
function play(src, button, bar) {
  const same = playing?.button === button;
  stopPlaying();
  if (same) return;
  player.src = src + '?v=' + Date.now();
  player.play().catch(() => {});
  playing = {button, bar};
  button.classList.add('is-playing');
  button.setAttribute('aria-label', 'Pause');
}

/* ---------- helpers ---------- */
const make = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
};
async function voicesApi(path, body) {
  const response = await fetch('/api/music' + path, body && {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Request failed.');
  return result;
}
function hue(text) {
  let h = 0;
  for (const c of text) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}
function initials(name) {
  return name.replace(/^the\s+/i, '').split(/\s+/).map(word => word[0]).join('').slice(0, 2).toUpperCase();
}
function ago(seconds) {
  const s = Date.now() / 1000 - seconds;
  if (s < 90) return 'just now';
  if (s < 5400) return Math.round(s / 60) + ' min ago';
  if (s < 129600) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' days ago';
}
const STATUS = {approved: 'In the cast', pending: 'Candidate', rejected: 'Dropped'};

function engineName(voice) {
  if (voice.designed_from) return 'Designed voice · ' + voice.id.slice(-4);
  if (voice.backend === 'kokoro') return 'Kokoro ' + (voice.stock || '');
  return ({qwen_reference: 'Qwen3 clone', qwen_design: 'Qwen3 VoiceDesign', chatterbox: 'Chatterbox',
    chatterbox_turbo: 'Chatterbox Turbo'})[voice.backend] || voice.backend;
}

function origin(voice) {
  if (voice.designed_from) return 'Designed by ORION';
  if (voice.backend === 'kokoro') return 'Stock voice (' + (voice.stock || 'Kokoro') + ') · ORION\'s own family';
  if (voice.id.startsWith('f2603278258232117a90')) return 'Engine test cloned from the first-voice take';
  return 'From an imported recording';
}

/* ---------- state ---------- */
const gallery = document.querySelector('#voice-gallery');
const stats = document.querySelector('#voice-stats');
const jobsBox = document.querySelector('#voice-jobs');
const processing = document.querySelector('#voice-processing');
let voices = [];
let presetsList = [];
let filter = 'all';
let lastSignature = '';
let busyVoices = new Set();

/* ---------- card ---------- */
function sampleList(voice) {
  const samples = [];
  if (voice.line) samples.push(['line', 'Your line', voice.line_text]);
  if (voice['line-jazz']) samples.push(['line-jazz', 'Your line over jazz', voice.line_text]);
  if (voice['jazz-preview']) samples.push(['jazz-preview', 'Over jazz', voice.performance?.text || voice.transcript]);
  if (voice.audition) samples.push(['audition', 'Audition', voice.performance?.text]);
  if (voice.reference) samples.push(['reference', voice.designed_from ? 'Voice print' : 'Reference', voice.transcript]);
  return samples;
}

function card(voice) {
  const node = make('article', 'voice-card status-' + voice.status);
  node.id = 'voice-' + voice.id;
  node.style.setProperty('--h', hue(voice.id));

  const top = make('div', 'card-top');
  const avatar = make('div', 'avatar', initials(voice.character));
  const title = make('div', 'card-title');
  title.append(make('h3', '', voice.character), make('span', 'voice-id', engineName(voice)));
  top.append(avatar, title, make('span', 'badge ' + voice.status, STATUS[voice.status] || voice.status));
  node.append(top);

  if (voice.designed_from) {
    node.append(make('p', 'variation', voice.variation ? '◆ ' + voice.variation.replace(/\.$/, '')
      : '◆ Exactly as described'));
  }
  const about = voice.designed_from || voice.direction;
  if (about) {
    const text = make('p', 'about', about);
    text.title = about;
    node.append(text);
  }
  node.append(make('p', 'meta', origin(voice) + ' · ' + ago(voice.created)));
  if (voice.backend === 'kokoro' && voice.status === 'approved') {
    node.append(make('p', 'note', 'Playlists skip stock voices, so this one is not used even though it is cast.'));
  }

  const samples = sampleList(voice);
  const box = make('div', 'samples');
  if (!samples.length) box.append(make('p', 'empty', 'No recording yet. Try a line below.'));
  samples.forEach(([asset, label, words], index) => {
    const row = make('div', 'sample' + (index === 0 ? ' lead' : ''));
    const button = make('button', 'play');
    button.type = 'button';
    button.setAttribute('aria-label', 'Play');
    const track = make('div', 'track');
    const bar = make('div', 'bar');
    track.append(bar);
    const label_ = make('div', 'sample-text');
    label_.append(make('strong', '', label));
    if (words) label_.append(make('span', '', '“' + words + '”'));
    label_.append(track);
    button.addEventListener('click', () => play('/api/music/casting/' + voice.id + '/' + asset + '.wav', button, bar));
    row.append(button, label_);
    box.append(row);
  });
  node.append(box);

  const say = make('form', 'say');
  const input = make('input');
  Object.assign(input, {maxLength: 300, required: true, placeholder: 'Type a line for ' + voice.character + ' to say…'});
  input.setAttribute('aria-label', 'Line for ' + voice.character);
  const speak = make('button', 'secondary', busyVoices.has(voice.id) ? 'Recording…' : 'Hear it');
  speak.disabled = busyVoices.has(voice.id);
  say.append(input, speak);
  say.addEventListener('submit', async event => {
    event.preventDefault();
    speak.disabled = true;
    speak.textContent = 'Recording…';
    try {
      await voicesApi('/casting/' + voice.id + '/lines', {text: input.value, processing: processing.value});
      busyVoices.add(voice.id);
      pollJobs();
    } catch (error) {
      speak.disabled = false;
      speak.textContent = 'Hear it';
      flash(error.message);
    }
  });
  node.append(say);

  const actions = make('div', 'actions');
  const decide = (status, text, className) => {
    const button = make('button', className, text);
    button.type = 'button';
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        await voicesApi('/casting/' + voice.id + '/decision', {status});
        await reload(true);
      } catch (error) {
        button.disabled = false;
        flash(error.message);
      }
    });
    return button;
  };
  if (voice.status === 'approved') actions.append(decide('rejected', 'Remove from cast', 'ghost'));
  else if (voice.status === 'pending') actions.append(decide('approved', 'Add to cast', 'primary'),
    decide('rejected', 'Drop', 'ghost'));
  else {
    actions.append(decide('approved', 'Bring back into the cast', 'secondary'));
    if (voice.id !== 'first-voice') actions.append(trashButton('voice', voice.id, voice.character, reload));
  }
  node.append(actions);
  return node;
}

/* ---------- gallery ---------- */
function render() {
  const counts = {approved: 0, pending: 0, rejected: 0};
  for (const voice of voices) counts[voice.status] = (counts[voice.status] || 0) + 1;
  stats.replaceChildren(
    ...[['approved', 'in the cast'], ['pending', 'candidates'], ['rejected', 'dropped']].map(([key, label]) => {
      const chip = make('span', 'stat ' + key);
      chip.append(make('b', '', String(counts[key] || 0)), document.createTextNode(' ' + label));
      return chip;
    }));
  const shown = voices.filter(voice => filter === 'all' || voice.status === filter);
  const groups = new Map();
  const order = presetsList.map(preset => preset.name);
  for (const voice of shown) {
    if (!groups.has(voice.character)) groups.set(voice.character, []);
    groups.get(voice.character).push(voice);
  }
  const names = [...groups.keys()].sort((a, b) =>
    ((order.indexOf(a) + 1) || 99) - ((order.indexOf(b) + 1) || 99) || a.localeCompare(b));
  if (!names.length) {
    const empty = make('div', 'empty-state');
    empty.append(make('h2', '', filter === 'all' ? 'No voices yet' : 'Nothing here'),
      make('p', '', 'Design a few voices and compare them side by side.'));
    gallery.replaceChildren(empty);
    return;
  }
  const rank = {approved: 0, pending: 1, rejected: 2};
  gallery.replaceChildren(...names.map(name => {
    const group = make('section', 'voice-group');
    const head = make('header', 'group-head');
    const list = groups.get(name).sort((a, b) => rank[a.status] - rank[b.status] || b.created - a.created);
    head.append(make('h2', '', name), make('span', 'count', list.length + (list.length === 1 ? ' voice' : ' voices')));
    const more = make('button', 'ghost small', '＋ More like this');
    more.type = 'button';
    more.addEventListener('click', () => openDesigner(name));
    head.append(more);
    const grid = make('div', 'cards');
    grid.append(...list.map(card));
    group.append(head, grid);
    return group;
  }));
}

async function reload(force = false) {
  const next = await voicesApi('/casting');
  const signature = JSON.stringify(next) + [...busyVoices].join();
  if (!force && signature === lastSignature) return;
  lastSignature = signature;
  voices = next;
  if (playing) return;           // never pull a card out from under the player; the next poll redraws
  render();
  if (typeof cast !== 'undefined') {
    cast = next;
    document.dispatchEvent(new Event('studio-cast-changed'));
  }
}

document.querySelector('#voice-filter').addEventListener('click', event => {
  const button = event.target.closest('button[data-filter]');
  if (!button) return;
  filter = button.dataset.filter;
  for (const chip of event.currentTarget.children) chip.classList.toggle('on', chip === button);
  render();
});

/* ---------- designer ---------- */
const designer = document.querySelector('#designer');
const designForm = document.querySelector('#design-form');
const presetGrid = document.querySelector('#preset-grid');

function choosePreset(name) {
  const preset = presetsList.find(item => item.name === name);
  for (const tile of presetGrid.children) tile.classList.toggle('on', tile.dataset.name === name);
  designForm.elements.character.value = preset ? preset.name : '';
  designForm.elements.voice.value = preset ? preset.voice : '';
  designForm.elements.direction.value = preset ? preset.direction : '';
  (preset ? designForm.elements.voice : designForm.elements.character).focus();
}

function openDesigner(name) {
  designer.hidden = false;
  if (name !== undefined) choosePreset(name);
  designer.scrollIntoView({behavior: 'smooth', block: 'start'});
}
document.querySelector('#open-designer').addEventListener('click', () => openDesigner());
document.querySelector('#close-designer').addEventListener('click', () => { designer.hidden = true; });

async function loadPresets() {
  presetsList = await voicesApi('/voices/presets');
  presetGrid.replaceChildren(...[...presetsList, {name: '', voice: 'Describe anyone you like.'}].map(preset => {
    const tile = make('button', 'preset');
    tile.type = 'button';
    tile.dataset.name = preset.name;
    tile.style.setProperty('--h', hue(preset.name || 'custom'));
    tile.append(make('span', 'avatar small', preset.name ? initials(preset.name) : '＋'),
      make('strong', '', preset.name || 'Your own character'),
      make('span', '', preset.role || preset.voice));
    tile.addEventListener('click', () => choosePreset(preset.name));
    return tile;
  }));
}

designForm.addEventListener('submit', async event => {
  event.preventDefault();
  const submit = designForm.querySelector('button[type=submit]');
  submit.disabled = true;
  try {
    const fields = Object.fromEntries(new FormData(designForm));
    await voicesApi('/voices/designs', {...fields, variants: Number(fields.variants)});
    designer.hidden = true;
    flash('Designing ' + fields.variants + ' voice' + (fields.variants === '1' ? '' : 's') + ' for '
      + fields.character + '. They appear below as each one finishes.');
    pollJobs();
  } catch (error) {
    flash(error.message);
  } finally {
    submit.disabled = false;
  }
});

/* ---------- jobs ---------- */
let pollTimer = null;
async function pollJobs() {
  clearTimeout(pollTimer);
  let list = [];
  try {
    list = await voicesApi('/voices/jobs');
  } catch (error) {
    pollTimer = setTimeout(pollJobs, 8000);
    return;
  }
  const active = list.filter(job => job.state === 'queued' || job.state === 'running');
  const recentFailures = list.filter(job => job.state === 'failed' && Date.now() / 1000 - job.created < 900);
  busyVoices = new Set(active.filter(job => job.kind === 'line').map(job => job.voice_id));
  const shown = [...active, ...recentFailures];
  renderJobs(document.querySelector('#scene-jobs'), shown.filter(job => job.kind === 'scene'));
  const progress = list.filter(job => job.kind === 'scene' && job.done >= 2).map(job => job.id + ':' + job.done + job.state);
  if (progress.some(key => !seenScenes.has(key))) {
    progress.forEach(key => seenScenes.add(key));
    loadScenes();
  }
  renderJobs(jobsBox, shown.filter(job => job.kind !== 'scene'));
  await reload().catch(() => {});
  pollTimer = setTimeout(pollJobs, active.length ? 2500 : 8000);
}

const seenScenes = new Set();
function renderJobs(box, rows) {
  box.replaceChildren(...rows.map(job => {
    const row = make('div', 'job ' + job.state);
    const pct = job.state === 'failed' ? 100 : Math.max(6, 100 * job.done / Math.max(1, job.total));
    const meter = make('div', 'meter');
    const fill = make('div', 'fill');
    fill.style.width = pct + '%';
    meter.append(fill);
    row.append(make('span', 'spinner'), make('span', 'job-text', job.state === 'failed'
      ? ({line: 'Recording ', scene: 'Writing the ', design: 'Designing '})[job.kind] + job.character.toLowerCase()
        .replace(/^the /, 'the ') + ' failed: ' + job.error
      : job.detail + (job.state === 'queued' ? ' (waiting its turn)' : '')), meter);
    return row;
  }));
}

/* ---------- scenes ---------- */
const sceneList = document.querySelector('#scene-list');
const sceneForm = document.querySelector('#scene-form');
const AMBIENCE = {rain: 'Rain', quiet_room: 'Quiet room', night_street: 'Night street', smoky_club: 'Smoky club'};

const FORM = {thought: 'One voice', exchange: 'Exchange', quote: 'From a book'};
const TAKES = [['locked', '', 'Locked voice', 'steadiest'], ['chatterbox', 'chatterbox', 'Chatterbox', 'voice + emotion'],
  ['design', 'design', 'VoiceDesign', 'most expressive']];
let sceneActing = '';

function takeRow(scene, [take, engine, label, about]) {
  const row = make('div', 'take' + ((scene.engine ?? null) === engine ? ' chosen' : ''));
  const button = make('button', 'play');
  button.type = 'button';
  button.setAttribute('aria-label', 'Play ' + label);
  const track = make('div', 'track');
  const bar = make('div', 'bar');
  track.append(bar);
  button.addEventListener('click', () => play('/api/music/scenes/' + scene.id + '/take-' + take + '.wav', button, bar));
  const text = make('div', 'take-text');
  text.append(make('strong', '', label), make('span', '', about), track);
  const pick = make('button', 'ghost pick', (scene.engine ?? null) === engine ? '✓ Chosen' : 'Use this one');
  pick.type = 'button';
  pick.addEventListener('click', async () => {
    try {
      await voicesApi('/scenes/' + scene.id + '/take', {engine});
      flash(label + ' chosen. New playlists open with this acting.');
      loadScenes();
    } catch (error) {
      flash(error.message);
    }
  });
  row.append(button, text, pick);
  return row;
}

function sceneCard(scene) {
  const node = make('article', 'scene-card');
  node.style.setProperty('--h', hue(scene.id));
  const head = make('div', 'scene-head');
  const title = make('div', 'scene-title');
  title.append(make('h3', '', scene.title), make('p', 'setting', scene.setting));
  head.append(title);
  const tags = make('div', 'tags');
  if (scene.form) tags.append(make('span', 'tag form', FORM[scene.form] || scene.form));
  tags.append(make('span', 'tag', AMBIENCE[scene.ambience] || scene.ambience),
    make('span', 'tag', (genreLabels[scene.genre] || scene.genre)),
    make('span', 'tag', scene.seconds ? Math.round(scene.seconds) + ' s' : 'not recorded'),
    make('span', 'tag faint', ago(scene.created)));
  const takes = make('div', 'takes');
  const recorded = TAKES.filter(([take]) => (scene.takes || []).includes(take));
  if (recorded.length) {
    takes.append(...recorded.map(row => takeRow(scene, row)));
  } else if (scene.preview) {            // scenes from before the three takes
    const row = make('div', 'take');
    const button = make('button', 'play');
    button.type = 'button';
    button.setAttribute('aria-label', 'Play');
    const track = make('div', 'track');
    const bar = make('div', 'bar');
    track.append(bar);
    button.addEventListener('click', () => play('/api/music/scenes/' + scene.id + '/preview.wav', button, bar));
    const text = make('div', 'take-text');
    text.append(make('strong', '', 'Preview'), make('span', '', 'one take'), track);
    row.append(button, text);
    takes.append(row);
  }
  const script = make('ol', 'script');
  for (const line of scene.lines) {
    const row = make('li');
    row.append(make('span', 'who', line.character), make('span', 'said', line.text),
      make('span', 'how', line.emotion));
    script.append(row);
  }
  node.append(head, tags, takes, script);
  if (scene.credit) node.append(make('p', 'credit', '— ' + scene.credit));
  const actions = make('div', 'actions');
  actions.append(trashButton('scene', scene.id, scene.title, loadScenes));
  node.append(actions);
  return node;
}

const genreLabels = {};
async function loadScenes() {
  const data = await voicesApi('/scenes');
  const select = document.querySelector('#scene-genre');
  if (!select.options.length) {
    select.append(new Option('Choose from the words', ''));
    for (const genre of data.genres) {
      genreLabels[genre.id] = genre.label;
      select.append(new Option(genre.label, genre.id));
    }
  }
  sceneActing = data.acting || '';
  const acting = TAKES.find(([, engine]) => engine === sceneActing);
  document.querySelector('#scene-acting').textContent = 'Playlists act with: ' + (acting ? acting[2] : 'Locked voice');
  sceneList.replaceChildren(...(data.scenes.length ? data.scenes.map(sceneCard) : [(() => {
    const empty = make('div', 'empty-state');
    empty.append(make('h2', '', 'No scenes yet'), make('p', '', 'Write one above. The cast performs it over jazz.'));
    return empty;
  })()]));
}

sceneForm.addEventListener('submit', async event => {
  event.preventDefault();
  const submit = sceneForm.querySelector('button');
  submit.disabled = true;
  try {
    await voicesApi('/scenes', Object.fromEntries(new FormData(sceneForm)));
    flash('Writing the scene. It appears below once the first take is recorded, then the other two follow.');
    pollJobs();
  } catch (error) {
    flash(error.message);
  } finally {
    submit.disabled = false;
  }
});
loadScenes().catch(error => flash(error.message));

function flash(text) {
  const box = document.querySelector('#message');
  box.textContent = text;
  clearTimeout(flash.timer);
  flash.timer = setTimeout(() => { box.textContent = ''; }, 9000);
}

loadPresets().then(() => reload(true)).catch(error => flash(error.message));
pollJobs();
