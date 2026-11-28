const $ = (id) => document.getElementById(id);

const STATE_TEXT = {
  online: 'Connected: printing',
  offline: 'No connection: tickets wait on the site and print when it is back',
  not_paired: 'Not printing here (only the PC with the printers is paired)',
  stopped: 'Stopped',
};

function showResult(el, ok, text) {
  el.className = ok ? 'good' : 'error';
  el.textContent = text;
}

function cleanError(error) {
  // Electron prefixes IPC errors with "Error invoking remote method '...': Error: "
  return String((error && error.message) || error).replace(/^Error invoking remote method '[^']+': (Error: )?/, '');
}

function renderStatus(status) {
  $('status').className = `status ${status.state}`;
  $('status-text').textContent = STATE_TEXT[status.state] || status.state;
  const last = status.lastContact ? `Last contact ${new Date(status.lastContact).toLocaleTimeString()}. ` : '';
  $('status-msg').textContent = last + (status.message || '');

  const recent = status.recent || [];
  const list = $('recent');
  list.innerHTML = '';
  if (!recent.length) {
    const li = document.createElement('li');
    li.className = 'msg';
    li.textContent = 'Nothing yet.';
    list.appendChild(li);
  }
  for (const item of recent) {
    const li = document.createElement('li');
    li.className = item.ok ? '' : 'bad';
    const what = document.createElement('div');
    what.className = 'what';
    what.textContent = `${item.ok ? 'Printed' : 'Failed'}: ${item.label || item.job}`;
    const meta = document.createElement('div');
    meta.className = 'meta';
    meta.textContent = `${item.printer} · ${new Date(item.at).toLocaleTimeString()}${item.reason ? ` · ${item.reason}` : ''}`;
    li.append(what, meta);
    list.appendChild(li);
  }
}

let escposPrinters = [];
let printerNames = [];

/** Every Windows printer on its own line, with its own ESC/POS tick and Test print. */
function renderPrinters() {
  const list = $('printer-list');
  list.innerHTML = '';
  if (!printerNames.length) {
    const empty = document.createElement('div');
    empty.className = 'msg';
    empty.textContent = 'No printers installed in Windows.';
    list.appendChild(empty);
    return;
  }
  for (const name of printerNames) {
    const row = document.createElement('div');
    row.className = 'printer';

    const label = document.createElement('div');
    label.className = 'name';
    label.textContent = name;

    const check = document.createElement('label');
    check.className = 'check';
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = escposPrinters.includes(name);
    box.addEventListener('change', () => setEscpos(name, box));
    check.append(box, document.createTextNode(' ESC/POS'));

    const test = document.createElement('button');
    test.textContent = 'Test print';
    test.addEventListener('click', () => testPrint(name, test));

    row.append(label, check, test);
    list.appendChild(row);
  }
}

async function setEscpos(name, box) {
  try {
    escposPrinters = await window.ury.setEscpos(name, box.checked);
    showResult($('test-result'), true, box.checked
      ? `${name}: tickets go straight to the printer (ESC/POS). Use Test print to check.`
      : `${name}: prints through its Windows driver again.`);
  } catch (error) {
    box.checked = !box.checked;
    showResult($('test-result'), false, cleanError(error));
  }
}

async function testPrint(name, button) {
  button.disabled = true;
  try {
    await window.ury.testPrint(name);
    showResult($('test-result'), true, `Sent a test page to ${name}.`);
  } catch (error) {
    showResult($('test-result'), false, `${name}: ${cleanError(error)}`);
  } finally {
    button.disabled = false;
  }
}

async function loadPrinters() {
  try {
    printerNames = await window.ury.listPrinters();
  } catch (error) {
    printerNames = [];
    showResult($('test-result'), false, cleanError(error));
  }
  renderPrinters();
}

function renderUpdate(update) {
  const text = {
    disabled: 'Updates are off in this build (development or no update feed).',
    idle: 'Checks for updates every few hours. Update now checks, downloads and installs straight away.',
    checking: 'Checking for updates...',
    up_to_date: 'Up to date.',
    downloading: update.manual
      ? `Downloading version ${update.version || ''} (${update.progress || 0}%). It installs as soon as it is downloaded.`
      : `Downloading version ${update.version || ''} (${update.progress || 0}%). Printing carries on.`,
    ready: update.manual
      ? `Installing version ${update.version}... ${update.message || ''}`
      : `Version ${update.version} is ready. It installs by itself between 3 and 5 a.m., when the app is quit, or now with Update now (printing pauses for about 10 seconds).`,
    installing: `Installing version ${update.version}. The app opens again in a few seconds.`,
    error: `Could not check for updates: ${update.message || 'no connection'}. Will try again later.`,
  }[update.state];
  $('update-text').textContent = text || update.state;
  const working = update.manual || ['disabled', 'checking', 'downloading', 'installing'].includes(update.state);
  $('update-now').disabled = working;
  $('update-now').textContent = update.state === 'ready' ? `Restart to update to ${update.version}` : 'Update now';
}

async function load() {
  const state = await window.ury.getState();
  $('site').value = state.siteUrl || '';
  $('agent').value = state.agentName || '';
  $('version').textContent = `URY POS ${state.version}`;
  $('unpair').classList.toggle('hidden', !state.paired);
  $('paired-as').textContent = state.paired ? `Paired as ${state.agentName} (${state.branch}) on ${state.siteUrl}` : '';
  renderOpenPos();
  $('start-page').value = state.startPage || 'station';
  $('full-screen').checked = state.fullScreen !== false;
  $('text-size').value = String(state.textSize || 0.875);
  $('keyboard-button').checked = state.keyboardButton !== false;
  $('update-button').checked = state.updateButton !== false;
  $('print-as-picture').checked = state.printAsPicture !== false;
  escposPrinters = state.escposPrinters || [];
  renderPrinters();
  renderStatus(state.status);
  renderUpdate(state.update);
}

$('update-now').addEventListener('click', () => window.ury.updateNow());
window.ury.onUpdate(renderUpdate);

$('pair').addEventListener('click', async () => {
  const button = $('pair');
  button.disabled = true;
  try {
    const result = await window.ury.pair({ siteUrl: $('site').value, agentName: $('agent').value, code: $('code').value });
    $('code').value = '';
    showResult($('pair-result'), true, `Paired as ${result.agentName}. Tickets for its printers now print here.`);
    await load();
  } catch (error) {
    showResult($('pair-result'), false, cleanError(error));
  } finally {
    button.disabled = false;
  }
});

$('unpair').addEventListener('click', async () => {
  if (!confirm('This PC will stop printing until it is paired again. Continue?')) return;
  await window.ury.unpair();
  await load();
});

async function saveScreen(settings) {
  try {
    await window.ury.setScreen(settings);
    showResult($('screen-result'), true, 'Saved.');
  } catch (error) {
    showResult($('screen-result'), false, cleanError(error));
  }
}
$('start-page').addEventListener('change', () => saveScreen({ startPage: $('start-page').value }));
$('text-size').addEventListener('change', () => saveScreen({ textSize: Number($('text-size').value) }));
$('full-screen').addEventListener('change', () => saveScreen({ fullScreen: $('full-screen').checked }));
$('keyboard-button').addEventListener('change', () => saveScreen({ keyboardButton: $('keyboard-button').checked }));
$('update-button').addEventListener('change', () => saveScreen({ updateButton: $('update-button').checked }));
$('print-as-picture').addEventListener('change', async () => {
  try {
    await window.ury.setScreen({ printAsPicture: $('print-as-picture').checked });
    showResult($('test-result'), true, 'Saved. Use Test print to check.');
  } catch (error) {
    showResult($('test-result'), false, cleanError(error));
  }
});

$('refresh').addEventListener('click', loadPrinters);
function renderOpenPos() {
  $('open-pos').disabled = !$('site').value.trim();
}
$('site').addEventListener('input', renderOpenPos);
$('site').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !$('open-pos').disabled) $('open-pos').click();
});

$('open-pos').addEventListener('click', async () => {
  try {
    await window.ury.setSite($('site').value);
    $('site-result').textContent = '';
    await window.ury.openPos();
  } catch (error) {
    showResult($('site-result'), false, cleanError(error));
  }
});

window.ury.onStatus(renderStatus);
load();
loadPrinters();
