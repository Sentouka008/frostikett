const data = JSON.parse($('data').textContent);
async function run(box, action) {
  say(box, '');
  try { await action(); } catch (error) { say(box, error.message, true); }
}
function make(tag, text = '', className = '') {
  const element = document.createElement(tag);
  element.textContent = text; element.className = className;
  return element;
}
function button(text, action) {
  const b = make('button', text);
  b.type = 'button';
  b.addEventListener('click', action);
  return b;
}
/** Kopiert auch ohne HTTPS, wo navigator.clipboard fehlt. */
function copy(text) {
  const area = make('textarea', text, 'sr');
  const focused = document.activeElement;
  document.body.append(area);
  area.select();
  const done = document.execCommand('copy');
  area.remove();
  focused?.focus();
  if (!done) throw new Error(t('Kopieren ging nicht. Markiere den Text und kopiere ihn von Hand.'));
}

async function checkPrinter() {
  say('status', t('Wird geprüft …'));
  try { say('status', (await request('/admin/status')).message); }
  catch (error) { say('status', error.message, true); }
}
$('refresh').addEventListener('click', checkPrinter);
onPrinterSaved = () => { say('printer-message', t('Drucker gespeichert.')); checkPrinter(); };
loadPrinters();
$('language').addEventListener('change', () => run('language-message', async () => {
  await request('/admin/language', {language: $('language').value});
  location.reload();
}));

for (const h of data.history) {
  const row = make('div', '', 'row'), info = make('span', [...h.lines, ...(h.beside || [])].map((l) => l[0]).join(' · '));
  info.append(make('small', t('{time} · {copies} Stück · {source}', {...h, source: t(h.source)})));
  const again = button(t('Nachdrucken'), () => run('history-message', async () => {
    again.disabled = true;
    try {
      const result = await request('/admin/reprint', {id: h.id});
      say('history-message', result.message, !result.confirmed);
    } finally { again.disabled = false; }
  }));
  row.append(info);
  if (!h.image) row.append(again);
  $('history').append(row);
}
if (!data.history.length) $('history').append(make('div', t('Gedruckte Etiketten erscheinen hier.'), 'row'));

let places = data.places;
/** Auswahl der Lagerorte; ein gelöschter Ort wird zu „Keiner“. */
function fillPlaces(select, value) {
  select.replaceChildren(new Option(t('Keiner'), ''), ...places.map((p) => new Option(p, p)));
  select.value = places.includes(value) ? value : '';
}
const colors = {green: t('Grün'), blue: t('Blau'), orange: t('Orange'), purple: t('Violett'), pink: t('Pink'), teal: t('Türkis')};
const presetsChanged = () => { $('save-presets').disabled = false; say('presets-message', ''); };
function addPreset(p) {
  const row = make('div', '', 'row preset');
  row.dataset.id = p.id;
  for (const [text, value, type] of [[t('Knopf'), p.button], [t('Text auf dem Etikett'), p.title], [t('Haltbar (Tage)'), p.days, 'number']]) {
    const box = make('label', text), input = make('input');
    input.type = type || 'text'; input.value = value;
    if (type) { input.min = 0; input.max = 3650; } else input.maxLength = 40;
    box.append(input); row.append(box);
  }
  const colorBox = make('label', t('Farbe')), select = make('select');
  for (const [value, text] of Object.entries(colors)) select.add(new Option(t(text), value));
  select.value = p.color || 'green';
  const paint = () => { select.dataset.color = select.value; };
  select.addEventListener('change', paint);
  paint();
  colorBox.append(select); row.append(colorBox);
  const placeBox = make('label', t('Lagerort')), place = make('select', '', 'place');
  fillPlaces(place, p.place);
  placeBox.append(place); row.append(placeBox);
  if (p.id) row.append(button(t('Link kopieren'), () => run('presets-message', async () => {
    copy(`${location.origin}/?preset=${p.id}`);
    say('presets-message', t('Link für „{name}“ kopiert.', {name: p.button}));
  })));
  const remove = button(t('Entfernen'), () => { row.remove(); presetsChanged(); });
  remove.classList.add('danger');
  row.append(remove);
  $('presets').append(row);
  return row;
}
const foodsChanged = () => { $('save-foods').disabled = false; say('foods-message', ''); };
let presets = data.presets;
function addFood(f) {
  const row = make('div', '', 'row preset');
  const field = (text, input) => { const box = make('label', text); box.append(input); row.append(box); return input; };
  const name = field(t('Name'), make('input')); name.value = f.name; name.maxLength = 40;
  const select = field(t('Vorlage'), make('select'));
  for (const p of presets) select.add(new Option(p.button, p.id));
  select.value = f.preset;
  const paint = () => { select.dataset.color = presets.find((p) => p.id === select.value)?.color || 'green'; };
  select.addEventListener('change', paint); paint();
  const days = field(t('Haltbar (Tage)'), make('input'));
  days.type = 'number'; days.min = 0; days.max = 3650; days.value = f.days;
  const remove = button(t('Entfernen'), () => { row.remove(); foodsChanged(); });
  remove.classList.add('danger');
  row.append(remove);
  $('foods').append(row);
  return row;
}
function showFoods(list) { $('foods').replaceChildren(); list.forEach(addFood); $('save-foods').disabled = true; }
const readFoods = () => [...$('foods').children].map((row) => {
  const [name, days] = row.querySelectorAll('input');
  return {name: name.value, preset: row.querySelector('select').value, days: Number(days.value)};
});
$('foods').addEventListener('input', foodsChanged);
function showStock(on) {
  $('stock-on').checked = on;
  $('foods-section').hidden = !on;
  $('places-section').hidden = !on;
  $('stock-link').hidden = !on;
}
$('stock-on').addEventListener('change', () => run('stock-message', async () => {
  const on = $('stock-on').checked;
  $('stock-on').disabled = true;
  try {
    await request('/admin/stock', {enabled: on});
    showStock(on);
    say('stock-message', on ? t('Vorrat eingeschaltet.') : t('Vorrat ausgeschaltet. Die Liste bleibt gespeichert.'));
  } catch (error) { showStock(!on); throw error; } finally { $('stock-on').disabled = false; }
}));
showStock(data.stock_on);
$('soon').value = data.soon;
$('soon').addEventListener('input', foodsChanged);
$('add-food').addEventListener('click', () => {
  const frozen = presets.find((p) => ['eingefroren', 'frozen'].includes(p.id)) || presets[0];
  addFood({name: '', preset: frozen.id, days: 90}).querySelector('input').focus();
  foodsChanged();
});
$('save-foods').addEventListener('click', () => run('foods-message', async () => {
  showFoods((await request('/admin/foods', {foods: readFoods(), soon: Number($('soon').value)})).foods);
  say('foods-message', t('Lebensmittel gespeichert.'));
}));
function showPresets(list) { $('presets').replaceChildren(); list.forEach(addPreset); $('save-presets').disabled = true; }
$('presets').addEventListener('input', presetsChanged);
$('add-preset').addEventListener('click', () => {
  addPreset({id: '', button: '', title: '', days: 0, color: 'green'}).querySelector('input').focus();
  presetsChanged();
});
$('save-presets').addEventListener('click', () => run('presets-message', async () => {
  const rows = [...$('presets').children].map((row) => {
    const [name, title, days] = row.querySelectorAll('input');
    return {id: row.dataset.id, button: name.value, title: title.value, days: Number(days.value),
      color: row.querySelector('select').value, place: row.querySelector('.place').value};
  });
  const open = $('save-foods').disabled ? null : readFoods();   // Ungespeichertes behalten
  const saved = await request('/admin/presets', {presets: rows});
  presets = saved.presets;
  showPresets(presets);
  showFoods(open || saved.foods);
  if (open) foodsChanged();
  say('presets-message', t('Vorlagen gespeichert.'));
}));

$('places').value = places.join('\n');
$('places').addEventListener('input', () => { $('save-places').disabled = false; say('places-message', ''); });
$('save-places').addEventListener('click', () => run('places-message', async () => {
  const saved = await request('/admin/places', {places: $('places').value.split('\n')});
  places = saved.places;
  presets = saved.presets;
  $('places').value = places.join('\n');
  document.querySelectorAll('.place').forEach((select) => fillPlaces(select, select.value));
  $('save-places').disabled = true;
  say('places-message', t('Lagerorte gespeichert.'));
}));

$('names').value = data.names.join('\n');
$('names').addEventListener('input', () => { $('save-names').disabled = false; say('names-message', ''); });
$('save-names').addEventListener('click', () => run('names-message', async () => {
  $('names').value = (await request('/admin/names', {names: $('names').value.split('\n')})).names.join('\n');
  $('save-names').disabled = true;
  say('names-message', t('Namen gespeichert.'));
}));

$('hook').textContent = `${location.origin}/api/print`;
$('token').value = data.token;
$('example').textContent = `curl -X POST ${location.origin}/api/print \\
  -H "Authorization: Bearer TOKEN" \\
  -H "Content-Type: application/json" \\
  -d '{"type":"date","item":"Soup","days":90}'`;
$('show-token').addEventListener('click', () => {
  const hidden = $('token').type === 'password';
  $('token').type = hidden ? 'text' : 'password';
  $('show-token').textContent = hidden ? t('Verbergen') : t('Anzeigen');
});
$('copy-token').addEventListener('click', () => run('token-message', async () => {
  copy($('token').value);
  say('token-message', t('Token kopiert.'));
}));
$('new-token').addEventListener('click', () => { $('token-dialog').returnValue = ''; $('token-dialog').showModal(); });
$('token-dialog').addEventListener('close', () => {
  if ($('token-dialog').returnValue !== 'replace') return;
  run('token-message', async () => {
    $('token').value = (await request('/admin/token', {})).token;
    say('token-message', t('Token ersetzt. Trage es jetzt in Home Assistant und den anderen Diensten ein.'));
  });
});

$('choose-backup').addEventListener('click', () => { $('backup-file').value = ''; $('backup-file').click(); });
$('backup-file').addEventListener('change', () => {
  if (!$('backup-file').files.length) return;
  $('backup-dialog').returnValue = '';
  $('backup-dialog').showModal();
});
$('backup-dialog').addEventListener('close', () => {
  if ($('backup-dialog').returnValue !== 'restore') return;
  run('backup-message', async () => {
    say('backup-message', t('Wird eingespielt …'));
    await restoreBackup($('backup-file').files[0]);
    say('backup-message', t('Sicherung eingespielt. Die Seite lädt neu …'));
    setTimeout(() => location.reload(), 1200);
  });
});

$('password-form').addEventListener('submit', (event) => {
  event.preventDefault();
  run('password-message', async () => {
    const result = await request('/admin/password', {old: $('old').value, new: $('new').value});
    event.target.reset();
    say('password-message', result.message);
  });
});
$('wifi-ssid').value = data.wifi.ssid;
$('wifi-password').value = data.wifi.password;
$('wifi-form').addEventListener('submit', (event) => {
  event.preventDefault();
  run('wifi-message', async () => {
    await request('/admin/wifi', {ssid: $('wifi-ssid').value, password: $('wifi-password').value});
    say('wifi-message', t('Gäste-WLAN gespeichert.'));
  });
});

for (const key of ['host', 'port', 'user']) $(`mqtt-${key}`).value = data.mqtt[key];
$('mqtt-password').placeholder = data.mqtt.password ? t('Gespeichert, leer lassen') : '';
async function checkMqtt() {
  try { const r = await request('/admin/mqtt'); say('mqtt-state', r.message, r.bad); }
  catch (error) { say('mqtt-state', error.message, true); }
}
$('mqtt-form').addEventListener('submit', (event) => {
  event.preventDefault();
  run('mqtt-message', async () => {
    await request('/admin/mqtt', {host: $('mqtt-host').value, port: Number($('mqtt-port').value),
      user: $('mqtt-user').value, password: $('mqtt-password').value});
    $('mqtt-password').value = '';
    say('mqtt-message', t('Gespeichert.'));
    say('mqtt-state', t('Verbindung wird aufgebaut …'));
    setTimeout(checkMqtt, 2500);
  });
});
showPresets(data.presets);
showFoods(data.foods);
checkPrinter();
checkMqtt();
