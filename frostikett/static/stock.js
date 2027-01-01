let last = null, timer;
const filters = [...document.querySelectorAll('.chips button')];
let place = '';
const bar = document.querySelector('.undo');
function show(text, bad, undo) {
  bar.hidden = false;
  say('message', text, bad);
  $('undo').hidden = !undo;
  clearTimeout(timer);
  timer = setTimeout(() => { if (!bar.contains(document.activeElement)) bar.hidden = true; }, 10000);
}
function paint(row, count) {
  row.dataset.count = count;
  showRow(row);
  row.querySelector('b').textContent = count > 1 ? ` × ${count}` : '';
}
/** Sichtbar ist, was noch da ist und am gewählten Ort liegt. */
function showRow(row) {
  row.hidden = row.dataset.count === '0' || Boolean(place && row.dataset.place !== place);
  const section = row.closest('section');
  section.hidden = ![...section.querySelectorAll('.row')].some((r) => !r.hidden);
}
filters.forEach((chip) => chip.addEventListener('click', () => {
  place = chip.dataset.place;
  filters.forEach((c) => c.setAttribute('aria-pressed', String(c === chip)));
  document.querySelectorAll('.row[data-id]').forEach(showRow);
}));
async function change(row, url, action) {
  const buttons = [row.querySelector('.use'), $('undo')];
  buttons.forEach((b) => { b.disabled = true; });
  try {
    const result = await request(url, {id: Number(row.dataset.id)});
    paint(row, result.count);
    action(result);
  } catch (error) { show(error.message, true, false); } finally {
    buttons.forEach((b) => { b.disabled = false; });
  }
}
document.querySelectorAll('.use').forEach((button) => button.addEventListener('click', () => {
  const row = button.closest('.row');
  change(row, '/stock/use', (result) => {
    last = row;
    show(result.count ? t('{item}: noch {count}', result) : t('{item} ist verbraucht.', result), false, true);
  });
}));
$('undo').addEventListener('click', () => {
  if (last) change(last, '/stock/undo', (result) => { last = null; show(t('{item} ist wieder da.', result), false, false); });
});
