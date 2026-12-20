(() => {
  const el = id => document.getElementById(id);
  const list = document.querySelector('.photo-roll');
  const active = list.querySelector('[aria-current]');
  if (active) list.scrollTop = active.offsetTop - list.offsetTop - 80;
  function search() {
    const term = el('filter').value.trim().toLowerCase();
    let found = 0;
    for (const link of list.querySelectorAll('a')) {
      link.hidden = (el('pending').checked && link.dataset.done === '1') ||
        !link.textContent.toLowerCase().includes(term);
      if (!link.hidden) found++;
    }
    el('no-match').hidden = Boolean(found);
  }
  el('filter').oninput = el('pending').onchange = search;
  const form = el('portrait-form');
  if (!form) return;
  const frame = form.querySelector('.photo-frame'), base = frame.firstElementChild;
  const live = el('live'), preview = el('preview'), input = el('upload');
  const prepared = el('prepared'), save = el('save'), notice = el('notice');
  let stream, url, version = 0;
  function stop() {
    if (stream) stream.getTracks().forEach(t => t.stop());
    stream = null;
    live.srcObject = null;
    live.hidden = el('snap').hidden = true;
    el('camera').hidden = el('choose').hidden = false;
  }
  function clear() {
    version++;
    stop();
    prepared.value = input.value = '';
    save.disabled = true;
    base.removeAttribute("hidden");
    el('cancel').hidden = preview.hidden = true;
    preview.removeAttribute('src');
    if (url) URL.revokeObjectURL(url);
    url = null;
    notice.textContent = 'Confirm the name and admission number before saving.';
  }
  function problem(message) { clear(); notice.textContent = message; }
  async function prepare(image, width, height, token) {
    if (!width || !height || token !== version) return;
    const canvas = document.createElement('canvas');
    canvas.width = 360;
    canvas.height = 480;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff';
    ctx.fillRect(0,0,360,480);
    const w = Math.min(width,height*.75), h = w/.75;
    ctx.drawImage(image,(width-w)/2,(height-h)/2,w,h,0,0,360,480);
    stop();
    const blob = await new Promise(resolve => canvas.toBlob(resolve,'image/jpeg',.94));
    if (token !== version) return;
    if (!blob) throw Error('Image conversion failed');
    const transfer = new DataTransfer();
    transfer.items.add(new File([blob],'portrait.jpg',{type:'image/jpeg'}));
    prepared.files = transfer.files;
    url = URL.createObjectURL(blob);
    preview.src = url;
    preview.hidden = el('cancel').hidden = false;
    base.setAttribute("hidden", "");
    notice.textContent = 'Check the crop and student details, then save or try again.';
    save.disabled = false;
  }
  el('camera').onclick = async () => {
    clear();
    const token = version;
    el('cancel').hidden = false;
    notice.textContent = 'Allow the browser to use your camera.';
    try {
      const camera = await navigator.mediaDevices.getUserMedia({
        video:{facingMode:{ideal:'environment'},width:{ideal:1280},height:{ideal:960}},audio:false
      });
      if (token !== version) { camera.getTracks().forEach(t => t.stop()); return; }
      stream = camera;
      live.srcObject = stream;
      base.setAttribute("hidden", "");
      el('camera').hidden = el('choose').hidden = true;
      live.hidden = false;
      await live.play();
      if (token !== version) return;
      notice.textContent = 'Centre the student’s face before taking the photo.';
      el('snap').hidden = false;
    } catch {
      if (version === token) problem('Camera unavailable. Use HTTPS or localhost, check permission, or choose a file.');
    }
  };
  el('snap').onclick = () => prepare(live,live.videoWidth,live.videoHeight,version)
    .catch(() => problem('Capture failed. Try again or choose a file.'));
  el('choose').onclick = () => { input.value=''; input.click(); };
  input.onchange = async () => {
    const file = input.files[0];
    if (!file) return;
    clear();
    const token = version;
    if (!['image/jpeg','image/png','image/webp'].includes(file.type) || file.size > 6*1024*1024)
      return problem('Choose a JPEG, PNG or WebP file up to 6 MB.');
    const image = new Image(), source = URL.createObjectURL(file);
    try {
      image.src = source;
      await image.decode();
      if (version !== token) return;
      if (Math.min(image.naturalWidth,image.naturalHeight)<100) return problem('Please choose a larger photo.');
      await prepare(image,image.naturalWidth,image.naturalHeight,token);
    } catch {
      if (version === token) problem('Could not prepare this image. Try another photograph.');
    } finally { URL.revokeObjectURL(source); }
  };
  el('cancel').onclick = clear;
  window.addEventListener('pagehide',clear);
  document.addEventListener('visibilitychange', () => { if (document.hidden && stream) clear(); });
  let busy = false;
  form.addEventListener('submit', event => {
    if (busy) { event.preventDefault(); return; }
    busy = true;
    notice.textContent = 'Saving…';
  });
  window.addEventListener('pageshow', () => { busy = false; });
})();
