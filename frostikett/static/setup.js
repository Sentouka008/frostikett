const data = JSON.parse($('data').textContent);
const steps = [...document.querySelectorAll('[data-step]')];
const firstStep = $('setup').dataset.fresh ? 0 : 1;      // das Passwort gibt es nur beim ersten Mal
let current = 0, busy = false;

const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });
function number(id, text) {
  if (!$(id).value || !$(id).validity.valid) { $(id).focus(); throw new Error(text); }
  return Number($(id).value);
}

async function checkPrinter() {
  $('test').disabled = true;
  say('status', t('Wird geprüft …'));
  try { say('status', (await request('/admin/status')).message); $('test').disabled = false; }
  catch (error) { say('status', error.message, true); }
}

/** Speichert einen Schritt. Ein Fehler hält die Einrichtung dort an. */
const save = {
  async password() {
    if ($('password').value !== $('repeat').value) { $('repeat').focus(); throw new Error(t('Die Passwörter sind verschieden.')); }
    await request('/setup/password', {password: $('password').value, language: $('language').value});
    location.replace('/setup');      // lädt die gespeicherten Werte und überspringt das Passwort
    return true;
  },
  async printer() {},
  async stock() {
    await request('/admin/stock', {enabled: $('stock-on').checked,
      ...($('stock-on').checked ? {soon: number('soon', t('Bitte 0 bis 3650 Tage eintragen.'))} : {})});
  },
  async names() { await request('/admin/names', {names: $('names').value.split('\n')}); },
  async wifi() {
    const on = $('wifi-on').checked;
    if (on && !$('wifi-ssid').value.trim()) { $('wifi-ssid').focus(); throw new Error(t('Bitte den WLAN-Namen eintragen.')); }
    await request('/admin/wifi', on ? {ssid: $('wifi-ssid').value, password: $('wifi-password').value} : {ssid: '', password: ''});
  },
  async mqtt() {
    const on = $('mqtt-on').checked;
    if (!on) { await request('/admin/mqtt', {host: ''}); return; }
    if (!$('mqtt-host').value.trim()) { $('mqtt-host').focus(); throw new Error(t('Bitte die IP von Home Assistant eintragen.')); }
    await request('/admin/mqtt', {host: $('mqtt-host').value, port: number('mqtt-port', t('Bitte einen gültigen Port eintragen.')),
      user: $('mqtt-user').value, password: $('mqtt-password').value});
    for (let i = 0; i < 16; i += 1) {
      await wait(500);
      const state = await request('/admin/mqtt');
      if (state.bad) throw new Error(state.message);
      if (state.connected) return;
    }
    throw new Error(t('Home Assistant antwortet nicht. Prüfe die IP oder schalte die Verbindung vorerst aus.'));
  },
  async done() {
    await request('/admin/setup-done', {});
    location.href = '/';
    return true;
  },
};

function paint() {
  $('next').disabled = $('back').disabled = busy;
  const last = current === steps.length - 1;
  $('next').textContent = busy ? t('Moment …') : last ? t('Zur Druckseite') : t('Weiter');
}
function show(index, focus = true) {
  current = index;
  steps.forEach((step, i) => { step.hidden = i !== index; });
  $('progress').textContent = t('Schritt {step} von {total}', {step: index + 1, total: steps.length});
  $('back').hidden = index <= firstStep || (firstStep === 0);
  say('message', '');
  paint();
  scrollTo(0, 0);
  if (focus) steps[index].querySelector('h1').focus();
  if (steps[index].dataset.step === 'printer') { loadPrinters(); checkPrinter(); }
}

document.querySelectorAll('[data-shows]').forEach((toggle) => {
  const paintMore = () => { $(toggle.dataset.shows).hidden = !toggle.checked; };
  toggle.addEventListener('change', paintMore);
  toggle.paintMore = paintMore;
});
if (!firstStep) $('mqtt-port').value = 1883;
else {
  $('stock-on').checked = data.stock_on;
  $('soon').value = data.soon;
  $('names').value = data.names.join('\n');
  $('wifi-on').checked = Boolean(data.wifi.ssid);
  $('wifi-ssid').value = data.wifi.ssid;
  $('wifi-password').value = data.wifi.password;
  $('mqtt-on').checked = Boolean(data.mqtt.host);
  for (const key of ['host', 'port', 'user']) $(`mqtt-${key}`).value = data.mqtt[key];
  $('mqtt-password').placeholder = data.mqtt.password ? t('Gespeichert, leer lassen') : '';
}
document.querySelectorAll('[data-shows]').forEach((toggle) => toggle.paintMore());
$('address').textContent = `${location.origin}/`;

$('language').addEventListener('change', () => location.replace(`/setup?language=${$('language').value}`));
onPrinterSaved = checkPrinter;
$('check').addEventListener('click', checkPrinter);
$('test').addEventListener('click', async () => {
  $('test').disabled = true;
  say('message', '');
  try {
    const result = await request('/print', {type: 'text', text: t('Hallo!'), size: 'large'});
    say('message', result.message, !result.confirmed);
  } catch (error) { say('message', error.message, true); } finally { $('test').disabled = false; }
});
$('choose-backup')?.addEventListener('click', () => { $('backup-file').value = ''; $('backup-file').click(); });
$('backup-file')?.addEventListener('change', async () => {
  if (!$('backup-file').files.length) return;
  $('choose-backup').disabled = true;
  say('message', t('Wird eingespielt …'));
  try {
    await restoreBackup($('backup-file').files[0]);
    location.href = '/';
  } catch (error) { say('message', error.message, true); $('choose-backup').disabled = false; }
});
$('back').addEventListener('click', () => show(current - 1));
$('setup').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (busy) return;
  busy = true;
  say('message', '');
  paint();
  let leaving = false;
  try {
    leaving = await save[steps[current].dataset.step]();
    if (!leaving) { busy = false; show(current + 1); }
  } catch (error) { say('message', error.message, true); } finally {
    if (!leaving) { busy = false; paint(); }
  }
});
show(firstStep, false);
$('setup').addEventListener('input', () => say('message', ''));
