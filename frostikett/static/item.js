const entry = $('entry');
function paint(count) {
  entry.dataset.count = count;
  $('left').textContent = t('{count} von {copies}', {count, copies: entry.dataset.copies});
  $('use').hidden = count === 0;
  $('use').textContent = count > 1 ? t('Eine Packung verbraucht') : t('Verbraucht');
  $('undo').hidden = count === Number(entry.dataset.copies);
}
async function change(url, text) {
  $('use').disabled = $('undo').disabled = true;
  try {
    const {count} = await request(url, {id: Number(entry.dataset.id)});
    paint(count);
    say('message', text(count));
  } catch (error) { say('message', error.message, true); } finally { $('use').disabled = $('undo').disabled = false; }
}
$('use').addEventListener('click', () => change('/stock/use', (n) => n ? t('Abgehakt, noch {count} da.', {count: n}) : t('Abgehakt, nichts mehr da.')));
$('undo').addEventListener('click', () => change('/stock/undo', () => t('Wieder im Vorrat.')));
let place = $('place')?.value;
$('place')?.addEventListener('change', async () => {
  const wanted = $('place').value;
  $('place').disabled = true;
  try {
    await request('/stock/place', {id: Number(entry.dataset.id), place: wanted});
    place = wanted;
    say('message', t('Lagerort gespeichert.'));
  } catch (error) { $('place').value = place; say('message', error.message, true); } finally { $('place').disabled = false; }
});
paint(Number(entry.dataset.count));
if (!Number(entry.dataset.count)) say('message', t('Schon abgehakt.'));
