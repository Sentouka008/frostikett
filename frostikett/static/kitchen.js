const form = $('form');
const label = $('label');
const copies = $('copies');
const people = [...document.querySelectorAll('[name=person]')];
const tabs = ['datum', 'name', 'text', 'mehr'];
const chips = [...document.querySelectorAll('.chips button')];
const hints = {name: t('Name auswählen oder eingeben'), text: t('Text eingeben'), spice: t('Gewürz eingeben'),
  box: t('Zimmer eingeben'), cable: t('Beschriftung eingeben'), wifi: t('Noch nicht eingerichtet'), datum: t('Haltbarkeit prüfen')};
let busy = false, ready = false, run = 0, timer, placeFor, placeWanted;

const count = () => Number(copies.textContent);
const tab = () => form.elements.tab.value;
const kind = () => form.elements.kind.value;
const preset = () => document.querySelector('[name=preset]:checked').value;
const same = (a, b) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** Druckauftrag aus der aktuellen Auswahl, oder null, solange etwas fehlt. */
function job() {
  if (tab() === 'datum') {
    const wanted = {type: 'date', preset: preset(), item: $('item').value};
    if (!$('days')) return wanted;      // Vorrat ist ausgeschaltet
    if (!$('days').validity.valid) return null;
    wanted.track = $('track').checked;
    if ($('place') && !$('place').disabled) wanted.place = $('place').value;
    return $('days').value ? {...wanted, days: Number($('days').value)} : wanted;
  }
  if (tab() === 'name') {
    const name = $('other').value.trim() || people.find((p) => p.checked)?.value;
    return name ? {type: 'name', name, with_date: $('with-date').checked} : null;
  }
  if (tab() === 'mehr') {
    const value = (id) => $(id).value.trim();
    if (kind() === 'wifi') return form.dataset.wifi ? {type: 'wifi'} : null;
    if (kind() === 'spice') return value('spice') ? {type: 'spice', name: value('spice'), with_date: $('filled').checked} : null;
    if (kind() === 'cable') return value('cable') ? {type: 'cable', text: value('cable')} : null;
    return value('room') ? {type: 'box', room: value('room'), number: value('number'), content: $('content').value} : null;
  }
  return $('free').value.trim() ? {type: 'text', text: $('free').value, size: form.elements.size.value} : null;
}

function updateButton() {
  $('print').disabled = busy || !ready;
  $('print').textContent = busy ? t('Wird gedruckt …') : count() > 1 ? t('{count} × drucken', {count: count()}) : t('Drucken');
  $('less').disabled = busy || count() <= 1;
  $('more').disabled = busy || count() >= Number(copies.dataset.max);
}

function showEmpty(text) {
  ready = false;
  label.hidden = true;
  label.classList.remove('out');
  $('empty').hidden = false;
  $('empty').textContent = text;
  updateButton();
}

async function refresh() {
  const current = ++run, wanted = job();
  if (!wanted) { showEmpty(hints[tab() === 'mehr' ? kind() : tab()]); return; }
  try {
    const result = await request('/preview', wanted);
    if (current !== run) return;
    label.src = result.image;
    label.alt = t('Vorschau: {text}', {text: result.text});
    label.hidden = false;
    $('empty').hidden = true;
    ready = true;
    updateButton();
  } catch (error) {
    if (current !== run) return;
    showEmpty(t('Keine Vorschau'));
    say('message', error.message, true);
  }
}

/** Blendet ein, was zur Auswahl gehört. */
function showParts() {
  tabs.forEach((id) => { $(id).hidden = id !== tab(); });
  document.querySelectorAll('[data-kind]').forEach((part) => { part.hidden = part.dataset.kind !== kind(); });
  chips.forEach((chip) => chip.setAttribute('aria-pressed',
    String(same(chip.dataset.item, $('item').value) && chip.dataset.preset === preset())));
  if ($('track-row')) $('track-row').hidden = !$('item').value.trim();
  if (!$('place')) return;
  if (placeFor !== preset()) {       // neue Vorlage, neuer üblicher Ort
    placeFor = preset();
    placeWanted = document.querySelector('[name=preset]:checked').dataset.place;
  } else if (!$('place').disabled) placeWanted = $('place').value;
  // Ausgegraut steht im Feld, was noch fehlt.
  const missing = !$('item').value.trim() ? t('Erst Inhalt eintragen') : $('track').checked ? '' : t('Nur mit Vorrat');
  $('place').disabled = Boolean(missing);
  $('place-hint').textContent = missing;
  $('place').value = missing ? '-' : placeWanted;
}

/** Farbe der Etikettenart; gedruckt wird immer schwarz. */
function showColor() {
  const source = tab() === 'datum' ? '[name=preset]:checked' : '[name=tab]:checked';
  document.body.dataset.color = document.querySelector(source).dataset.color;
}

function changed(event) {
  showColor();
  if (event.target === $('other') && $('other').value) people.forEach((p) => { p.checked = false; });
  if (event.target.name === 'person') $('other').value = '';
  showParts();
  say('message', '');
  ready = false;   // erst drucken, wenn die Vorschau zur Auswahl passt
  run += 1;
  updateButton();
  clearTimeout(timer);
  timer = setTimeout(refresh, event.type === 'input' && event.target.matches('textarea, input:not([type=radio], [type=checkbox])') ? 250 : 0);
}
form.addEventListener('input', changed);
chips.forEach((chip) => chip.addEventListener('click', () => {
  const again = chip.getAttribute('aria-pressed') === 'true';
  $('item').value = again ? '' : chip.dataset.item;
  $('days').value = '';
  const wanted = [...document.querySelectorAll('[name=preset]')].find((p) => p.value === chip.dataset.preset);
  if (wanted) wanted.checked = true;
  $('item').dispatchEvent(new Event('input', {bubbles: true}));
}));

function step(by) { copies.textContent = count() + by; updateButton(); }
$('less').addEventListener('click', () => step(-1));
$('more').addEventListener('click', () => step(1));

label.addEventListener('animationend', () => label.classList.remove('out'));
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (busy || !ready) return;
  busy = true;
  say('message', '');
  updateButton();
  try {
    const result = await request('/print', {...job(), copies: count()});
    label.classList.remove('out');
    void label.offsetWidth;   // startet die Animation neu
    label.classList.add('out');
    say('message', result.message, !result.confirmed);
    copies.textContent = 1;
  } catch (error) {
    say('message', error.message, true);
  } finally {
    busy = false;
    updateButton();
  }
});

// Links von den NFC-Stickern: ?tab=name, ?preset=frozen oder ?tab=more&kind=box. Die deutschen Namen gelten weiter.
const query = new URLSearchParams(location.search);
const aliases = {date: 'datum', more: 'mehr'};
for (const [name, value] of [['tab', aliases[query.get('tab')] || query.get('tab')], ['kind', query.get('kind') || query.get('art')],
  ['preset', query.get('preset') || query.get('vorlage')]]) {
  const input = [...document.querySelectorAll(`[name=${name}]`)].find((i) => i.value === value);
  if (input) input.checked = true;
}
showParts();
showColor();
updateButton();
refresh();
