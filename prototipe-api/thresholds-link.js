function addLogout(drawer) {
  const logout = document.createElement('form');
  logout.className = 'staff-logout';
  logout.method = 'post';
  logout.action = '/logout';
  const submit = document.createElement('button');
  submit.type = 'submit';
  submit.textContent = 'Keluar';
  logout.append(submit);
  const feedback = document.createElement('span');
  feedback.className = 'logout-feedback';
  feedback.setAttribute('role', 'status');
  logout.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    feedback.textContent = '';
    try {
      // Form navigasi dapat mengirim Origin null saat Referrer-Policy memakai no-referrer.
      const response = await fetch('/logout', { method: 'POST', redirect: 'manual', signal: AbortSignal.timeout(8000) });
      if (response.type !== 'opaqueredirect') throw new Error('Gagal keluar');
      location.replace('/page/warga');
    } catch {
      feedback.textContent = 'Belum berhasil keluar. Coba lagi.';
      submit.disabled = false;
    }
  });
  logout.append(feedback);
  drawer.append(logout);
}

async function pollSensorConnection(indicator) {
  let online = false;
  try {
    const response = await fetch('/api/resident/status', { signal: AbortSignal.timeout(5000) });
    if (response.ok) {
      const status = await response.json();
      online = status.device?.online === true;
      const timer = document.querySelector('#staff-rain-timer');
      const seconds = status.device?.context?.rain_wet_seconds;
      if (timer) timer.textContent = online && Number.isInteger(seconds)
        ? `Pelat hujan · ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')} / 2:00`
        : 'Durasi pelat belum tersedia';
    }
  } catch {
    // Tampilkan Terputus juga bila API gagal dijangkau.
  }
  const state = online ? 'Terhubung' : 'Terputus';
  indicator.dataset.state = online ? 'online' : 'offline';
  if (indicator.textContent !== state) indicator.textContent = state;
  setTimeout(() => pollSensorConnection(indicator), 2000);
}

function addSidebar(bar) {
  const topbar = bar.closest('.topbar');
  const brand = topbar.querySelector('.brand');
  const drawer = document.createElement('dialog');
  drawer.id = 'staff-sidebar';
  drawer.className = 'staff-sidebar';
  drawer.setAttribute('aria-labelledby', 'staff-sidebar-title');
  const heading = document.createElement('div');
  heading.className = 'sidebar-heading';
  const title = document.createElement('h2');
  title.id = 'staff-sidebar-title';
  title.textContent = 'Navigasi';
  const close = document.createElement('button');
  close.type = 'button';
  close.textContent = 'Tutup';
  heading.append(title, close);
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'sidebar-toggle';
  toggle.setAttribute('aria-label', 'Buka menu');
  toggle.setAttribute('aria-controls', drawer.id);
  toggle.setAttribute('aria-expanded', 'false');
  const logo = brand.querySelector('.brand-mark');
  if (!logo) return;
  toggle.append(logo);
  brand.before(toggle);
  if (location.pathname === '/page') bar.querySelector('[href="/page"]')?.setAttribute('aria-current', 'page');
  drawer.append(heading, bar);
  if (!bar.querySelector('[href="/login"]')) addLogout(drawer);
  document.body.append(drawer);
  toggle.addEventListener('click', () => {
    drawer.showModal();
    toggle.setAttribute('aria-expanded', 'true');
  });
  close.addEventListener('click', () => drawer.close());
  drawer.addEventListener('click', event => {
    if (event.target !== drawer) return;
    const bounds = drawer.getBoundingClientRect();
    if (event.clientX >= bounds.right || event.clientY < bounds.top || event.clientY >= bounds.bottom) drawer.close();
  });
  drawer.addEventListener('close', () => {
    toggle.setAttribute('aria-expanded', 'false');
    toggle.focus();
  });
}

function setupPortalNav() {
  const bar = document.querySelector('.main-nav');
  const controls = bar?.closest('.topbar-right');
  if (!controls) return;

  const staff = bar.querySelector('[href="/"]');
  const residentTab = bar.querySelector('[href="/warga"]');
  if (staff && residentTab) {
    document.querySelector('.topbar .brand-copy h1').textContent = 'Sensor Longsor';
    document.title = 'Dasbor Teknisi · Sensor Longsor';
    const indicator = document.createElement('span');
    indicator.className = 'sensor-connection';
    indicator.setAttribute('role', 'status');
    indicator.textContent = 'Memeriksa sensor';
    controls.append(indicator);
    const timer = document.createElement('p');
    timer.id = 'staff-rain-timer';
    document.querySelector('main')?.prepend(timer);
    pollSensorConnection(indicator);

    staff.href = '/page';
    // Ganti tab bawaan agar browser membuka halaman warga dari server.
    const resident = residentTab.cloneNode(true);
    resident.href = '/page/warga';
    residentTab.replaceWith(resident);

    const settings = document.createElement('a');
    settings.href = '/page/pengaturan';
    settings.textContent = 'Ambang';
    settings.setAttribute('aria-label', 'Pengaturan Ambang');
    for (const external of [resident, settings]) {
      external.addEventListener('click', event => event.stopPropagation());
    }
    bar.append(settings);
  }

  if (document.body.dataset.auth === 'session') {
    const indicator = controls.querySelector('.sensor-connection');
    if (indicator) pollSensorConnection(indicator);
  }
  addSidebar(bar);
}

window.addEventListener('TrunkApplicationStarted', setupPortalNav, { once: true });
setupPortalNav();
