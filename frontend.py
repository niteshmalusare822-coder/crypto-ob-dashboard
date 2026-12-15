"""frontend.py — the page, its script and its stylesheet, kept as Python strings.

The frontend stays in this module because the deployment serves these strings
through app.py. Existing filters, zone columns, API paths and render_index()
contract are preserved. Trade-plan columns read the optional `trade` object
attached to 15M rows by the scanner. PLANNED shows 15M planning levels while
READY shows confirmed 5M trigger levels; WAIT shows the relevant blockers.
"""

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Crypto OB + FVG Zones</title>
  <link rel="stylesheet" href="/static/style.css?v=3">
</head>
<body>
<header>
  <div>
    <h1>Crypto OB + FVG Zones</h1>
    <p>1H Bias · 15M OB/FVG Setup · 5M Entry Confirmation · __SYMBOL_COUNT__ coins</p>
  </div>
  <span id="health">Connecting…</span>
</header>
<main>
  <section class="stats">
    <div><small>Active zones</small><b id="c-active">—</b></div>
    <div><small>Active OB + FVG</small><b id="c-obfvg">—</b></div>
    <div><small>Price in / near zone</small><b id="c-near">—</b></div>
    <div><small>5M READY plans</small><b id="c-ready">—</b></div>
    <div><small>Updated</small><b id="updated">—</b></div>
  </section>
  <section class="toolbar">
    <input id="search" placeholder="Search coin e.g. BTC">
    <select id="kind"><option value="">All types</option><option>OB+FVG</option><option>OB</option><option>FVG</option></select>
    <select id="tf"><option value="">All timeframes</option>__TF_OPTIONS__</select>
    <select id="direction"><option value="">Both directions</option><option>BULLISH</option><option>BEARISH</option></select>
    <select id="status"><option>ACTIVE</option><option value="">All statuses</option><option>MITIGATED</option><option>EXPIRED</option></select>
    <label class="chk"><input type="checkbox" id="onlynear" checked> near price only</label>
    <button id="refresh">Refresh</button>
  </section>
  <div class="table-wrap">
    <table>
      <thead><tr>
        <th>Coin</th><th>TF</th><th>Type</th><th>Direction</th>
        <th>Zone low</th><th>Zone high</th><th>Zone entry</th><th>Zone stop</th>
        <th>Plan / 5M Entry</th><th>Plan / 5M SL</th><th>TP1</th><th>TP2</th><th>TP3</th>
        <th>Price</th><th>Distance</th><th>Age</th><th>Zone status</th><th>Trade state / blocker</th>
      </tr></thead>
      <tbody id="rows"><tr><td colspan="18">Loading zones…</td></tr></tbody>
    </table>
  </div>
  <p class="note">
    Strategy flow: 1H determines directional bias, 15M defines the OB/FVG setup,
    and a same-direction 5M zone near the 15M setup is used as the entry trigger.
    PLANNED entry/SL/TP levels are estimated from the 15M setup while waiting
    for 5M confirmation. READY entry/SL levels come from the confirmed 5M trigger.
    TP1–TP3 prefer valid opposing active 1H/15M OB/FVG zones, then use 1R/2R/3R
    fallback levels where valid. WAIT means the 1H bias, setup, or another required
    condition is missing or conflicting. These are planning levels only; no orders are placed.
  </p>
</main>
<script src="/static/app.js?v=3"></script>
</body>
</html>
"""

APP_JS = r"""const rows = document.getElementById("rows");
const ids = ["search", "kind", "tf", "direction", "status", "onlynear"];
let data = [];

const px = n => (n === null || n === undefined || typeof n === "object" || isNaN(n))
  ? "—" : Number(n).toLocaleString("en-US", { maximumSignificantDigits: 8 });

function tradeState(t) {
  if (!t) return "WAIT · plan unavailable";
  if (t.state === "PLANNED") return "PLANNED · Waiting 5M trigger";
  if (t.state !== "READY") {
    const blockers = Array.isArray(t.blockers) ? t.blockers.join(", ") : "";
    return "WAIT" + (blockers ? " · " + blockers : "");
  }
  return "READY · " + (t.bias || "1H bias aligned");
}

function targetCell(t, index) {
  const item = t && Array.isArray(t.targets) ? t.targets[index] : null;
  if (!item) return "—";
  const source = item.source || "target";
  return `${px(item.price)} <small>(${source})</small>`;
}

function render() {
  const q = document.getElementById("search").value.trim().toUpperCase();
  const f = id => document.getElementById(id).value;
  const near = document.getElementById("onlynear").checked;
  const list = data.filter(x =>
    (!q || String(x.symbol || "").includes(q)) &&
    (!f("kind") || x.kind === f("kind")) &&
    (!f("tf") || x.timeframe === f("tf")) &&
    (!f("direction") || x.direction === f("direction")) &&
    (!f("status") || x.status === f("status")) &&
    (!near || x.near));

  rows.innerHTML = list.length ? list.map(x => {
    // A trade plan belongs to its 15M setup row; do not show it as a 5M zone signal.
    const t = x.timeframe === "15m" ? x.trade : null;
    return `
      <tr class="${x.in_zone ? "inzone" : ""}">
        <td>${x.symbol}</td><td>${x.timeframe}</td>
        <td><span class="pill k-${String(x.kind || "").replace("+", "")}">${x.kind || "—"}</span></td>
        <td class="${x.direction || ""}">${x.direction || "—"}</td>
        <td>${px(x.zone_low)}</td><td>${px(x.zone_high)}</td>
        <td>${px(x.entry)}</td><td>${px(x.stop)}</td>
        <td>${t ? px(t.entry) : "—"}</td><td>${t ? px(t.stop) : "—"}</td>
        <td>${targetCell(t, 0)}</td><td>${targetCell(t, 1)}</td><td>${targetCell(t, 2)}</td>
        <td>${px(x.price)}</td>
        <td>${x.in_zone ? "IN ZONE" : (x.distance_pct === undefined ? "—" : x.distance_pct + "%")}</td>
        <td>${x.age_bars === undefined ? "—" : x.age_bars}</td>
        <td><span class="pill">${x.status || "—"}${x.retested ? " · retested" : ""}</span></td>
        <td>${tradeState(t)}</td>
      </tr>`;
  }).join("")
  : '<tr><td colspan="18">No zones match these filters.</td></tr>';
}

async function load() {
  const health = document.getElementById("health");
  health.textContent = "Loading…";
  try {
    const r = await fetch("/api/zones", { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    const j = await r.json();
    data = j.results || [];
    const counts = j.counts || {};
    document.getElementById("c-active").textContent = counts.active ?? "—";
    document.getElementById("c-obfvg").textContent = counts.ob_fvg ?? "—";
    document.getElementById("c-near").textContent = counts.near ?? "—";
    document.getElementById("c-ready").textContent =
      data.filter(x => x.timeframe === "15m" && x.trade && x.trade.state === "READY").length;
    document.getElementById("updated").textContent = j.updated_at
      ? new Date(j.updated_at).toLocaleTimeString() : "scanning…";
    health.textContent = j.warming ? "First scan running…"
      : (j.errors && j.errors.length ? `Partial · ${j.errors.length} data errors` : "Online");
    render();
    if (j.warming) setTimeout(load, 5000);
  } catch (e) {
    health.textContent = "API error";
    rows.innerHTML = `<tr><td colspan="18">${e.message}</td></tr>`;
  }
}

ids.forEach(id => document.getElementById(id).addEventListener("input", render));
document.getElementById("refresh").addEventListener("click", load);
load();
setInterval(load, 60000);
"""

STYLE_CSS = r""":root{color-scheme:dark;font-family:Inter,system-ui,Arial;background:#0b1020;color:#e8edf8}
*{box-sizing:border-box}body{margin:0}
header{padding:28px 5vw;background:#111a30;border-bottom:1px solid #26334e;display:flex;justify-content:space-between;align-items:center}
h1{margin:0;font-size:28px}header p,.note{color:#9eacc5}
main{padding:28px 5vw}
.stats{display:grid;grid-template-columns:repeat(5,minmax(130px,1fr));gap:14px}
.stats div{background:#141f36;border:1px solid #26334e;border-radius:12px;padding:18px}
.stats small{display:block;color:#9eacc5}.stats b{display:block;font-size:25px;margin-top:8px}
.toolbar{display:flex;flex-wrap:wrap;gap:10px;margin:24px 0}
.toolbar input,.toolbar select,.toolbar button{background:#141f36;color:#e8edf8;border:1px solid #344361;border-radius:8px;padding:11px}
.toolbar input{flex:1;min-width:180px}.toolbar button{cursor:pointer}
.chk{display:flex;align-items:center;gap:6px;color:#9eacc5;font-size:14px}
.table-wrap{overflow:auto;background:#111a30;border:1px solid #26334e;border-radius:12px}
table{width:100%;border-collapse:collapse;min-width:1650px}
th,td{text-align:left;padding:13px 15px;border-bottom:1px solid #26334e;font-size:13px;white-space:nowrap}
th{color:#9eacc5;font-weight:600}.pill{padding:4px 8px;border-radius:20px;background:#29344c}
.BULLISH{color:#5ee0a0}.BEARISH{color:#ff8585}
.note{font-size:12px;margin-top:18px;line-height:1.6}
tr.inzone td{background:#17283f}
.k-OBFVG{background:#1d4d3a;color:#8ff0bf}.k-OB{background:#2a3a5e}.k-FVG{background:#4a3a1d;color:#f0cf8f}
td small{display:block;color:#9eacc5;font-size:11px;margin-top:3px}
@media(max-width:900px){.stats{grid-template-columns:repeat(2,minmax(130px,1fr))}}
@media(max-width:650px){header{align-items:flex-start;gap:12px;flex-direction:column}.toolbar input{flex-basis:100%}}
"""

def render_index(symbol_count, timeframes):
    options = "".join(f"<option>{t}</option>" for t in timeframes)
    return (INDEX_HTML
            .replace("__SYMBOL_COUNT__", str(symbol_count))
            .replace("__TF_OPTIONS__", options))
