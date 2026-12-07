/* Quote view – share actions */
(() => {
  const S = JSON.parse(document.getElementById('share').textContent);
  const mailDlg = document.getElementById('mailDlg'), form = document.getElementById('mailForm');
  const busy = document.getElementById('pdfBusy');

  async function getPdfFile() {
    busy.hidden = false;
    try {
      const res = await fetch(S.pdf_url, { cache: 'no-store' });
      if (!res.ok) throw new Error((await res.text()).slice(0, 200) || ('Server error ' + res.status));
      const blob = await res.blob();
      if (blob.size < 1000) throw new Error('empty PDF received');
      return new File([blob], S.filename, { type: 'application/pdf' });
    } finally { busy.hidden = true; }
  }
  const download = file => {
    const url = URL.createObjectURL(file);
    const a = document.createElement('a'); a.href = url; a.download = file.name; a.rel = 'noopener';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  };

  /* Download: build the PDF, then save it to the device (never opens the PDF in the browser tab). */
  const dlBtn = document.getElementById('btnDl');
  dlBtn.addEventListener('click', async () => {
    dlBtn.disabled = true; dlBtn.textContent = '⏳ Preparing PDF…';
    try {
      const file = await getPdfFile();
      download(file);
      toast('PDF downloaded ✓ (' + (file.size / 1048576).toFixed(1) + ' MB)', 4000);
    } catch (e) {
      toast('PDF could not be created: ' + String(e.message || e).slice(0, 140) + ' – please try again.', 7000);
    } finally { dlBtn.disabled = false; dlBtn.textContent = dlBtn.dataset.label; }
  });

  /* WhatsApp: on phones this shares the PDF itself; on a computer it opens the chat with the
     message ready and downloads the PDF so you can attach it. */
  document.getElementById('btnWa').addEventListener('click', async () => {
    let file;
    try { file = await getPdfFile(); } catch (e) { toast('PDF could not be created: ' + e.message.slice(0, 120), 5000); return; }
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      try { await navigator.share({ files: [file], text: S.wa_msg, title: S.subject }); return; }
      catch (e) { if (e.name === 'AbortError') return; }
    }
    download(file);
    window.open('https://wa.me/' + S.wa_phone + '?text=' + encodeURIComponent(S.wa_msg), '_blank');
    toast('PDF downloaded – attach it in the WhatsApp chat that just opened.', 6000);
  });

  document.getElementById('btnMail').addEventListener('click', () => mailDlg.showModal());
  document.getElementById('mailto').addEventListener('click', async () => {
    try { download(await getPdfFile()); } catch (e) { toast('PDF could not be created.'); }
    const to = form.to.value.trim();
    location.href = 'mailto:' + encodeURIComponent(to) + '?subject=' + encodeURIComponent(form.subject.value) +
      '&body=' + encodeURIComponent(form.body.value);
    toast('PDF downloaded – attach it to the email.', 6000);
  });
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const btn = form.querySelector('button[type=submit]'); btn.disabled = true; btn.textContent = 'Sending…';
    const r = await api(location.pathname + '/email', { json: { to: form.to.value, subject: form.subject.value, body: form.body.value } });
    btn.disabled = false; btn.textContent = 'Send with PDF';
    if (r.ok) { mailDlg.close(); toast('Email sent ✓'); } else toast(r.error || 'Could not send', 6000);
  });
})();
