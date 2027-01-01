/** Druckerauswahl für Verwaltung und Einrichtung. */
let queues = [];
let onPrinterSaved = () => {};
function paintPrinter() {
  const queue = queues.find((q) => q.queue === $('device').value);
  $('size-row').hidden = !queue;
  $('red-row').hidden = Boolean(queue);
  return queue;
}
function fillSizes(queue, wanted) {
  $('label-size').replaceChildren(...queue.sizes.map((s) => new Option(s.text, s.id)));
  $('label-size').value = queue.sizes.some((s) => s.id === wanted) ? wanted : queue.default;
}
async function loadPrinters() {
  try {
    const result = await request('/admin/printer');
    queues = result.queues;
    $('device').replaceChildren($('device').options[0], ...queues.map((q) => new Option(q.queue, q.queue)));
    $('device').value = result.current.queue || '';
    $('red').checked = Boolean(result.current.red);
    const queue = paintPrinter();
    if (queue) fillSizes(queue, result.current.size);
  } catch (error) { say('status', error.message, true); }
}
$('printer-choice').addEventListener('change', async (event) => {
  const queue = paintPrinter();
  if (queue && event.target === $('device')) fillSizes(queue);
  try {
    await request('/admin/printer', queue ? {type: 'cups', queue: queue.queue, size: $('label-size').value}
      : {type: 'brother', red: $('red').checked});
    onPrinterSaved();
  } catch (error) { say('status', error.message, true); }
});
