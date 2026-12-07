/* Shared helpers */
window.CSRF = document.querySelector('meta[name=csrf-token]')?.content || '';

window.toast = function (msg, ms = 2600) {
  const t = document.getElementById('toast');
  if (!t) return;
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove('show'), ms);
};

window.api = async function (url, opts = {}) {
  const o = Object.assign({ method: 'POST', headers: {} }, opts);
  o.headers['X-CSRF-Token'] = window.CSRF;
  if (o.json !== undefined) {
    o.headers['Content-Type'] = 'application/json';
    o.body = JSON.stringify(o.json);
    delete o.json;
  }
  let res, data = {};
  try {
    res = await fetch(url, o);
    data = await res.json();
  } catch (e) {
    data = { ok: false, errors: ['Network problem – please try again.'] };
  }
  if (res && res.status === 401) { location.href = '/login'; }
  return data;
};

window.inr = function (n) {
  n = Number(n) || 0;
  const neg = n < 0; n = Math.abs(n);
  const paise = Math.round(n * 100), whole = Math.floor(paise / 100), frac = paise % 100;
  let s = String(whole);
  if (s.length > 3) {
    let head = s.slice(0, -3), tail = s.slice(-3), parts = [];
    while (head.length > 2) { parts.unshift(head.slice(-2)); head = head.slice(0, -2); }
    if (head) parts.unshift(head);
    s = parts.concat(tail).join(',');
  }
  if (frac) s += '.' + String(frac).padStart(2, '0');
  return (neg ? '-' : '') + '₹' + s;
};

/* dialogs: close buttons + click on backdrop */
document.querySelectorAll('dialog.dlg').forEach(d => {
  d.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', () => d.close()));
  d.addEventListener('click', e => { if (e.target === d) d.close(); });
});

/* Logo uploads: shrink big images in the browser (Vercel accepts only ~4.5 MB per request) */
document.querySelectorAll('input[type=file][name=logo]').forEach(inp => inp.addEventListener('change', async () => {
  const f = inp.files && inp.files[0];
  if (!f || f.size < 1.5 * 1024 * 1024) return;
  try {
    const bmp = await createImageBitmap(f, { imageOrientation: 'from-image' });
    const sc = Math.min(1, 700 / Math.max(bmp.width, bmp.height));
    const cv = document.createElement('canvas');
    cv.width = Math.round(bmp.width * sc); cv.height = Math.round(bmp.height * sc);
    cv.getContext('2d').drawImage(bmp, 0, 0, cv.width, cv.height);
    const blob = await new Promise(r => cv.toBlob(r, 'image/png'));
    const dt = new DataTransfer(); dt.items.add(new File([blob], 'logo.png', { type: 'image/png' }));
    inp.files = dt.files;
  } catch (e) { /* send the original */ }
}));
