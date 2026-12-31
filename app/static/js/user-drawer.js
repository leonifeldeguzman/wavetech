window.userDrawer = function (d, onSubmit) {
  var f = d.querySelector('form'), file = f.elements.photo, save = f.querySelector('.ud-save');
  var crop = f.querySelector('.ud-crop'), cv = crop.querySelector('canvas'), zoom = crop.querySelector('input');
  var err = f.querySelector('[data-ud-photo-error]'), img = null, x = 0, y = 0, drag = null, busy = false;
  function state() { return JSON.stringify(Array.from(new FormData(f)).filter(function (p) { return p[0] !== 'photo'; })); }
  var start = state();
  function dirty() { return !!img || f.hasAttribute('data-error') || state() !== start; }
  function sync() { save.disabled = busy || !dirty(); }
  function open() { d.showModal(); d.offsetWidth; d.classList.add('in'); sync(); }
  function close() {
    if (busy || (dirty() && !confirm('Discard your unsaved changes?'))) return;
    d.classList.remove('in');
    setTimeout(function () { d.close(); f.reset(); clearPhoto(); f.removeAttribute('data-error'); }, 500);
  }
  function draw() {
    var s = 512 / Math.min(img.width, img.height) * zoom.value, w = img.width * s, h = img.height * s;
    x = Math.min(0, Math.max(512 - w, x)); y = Math.min(0, Math.max(512 - h, y));
    var c = cv.getContext('2d'); c.fillStyle = '#fff'; c.fillRect(0, 0, 512, 512); c.drawImage(img, x, y, w, h);
  }
  function clearPhoto() { img = null; file.value = ''; crop.hidden = true; err.textContent = ''; sync(); }
  file.onchange = function () {
    var picked = file.files[0];
    if (!picked) return clearPhoto();
    if (!/^image\/(png|jpeg|webp)$/.test(picked.type) || picked.size > 2097152) {
      clearPhoto(); err.textContent = 'Choose a JPG, PNG or WebP image, 2 MB or smaller.'; return;
    }
    var i = new Image();
    i.onload = function () {
      img = i; zoom.value = 1; crop.hidden = false; err.textContent = '';
      var s = 512 / Math.min(i.width, i.height); x = (512 - i.width * s) / 2; y = (512 - i.height * s) / 2;
      draw(); sync();
    };
    i.onerror = function () { clearPhoto(); err.textContent = 'That image could not be read.'; };
    i.src = URL.createObjectURL(picked);
  };
  zoom.oninput = draw;
  cv.onpointerdown = function (e) { drag = [e.clientX, e.clientY]; cv.setPointerCapture(e.pointerId); };
  cv.onpointerup = cv.onpointercancel = function () { drag = null; };
  cv.onpointermove = function (e) {
    if (!drag) return;
    var k = 512 / cv.clientWidth;
    x += (e.clientX - drag[0]) * k; y += (e.clientY - drag[1]) * k; drag = [e.clientX, e.clientY]; draw();
  };
  f.querySelector('[data-ud-cancel-photo]').onclick = clearPhoto;
  f.querySelectorAll('[data-ud-close]').forEach(function (b) { b.onclick = close; });
  d.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.preventDefault(); close(); } });
  d.addEventListener('cancel', function (e) { e.preventDefault(); close(); });
  d.onclick = function (e) { if (e.target === d) close(); };
  f.oninput = f.onchange = sync;
  function send() {
    busy = true; sync(); save.textContent = 'Saving…';
    if (onSubmit) onSubmit(f, function () { busy = false; save.textContent = 'Save changes'; sync(); }); else f.submit();
  }
  f.onsubmit = function (e) {
    e.preventDefault();
    if (busy || !f.reportValidity()) return;
    if (!img) return send();
    cv.toBlob(function (blob) {
      var t = new DataTransfer(); t.items.add(new File([blob], 'photo.jpg', { type: 'image/jpeg' })); file.files = t.files; send();
    }, 'image/jpeg', 0.9);
  };
  open();
  return { open: function () { start = state(); open(); } };
};