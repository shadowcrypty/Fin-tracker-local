"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const state = {
  pid: null, holdings: null, history: [], txs: [],
  sort: { key: "value", dir: -1 }, open: new Set(),
  range: "ALL", mode: "value", tradeType: "BUY", editId: null,
  compare: [], compareData: {}, qtyMode: "qty",   // qtyMode: "qty" (shares) or "amount" (dollars)   // compare: [{symbol, name, on}]; compareData: {symbol: [{date, close}]}
};
const COMPARE_COLORS = ["#f0b429", "#a970ff", "#26c6da", "#ff8a65", "#ec407a", "#9ccc65", "#5c6bc0", "#d4e157"];
let lineChart, pieChart;

// ---------- formatting ----------
const nf = (d = 2) => new Intl.NumberFormat("tr-TR", { minimumFractionDigits: d, maximumFractionDigits: d });
const money = (v, cur = "USD") => v == null ? "–" :
  new Intl.NumberFormat("tr-TR", { style: "currency", currency: cur, maximumFractionDigits: 2 }).format(v);
const num = (v, d = 2) => v == null ? "–" : nf(d).format(v);
const qty = v => v == null ? "–" : new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 6 }).format(v);
const pct = v => v == null ? "–" : (v > 0 ? "+" : "") + nf(2).format(v) + "%";
const signed = (v, cur) => v == null ? "–" : (v > 0 ? "+" : "") + money(v, cur);
const cls = v => v == null || Math.abs(v) < 1e-9 ? "" : v > 0 ? "up" : "down";
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// ---------- api ----------
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) {
    const d = body?.detail;
    throw new Error(Array.isArray(d) ? d.map(x => x.msg.replace(/^Value error, /, "")).join(", ") : d || r.statusText);
  }
  return body;
}

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.hidden = false;
  clearTimeout(t._h); t._h = setTimeout(() => (t.hidden = true), 3500);
}

// ---------- portfolios ----------
async function loadPortfolios(selectId) {
  const list = await api("/api/portfolios");
  const sel = $("#pfSelect");
  sel.innerHTML = list.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
  const saved = selectId ?? Number(localStorage.getItem("pid"));
  state.pid = list.some(p => p.id === saved) ? saved : list[0]?.id;
  sel.value = state.pid;
  updateExportLinks();
}

function updateExportLinks() {
  $("#exportXlsx").href = `/api/export.xlsx?portfolio_id=${state.pid}`;
  $("#exportCsv").href = `/api/export.csv?portfolio_id=${state.pid}`;
  try { localStorage.setItem("pid", state.pid); } catch {}
}

$("#pfSelect").onchange = e => { state.pid = Number(e.target.value); state.open.clear(); updateExportLinks(); refreshAll(); };
$("#pfNew").onclick = async () => {
  const name = prompt("Yeni portföy adı:");
  if (!name?.trim()) return;
  const b = askBudget("Bütçe (boş bırakırsan limit olmaz):", "");
  if (b === undefined) return;
  try { const { id } = await api("/api/portfolios", { method: "POST", body: JSON.stringify({ name, budget: b }) });
    await loadPortfolios(id); refreshAll(); } catch (e) { toast(e.message, true); }
};
$("#pfRename").onclick = async () => {
  const cur = $("#pfSelect").selectedOptions[0]?.text;
  const name = prompt("Yeni ad:", cur);
  if (!name?.trim() || name === cur) return;
  try { await api(`/api/portfolios/${state.pid}`, { method: "PATCH", body: JSON.stringify({ name }) });
    await loadPortfolios(state.pid); } catch (e) { toast(e.message, true); }
};
$("#pfDelete").onclick = async () => {
  const cur = $("#pfSelect").selectedOptions[0]?.text;
  if (!confirm(`"${cur}" portföyü ve tüm işlemleri silinsin mi? Bu geri alınamaz.`)) return;
  try { await api(`/api/portfolios/${state.pid}`, { method: "DELETE" }); await loadPortfolios(); refreshAll(); }
  catch (e) { toast(e.message, true); }
};

// ---------- budget ----------
/** prompt for an amount; returns number, null (no limit) or undefined (cancelled/invalid) */
function askBudget(msg, current) {
  const v = prompt(msg, current);
  if (v === null) return undefined;
  if (!v.trim()) return null;
  const n = Number(v.replace(/[^\d.,-]/g, "").replace(/\.(?=\d{3}(\D|$))/g, "").replace(",", "."));
  if (!(n > 0)) { toast("Geçerli bir tutar gir (ör. 10000)", true); return undefined; }
  return n;
}

$("#budgetEdit").onclick = async () => {
  const cur = state.holdings?.total.budget;
  const b = askBudget("Portföy bütçesi (boş bırakırsan limit kalkar):", cur ?? "");
  if (b === undefined) return;
  try { await api(`/api/portfolios/${state.pid}/budget`, { method: "PUT", body: JSON.stringify({ budget: b }) });
    toast(b ? `Bütçe ${money(b)} olarak ayarlandı` : "Bütçe limiti kaldırıldı"); refreshAll(); }
  catch (e) { toast(e.message, true); }
};

// ---------- data ----------
async function refreshAll() {
  if (!state.pid) return;
  $("#asOf").textContent = "yükleniyor…";
  const [h, tx] = await Promise.allSettled([api(`/api/portfolios/${state.pid}/holdings`),
                                            api(`/api/portfolios/${state.pid}/transactions`)]);
  if (tx.status === "fulfilled") { state.txs = tx.value; renderTxs(); }
  if (h.status === "fulfilled") {
    state.holdings = h.value; renderSummary(); renderHoldings(); renderPie();
    $("#asOf").textContent = "güncelleme: " + new Date(h.value.as_of).toLocaleTimeString("tr-TR");
  } else { $("#asOf").textContent = ""; toast(h.reason.message, true); }
  loadHistory();
}

async function loadHistory() {
  try { state.history = await api(`/api/portfolios/${state.pid}/history`); }
  catch (e) { state.history = []; toast(e.message, true); }
  await loadCompareData();
  renderLine();
}

// ---------- summary ----------
function renderSummary() {
  const t = state.holdings.total;
  $("#sValue").textContent = money(t.value);
  $("#sToday").innerHTML = `<span class="${cls(t.todays_gain)}">${signed(t.todays_gain)}<small>${pct(t.todays_pct)}</small></span>`;
  $("#sTotal").innerHTML = `<span class="${cls(t.total_change)}">${signed(t.total_change)}<small>${pct(t.total_change_pct)}</small></span>`;
  $("#sRealized").innerHTML = `<span class="${cls(t.realized)}">${signed(t.realized)}</span>`;
  $("#sCost").textContent = money(t.cost_basis);
  $("#sIncome").textContent = money(t.est_annual_income);

  const hasBudget = t.budget != null;
  $("#sEquity").textContent = hasBudget ? `nakit dahil ${money(t.equity)} (${pct(t.budget_return_pct)})` : "";
  $("#budgetEdit").textContent = hasBudget ? "Düzenle" : "Bütçe belirle";
  $("#sCash").innerHTML = hasBudget ? `${money(t.cash)}` : "Limit yok";
  $("#sBudget").textContent = hasBudget ? `${money(t.budget - t.cash)} kullanıldı / ${money(t.budget)}` : "";
  const bar = $("#budgetBar"); bar.hidden = !hasBudget;
  if (hasBudget) {
    const freeRatio = Math.max(0, Math.min(1, t.cash / t.budget));
    bar.firstElementChild.style.width = (freeRatio * 100) + "%";
    bar.className = "bar" + (freeRatio <= 0.001 ? " out" : freeRatio < 0.1 ? " low" : "");
  }
}

// ---------- holdings table ----------
function renderHoldings() {
  const { rows, total } = state.holdings;
  const { key, dir } = state.sort;
  const sorted = [...rows].sort((a, b) => {
    const x = a[key], y = b[key];
    if (x == null) return 1; if (y == null) return -1;
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir;
  });
  $$("#holdings th").forEach(th => {
    th.classList.toggle("sorted", th.dataset.k === key);
    th.classList.toggle("asc", th.dataset.k === key && dir === 1);
  });

  $("#holdEmpty").hidden = rows.length > 0;
  $("#holdings tbody").innerHTML = sorted.map(r => {
    const c = r.currency, open = state.open.has(r.instrument_id);
    const main = `<tr class="pos">
      <td class="l"><div class="sym"><button class="toggle" data-iid="${r.instrument_id}" title="İşlemleri göster">${open ? "▾" : "▸"}</button>
        <b>${esc(r.symbol)}</b><small title="${esc(r.name)}">${esc(r.name)}</small></div></td>
      <td>${num(r.price)}</td>
      <td class="${cls(r.change)}">${num(r.change)}</td>
      <td class="${cls(r.change_pct)}">${pct(r.change_pct)}</td>
      <td>${r.weight == null ? "–" : num(r.weight) + "%"}</td>
      <td>${qty(r.shares)}</td>
      <td>${num(r.avg_cost)}</td>
      <td class="${cls(r.todays_gain)}">${num(r.todays_gain)}</td>
      <td>${r.est_annual_income ? money(r.est_annual_income, c) : "–"}</td>
      <td class="${cls(r.total_change)}">${num(r.total_change)}</td>
      <td class="${cls(r.total_change_pct)}">${pct(r.total_change_pct)}</td>
      <td><b>${money(r.value, c)}</b></td>
      <td class="act-col"><span class="quick-trade">
        <button class="qt buy" data-trade="BUY" data-iid="${r.instrument_id}" title="${esc(r.symbol)} al">Al</button>
        <button class="qt sell" data-trade="SELL" data-iid="${r.instrument_id}" title="${esc(r.symbol)} sat">Sat</button>
      </span></td></tr>`;
    const lots = !open ? "" : r.lots.slice().reverse().map(l => `<tr class="lot">
      <td class="l"><span class="tag ${l.type}">${l.type === "BUY" ? "AL" : "SAT"}</span> ${l.trade_date}</td>
      <td>${num(l.price)}</td><td></td><td></td><td></td><td>${qty(l.quantity)}</td>
      <td colspan="2" class="l">${l.fee ? "Kom: " + num(l.fee) : ""} ${esc(l.note || "")}</td>
      <td></td>
      <td class="${cls(r.price - l.price)}">${l.type === "BUY" && r.price ? num((r.price - l.price) * l.quantity) : ""}</td>
      <td class="${cls(r.price - l.price)}">${l.type === "BUY" && r.price ? pct((r.price / l.price - 1) * 100) : ""}</td>
      <td colspan="2">${txActions(l.id)}</td></tr>`).join("");
    return main + lots;
  }).join("");

  $("#holdings tfoot").innerHTML = rows.length ? `<tr><td class="l">TOPLAM</td><td></td><td></td>
    <td class="${cls(total.todays_pct)}">${pct(total.todays_pct)}</td><td>100%</td><td></td><td></td>
    <td class="${cls(total.todays_gain)}">${num(total.todays_gain)}</td><td>${money(total.est_annual_income)}</td>
    <td class="${cls(total.total_change)}">${num(total.total_change)}</td>
    <td class="${cls(total.total_change_pct)}">${pct(total.total_change_pct)}</td><td>${money(total.value)}</td><td></td></tr>` : "";
}

$("#holdings thead").onclick = e => {
  const k = e.target.closest("th")?.dataset.k; if (!k) return;
  state.sort = { key: k, dir: state.sort.key === k ? -state.sort.dir : (k === "symbol" ? 1 : -1) };
  renderHoldings();
};
$("#holdings tbody").addEventListener("click", e => {
  const t = e.target.closest(".toggle");
  if (t) { const id = Number(t.dataset.iid); state.open.has(id) ? state.open.delete(id) : state.open.add(id); renderHoldings(); }
  const q = e.target.closest("[data-trade]");
  if (q) {
    const r = state.holdings.rows.find(x => x.instrument_id === Number(q.dataset.iid));
    if (r) openTradeFor(r, q.dataset.trade);
  }
});

// ---------- transactions table ----------
const txActions = id => `<span class="row-actions"><button data-edit="${id}">Düzenle</button><button class="del" data-del="${id}">Sil</button></span>`;

function renderTxs() {
  $("#txEmpty").hidden = state.txs.length > 0;
  $("#txs tbody").innerHTML = state.txs.map(t => `<tr>
    <td class="l">${t.trade_date}</td><td class="l"><span class="tag ${t.type}">${t.type === "BUY" ? "AL" : "SAT"}</span></td>
    <td class="l"><b>${esc(t.symbol)}</b></td><td>${qty(t.quantity)}</td><td>${num(t.price)}</td>
    <td>${num(t.fee)}</td><td>${money(t.quantity * t.price, t.currency)}</td>
    <td class="l">${esc(t.note || "")}</td><td>${txActions(t.id)}</td></tr>`).join("");
}

document.addEventListener("click", async e => {
  const del = e.target.closest("[data-del]"), edit = e.target.closest("[data-edit]");
  if (del) {
    if (!confirm("Bu işlem silinsin mi?")) return;
    try { await api(`/api/transactions/${del.dataset.del}`, { method: "DELETE" }); toast("İşlem silindi"); refreshAll(); }
    catch (err) { toast(err.message, true); }
  } else if (edit) {
    const t = state.txs.find(x => x.id === Number(edit.dataset.edit));
    if (t) openTrade(t);
  }
});

$$(".tabs button").forEach(b => b.onclick = () => {
  $$(".tabs button").forEach(x => x.classList.toggle("on", x === b));
  $("#tabHoldings").hidden = b.dataset.tab !== "holdings";
  $("#tabTxs").hidden = b.dataset.tab !== "txs";
});
$("#refresh").onclick = refreshAll;

// ---------- charts ----------
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
Chart.defaults.color = "#8b95a3";
Chart.defaults.borderColor = "#2a313c";
Chart.defaults.font.family = "Inter, Segoe UI, system-ui, sans-serif";

function rangeFilter(data) {
  if (state.range === "ALL" || !data.length) return data;
  const now = new Date(); let from;
  if (state.range === "YTD") from = new Date(now.getFullYear(), 0, 1);
  else { from = new Date(now); from.setMonth(now.getMonth() - { "1M": 1, "3M": 3, "1Y": 12 }[state.range]); }
  const iso = from.toISOString().slice(0, 10);
  return data.filter(d => d.date >= iso);
}

function compareDatasets(data) {
  // Everything rebased to 0% at the first day of the selected range.
  const base = data[0].index;
  const sets = [{ label: "Portföy", data: data.map(d => (d.index / base - 1) * 100), borderColor: css("--accent"),
                  backgroundColor: "rgba(79,140,255,.10)", fill: true, pointRadius: 0, borderWidth: 2.2, tension: .2 }];
  state.compare.forEach((c, i) => {
    if (!c.on) return;
    const series = state.compareData[c.symbol] || [];
    if (!series.length) return;
    let j = 0, last = null, first = null;
    const vals = data.map(d => {          // align to portfolio dates, carrying the last close forward
      while (j < series.length && series[j].date <= d.date) last = series[j++].close;
      if (last == null) return null;
      first ??= last;
      return (last / first - 1) * 100;
    });
    sets.push({ label: c.symbol, data: vals, borderColor: COMPARE_COLORS[i % COMPARE_COLORS.length],
                pointRadius: 0, borderWidth: 1.6, tension: .2, spanGaps: true });
  });
  return sets;
}

function renderLine() {
  const data = rangeFilter(state.history);
  $("#lineEmpty").hidden = data.length > 0;
  const labels = data.map(d => d.date);
  const comparing = data.length > 0 && state.compare.some(c => c.on);
  $("#modeSeg").hidden = comparing;
  const datasets = comparing ? compareDatasets(data) : state.mode === "value" ? [
    { label: "Piyasa Değeri", data: data.map(d => d.value), borderColor: css("--accent"),
      backgroundColor: "rgba(79,140,255,.12)", fill: true, tension: .2, pointRadius: 0, borderWidth: 2 },
    { label: "Yatırılan (maliyet)", data: data.map(d => d.invested), borderColor: "#8b95a3",
      borderDash: [5, 4], pointRadius: 0, borderWidth: 1.5, stepped: true },
    ...(data.some(d => d.equity != null) ? [
      { label: "Toplam (nakit dahil)", data: data.map(d => d.equity), borderColor: css("--warn"),
        pointRadius: 0, borderWidth: 1.5, tension: .2 }] : []),
  ] : [
    { label: "Toplam K/Z (gerçekleşen dahil)", data: data.map(d => d.pnl), pointRadius: 0, borderWidth: 2, tension: .2, fill: "origin",
      segment: { borderColor: c => c.p1.parsed.y >= 0 ? css("--up") : css("--down") },
      backgroundColor: c => (c.raw ?? 0) >= 0 ? "rgba(47,191,113,.12)" : "rgba(239,83,80,.12)", borderColor: css("--up") },
  ];
  if (lineChart) lineChart.destroy();
  lineChart = new Chart($("#lineChart"), {
    type: "line", data: { labels, datasets },
    options: {
      maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { boxWidth: 12 } },
        tooltip: { callbacks: { label: c => `${c.dataset.label}: ${comparing ? pct(c.parsed.y) : money(c.parsed.y)}` } } },
      scales: { x: { ticks: { maxTicksLimit: 8 }, grid: { display: false } },
                y: { ticks: { callback: v => comparing ? nf(0).format(v) + "%" : money(v).replace(/,00$/, "") } } },
    },
  });
}

function renderPie() {
  const t = state.holdings.total;
  const rows = state.holdings.rows.filter(r => r.value > 0).map(r => ({ ...r }));
  if (t.cash > 0) {
    rows.push({ symbol: "Nakit", value: t.cash });
    rows.forEach(r => (r.weight = r.value / t.equity * 100));
  }
  const palette = ["#4f8cff", "#2fbf71", "#f0b429", "#ef5350", "#a970ff", "#26c6da", "#ff8a65", "#9ccc65",
                   "#ec407a", "#78909c", "#5c6bc0", "#d4e157"];
  if (pieChart) pieChart.destroy();
  pieChart = new Chart($("#pieChart"), {
    type: "doughnut",
    data: { labels: rows.map(r => r.symbol),
      datasets: [{ data: rows.map(r => r.value), backgroundColor: rows.map((_, i) => palette[i % palette.length]),
                   borderColor: css("--panel"), borderWidth: 2 }] },
    options: { maintainAspectRatio: false, cutout: "62%",
      plugins: { legend: { position: "right", labels: { boxWidth: 10 } },
        tooltip: { callbacks: { label: c => `${c.label}: ${money(c.parsed)} (${num(rows[c.dataIndex].weight)}%)` } } } },
  });
}

$("#rangeSeg").onclick = e => { const b = e.target.closest("button"); if (!b) return;
  state.range = b.dataset.r; $$("#rangeSeg button").forEach(x => x.classList.toggle("on", x === b)); renderLine(); };
$("#modeSeg").onclick = e => { const b = e.target.closest("button"); if (!b) return;
  state.mode = b.dataset.m; $$("#modeSeg button").forEach(x => x.classList.toggle("on", x === b)); renderLine(); };

// ---------- compare ----------
try { state.compare = JSON.parse(localStorage.getItem("compare") || "[]"); } catch { state.compare = []; }
const saveCompare = () => { try { localStorage.setItem("compare", JSON.stringify(state.compare)); } catch {} };

async function loadCompareData() {
  const start = state.history[0]?.date;
  const need = state.compare.map(c => c.symbol);
  if (!start || !need.length) { state.compareData = {}; return; }
  try {
    state.compareData = await api(`/api/compare?symbols=${encodeURIComponent(need.join(","))}&start=${start}&market=US`);
  } catch (e) { toast(e.message, true); }
}

function renderCompareChips() {
  const chip = (c, i, withBox) => `<label class="chip${c.on || !withBox ? "" : " off"}" style="--c:${COMPARE_COLORS[i % COMPARE_COLORS.length]}" title="${esc(c.name || c.symbol)}">
      ${withBox ? `<input type="checkbox" data-sym="${esc(c.symbol)}" ${c.on ? "checked" : ""}>` : `<span class="dot"></span>`}
      <b>${esc(c.symbol)}</b><button type="button" class="x" data-rm="${esc(c.symbol)}" aria-label="${esc(c.symbol)} kaldır">×</button></label>`;
  $("#compareChips").innerHTML = state.compare.map((c, i) => chip(c, i, true)).join("");
  $("#compareDlgChips").innerHTML = state.compare.length
    ? state.compare.map((c, i) => chip(c, i, false)).join("") : `<span class="muted">Henüz seçim yok.</span>`;
}

async function addCompare(symbol, name) {
  symbol = symbol.toUpperCase();
  if (state.compare.some(c => c.symbol === symbol)) { toast(`${symbol} zaten listede`); return; }
  state.compare.push({ symbol, name, on: true });
  saveCompare(); renderCompareChips();
  await loadCompareData();
  if (!state.compareData[symbol]?.length) toast(`${symbol} için geçmiş fiyat bulunamadı`, true);
  renderLine();
}

function removeCompare(symbol) {
  state.compare = state.compare.filter(c => c.symbol !== symbol);
  delete state.compareData[symbol];
  saveCompare(); renderCompareChips(); renderLine();
}

const cmpDlg = $("#compareDlg"), cmpInput = $("#compareInput");
const compareSearch = symbolSearch({
  input: cmpInput, list: $("#compareList"), market: () => "US",
  onPick: it => { cmpInput.value = ""; addCompare(it.symbol, it.name); cmpInput.focus(); },
});
$("#compareAdd").onclick = () => { cmpInput.value = ""; compareSearch.close(); renderCompareChips(); cmpDlg.showModal(); cmpInput.focus(); };
$("#compareDone").onclick = () => cmpDlg.close();
$("#compareForm").onsubmit = e => e.preventDefault();   // Enter in the search box must not close the dialog
$(".quick").onclick = e => { const b = e.target.closest("button[data-q]"); if (b) addCompare(b.dataset.q, b.dataset.n); };

document.addEventListener("change", e => {
  const box = e.target.closest("#compareChips input[data-sym]"); if (!box) return;
  const c = state.compare.find(x => x.symbol === box.dataset.sym);
  if (c) { c.on = box.checked; saveCompare(); renderCompareChips(); renderLine(); }
});
document.addEventListener("click", e => {
  const rm = e.target.closest("[data-rm]"); if (!rm) return;
  e.preventDefault(); removeCompare(rm.dataset.rm);
});
renderCompareChips();

// ---------- trade dialog ----------
const dlg = $("#tradeDlg"), form = $("#tradeForm");

function setType(t) {
  state.tradeType = t;
  $$("#typeSeg button").forEach(b => b.classList.toggle("on", b.dataset.t === t));
  updateHint();
}

function heldShares(symbol) {
  return state.holdings?.rows.find(r => r.symbol === symbol.toUpperCase())?.shares ?? 0;
}

// ----- quantity by shares or by dollar amount -----
const activeQtyInput = () => state.qtyMode === "amount" ? form.amount : form.quantity;
const focusQty = () => activeQtyInput().focus();

function setQtyMode(m) {
  const price = Number(form.price.value) || 0;
  if (m === "amount" && state.qtyMode !== "amount") {          // carry the value over
    const q = Number(form.quantity.value);
    form.amount.value = q > 0 && price ? Math.round(q * price * 100) / 100 : "";
  }
  state.qtyMode = m;
  $$("#qtyModeSeg button").forEach(b => b.classList.toggle("on", b.dataset.m === m));
  form.quantity.hidden = m === "amount"; form.amount.hidden = m !== "amount";
  form.quantity.required = m !== "amount"; form.amount.required = m === "amount";
  updateHint();
}

/** In amount mode, quantity = amount / price (fractional shares). Selling ~everything snaps to the held amount. */
function syncQuantity() {
  const conv = $("#qtyConv");
  const price = Number(form.price.value) || 0;
  if (state.qtyMode !== "amount") {
    const q = Number(form.quantity.value) || 0;
    conv.textContent = q && price ? `≈ ${money(q * price)}` : "";
    return;
  }
  const amount = Number(form.amount.value) || 0;
  if (!amount || !price) { form.quantity.value = ""; conv.textContent = price ? "" : "Önce fiyat gir"; return; }
  let q = Math.round(amount / price * 1e6) / 1e6;
  const held = heldShares(form.symbol.value.trim());
  if (state.tradeType === "SELL" && held && Math.abs(q - held) < held * 1e-4) q = held;
  form.quantity.value = q;
  conv.textContent = `≈ ${qty(q)} adet`;
}

function updateHint() {
  syncQuantity();
  const sym = form.symbol.value.trim().toUpperCase();
  const held = sym ? heldShares(sym) : 0;
  const px = Number(form.price.value) || 0;
  $("#tradeHint").textContent = sym && held ? `Eldeki: ${qty(held)} adet` + (px ? ` (≈ ${money(held * px)})` : "") +
    (state.tradeType === "SELL" ? " — tamamını satmak için alana çift tıkla" : "") : "";
  const total = (Number(form.quantity.value) || 0) * (Number(form.price.value) || 0);
  const fee = Number(form.fee.value) || 0;
  $("#tradeTotal").textContent = money(state.tradeType === "BUY" ? total + fee : total - fee) +
    (fee ? (state.tradeType === "BUY" ? " (komisyon dahil)" : " (komisyon düşülmüş)") : "");

  // free budget before/after this trade (when editing, the original trade's effect is undone first)
  const t = state.holdings?.total, hint = $("#budgetHint");
  if (t?.budget == null) { hint.textContent = ""; hint.className = "hint"; $("#tradeSubmit").disabled = false; return; }
  const flow = tx => tx.type === "BUY" ? -(tx.quantity * tx.price + (tx.fee || 0)) : tx.quantity * tx.price - (tx.fee || 0);
  const orig = state.editId ? state.txs.find(x => x.id === state.editId) : null;
  const before = t.cash - (orig ? flow(orig) : 0);
  const after = before + flow({ type: state.tradeType, quantity: Number(form.quantity.value) || 0,
                                price: Number(form.price.value) || 0, fee });
  const over = after < -0.005;
  hint.className = "hint" + (over ? " over" : "");
  hint.textContent = `Serbest bütçe: ${money(before)} → işlem sonrası ${money(after)}` +
    (over ? ` — ${money(-after)} yetersiz` : "");
  $("#tradeSubmit").disabled = over;
}

function openTrade(tx = null) {
  form.reset();
  state.editId = tx?.id ?? null;
  $("#tradeTitle").textContent = tx ? "İşlemi Düzenle" : "Yeni İşlem";
  $("#tradeErr").textContent = "";
  $("#symName").textContent = tx?.name ?? "";
  tradeSearch.close();
  form.trade_date.value = tx?.trade_date ?? new Date().toLocaleDateString("sv-SE");
  form.trade_date.max = new Date().toLocaleDateString("sv-SE");
  if (tx) {
    form.symbol.value = tx.symbol; form.market.value = tx.market; form.quantity.value = tx.quantity;
    form.price.value = tx.price; form.fee.value = tx.fee; form.note.value = tx.note ?? "";
  }
  setType(tx?.type ?? "BUY");
  setQtyMode(tx ? "qty" : state.qtyMode);
  dlg.showModal();
  (tx ? form.quantity : form.symbol).focus();
}

/** Trade dialog pre-filled for a position: symbol, name, side and the latest price; cursor in quantity. */
function openTradeFor(r, type) {
  openTrade();
  form.symbol.value = r.symbol; form.market.value = r.market;
  $("#symName").textContent = r.name || "";
  $("#tradeTitle").textContent = `${r.symbol} ${type === "BUY" ? "Alım" : "Satış"}`;
  if (r.price) form.price.value = Math.round(r.price * 10000) / 10000;
  setType(type);
  focusQty();
  fillPrice();   // refresh to the latest quote
}

$("#tradeOpen").onclick = () => openTrade();
$("#tradeCancel").onclick = () => dlg.close();
$("#typeSeg").onclick = e => { const b = e.target.closest("button"); if (b) setType(b.dataset.t); };
form.addEventListener("input", updateHint);
$("#qtyModeSeg").onclick = e => { const b = e.target.closest("button"); if (b) { setQtyMode(b.dataset.m); focusQty(); } };
form.quantity.ondblclick = form.amount.ondblclick = () => {
  const h = heldShares(form.symbol.value.trim());
  if (state.tradeType !== "SELL" || !h) return;
  if (state.qtyMode === "amount") form.amount.value = Math.round(h * (Number(form.price.value) || 0) * 100) / 100;
  form.quantity.value = h;
  updateHint();
  if (state.qtyMode === "amount") form.quantity.value = h;   // exact, not re-derived from the rounded amount
};

async function fillPrice() {
  const sym = form.symbol.value.trim();
  if (!sym) { form.symbol.focus(); return; }
  const btn = $("#fetchPrice"); btn.disabled = true; btn.textContent = "…";
  try {
    const q = await api(`/api/quote/${form.market.value}/${encodeURIComponent(sym)}`);
    form.price.value = Math.round(q.price * 10000) / 10000; updateHint(); $("#tradeErr").textContent = "";
  } catch (e) { $("#tradeErr").textContent = e.message; }
  finally { btn.disabled = false; btn.textContent = "Güncel"; }
}
$("#fetchPrice").onclick = fillPrice;

// ---------- symbol search (autocomplete) ----------
/** Live symbol search on an <input> with a dropdown <ul>. Used by the trade form and the compare dialog. */
function symbolSearch({ input, list, market, onPick, onInput }) {
  const st = { items: [], active: -1, timer: null, ctrl: null, seq: 0 };

  function close() {
    list.hidden = true; st.items = []; st.active = -1;
    input.setAttribute("aria-expanded", "false");
  }

  function render(msg) {
    if (msg) { list.innerHTML = `<li class="msg">${esc(msg)}</li>`; }
    else list.innerHTML = st.items.map((it, i) => {
      const held = heldShares(it.symbol);
      return `<li role="option" data-i="${i}" class="${i === st.active ? "on" : ""}" aria-selected="${i === st.active}">
        <b>${esc(it.symbol)}</b><span class="nm">${esc(it.name)}</span>
        <span class="ex">${esc(it.exchange_name || it.exchange)}${it.type ? " · " + esc(it.type) : ""}${held ? " · elde " + qty(held) : ""}</span></li>`;
    }).join("");
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  async function run(q) {
    const my = ++st.seq;
    st.ctrl?.abort(); st.ctrl = new AbortController();
    render("Aranıyor…");
    try {
      const r = await fetch(`/api/search?q=${encodeURIComponent(q)}&market=${market()}`, { signal: st.ctrl.signal });
      const data = await r.json();
      if (my !== st.seq) return;              // a newer keystroke won
      if (!r.ok) throw new Error(data.detail || "Arama başarısız");
      st.items = data; st.active = data.length ? 0 : -1;
      data.length ? render() : render("Sonuç yok");
    } catch (e) { if (e.name !== "AbortError" && my === st.seq) render(e.message); }
  }

  function pick(i) {
    const it = st.items[i]; if (!it) return;
    close(); onPick(it);
  }

  input.addEventListener("input", () => {
    onInput?.();
    clearTimeout(st.timer);
    const q = input.value.trim();
    if (!q) { st.seq++; close(); return; }
    st.timer = setTimeout(() => run(q), 200);
  });
  input.addEventListener("keydown", e => {
    if (list.hidden || !st.items.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      st.active = (st.active + (e.key === "ArrowDown" ? 1 : -1) + st.items.length) % st.items.length;
      render();
    } else if (e.key === "Enter" || e.key === "Tab") {
      if (st.active >= 0) { e.preventDefault(); pick(st.active); }
    } else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
  });
  list.addEventListener("mousedown", e => {   // mousedown fires before the input's blur
    const li = e.target.closest("li[data-i]"); if (li) { e.preventDefault(); pick(Number(li.dataset.i)); }
  });
  input.addEventListener("blur", () => setTimeout(close, 100));
  return { close, run };
}

const tradeSearch = symbolSearch({
  input: form.symbol, list: $("#symList"), market: () => form.market.value,
  onInput: () => ($("#symName").textContent = ""),
  onPick: it => {
    form.symbol.value = it.symbol;
    $("#symName").textContent = [it.name, it.exchange_name].filter(Boolean).join(" · ");
    updateHint(); fillPrice(); focusQty();
  },
});
form.market.addEventListener("change", () => { if (form.symbol.value.trim()) tradeSearch.run(form.symbol.value.trim()); });

form.onsubmit = async e => {
  e.preventDefault();
  const body = {
    type: state.tradeType, symbol: form.symbol.value.trim(), market: form.market.value,
    trade_date: form.trade_date.value, quantity: Number(form.quantity.value), price: Number(form.price.value),
    fee: Number(form.fee.value) || 0, note: form.note.value.trim() || null,
  };
  if (!(body.quantity > 0) || !(body.price > 0)) { $("#tradeErr").textContent = state.qtyMode === "amount" ? "Tutar ve fiyat sıfırdan büyük olmalı." : "Adet ve fiyat sıfırdan büyük olmalı."; return; }
  const btn = $("#tradeSubmit"); btn.disabled = true;
  try {
    if (state.editId) await api(`/api/transactions/${state.editId}`, { method: "PUT", body: JSON.stringify(body) });
    else await api(`/api/portfolios/${state.pid}/transactions`, { method: "POST", body: JSON.stringify(body) });
    dlg.close();
    toast(`${body.symbol.toUpperCase()} ${body.type === "BUY" ? "alımı" : "satışı"} kaydedildi`);
    refreshAll();
  } catch (err) { $("#tradeErr").textContent = err.message; }
  finally { btn.disabled = false; }
};

// ---------- boot ----------
(async () => {
  const markets = await api("/api/markets");
  $("#marketSel").innerHTML = markets.map(m => `<option value="${m.code}">${esc(m.label)}</option>`).join("");
  await loadPortfolios();
  refreshAll();
  setInterval(() => { if (!document.hidden && !dlg.open) refreshAll(); }, 60_000);
})();
