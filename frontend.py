"""frontend.py — the page, its script and its stylesheet, kept as Python strings.

Why not templates/ and static/: files ending in .html, .js and .css lost their
extension on upload to GitHub (static/app, static/style, templates/index), so
Flask could not find them and the page returned an error. Python files keep
their names, so the front end lives here and is served by app.py.
"""

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Crypto OB + FVG Zones</title>
  <link rel="stylesheet" href="/static/style.css?v=2">
</head>
<body>
<header>
  <div>
    <h1>Crypto OB + FVG Zones</h1>
    <p>Order Block and Fair Value Gap zones · 1H / 15M · __SYMBOL_COUNT__ coins</p>
  </div>
  <span id="health">Connecting…</span>
</header>
<main>
  <section class="stats">
    <div><small>Active zones</small><b id="c-active">—</b></div>
    <div><small>Active OB + FVG</small><b id="c-obfvg">—</b></div>
    <div><small>Price in / near zone</small><b id="c-near">—</b></div>
    <div><small>Updated</small><b id="updated">—</b></div>
  </section>
  <section class="toolbar">
    <input id="search" placeholder="Search coin e.g. BTC">
    <select id="kind"><option value="">All types</option><option>OB+FVG</option><option>OB</option><option>FVG</option></select>
    <select id="tf"><option value="">All timeframes</option>__TF_OPTIONS__</select>
    <select id="direction"><option value="">Both directions</option><option>BULLISH</option><option>BEARISH</option></select>
    <select id="status"><option>ACTIVE</option><option value="">All statuses</option><option>MITIGATED</option><option>EXPIRED</option></select>
    <label class="chk"><input type="checkbox" id="onlynear"> near price only</label>
    <button id="refresh">Refresh</button>
  </section>
  <div class="table-wrap">
    <table>
      <thead><tr><th>Coin</th><th>TF</th><th>Type</th><th>Direction</th><th>Zone low</th><th>Zone high</th><th>Entry (50%)</th><th>Stop</th><th>Price</th><th>Distance</th><th>Age</th><th>Status</th></tr></thead>
      <tbody id="rows"><tr><td colspan="12">Loading zones…</td></tr></tbody>
    </table>
  </div>
  <p class="note">Zones are detected from closed public candles. A zone is a point of interest, not a trade instruction, and no orders are placed. "Entry" is the middle of the zone and "Stop" sits beyond the zone wick; both are planning levels only.</p>
</main>
<script src="/static/app.js?v=2"></script>
</body>
</html>
"""

APP_JS = r"""const rows = document.getElementById("rows");
const ids = ["search", "kind", "tf", "direction", "status", "onlynear"];
let data = [];

const px = n => (n === null || n === undefined || isNaN(n)) ? "—"
  : Number(n).toLocaleString("en-US", { maximumSignificantDigits: 7 });

function render() {
  const q = document.getElementById("search").value.trim().toUpperCase();
  const f = id => document.getElementById(id).value;
  const near = document.getElementById("onlynear").checked;
  const list = data.filter(x =>
    (!q || x.symbol.includes(q)) &&
    (!f("kind") || x.kind === f("kind")) &&
    (!f("tf") || x.timeframe === f("tf")) &&
    (!f("direction") || x.direction === f("direction")) &&
    (!f("status") || x.status === f("status")) &&
    (!near || x.near));
  rows.innerHTML = list.length ? list.map(x => `
    <tr class="${x.in_zone ? "inzone" : ""}">
      <td>${x.symbol}</td><td>${x.timeframe}</td>
      <td><span class="pill k-${x.kind.replace("+", "")}">${x.kind}</span></td>
      <td class="${x.direction}">${x.direction}</td>
      <td>${px(x.zone_low)}</td><td>${px(x.zone_high)}</td>
      <td>${px(x.entry)}</td><td>${px(x.stop)}</td><td>${px(x.price)}</td>
      <td>${x.in_zone ? "IN ZONE" : x.distance_pct + "%"}</td>
      <td>${x.age_bars}</td>
      <td><span class="pill">${x.status}${x.retested ? " · retested" : ""}</span></td>
    </tr>`).join("")
    : '<tr><td colspan="12">No zones match these filters.</td></tr>';
}

async function load() {
  const health = document.getElementById("health");
  health.textContent = "Loading…";
  try {
    const r = await fetch("/api/zones", { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    const j = await r.json();
    data = j.results || [];
    document.getElementById("c-active").textContent = j.counts.active;
    document.getElementById("c-obfvg").textContent = j.counts.ob_fvg;
    document.getElementById("c-near").textContent = j.counts.near;
    document.getElementById("updated").textContent = j.updated_at
      ? new Date(j.updated_at).toLocaleTimeString() : "scanning…";
    health.textContent = j.warming ? "First scan running…"
      : (j.errors && j.errors.length ? `Partial · ${j.errors.length} data errors` : "Online");
    render();
    if (j.warming) setTimeout(load, 5000);
  } catch (e) {
    health.textContent = "API error";
    rows.innerHTML = `<tr><td colspan="12">${e.message}</td></tr>`;
  }
}

ids.forEach(id => document.getElementById(id).addEventListener("input", render));
document.getElementById("refresh").addEventListener("click", load);
load();
setInterval(load, 60000);
"""

STYLE_CSS = r""":root{color-scheme:dark;font-family:Inter,system-ui,Arial;background:#0b1020;color:#e8edf8}*{box-sizing:border-box}body{margin:0}header{padding:28px 5vw;background:#111a30;border-bottom:1px solid #26334e;display:flex;justify-content:space-between;align-items:center}h1{margin:0;font-size:28px}header p,.note{color:#9eacc5}main{padding:28px 5vw}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}.stats div{background:#141f36;border:1px solid #26334e;border-radius:12px;padding:18px}.stats small{display:block;color:#9eacc5}.stats b{display:block;font-size:25px;margin-top:8px}.toolbar{display:flex;gap:10px;margin:24px 0}.toolbar input,.toolbar select,.toolbar button{background:#141f36;color:#e8edf8;border:1px solid #344361;border-radius:8px;padding:11px}.toolbar input{flex:1}.toolbar button{cursor:pointer}.table-wrap{overflow:auto;background:#111a30;border:1px solid #26334e;border-radius:12px}table{width:100%;border-collapse:collapse;min-width:760px}th,td{text-align:left;padding:13px 15px;border-bottom:1px solid #26334e;font-size:14px}th{color:#9eacc5;font-weight:600}.pill{padding:4px 8px;border-radius:20px;background:#29344c}.BULLISH{color:#5ee0a0}.BEARISH{color:#ff8585}.note{font-size:12px;margin-top:18px}@media(max-width:650px){.stats{grid-template-columns:repeat(2,1fr)}.toolbar{flex-wrap:wrap}.toolbar input{flex-basis:100%}header{align-items:flex-start;gap:12px;flex-direction:column}}
.toolbar{flex-wrap:wrap}.chk{display:flex;align-items:center;gap:6px;color:#9eacc5;font-size:14px}.chk input{padding:0}
tr.inzone td{background:#17283f}.k-OBFVG{background:#1d4d3a;color:#8ff0bf}.k-OB{background:#2a3a5e}.k-FVG{background:#4a3a1d;color:#f0cf8f}
table{min-width:980px}
"""


def render_index(symbol_count, timeframes):
    options = "".join(f"<option>{t}</option>" for t in timeframes)
    return (INDEX_HTML
            .replace("__SYMBOL_COUNT__", str(symbol_count))
            .replace("__TF_OPTIONS__", options))
