import {createVoice} from './voice.js';
const $ = id => document.getElementById(id);
let ws, voice, retry, confirmation, boot;
const replies = new Map(), tasks = new Map();
const note = text => { $('notice').textContent = text; };
function send(data) {
  if (ws?.readyState !== WebSocket.OPEN) { note('Disconnected. Your instruction was not sent.'); return false; }
  ws.send(JSON.stringify(data)); return true;
}
function connected(on) {
  for (const id of ['text','send','mic','stop']) $(id).disabled = !on;
  $('link').textContent = on ? 'Connected' : 'Disconnected';
}
function message(role, text) {
  const el = document.createElement('div'); el.className = `msg ${role}`;
  const name = document.createElement('b'), body = document.createElement('span');
  name.textContent = role === 'user' ? 'YOU' : 'ORION'; body.textContent = text;
  el.append(name, body); $('chat').append(el);
  while ($('chat').children.length > 100) $('chat').firstChild.remove();
  $('chat').scrollTop = $('chat').scrollHeight; return body;
}
function feed(m) {
  const el = document.createElement('p'); el.textContent = `${m.ts || ''} ${m.text || ''}`; $('feed').prepend(el);
  while ($('feed').children.length > 60) $('feed').lastChild.remove();
}
function renderTasks() {
  $('tasks').replaceChildren();
  if (!tasks.size) $('tasks').textContent = 'No active tasks.';
  for (const [id,t] of tasks) {
    const el = document.createElement('div'); el.className = 'task';
    const label = document.createElement('b'), text = document.createElement('span');
    label.textContent = t.label || t.name || 'Task'; text.textContent = t.text || t.detail || 'Working'; el.append(label,text);
    for (const action of (['develop_orion','ask_claude_code'].includes(t.name) ? ['pause','resume','cancel'] : ['cancel'])) {
      const b = document.createElement('button'); b.textContent = action;
      b.onclick = () => send(action === 'cancel' ? {type:'cancel_task',task:id} : {type:'coding_control',action,task:id});
      el.append(b);
    }
    $('tasks').append(el);
  }
}
function event(m) {
  if (m.type === 'hello') {
    if (boot && boot !== m.boot) { location.reload(); return; } boot = m.boot;
    connected(true); $('pair').hidden = true; $('chat').replaceChildren(); replies.clear();
    (m.chat || []).forEach(c => message(c.role, c.text));
    $('feed').replaceChildren(); (m.feed || []).forEach(feed);
    tasks.clear(); (m.tasks || []).forEach(t => tasks.set(t.id,t)); renderTasks();
  } else if (m.type === 'user') message('user',m.text);
  else if (m.type === 'reply') {
    if (!replies.has(m.id)) replies.set(m.id,message('assistant',''));
    replies.get(m.id).textContent = m.text;
    $('chat').scrollTop = $('chat').scrollHeight;
  } else if (m.type === 'feed') feed(m);
  else if (m.type === 'node_start') { tasks.set(m.id,m); renderTasks(); }
  else if (m.type === 'node_progress' || m.type === 'node_identity') { if (tasks.has(m.id)) Object.assign(tasks.get(m.id),m); renderTasks(); }
  else if (m.type === 'node_end') { tasks.delete(m.id); renderTasks(); }
  else if (m.type === 'alert') note(m.text);
  else if (m.type === 'remote_confirmation') {
    confirmation = m.token; $('confirm-text').textContent = m.text;
    if (!$('confirm').open) $('confirm').showModal();
  }
}
async function connect() {
  clearTimeout(retry);
  if (ws && [WebSocket.OPEN,WebSocket.CONNECTING].includes(ws.readyState)) return;
  try {
    const r = await fetch('/api/session/status',{cache:'no-store'});
    if (!r.ok) { connected(false); $('pair').hidden = location.protocol !== 'https:';
      note(location.protocol === 'https:' ? 'Pair this phone to continue.' : 'Open Mobile from your authenticated ORION desktop window.'); return; }
    $('desktop').hidden = location.protocol === 'https:';
    ws = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws`);
    ws.onmessage = e => { try { event(JSON.parse(e.data)); } catch { note('Could not read an update.'); } };
    ws.onclose = () => { connected(false); confirmation = null; $('confirm').close(); voice?.cancelCapture(); retry=setTimeout(connect,2000); };
  } catch { connected(false); retry=setTimeout(connect,3000); }
}
$('pair-form').onsubmit = async e => {
  e.preventDefault();
  try {
    const r = await fetch('/api/mobile/pair',{method:'POST',headers:{'X-Orion-Pair':$('code').value.trim()}});
    $('code').value = '';
    if (!r.ok) { note('Pairing failed. Generate a fresh code on your PC.'); return; }
    note('Phone paired.'); connect();
  } catch { note('Cannot reach ORION. Check your Tailscale connection.'); }
};
$('new-code').onclick = async () => {
  try {
    const r = await fetch('/api/mobile/code',{method:'POST'});
    if (!r.ok) { note('Only the authenticated desktop window can generate pairing codes.'); return; }
    $('pair-code').textContent = (await r.json()).code;
    setTimeout(() => { $('pair-code').textContent = ''; },300000);
  } catch { note('Could not generate a code.'); }
};
$('command').onsubmit = e => {
  e.preventDefault(); const text = $('text').value.trim();
  if (text && send({type:'user_text',text})) $('text').value = '';
};
$('approve').onclick = () => { if (confirmation) send({type:'confirm_remote',token:confirmation}); confirmation=null; $('confirm').close(); };
$('decline').onclick = () => { confirmation=null; $('confirm').close(); };
$('stop').onclick = () => send({type:'stop'});
$('mic').onclick = async () => {
  try {
    voice ||= createVoice({onText:text => { $('text').value=text; note('Review the transcript, then tap Send.'); },
      onHint:note,onMic:ok => { if (!ok) note('Microphone unavailable. Allow microphone access or type instead.'); },
      onCapture:on => { $('mic-state').textContent=on ? 'Listening…' : 'Voice stays on your PC'; }});
    await voice.pttStart(); voice.pttEnd();
  } catch { note('Microphone unavailable. Allow microphone access over HTTPS, or type instead.'); }
};
document.addEventListener('visibilitychange',() => { if (!document.hidden) connect(); else voice?.cancelCapture(); });
window.addEventListener('online',connect);
connect();
