const form = document.getElementById('signin');
const msg = document.getElementById('msg');
const go = document.getElementById('go');
let timer = null;

function lockFor(seconds) {
  go.disabled = true;
  let left = seconds;
  const tick = () => {
    if (left <= 0) { clearInterval(timer); go.disabled = false; msg.textContent = 'You can try again.'; return; }
    const m = Math.floor(left / 60), s = String(left % 60).padStart(2, '0');
    msg.textContent = `Too many wrong tries. Try again in ${m}:${s}.`;
    left -= 1;
  };
  clearInterval(timer); tick(); timer = setInterval(tick, 1000);
}

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  msg.textContent = '';
  go.disabled = true;
  try {
    const r = await fetch('/api/signin', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: form.password.value }),
    });
    const data = await r.json().catch(() => ({}));
    if (r.ok) { location.replace('/'); return; }
    form.password.value = '';
    if (r.status === 429) { lockFor(data.seconds || 300); return; }
    if (r.status === 409) msg.textContent = 'No password is set yet. On the Pi run: sudo smartdevops-set-password';
    else msg.textContent = 'Wrong password.';
  } catch {
    msg.textContent = 'The Pi did not answer.';
  }
  go.disabled = false;
});
