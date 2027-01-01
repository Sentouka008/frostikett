const $ = (id) => document.getElementById(id);
const texts = JSON.parse($('i18n').textContent);
/** Übersetzt einen deutschen Text; {name} wird durch values.name ersetzt. */
const t = (text, values = {}) => (texts[text] || text).replace(/\{(\w+)\}/g, (all, key) => values[key] ?? all);
function say(id, message, bad = false) {
  $(id).textContent = message;
  $(id).classList.toggle('bad', bad);
}
/** Lässt eine Sicherungsdatei auswählen und spielt sie ein. */
async function restoreBackup(file) {
  let content;
  try { content = JSON.parse(await file.text()); } catch { throw new Error(t('Das ist keine gültige Sicherung von Frostikett.')); }
  await request('/admin/restore', content);
}
async function request(url, data) {
  let response;
  try {
    response = await fetch(url, data === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
    });
  } catch {
    throw new Error(t('Keine Verbindung zum Drucker-Pi. Prüfe, ob du im WLAN bist.'));
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || t('Auf dem Pi ist ein Fehler aufgetreten. Lade die Seite neu.'));
  return result;
}
