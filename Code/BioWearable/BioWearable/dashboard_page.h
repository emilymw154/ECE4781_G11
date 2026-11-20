// =============================================================================
//  dashboard_page.h  -  the web page the Beetle serves (HTML + CSS + JavaScript)
//  It is one self-contained page: no internet connection or app is needed.
// =============================================================================
#pragma once
#include <Arduino.h>

const char DASHBOARD_HTML[] PROGMEM = R"HTML(<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BioWearable</title>
<style>
  :root {
    --bg:#f4f5f7; --card:#ffffff; --ink:#16181d; --muted:#667085; --line:#e3e6eb;
    --c1:#2563eb; --c2:#d9480f; --c3:#0f9d76; --ok:#0f9d76; --bad:#c92a2a;
  }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#0f1115; --card:#181b21; --ink:#eceef2; --muted:#98a2b3; --line:#2a2f38;
            --c1:#6ea8fe; --c2:#ff9a62; --c3:#4fd1a5; --ok:#4fd1a5; --bad:#ff8787; }
  }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink);
         font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }
  main { max-width:980px; margin:0 auto; padding:16px; }
  header { display:flex; flex-wrap:wrap; align-items:center; gap:8px 16px; margin-bottom:14px; }
  h1 { font-size:20px; margin:0; flex:1 1 auto; }
  h2 { font-size:14px; margin:0; font-weight:600; }
  .chips { display:flex; flex-wrap:wrap; gap:6px; }
  .chip { font-size:12px; padding:3px 9px; border:1px solid var(--line); border-radius:999px; color:var(--muted); }
  .chip.on { color:var(--ok); border-color:var(--ok); }
  .chip.off { color:var(--bad); border-color:var(--bad); }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px; }
  .charts { display:grid; gap:12px; }
  .chart-head { display:flex; flex-wrap:wrap; align-items:center; gap:6px 14px; margin-bottom:8px; }
  .chart-head h2 { flex:1 1 auto; }
  .legend { display:flex; gap:12px; font-size:12px; color:var(--muted); }
  .legend i { display:inline-block; width:10px; height:3px; border-radius:2px; margin-right:5px; vertical-align:middle; }
  canvas { display:block; width:100%; height:170px; }
  .note { font-size:12px; color:var(--muted); margin:6px 0 0; }
  button { font:inherit; font-weight:600; padding:7px 14px; border-radius:8px; cursor:pointer;
           border:1px solid var(--c1); background:var(--c1); color:#fff; }
  button.secondary { background:transparent; color:var(--c1); }
  button.stop { background:var(--bad); border-color:var(--bad); }
  button:disabled { opacity:.45; cursor:not-allowed; }
  h3 { font-size:13px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:20px 0 8px; }
  .tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; }
  .tile .label { font-size:13px; color:var(--muted); }
  .tile .value { font-size:34px; font-weight:650; line-height:1.15; margin-top:2px; font-variant-numeric:tabular-nums; }
  .tile .value small { font-size:15px; font-weight:500; color:var(--muted); margin-left:4px; }
  .tile .sub { font-size:12px; color:var(--muted); margin-top:2px; min-height:1.4em; }
</style>
</head>
<body>
<main>
  <header>
    <h1>BioWearable</h1>
    <div class="chips">
      <span class="chip" id="chipLink">Connecting</span>
      <span class="chip" id="chipAccel">Accelerometer</span>
      <span class="chip" id="chipPpg">PPG</span>
      <span class="chip" id="chipBioz">BioZ</span>
    </div>
  </header>

  <section class="charts">
    <div class="card">
      <div class="chart-head">
        <h2>Movement (accelerometer, g)</h2>
        <div class="legend">
          <span><i style="background:var(--c1)"></i>X</span>
          <span><i style="background:var(--c2)"></i>Y</span>
          <span><i style="background:var(--c3)"></i>Z</span>
        </div>
      </div>
      <canvas id="cvAccel"></canvas>
    </div>

    <div class="card">
      <div class="chart-head">
        <h2>Pulse sensor trend (last 2 minutes)</h2>
        <div class="legend">
          <span><i style="background:var(--c2)"></i>Heart rate (bpm)</span>
          <span><i style="background:var(--c1)"></i>SpO2 (%)</span>
        </div>
      </div>
      <canvas id="cvPpg"></canvas>
      <p class="note">This pulse board reports finished heart-rate and SpO2 numbers every 4 seconds, not the raw light waveform.</p>
    </div>

    <div class="card">
      <div class="chart-head">
        <h2>BioZ impedance |Z| (ohms)</h2>
        <button id="btnCal" class="secondary" disabled>Calibrate</button>
        <button id="btnBioz" disabled>Start BioZ</button>
      </div>
      <canvas id="cvBioz"></canvas>
      <p class="note" id="biozNote"></p>
    </div>
  </section>

  <h3>Averages</h3>
  <section class="tiles">
    <div class="card tile"><div class="label">Heart rate</div>
      <div class="value"><span id="vHr">--</span><small>bpm</small></div><div class="sub" id="sHr"></div></div>
    <div class="card tile"><div class="label">Blood oxygen (SpO2)</div>
      <div class="value"><span id="vSp">--</span><small>%</small></div><div class="sub" id="sSp"></div></div>
    <div class="card tile"><div class="label">Breathing rate</div>
      <div class="value"><span id="vBr">--</span><small>breaths/min</small></div><div class="sub" id="sBr"></div></div>
    <div class="card tile"><div class="label">BioZ impedance</div>
      <div class="value"><span id="vZ">--</span><small>&#937;</small></div><div class="sub" id="sZ"></div></div>
  </section>
</main>

<script>
// ---- Settings -------------------------------------------------------------
const POLL_MS = 250;                 // how often the page asks the Beetle for data
const KEEP = { accel: 250, trend: 120, bioz: 360 };   // points kept per graph

// ---- State ----------------------------------------------------------------
const $ = id => document.getElementById(id);
const data = { ax: [], ay: [], az: [], hr: [], sp: [], zm: [] };
let nextAccel = 0, nextBioz = 0, lastTrendMs = 0, latest = null;

function append(arr, values, keep) {
  for (const v of values) arr.push(v);
  if (arr.length > keep) arr.splice(0, arr.length - keep);
}
const fmt = (v, digits = 0) => (v === null || v === undefined) ? '--' : v.toFixed(digits);
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// ---- Line chart drawn on a <canvas> ---------------------------------------
function drawChart(canvas, series, emptyText) {
  const ratio = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = w * ratio; canvas.height = h * ratio;
  const g = canvas.getContext('2d');
  g.scale(ratio, ratio);
  g.font = '11px system-ui, sans-serif';
  const left = 44, right = 8, top = 8, bottom = 8;

  const all = series.flatMap(s => s.values.filter(v => v !== null));
  if (all.length < 2) {
    g.fillStyle = css('--muted'); g.textAlign = 'center';
    g.fillText(emptyText, w / 2, h / 2);
    return;
  }
  let lo = Math.min(...all), hi = Math.max(...all);
  const pad = Math.max((hi - lo) * 0.12, Math.abs(hi) * 0.002, 1e-3);
  lo -= pad; hi += pad;
  const y = v => top + (hi - v) / (hi - lo) * (h - top - bottom);

  g.strokeStyle = css('--line'); g.fillStyle = css('--muted');
  g.lineWidth = 1; g.textAlign = 'right'; g.textBaseline = 'middle';
  for (let i = 0; i <= 4; i++) {
    const v = lo + (hi - lo) * i / 4;
    g.beginPath(); g.moveTo(left, y(v)); g.lineTo(w - right, y(v)); g.stroke();
    const digits = (hi - lo) < 2 ? 2 : (hi - lo) < 20 ? 1 : 0;
    g.fillText(v.toFixed(digits), left - 6, y(v));
  }

  g.lineWidth = 1.8; g.lineJoin = 'round';
  for (const s of series) {
    const n = s.values.length;
    g.strokeStyle = css(s.color);
    g.beginPath();
    let pen = false;
    s.values.forEach((v, i) => {
      if (v === null) { pen = false; return; }
      const x = left + (w - left - right) * (n > 1 ? i / (n - 1) : 0);
      if (pen) g.lineTo(x, y(v)); else g.moveTo(x, y(v));
      pen = true;
    });
    g.stroke();
  }
}

function redraw() {
  drawChart($('cvAccel'), [
    { values: data.ax, color: '--c1' }, { values: data.ay, color: '--c2' }, { values: data.az, color: '--c3' }
  ], 'Waiting for accelerometer data');
  drawChart($('cvPpg'), [
    { values: data.hr, color: '--c2' }, { values: data.sp, color: '--c1' }
  ], 'Waiting for a pulse reading (keep the sensor still on skin)');
  drawChart($('cvBioz'), [{ values: data.zm, color: '--c3' }], 'No BioZ reading yet');
}

// ---- Update the text parts of the page ------------------------------------
function chip(id, label, ok) {
  $(id).textContent = label + (ok ? ': on' : ': not found');
  $(id).className = 'chip ' + (ok ? 'on' : 'off');
}

function render(d) {
  chip('chipAccel', 'Accelerometer', d.accelOk);
  chip('chipPpg', 'PPG', d.ppgOk);
  chip('chipBioz', 'BioZ', d.biozOk);

  $('vHr').textContent = fmt(d.hrAvg);
  $('sHr').textContent = d.hrAvg === null ? 'No reading' : `${d.avgWindow} s average, now ${fmt(d.hr)}`;
  $('vSp').textContent = fmt(d.spo2Avg);
  $('sSp').textContent = d.spo2Avg === null ? 'No reading' : `${d.avgWindow} s average, now ${fmt(d.spo2)}`;
  $('vBr').textContent = fmt(d.br, 1);
  $('sBr').textContent = d.brSrc === 'bioz' ? 'From BioZ impedance'
                       : d.brSrc === 'accel' ? 'From accelerometer (stay still)' : 'No steady breathing signal';
  $('vZ').textContent = fmt(d.zMean, 1);
  $('sZ').textContent = d.zMean === null ? 'No reading yet'
      : `Phase ${fmt(d.zPhase, 1)} deg at ${(d.zFreq / 1000).toFixed(1)} kHz, ${d.zSeconds} s ${d.biozOn ? 'so far' : 'reading'}`;

  const btn = $('btnBioz');
  btn.disabled = !d.biozOk;
  btn.textContent = d.biozOn ? 'Stop BioZ' : 'Start BioZ';
  btn.className = d.biozOn ? 'stop' : '';
  $('btnCal').disabled = !d.biozOk || d.biozOn;
  $('biozNote').textContent = !d.biozOk
      ? 'BioZ board not detected. Wire it up and set ENABLE_BIOZ to 1 in config.h.'
      : d.biozOn ? 'Measuring. Keep still for a steady reading.'
      : `Stopped. Calibration scale ${d.zCal.toFixed(3)} (1.000 = not calibrated).`;
}

// ---- Talk to the Beetle ---------------------------------------------------
async function poll() {
  try {
    const r = await fetch(`/data?a=${nextAccel}&z=${nextBioz}`, { cache: 'no-store' });
    const d = await r.json();
    latest = d;
    if (d.aNext < nextAccel) { data.ax = []; data.ay = []; data.az = []; }   // Beetle restarted
    if (d.zNext < nextBioz) data.zm = [];
    nextAccel = d.aNext; nextBioz = d.zNext;
    append(data.ax, d.ax.map(v => v / 1000), KEEP.accel);
    append(data.ay, d.ay.map(v => v / 1000), KEEP.accel);
    append(data.az, d.az.map(v => v / 1000), KEEP.accel);
    append(data.zm, d.zm, KEEP.bioz);
    if (Date.now() - lastTrendMs >= 1000) {
      lastTrendMs = Date.now();
      append(data.hr, [d.hr], KEEP.trend);
      append(data.sp, [d.spo2], KEEP.trend);
    }
    render(d);
    redraw();
    $('chipLink').textContent = 'Connected'; $('chipLink').className = 'chip on';
  } catch (e) {
    $('chipLink').textContent = 'Connection lost'; $('chipLink').className = 'chip off';
  }
  setTimeout(poll, POLL_MS);
}

$('btnBioz').onclick = async () => {
  const turnOn = !(latest && latest.biozOn);
  if (turnOn) data.zm = [];
  $('btnBioz').disabled = true;
  await fetch('/bioz?on=' + (turnOn ? 1 : 0), { method: 'POST' });
};
$('btnCal').onclick = async () => {
  $('btnCal').disabled = true; $('btnCal').textContent = 'Calibrating';
  const r = await fetch('/bioz?cal=1', { method: 'POST' });
  $('btnCal').textContent = r.ok ? 'Calibrate' : 'Calibration failed';
};
window.addEventListener('resize', redraw);
poll();
</script>
</body>
</html>
)HTML";
