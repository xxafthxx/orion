// Music Studio library: playlists with stages, videos and waveforms; every track; the Trash.
// Uses the shared player and helpers from music-voices.js (play, player, playing, make, voicesApi, hue, ago).

const GENRES = {noir: 'Executive Noir Jazz', lofi: 'Lo-fi Jazz Hop', lounge: 'Bossa Nova Lounge'};
const STAGES = [['casting', 'Cast'], ['plan', 'Plan'], ['music', 'Music'], ['artwork', 'Artwork'],
  ['render', 'Render'], ['review', 'Review']];
const TRACK_STATE = {queued: 'Queued', paused: 'Paused', generating: 'Generating', complete: 'Ready',
  failed: 'Failed', cancelled: 'Cancelled', interrupted: 'Interrupted'};

function clock(seconds) {
  if (!Number.isFinite(seconds)) return '';
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor(s / 60) % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0');
}

/* ---------- toast with undo ---------- */
function toast(text, action, label = 'Undo') {
  let box = document.querySelector('#toast');
  if (!box) {
    box = make('div', 'toast');
    box.id = 'toast';
    box.setAttribute('role', 'status');
    document.body.append(box);
  }
  box.replaceChildren(make('span', '', text));
  if (action) {
    const button = make('button', 'ghost', label);
    button.type = 'button';
    button.addEventListener('click', async () => {
      box.classList.remove('show');
      await action();
    });
    box.append(button);
  }
  box.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => box.classList.remove('show'), 9000);
}

/* ---------- delete into the Trash, with undo ---------- */
async function trashItem(kind, id, title, after) {
  try {
    const entry = await voicesApi('/library/delete', {kind, id});
    if (playing) stopPlaying();
    toast('“' + title + '” moved to the Trash.', async () => {
      try {
        await voicesApi('/trash/' + entry.id + '/restore', {});
        toast('“' + title + '” restored.');
        refreshEverything(after);
      } catch (error) {
        toast(error.message);
      }
    });
    refreshEverything(after);
  } catch (error) {
    toast(error.message);
  }
}
function refreshEverything(after) {
  if (after) after();
  loadLibrary(true).catch(() => {});
  loadTrash().catch(() => {});
}
function trashButton(kind, id, title, after) {
  const button = make('button', 'ghost danger', 'Delete');
  button.type = 'button';
  button.title = 'Move to the Trash (you can restore it)';
  button.addEventListener('click', () => trashItem(kind, id, title, after));
  return button;
}

/* ---------- waveform player ---------- */
const peakCache = new Map();
const waveObserver = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    waveObserver.unobserve(entry.target);
    entry.target.loadPeaks();
  }
}, {rootMargin: '200px'});

function drawPeaks(canvas, peaks, color) {
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth || canvas.parentElement.clientWidth || 300;
  const height = canvas.clientHeight || 44;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext('2d');
  ctx.scale(ratio, ratio);
  ctx.fillStyle = color;
  const bars = Math.max(20, Math.floor(width / 3));
  for (let i = 0; i < bars; i++) {
    const from = Math.floor(i * peaks.length / bars);
    const to = Math.max(from + 1, Math.floor((i + 1) * peaks.length / bars));
    let value = 0;
    for (let j = from; j < to; j++) value = Math.max(value, peaks[j] || 0);
    const h = Math.max(1.5, value * (height - 4));
    ctx.fillRect(i * 3, (height - h) / 2, 2, h);
  }
}

function waveform(src, peaksUrl, {label = '', big = false} = {}) {
  const node = make('div', 'wave' + (big ? ' big' : ''));
  const button = make('button', 'play');
  button.type = 'button';
  button.setAttribute('aria-label', 'Play ' + label);
  const body = make('div', 'wave-body');
  const base = make('canvas', 'wave-base');
  const bar = make('div', 'wave-played');
  const top = make('canvas', 'wave-top');
  bar.append(top);
  body.append(base, bar);
  const time = make('span', 'wave-time', '');
  node.append(button, body, time);
  button.addEventListener('click', () => play(src, button, bar));
  body.addEventListener('click', event => {
    const box = body.getBoundingClientRect();
    const fraction = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
    if (playing?.button !== button) {
      play(src, button, bar);
      player.addEventListener('loadedmetadata', () => { player.currentTime = fraction * player.duration; },
        {once: true});
    } else if (player.duration) {
      player.currentTime = fraction * player.duration;
    }
  });
  body.loadPeaks = async () => {
    try {
      if (!peakCache.has(peaksUrl)) peakCache.set(peaksUrl, voicesApi(peaksUrl.replace(/^\/api\/music/, '')));
      const data = await peakCache.get(peaksUrl);
      time.textContent = clock(data.duration);
      const paint = () => {
        drawPeaks(base, data.peaks, 'rgba(200, 190, 170, .32)');
        top.style.width = body.clientWidth + 'px';
        drawPeaks(top, data.peaks, '#d7b46a');
      };
      requestAnimationFrame(paint);
      new ResizeObserver(paint).observe(body);
    } catch {
      peakCache.delete(peaksUrl);
      node.classList.add('no-peaks');
    }
  };
  waveObserver.observe(body);
  return node;
}

/* ---------- theatre: watch a rendered playlist ---------- */
function theatre(release) {
  let dialog = document.querySelector('#theatre');
  if (!dialog) {
    dialog = make('dialog', 'theatre');
    dialog.id = 'theatre';
    document.body.append(dialog);
    dialog.addEventListener('close', () => dialog.querySelector('video')?.pause());
    dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  }
  if (playing) stopPlaying();
  const base = '/api/music/packages/' + release.id + '/';
  const video = make('video');
  video.controls = true;
  video.preload = 'metadata';
  video.src = base + 'video.mp4';
  if (release.package.thumbnail) video.poster = base + release.package.thumbnail;
  const close = make('button', 'ghost close', '✕');
  close.type = 'button';
  close.setAttribute('aria-label', 'Close');
  close.addEventListener('click', () => dialog.close());
  const head = make('div', 'theatre-head');
  const titles = make('div');
  titles.append(make('p', 'eyebrow', release.package.label || 'Playlist'),
    make('h2', '', release.title));
  head.append(titles, close);
  const chapters = make('ol', 'chapters');
  const rows = (release.package.chapters || []).map((chapter, i, list) => {
    const row = make('li');
    const jump = make('button', 'chapter');
    jump.type = 'button';
    jump.append(make('span', 'at', clock(chapter.start)), make('span', 'name', chapter.title),
      make('span', 'len', clock((list[i + 1]?.start ?? release.package.duration) - chapter.start)));
    jump.addEventListener('click', () => { video.currentTime = chapter.start; video.play().catch(() => {}); });
    row.append(jump);
    chapters.append(row);
    return [chapter.start, row];
  });
  video.addEventListener('timeupdate', () => {
    let current = null;
    for (const [start, row] of rows) if (video.currentTime >= start) current = row;
    for (const [, row] of rows) row.classList.toggle('now', row === current);
  });
  const files = make('div', 'files');
  for (const [name, label] of [['video.mp4', 'Video'], ['album.flac', 'Album audio'], ['thumbnail.jpg', 'Thumbnail'],
    ['description.txt', 'Description'], ['dialogue.srt', 'Captions']]) {
    const link = make('a', 'file', label);
    link.href = base + name;
    link.target = '_blank';
    link.rel = 'noopener';
    files.append(link);
  }
  const side = make('div', 'theatre-side');
  side.append(make('h3', '', 'Chapters'), chapters, files);
  const stage = make('div', 'theatre-stage');
  stage.append(video, side);
  dialog.replaceChildren(head, stage);
  dialog.showModal();
  video.play().catch(() => {});
}

/* ---------- playlists ---------- */
let library = {releases: [], rendering: [], trash: 0};
const playlistBox = document.querySelector('#playlist-grid');
const trackBox = document.querySelector('#track-grid');
const cards = new Map();          // key -> {signature, node}

function pill(text, kind) {
  return make('span', 'pill ' + kind, text);
}

function statusOf(release) {
  const job = release.production;
  if (job) {
    if (job.state === 'review') return ['Ready for review', 'ok'];
    if (job.state === 'blocked') return [/cancelled/i.test(job.detail || '') ? 'Stopped' : 'Needs attention', 'bad'];
    return ['In production', 'busy'];
  }
  if (release.package?.video) return ['Rendered', 'ok'];
  if (release.tracks.some(row => ['queued', 'generating', 'paused'].includes(row.state))) return ['In production', 'busy'];
  return ['Tracks only', 'faint'];
}

function stepper(job) {
  const node = make('ol', 'stepper');
  const current = job.state === 'blocked' ? (job.resume_stage || 'music') : job.state;
  const index = STAGES.findIndex(([key]) => key === current);
  STAGES.forEach(([key, label], i) => {
    const state = job.state === 'review' || i < index ? 'done' : i === index
      ? (job.state === 'blocked' ? 'stopped' : 'now') : '';
    node.append(make('li', state, label));
  });
  return node;
}

function actionButton(text, className, work) {
  const button = make('button', className, text);
  button.type = 'button';
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      await work();
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

function playlistCard(release) {
  const node = make('article', 'pl-card');
  node.style.setProperty('--h', hue(release.id));
  const job = release.production;
  const pkg = release.package;
  const cover = make('div', 'pl-cover');
  if (pkg?.thumbnail) {
    const image = make('img');
    image.loading = 'lazy';
    image.alt = '';
    image.src = '/api/music/packages/' + release.id + '/' + pkg.thumbnail;
    cover.append(image);
  } else {
    cover.append(make('span', 'pl-initials', initials(release.title)));
  }
  if (pkg?.video) {
    const watch = make('button', 'watch');
    watch.type = 'button';
    watch.setAttribute('aria-label', 'Watch ' + release.title);
    watch.append(make('span', 'watch-icon'), make('span', '', 'Watch'));
    watch.addEventListener('click', () => theatre(release));
    cover.append(watch);
    if (pkg.duration) cover.append(make('span', 'pl-length', clock(pkg.duration)));
  }
  const body = make('div', 'pl-body');
  const [statusText, statusKind] = statusOf(release);
  const meta = make('div', 'pl-meta');
  meta.append(pill(statusText, statusKind));
  const genre = GENRES[job?.genre] || pkg?.label;
  if (genre) meta.append(make('span', 'tag', genre));
  const done = release.tracks.filter(row => row.state === 'complete').length;
  meta.append(make('span', 'tag', release.tracks.length
    ? done + ' of ' + (job?.count || release.tracks.length) + ' tracks' : (job?.count ? job.count + ' tracks' : 'no tracks')));
  meta.append(make('span', 'tag faint', ago(release.created)));
  body.append(make('h3', '', release.title), meta);
  if (job) body.append(stepper(job), make('p', 'pl-detail', job.detail || ''));
  if (pkg?.album_audio) {
    body.append(waveform('/api/music/packages/' + release.id + '/album.flac',
      '/api/music/library/' + release.id + '/peaks', {label: release.title, big: true}));
  }
  const list = make('ol', 'pl-tracks');
  for (const track of release.tracks) {
    const row = make('li', 'pl-track ' + track.state);
    const name = make('div', 'pl-track-name');
    name.append(make('span', 'seq', String(track.sequence || '').padStart(2, '0')), make('span', '', track.title),
      make('span', 'state ' + track.state, TRACK_STATE[track.state] || track.state));
    row.append(name);
    if (track.state === 'complete') {
      row.append(waveform('/api/music/' + track.id + '/audio', '/api/music/' + track.id + '/peaks',
        {label: track.title}));
    } else if (track.error) {
      row.append(make('p', 'pl-error', track.error));
    }
    list.append(row);
  }
  if (release.tracks.length) body.append(list);
  if (release.tracks.length > 6) {            // a long playlist folds to its first tracks
    list.classList.add('folded');
    const more = make('button', 'ghost more', 'Show all ' + release.tracks.length + ' tracks');
    more.type = 'button';
    more.addEventListener('click', () => {
      const folded = list.classList.toggle('folded');
      more.textContent = folded ? 'Show all ' + release.tracks.length + ' tracks' : 'Show fewer';
    });
    body.append(more);
  }
  const actions = make('div', 'actions');
  if (job && ['casting', 'plan', 'music', 'artwork', 'render'].includes(job.state)) {
    actions.append(actionButton('Cancel', 'ghost', async () => {
      await voicesApi('/productions/' + release.id + '/cancel', {});
      toast('“' + release.title + '” stopped. Resume carries on from the same stage.');
      loadLibrary(true);
    }));
  }
  if (job?.state === 'blocked') {
    actions.append(actionButton('Resume', 'primary', async () => {
      await voicesApi('/productions/' + release.id + '/resume', {});
      toast('“' + release.title + '” resumed.');
      loadLibrary(true);
    }));
  }
  if (job?.state === 'review') {
    const notes = make('textarea', 'pl-notes');
    notes.rows = 2;
    notes.maxLength = 1000;
    notes.placeholder = 'What should ORION keep or change next time?';
    body.append(notes);
    for (const [decision, text] of [['approved', 'Approve direction'], ['rejected', 'Reject direction']]) {
      actions.append(actionButton(text, decision === 'approved' ? 'secondary' : 'ghost', async () => {
        await voicesApi('/productions/' + release.id + '/feedback', {decision, notes: notes.value});
        toast('Noted. ORION uses it for the next playlist.');
        loadLibrary(true);
      }));
    }
  }
  if (release.tracks.length) {
    actions.append(actionButton('Edit & export', 'ghost', async () => {
      location.hash = '#release';
      const select = document.querySelector('#release-select');
      if ([...select.options].some(option => option.value === release.id)) {
        select.value = release.id;
        select.dispatchEvent(new Event('change'));
      }
    }));
  }
  const busy = job && ['casting', 'plan', 'music', 'artwork', 'render'].includes(job.state);
  if (!busy && !library.rendering.includes(release.id)) {
    const spacer = make('span', 'spacer');
    actions.append(spacer, trashButton('release', release.id, release.title));
  }
  if (job?.feedback?.length) {
    const last = job.feedback[job.feedback.length - 1];
    body.append(make('p', 'pl-feedback', (last.decision === 'approved' ? 'You approved' : 'You rejected')
      + (last.notes ? ': “' + last.notes + '”' : '')));
  }
  body.append(actions);
  node.append(cover, body);
  return node;
}

function reconcile(box, items, keyOf, build, signatureOf) {
  const wanted = [];
  for (const item of items) {
    const key = keyOf(item);
    const signature = signatureOf(item);
    let saved = cards.get(key);
    const isPlaying = saved && playing && saved.node.contains(playing.button);
    if (!saved || (saved.signature !== signature && !isPlaying)) {
      const node = build(item);
      if (saved) saved.node.replaceWith(node);
      saved = {signature, node};
      cards.set(key, saved);
    }
    wanted.push(saved.node);
  }
  const keep = new Set(wanted);
  for (const child of [...box.children]) if (!keep.has(child)) child.remove();
  wanted.forEach((node, i) => { if (box.children[i] !== node) box.insertBefore(node, box.children[i] || null); });
}

let playlistFilter = 'all';
function renderPlaylists() {
  if (!playlistBox) return;
  const rows = library.releases.filter(release => release.production || release.package || release.tracks.length > 1)
    .filter(release => {
      const [, kind] = statusOf(release);
      return playlistFilter === 'all' || (playlistFilter === 'busy' && kind === 'busy')
        || (playlistFilter === 'ready' && kind === 'ok') || (playlistFilter === 'stopped' && kind === 'bad');
    });
  document.querySelector('#playlist-stats').textContent = library.releases.filter(row => row.package?.video).length
    + ' rendered · ' + library.releases.filter(row => statusOf(row)[1] === 'busy').length + ' in production';
  if (!rows.length) {
    const empty = make('div', 'empty-state');
    empty.append(make('h2', '', playlistFilter === 'all' ? 'No playlists yet' : 'Nothing here'),
      make('p', '', 'Ask ORION: “Make a 10 minute Gentleman’s Stereo playlist, noir jazz, three tracks.”'));
    playlistBox.replaceChildren(empty);
    return;
  }
  playlistBox.querySelector('.empty-state')?.remove();
  reconcile(playlistBox, rows, row => 'pl:' + row.id, playlistCard,
    row => JSON.stringify([row, library.rendering.includes(row.id)]));
}

/* ---------- tracks ---------- */
let trackFilter = 'all';
function trackCard(track) {
  const node = make('article', 'tr-card ' + track.state);
  node.style.setProperty('--h', hue(track.album || track.id));
  const head = make('div', 'tr-head');
  const titles = make('div', 'tr-titles');
  titles.append(make('h3', '', track.title), make('p', 'tr-album', track.albumTitle || ''));
  head.append(titles, pill(TRACK_STATE[track.state] + (track.review ? ' · ' + track.review : ''),
    track.state === 'complete' ? (track.review === 'rejected' ? 'bad' : 'ok')
      : ['failed', 'cancelled', 'interrupted'].includes(track.state) ? 'bad' : 'busy'));
  node.append(head);
  if (track.state === 'complete') {
    node.append(waveform('/api/music/' + track.id + '/audio', '/api/music/' + track.id + '/peaks', {label: track.title}));
  } else {
    node.append(make('p', 'tr-wait', track.error || track.resource_wait
      || (track.state === 'generating' ? 'ACE-Step is making it now.' : TRACK_STATE[track.state])));
  }
  const heard = track.listened && !track.listened.error ? track.listened : null;
  if (heard || track.listen_note) {
    // What ORION's own listener heard (music_listen.py): style = sounds like the band, quality = clean recording.
    const line = make('p', 'tr-heard' + (track.listen_note && track.state === 'complete' ? ' warn' : ''));
    line.textContent = (heard ? 'Heard: ' + Math.round(heard.style * 100) + '% ' + (heard.style >= .6 ? 'on style' : 'off style')
      + ' · quality ' + Math.round(heard.quality * 100) + '%' : '')
      + (track.attempts > 1 ? ' · ' + track.attempts + ' attempts' : '')
      + (track.listen_note ? (heard ? ' · ' : '') + track.listen_note : '');
    node.append(line);
  }
  node.append(make('p', 'tr-caption', track.caption || ''));
  const commands = {queued: ['pause', 'cancel', 'edit'], paused: ['resume', 'cancel', 'edit'], generating: ['cancel'],
    failed: ['retry'], interrupted: ['retry'], cancelled: ['retry'], complete: ['approve', 'reject']};
  const actions = make('div', 'actions');
  for (const command of commands[track.state] || []) {
    if (command === 'approve' && track.review === 'approved') continue;
    if (command === 'reject' && track.review === 'rejected') continue;
    actions.append(actionButton(command[0].toUpperCase() + command.slice(1),
      command === 'approve' ? 'secondary' : 'ghost', async () => {
        const caption = command === 'edit' ? window.prompt('Music caption', track.caption) : null;
        if (command === 'edit' && caption === null) return;
        await voicesApi('/' + track.id, {command, caption});
        loadLibrary(true);
      }));
  }
  if (track.state !== 'generating') actions.append(make('span', 'spacer'), trashButton('track', track.id, track.title));
  node.append(actions);
  return node;
}

function renderTracks() {
  if (!trackBox) return;
  const query = (document.querySelector('#track-search').value || '').toLowerCase();
  const rows = library.releases.flatMap(release => release.tracks.map(track => ({...track,
    album: release.tracks.length > 1 || release.production ? release.id : '',
    albumTitle: release.tracks.length > 1 || release.production ? release.title : ''})))
    .filter(track => trackFilter === 'all' || (trackFilter === 'ready' && track.state === 'complete')
      || (trackFilter === 'busy' && ['queued', 'paused', 'generating'].includes(track.state))
      || (trackFilter === 'problem' && ['failed', 'cancelled', 'interrupted'].includes(track.state)))
    .filter(track => !query || [track.title, track.caption, track.albumTitle, track.state]
      .some(value => (value || '').toLowerCase().includes(query)));
  document.querySelector('#track-stats').textContent = library.releases.reduce((n, row) => n + row.tracks.length, 0)
    + ' tracks';
  if (!rows.length) {
    const empty = make('div', 'empty-state');
    empty.append(make('h2', '', 'No tracks here'), make('p', '', 'Compose one, or ask ORION for a playlist.'));
    trackBox.replaceChildren(empty);
    return;
  }
  trackBox.querySelector('.empty-state')?.remove();
  reconcile(trackBox, rows, row => 'tr:' + row.id, trackCard, row => JSON.stringify(row));
}

/* ---------- trash ---------- */
const KIND = {release: 'Playlist', track: 'Track', scene: 'Scene', voice: 'Voice'};
function size(bytes) {
  return bytes > 1e9 ? (bytes / 1e9).toFixed(1) + ' GB' : bytes > 1e6 ? Math.round(bytes / 1e6) + ' MB'
    : Math.max(1, Math.round(bytes / 1e3)) + ' KB';
}
async function loadTrash() {
  const box = document.querySelector('#trash-list');
  if (!box) return;
  const rows = await voicesApi('/trash');
  const count = document.querySelector('#trash-count');
  count.textContent = rows.length || '';
  count.hidden = !rows.length;
  document.querySelector('#trash-stats').textContent = rows.length
    ? rows.length + ' items · ' + size(rows.reduce((n, row) => n + (row.size || 0), 0)) : 'Empty';
  document.querySelector('#empty-trash').disabled = !rows.length;
  if (!rows.length) {
    const empty = make('div', 'empty-state');
    empty.append(make('h2', '', 'The Trash is empty'),
      make('p', '', 'Deleted playlists, tracks, scenes and voices wait here until you restore them or delete them for good.'));
    box.replaceChildren(empty);
    return;
  }
  box.replaceChildren(...rows.map(row => {
    const node = make('article', 'trash-row');
    const text = make('div', 'trash-text');
    text.append(make('span', 'pill faint', KIND[row.kind] || row.kind), make('strong', '', row.title),
      make('span', 'tag faint', 'deleted ' + ago(row.deleted) + ' · ' + size(row.size || 0)));
    const actions = make('div', 'actions');
    actions.append(actionButton('Restore', 'secondary', async () => {
      await voicesApi('/trash/' + row.id + '/restore', {});
      toast('“' + row.title + '” restored.');
      refreshEverything(() => { if (typeof reload === 'function') reload(); if (typeof loadScenes === 'function') loadScenes(); });
    }), actionButton('Delete forever', 'ghost danger', async () => {
      if (!window.confirm('Delete “' + row.title + '” for good? Its files are removed from disk and cannot be restored.')) return;
      await voicesApi('/trash/' + row.id + '/purge', {});
      toast('“' + row.title + '” deleted for good.');
      loadTrash();
    }));
    node.append(text, actions);
    return node;
  }));
}
document.querySelector('#empty-trash')?.addEventListener('click', async () => {
  if (!window.confirm('Delete everything in the Trash for good? The files are removed from disk and cannot be restored.')) return;
  try {
    const result = await voicesApi('/trash/empty', {});
    toast('Trash emptied: ' + result.removed + ' items, ' + size(result.bytes) + ' freed.');
    loadTrash();
  } catch (error) {
    toast(error.message);
  }
});

/* ---------- loading ---------- */
let librarySignature = '';
async function loadLibrary(force = false) {
  const data = await voicesApi('/library');
  const signature = JSON.stringify(data);
  if (!force && signature === librarySignature) return;
  librarySignature = signature;
  library = data;
  renderPlaylists();
  renderTracks();
  const count = document.querySelector('#trash-count');
  if (count) {
    count.textContent = data.trash || '';
    count.hidden = !data.trash;
  }
}

function chips(selector, set) {
  const box = document.querySelector(selector);
  box?.addEventListener('click', event => {
    const button = event.target.closest('button[data-filter]');
    if (!button) return;
    for (const item of box.querySelectorAll('button')) item.classList.toggle('on', item === button);
    set(button.dataset.filter);
  });
}
chips('#playlist-filter', value => { playlistFilter = value; renderPlaylists(); });
chips('#track-filter', value => { trackFilter = value; renderTracks(); });
document.querySelector('#track-search')?.addEventListener('input', renderTracks);
window.addEventListener('hashchange', () => {
  if (location.hash === '#trash') loadTrash().catch(error => toast(error.message));
  if (['#automatic', '#library'].includes(location.hash)) loadLibrary(true).catch(error => toast(error.message));
});
loadLibrary(true).catch(error => toast(error.message));
loadTrash().catch(() => {});
setInterval(() => {
  if (document.hidden) return;
  if (['#automatic', '#library'].includes(location.hash)) loadLibrary().catch(() => {});
}, 5000);
