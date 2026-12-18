const form = document.querySelector('#create');
const service = document.querySelector('#service');
const message = document.querySelector('#message');
const search = document.querySelector('#search');
const list = document.querySelector('#tracks');
let tracks = [];
let lastTracks = '';

async function api(path, body) {
  const response = await fetch('/api/music' + path, body && {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Music Studio request failed.');
  return result;
}

function element(tag, value) {
  const node = document.createElement(tag);
  if (value) node.textContent = value;
  return node;
}

function render() {
  if (!list || !search) return;      // the Tracks page is drawn by music-library.js
  const query = search.value.toLowerCase();
  const existing = new Map(Array.from(list.children, row => [row.dataset.id, row]));
  let position = list.firstElementChild;
  for (const track of tracks) {
    if (!Object.values({title: track.title, caption: track.caption, state: track.state})
      .some(value => value.toLowerCase().includes(query))) continue;
    const saved = existing.get(track.id);
    let row = saved;
    const revision = JSON.stringify(track);
    if (!row || row.dataset.revision !== revision) {
      row = element('article');
      row.dataset.id = track.id;
      row.dataset.revision = revision;
      row.append(element('h3', track.title), element('p', track.caption));
      const analysis = track.analysis;
      const stats = analysis ? ' · ' + analysis.integrated_lufs + ' LUFS · ' + analysis.true_peak_dbtp + ' dBTP' : '';
      row.append(element('p', track.state + ' · ' + track.seconds + ' s requested' + stats
        + (track.review ? ' · ' + track.review : '')
        + (track.after_generation ? ' · will be ' + track.after_generation + ' after ACE-Step finishes' : '')
        + (track.resource_wait ? ' · ' + track.resource_wait : '')
        + (track.error ? ' · ' + track.error : '')));
      if (analysis) {
        const audio = saved?.querySelector('audio') || element('audio');
        audio.controls = true;
        audio.preload = 'none';
        if (!audio.getAttribute('src')) audio.src = '/api/music/' + track.id + '/audio';
        row.append(audio);
      }
      const commands = {queued: ['pause', 'cancel', 'edit'], paused: ['resume', 'cancel', 'edit'],
        generating: ['pause', 'cancel'], failed: ['retry'], interrupted: ['retry'],
        cancelled: ['retry'], complete: ['approve', 'reject']};
      for (const command of commands[track.state] || []) {
        const button = element('button', command[0].toUpperCase() + command.slice(1));
        button.type = 'button';
        button.addEventListener('click', async () => {
          const caption = command === 'edit' ? window.prompt('Music caption', track.caption) : null;
          if (command === 'edit' && caption === null) return;
          button.disabled = true;
          try {
            await api('/' + track.id, {command, caption});
            await refresh();
          } catch (error) {
            message.textContent = error.message;
          } finally {
            button.disabled = false;
          }
        });
        row.append(button);
      }
      if (saved) {
        if (position === saved) position = row;
        saved.replaceWith(row);
      }
    }
    if (row !== position) list.insertBefore(row, position);
    position = row.nextElementSibling;
    existing.delete(track.id);
  }
  for (const row of existing.values()) row.remove();
}

let refreshing = false;
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const data = await api('');
    const model = data.service?.default_model || data.service?.service || 'ACE-Step offline';
    service.textContent = [model, data.resources.ram_available_mib + ' MiB RAM free',
      data.resources.gpu_free_mib === null ? 'GPU unavailable' : data.resources.gpu_free_mib + ' MiB VRAM free'].join(' · ');
    const next = JSON.stringify(data.tracks);
    if (next !== lastTracks) {
      tracks = data.tracks;
      lastTracks = next;
      render();
    }
  } catch (error) {
    service.textContent = error.message;
  } finally {
    refreshing = false;
  }
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  const button = form.querySelector('button');
  button.disabled = true;
  const values = Object.fromEntries(new FormData(form));
  try {
    await api('', {...values, seconds: Number(values.seconds)});
    form.reset();
    message.textContent = 'Track queued.';
    await refresh();
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
search?.addEventListener('input', render);
refresh();
setInterval(refresh, 4000);
const packages = document.querySelector('#packages');
const releaseSelect = document.querySelector('#release-select');
let cast = [];
function approvedVoiceOptions() {
  return cast.filter(voice => voice.status === 'approved')
    .map(voice => [voice.id, voice.character + ' · ' + (engineLabels[voice.backend] || voice.backend) + ' · ' + voice.id]);
}
releaseSelect.addEventListener('change', renderPackages);

function renderPackages() {
  const groups = new Map();
  for (const track of tracks) {
    const id = track.album || track.id;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push(track);
  }
  const signature = [...groups.keys()].join(' ');
  if (releaseSelect.dataset.groups !== signature) {
    const previous = releaseSelect.value;
    releaseSelect.replaceChildren(...studioSelect([...groups].map(([id, group]) => [id,
      (group[0].album_title || group[0].title) + ' · ' + group.length + (group.length === 1 ? ' track' : ' tracks')])).options);
    if (groups.has(previous)) releaseSelect.value = previous;
    releaseSelect.dataset.groups = signature;
  }
  for (const existing of packages.children) existing.hidden = existing.dataset.id !== releaseSelect.value;
  for (const [id, group] of groups) {
    if (id !== releaseSelect.value) continue;
    let row = Array.from(packages.children).find(item => item.dataset.id === id);
    if (!row) {
      row = element('article');
      row.dataset.id = id;
      const title = group[0].album_title || (group[0].album ? group[0].title.replace(/ · \d+$/, '') : group[0].title);
      const titleInput = element('input');
      titleInput.maxLength = 100;
      titleInput.value = title;
      const titleLabel = element('label', 'Release title');
      titleLabel.append(titleInput);
      const descriptionText = element('textarea');
      descriptionText.rows = 3;
      descriptionText.maxLength = 1700;
      const descriptionLabel = element('label', 'YouTube description opening');
      descriptionLabel.append(descriptionText);
      const status = element('p', 'Checking package…');
      const restore = element('button', 'Load last export into editor');
      restore.className = 'restore-package';
      restore.hidden = true;
      let existingArtwork = '';
      const artworkStatus = element('output');
      const preview = element('details');
      preview.className = 'package-preview';
      preview.hidden = true;
      preview.append(element('summary', 'Watch current export'));
      status.className = 'package-status';
      const assets = element('div');
      assets.className = 'package-assets';
      const height = element('select');
      for (const resolution of [1080, 2160]) {
        const option = element('option', resolution + 'p');
        option.value = resolution;
        height.append(option);
      }
      const quality = element('label', 'Resolution');
      quality.append(height);
      const motion = studioSelect([['rain', 'Fixed camera · window rain'], ['', 'Fixed camera · still']]);
      const motionLabel = studioField('Picture motion', motion);
      const artworkFile = element('input');
      artworkFile.type = 'file';
      artworkFile.accept = 'image/png,image/jpeg,image/webp';
      const artworkLabel = element('label', 'Original or authorized artwork');
      artworkLabel.append(artworkFile);
      const artworkPrompt = element('textarea');
      artworkPrompt.rows = 2;
      artworkPrompt.maxLength = 6000;
      const promptLabel = element('label', 'Or generate artwork with a local ComfyUI prompt');
      promptLabel.append(artworkPrompt);
      const timeline = dialogueEditor();
      restore.addEventListener('click', () => {
        const saved = row.savedEdit;
        if (!saved) return;
        titleInput.value = saved.title;
        descriptionText.value = saved.description;
        if ([...height.options].some(option => Number(option.value) === saved.height)) height.value = saved.height;
        artworkFile.value = '';
        artworkPrompt.value = '';
        existingArtwork = saved.artwork.image_id || '';
        artworkStatus.textContent = existingArtwork ? 'Artwork from the last export is selected.' : '';
        motion.value = saved.artwork.motion?.includes('localized window rain') ? 'rain' : '';
        timeline.restore(saved.cues);
      });
      const candidate = element('input');
      candidate.type = 'checkbox';
      candidate.className = 'review-candidate';
      const candidateLabel = element('label', 'Render a local draft before track approval');
      candidateLabel.className = 'check';
      candidateLabel.prepend(candidate);
      const build = element('button', 'Master and render');
      build.className = 'package-build';
      candidate.addEventListener('change', () => {
        row.dataset.checkedAt = '';
        renderPackages();
      });
      build.addEventListener('click', async () => {
        build.disabled = true;
        try {
          const cues = timeline.cues();
          let artworkId = artworkPrompt.value.trim() ? '' : existingArtwork;
          if (artworkFile.files.length) {
            const file = artworkFile.files[0];
            const response = await fetch('/api/images', {method: 'POST', headers: {
              'x-image-name': encodeURIComponent(file.name)
            }, body: file});
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Artwork upload failed.');
            artworkId = data.id;
          }
          await api('/packages/' + id, {title: titleInput.value.trim(), description: descriptionText.value.trim(),
            height: Number(height.value), motion: motion.value === 'rain',
            cues, artwork_id: artworkId, artwork_prompt: artworkPrompt.value.trim(), review_candidate: candidate.checked});
          status.textContent = 'Rendering…';
        } catch (error) {
          status.textContent = error.message;
          build.disabled = false;
        }
      });
      row.append(element('h3', title), titleLabel, descriptionLabel, quality, motionLabel, artworkLabel,
        promptLabel, artworkStatus, timeline.editor, candidateLabel, build, status, restore, preview, assets);
      packages.append(row);
    }
    const reviewCandidate = row.querySelector('.review-candidate').checked;
    const eligible = group.every(track => track.state === 'complete' && track.review !== 'rejected'
      && (reviewCandidate || track.review === 'approved'));
    const build = row.querySelector('.package-build');
    if (!row.dataset.checkedAt || Date.now() - Number(row.dataset.checkedAt) > 4000) {
      row.dataset.checkedAt = Date.now();
      api('/packages/' + id).then(result => {
        build.disabled = !eligible || result.state === 'rendering';
        row.savedEdit = result.edit;
        row.querySelector('.restore-package').hidden = !result.edit;
        const preview = row.querySelector('.package-preview');
        preview.hidden = !result.assets?.includes('video.mp4');
        if (!preview.hidden && !preview.querySelector('video')) {
          const video = element('video');
          video.controls = true;
          video.preload = 'none';
          video.src = '/api/music/packages/' + id + '/video.mp4';
          preview.append(video);
        }
        const status = row.querySelector('.package-status');
        status.textContent = result.error || (result.state === 'not built' && !eligible ? 'Complete all tracks, then approve them or select a local review draft.' : result.detail || result.state);
        const assets = row.querySelector('.package-assets');
        const signature = (result.assets || []).join(' ');
        if (assets.dataset.signature !== signature) {
          assets.dataset.signature = signature;
          assets.replaceChildren(...(result.assets || []).map(asset => {
            const link = element('a', asset);
            link.href = '/api/music/packages/' + id + '/' + asset;
            link.target = '_blank';
            link.rel = 'noopener';
            return link;
          }));
        }
      }).catch(error => { row.querySelector('.package-status').textContent = error.message; });
    }
  }
}

setInterval(renderPackages, 4500);

const dialogueForm = document.querySelector('#dialogue-search');
const dialogueCandidates = document.querySelector('#dialogue-candidates');

function showCandidates(rows) {
  dialogueCandidates.replaceChildren(...rows.map(candidate => {
    const row = element('article');
    const source = element('a', candidate.title || 'Catalogue record');
    source.href = candidate.source;
    source.target = '_blank';
    source.rel = 'noopener';
    const label = element('p', candidate.status + ' · ' + (candidate.date || 'Date unknown'));
    const evidence = element('a', 'View archived catalogue record');
    evidence.href = '/api/music/dialogue/evidence/' + candidate.id;
    evidence.target = '_blank';
    evidence.rel = 'noopener';
    const panel = element('details');
    panel.append(element('summary', 'Record an evidence review'));
    const decisionForm = element('form');
    const status = element('select');
    status.name = 'status';
    for (const decision of ['Insufficient evidence', 'Pending human review', 'Rejected',
      'Expired permission', 'Approved by owner']) {
      const option = element('option', decision);
      option.selected = decision === candidate.status;
      status.append(option);
    }
    const selectLabel = element('label', 'Review status');
    selectLabel.append(status);
    decisionForm.append(selectLabel);
    const fields = {edition: 'Exact edition', excerpt: 'Exact excerpt timestamps',
      license: 'License or written permission', territories: 'Authorized territories',
      rights_notes: 'Evidence for recording, dialogue, performances, background music and adaptation',
      attribution: 'Attribution requirements', evidence_urls: 'Supporting HTTPS links, one per line'};
    for (const [name, title] of Object.entries(fields)) {
      const input = element('textarea');
      input.name = name;
      input.rows = 2;
      input.maxLength = 2500;
      input.value = name === 'evidence_urls' ? (candidate.review?.evidence_urls || []).join('\n')
        : candidate.review?.[name] || '';
      const field = element('label', title);
      field.append(input);
      decisionForm.append(field);
    }
    const owner = element('input');
    owner.type = 'checkbox';
    owner.name = 'owner_attests';
    const ownerLabel = element('label', 'I have verified the rights and territories for the exact excerpt');
    ownerLabel.append(owner);
    const save = element('button', 'Save review');
    decisionForm.append(ownerLabel, save);
    decisionForm.addEventListener('submit', async event => {
      event.preventDefault();
      save.disabled = true;
      const values = Object.fromEntries(new FormData(decisionForm));
      const {status, owner_attests, evidence_urls, ...fields} = values;
      try {
        const updated = await api('/dialogue/review/' + candidate.id, {status, fields,
          evidence_urls: evidence_urls.split(/\r?\n/).map(line => line.trim()).filter(Boolean),
          owner_attests: owner_attests === 'on'});
        label.textContent = updated.status + ' · ' + (candidate.date || 'Date unknown');
        owner.checked = false;
        message.textContent = 'Local evidence review saved.';
      } catch (error) {
        message.textContent = error.message;
      } finally {
        save.disabled = false;
      }
    });
    panel.append(decisionForm);
    row.append(source, label, element('p', candidate.uncertainties.join(' · ')), evidence, panel);
    return row;
  }));
}

dialogueForm.addEventListener('submit', async event => {
  event.preventDefault();
  const button = dialogueForm.querySelector('button');
  button.disabled = true;
  try {
    const rows = await api('/dialogue/search', Object.fromEntries(new FormData(dialogueForm)));
    showCandidates(await api('/dialogue/candidates'));
    message.textContent = rows.length ? 'Found ' + rows.length + ' catalogue records for review.' : 'No catalogue matches.';
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
api('/dialogue/candidates').then(showCandidates).catch(error => { message.textContent = error.message; });

const albumForm = document.querySelector('#create-album');
albumForm.addEventListener('submit', async event => {
  event.preventDefault();
  const button = albumForm.querySelector('button');
  button.disabled = true;
  try {
    const values = Object.fromEntries(new FormData(albumForm));
    const captions = values.captions.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    const queued = await api('/albums', {title: values.title, minutes: Number(values.minutes), captions,
      auto_package: values.auto_package === "on"});
    message.textContent = 'Queued ' + queued.length + ' tracks.';
    albumForm.reset();
    await refresh();
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

const researchForm = document.querySelector('#youtube-research');
const researchResults = document.querySelector('#youtube-results');

researchForm.addEventListener('submit', async event => {
  event.preventDefault();
  const button = researchForm.querySelector('button');
  button.disabled = true;
  researchResults.replaceChildren(element('p', 'Checking public YouTube results…'));
  try {
    const report = await api('/research/search', Object.fromEntries(new FormData(researchForm)));
    const videos = report.videos.map(video => {
      const row = element('article');
      const link = element('a', video.title);
      link.href = video.url;
      link.target = '_blank';
      link.rel = 'noopener';
      row.append(link, element('p', video.channel + ' · ' + video.views + ' views · '
        + video.views_per_day_estimate + ' estimated views/day'
        + (video.subscribers_rounded === null ? '' : ' · ' + video.subscribers_rounded + ' subscribers')));
      return row;
    });
    researchResults.replaceChildren(element('p', report.basis || 'No matches.'), ...videos);
  } catch (error) {
    researchResults.replaceChildren(element('p', error.message));
  } finally {
    button.disabled = false;
  }
});


const analyticsForm = document.querySelector('#youtube-analytics');
const analyticsResults = document.querySelector('#analytics-results');

function showAnalytics(report) {
  if (!report) return;
  const lines = report.videos.map(video => {
    const row = element('article');
    row.append(element('h3', video.title));
    const metrics = [[video.views, 'views'], [video.watch_hours, 'watch hours'],
      [video.impressions, 'impressions'], [video.ctr_percent, '% impression CTR'],
      [video.net_subscribers, 'net subscribers'],
      [video.estimated_revenue, report.currency + ' estimated revenue'],
      [video.estimated_rpm, report.currency + ' estimated per 1,000 views']];
    row.append(element('p', metrics.filter(([value]) => value !== null)
      .map(([value, name]) => value.toLocaleString() + ' ' + name).join(' · ')));
    return row;
  });
  analyticsResults.replaceChildren(element('p', report.period + ' · YouTube Studio CSV'), ...lines);
}
api('/analytics/latest').then(showAnalytics).catch(error => { analyticsResults.textContent = error.message; });

analyticsForm.addEventListener('submit', async event => {
  event.preventDefault();
  const submit = analyticsForm.querySelector('button');
  submit.disabled = true;
  try {
    const fields = new FormData(analyticsForm);
    const response = await fetch('/api/music/analytics/import?period=' + encodeURIComponent(fields.get('period')),
      {method: 'POST', body: fields.get('file')});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Analytics import failed.');
    showAnalytics(result);
    analyticsForm.reset();
  } catch (error) {
    analyticsResults.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});
// The Voices page (music-voices.js) draws the cast; this keeps `cast` current for the dialogue editor.
async function loadCasting() {
  cast = await api('/casting');
  document.dispatchEvent(new Event('studio-cast-changed'));
  return cast;
}

const productionPanel = document.querySelector('#studio-productions');
let lastProductions = '';
async function loadProductions() {
  if (!productionPanel) return;      // the Playlists page is drawn by music-library.js
  const jobs = await api('/productions');
  const signature = JSON.stringify(jobs.map(job => [job.id, job.state, job.detail, job.feedback]));
  if (signature === lastProductions) return;
  lastProductions = signature;
  productionPanel.replaceChildren(...jobs.map(job => {
    const row = element('article');
    row.append(element('h3', job.release?.title || 'Playlist ' + job.id), element('p', job.detail));
    if (job.state === 'review') {
      const notes = element('textarea');
      notes.placeholder = 'What should ORION retain or change next time?';
      notes.maxLength = 1000;
      row.append(notes);
      for (const decision of ['approved', 'rejected']) {
        const button = element('button', decision === 'approved' ? 'Approve direction' : 'Reject direction');
        button.addEventListener('click', async () => {
          try {
            await api('/productions/' + job.id + '/feedback', {decision, notes: notes.value});
            await loadProductions();
          } catch (error) {
            message.textContent = error.message;
          }
        });
        row.append(button);
      }
    }
    return row;
  }));
}
loadProductions().catch(() => {});
setInterval(() => loadProductions().catch(() => {}), 12000);

