// Shared HUD remote access: pairing and explicit, one-use server challenges.
export const remote = location.protocol === 'https:';
export function remoteAccess({connect, send, notify}) {
  const pair = document.querySelector('#phone-pair');
  const dialog = document.querySelector('#remote-confirm');
  let token = null, expiry;
  function clear() {
    token = null; clearTimeout(expiry); dialog.close();
    document.querySelector('#remote-review').textContent = '';
  }
  document.querySelector('#phone-pair-form').onsubmit = async e => {
    e.preventDefault();
    const input = document.querySelector('#phone-code');
    const code = input.value.trim(); input.value = '';
    try {
      const response = await fetch('/api/mobile/pair', {method:'POST', headers:{'X-Orion-Pair':code}});
      if (!response.ok) throw new Error('Invalid or expired code. Generate a fresh code on your PC.');
      pair.hidden = true; connect();
    } catch (error) { document.querySelector('#pair-notice').textContent = error.message; }
  };
  document.querySelector('#remote-approve').onclick = () => {
    if (token) send({type:'confirm_remote', token});
    clear();
  };
  document.querySelector('#remote-decline').onclick = clear;
  dialog.addEventListener('cancel', clear);
  return {
    locked() { if (remote) pair.hidden = false; },
    clear,
    challenge(m) {
      clear(); token = m.token;
      document.querySelector('#remote-review').textContent = m.text;
      dialog.showModal();
      expiry = setTimeout(() => { clear(); notify('Confirmation expired. Send the instruction again.'); }, 60000);
    },
  };
}
