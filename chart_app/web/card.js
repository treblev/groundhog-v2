import { App } from "@modelcontextprotocol/ext-apps";
import { mountRules } from "./price-rules.js";
import { mountStockAlerts } from "./stock-alerts.js";
import {
  createChart,
  CandlestickSeries,
  LineSeries,
  HistogramSeries,
  createSeriesMarkers,
} from "lightweight-charts";

const el = (id) => document.getElementById(id);
const chart = createChart(el("plot"), {
  autoSize: true,
  layout: { background: { color: "#10181c" }, textColor: "#b0bfbd" },
  grid: { vertLines: { color: "#1c292f" }, horzLines: { color: "#223137" } },
  timeScale: { borderColor: "#45555b" },
});
const candles = chart.addSeries(CandlestickSeries, {
  upColor: "#78cfb7",
  downColor: "#ed937f",
  borderVisible: false,
  wickUpColor: "#78cfb7",
  wickDownColor: "#ed937f",
});
const closes = chart.addSeries(LineSeries, {
  color: "#b5c8ea",
  lineWidth: 2,
  priceLineVisible: false,
});
const volume = chart.addSeries(HistogramSeries, {
  priceScaleId: "volume",
  color: "#47666b",
  priceFormat: { type: "volume" },
  lastValueVisible: false,
  priceLineVisible: false,
});
chart
  .priceScale("volume")
  .applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
chart
  .priceScale("right")
  .applyOptions({ scaleMargins: { top: 0.08, bottom: 0.22 } });
const overlays = {};
for (const [name, color] of [
  ["sma50", "#f1c178"],
  ["sma200", "#aea1e6"],
]) {
  overlays[name] = chart.addSeries(LineSeries, {
    color,
    lineWidth: 1,
    priceLineVisible: false,
    lastValueVisible: false,
  });
  el(name).onchange = () =>
    overlays[name].applyOptions({ visible: el(name).checked });
}
const candleMarkers = createSeriesMarkers(candles),
  closeMarkers = createSeriesMarkers(closes);
const app = new App({ name: "groundhog-chart", version: "1" }, {});
let state,
  bars = new Map(),
  requestNumber = 0;
const complete = (b) => [b.open, b.high, b.low].every((v) => v != null);
const point = (b, value) =>
  value == null ? { time: b.time } : { time: b.time, value };
function quote(b) {
  el("quote").textContent = b
    ? [
        b.time,
        ...["open", "high", "low", "close", "volume"].map(
          (k) =>
            k[0].toUpperCase() + " " + (b[k]?.toLocaleString("en-US") ?? "—"),
        ),
      ].join("   ")
    : "";
}
function selectAlert(time) {
  const alert = state?.alerts.find((a) => a.time === time);
  el("detail").textContent = alert ? alert.time + " · " + alert.message : "";
  el("alerts").value = alert?.time ?? "";
}
function display(result, target = null) {
  if (result.isError) {
    const message = result.content[0].text;
    el("message").textContent = message;
    return;
  }
  if (dialog.open) dialog.close();
  state = result.structuredContent;
  priceRules.draw(state.ticker, target?.priceRule);
  selectedPrice = null;
  updateAlertButton();
  el("ticker").value = state.ticker;
  el("interval").value = state.timeframe;
  el("period").value = state.period;
  el("heading").textContent = state.ticker;
  highlightSelection();
  el("fresh").textContent = state.latest
    ? "Latest stored bar · " + state.latest
    : "";
  el("message").textContent = state.bars.length
    ? ""
    : state.latest ? "No completed bars in this range." : "No stored prices for " + state.ticker + ".";
  bars = new Map(state.bars.map((b) => [b.time, b]));
  candles.setData(state.bars.map((b) => (complete(b) ? b : { time: b.time })));
  closes.setData(state.bars.map((b) => point(b, complete(b) ? null : b.close)));
  el("closeLabel").textContent = state.bars.some((b) => !complete(b))
    ? "Blue line · Close-only history"
    : "";
  volume.setData(state.bars.map((b) => point(b, b.volume)));
  for (const name in overlays)
    overlays[name].setData(state.bars.map((b) => point(b, b[name])));
  const markers = state.alerts.map((a) => ({
    time: a.time,
    position: a.direction === "bullish" ? "belowBar" : "aboveBar",
    shape: a.direction === "bullish" ? "arrowUp" : "arrowDown",
    color: a.direction === "bullish" ? "#92e6ce" : "#ffa494",
  }));
  const selected = target && bars.get(target.date);
  if (selected) {
    const existing = state.timeframe === "weekly" && markers.find(m => m.time === selected.time);
    const highlight = { color: "#ffd166", text: target.label, size: 1.2 };
    if (existing) {
      Object.assign(existing, highlight);
    } else {
      markers.push({ time: selected.time, position: "aboveBar", shape: "circle", ...highlight });
    }
    markers.sort((a, b) => a.time.localeCompare(b.time));
  }
  candleMarkers.setMarkers(markers.filter((m) => complete(bars.get(m.time))));
  closeMarkers.setMarkers(markers.filter((m) => !complete(bars.get(m.time))));
  el("alerts").replaceChildren(
    new Option(state.alerts.length ? "Select an alert" : "None in range", ""),
    ...state.alerts.map(
      (a) => new Option(a.time + " · " + a.direction, a.time),
    ),
  );
  selectAlert(selected?.time ?? "");
  quote(selected || state.bars.at(-1));
  if (selected) {
    const index = state.bars.indexOf(selected);
    const radius = state.timeframe === "weekly" ? 5 : 25;
    chart.timeScale().setVisibleLogicalRange({ from: index - radius, to: index + radius });
    el("message").textContent = target.label + " · " + selected.time + " · Highlighted in gold";
  } else {
    chart.timeScale().fitContent();
    if (target) el("message").textContent = "No stored bar for " + target.date + ".";
  }
}
async function reload(target = null) {
  const id = ++requestNumber;
  el("message").textContent = "Loading…";
  try {
    const r = await app.callServerTool({
      name: "show_chart",
      arguments: {
        ticker: target?.ticker ?? el("ticker").value,
        timeframe: target?.timeframe ?? el("interval").value,
        period: target ? "all" : el("period").value,
      },
    });
    if (id === requestNumber) display(r, target);
  } catch (e) {
    if (id === requestNumber) el("message").textContent = e.message;
  }
}
el("controls").onsubmit = (e) => {
  e.preventDefault();
  reload();
};
el("interval").onchange = el("period").onchange = () => reload();
el("alerts").onchange = () => selectAlert(el("alerts").value);
let alertSymbols;
let selectedPrice;
const dialog = el("rule-dialog");
const level = el("rule-level");
const direction = el("rule-direction");

function updateAlertButton() {
  if (!state || !alertSymbols) return;
  const eligible = alertSymbols.has(state.ticker);
  el("add-alert").disabled = !eligible;
  el("rule-status").textContent = eligible
    ? "Click the chart to pick a price."
    : "Alerts require a stock on the configured watchlist.";
}

chart.subscribeClick((e) => {
  selectAlert(e.time);
  if (!e.point || el("add-alert").disabled) return;
  const price = candles.coordinateToPrice(e.point.y) ?? closes.coordinateToPrice(e.point.y);
  if (price > 0) {
    selectedPrice = price.toFixed(2);
    el("rule-status").textContent = "Selected $" + selectedPrice;
  }
});

function updateWarning() {
  const close = state.latestDailyClose;
  const price = level.valueAsNumber;
  const past = direction.value === "above" ? close > price : close < price;
  el("rule-warning").textContent = close != null && price > 0 && past
    ? "The latest close is already past this level. Only a new crossing will trigger the alert."
    : "";
  el("rule-error").textContent = "";
}

el("add-alert").onclick = () => {
  const close = state.latestDailyClose;
  el("rule-title").textContent = "Add alert · " + state.ticker;
  el("rule-close").textContent = close == null ? "No stored close yet."
    : "Latest daily close · $" + close.toFixed(2) + " · " + state.latest;
  level.value = selectedPrice ?? close?.toFixed(2) ?? "";
  direction.value = close != null && level.valueAsNumber < close ? "below" : "above";
  updateWarning();
  dialog.showModal();
};
level.oninput = direction.onchange = updateWarning;
el("rule-cancel").onclick = () => dialog.close();
dialog.oncancel = event => {
  if (el("rule-save").disabled) event.preventDefault();
};
el("rule-form").onsubmit = async event => {
  event.preventDefault();
  if (el("rule-save").disabled) return;
  const rule = {ticker: state.ticker, level: level.valueAsNumber.toFixed(2), direction: direction.value};
  const fields = event.currentTarget.elements;
  for (const field of fields) field.disabled = true;
  try {
    const response = await app.callServerTool({name: "create_price_alert", arguments: rule});
    if (response.isError) throw Error(response.content[0].text);
    priceRules.load();
    if (state.ticker !== rule.ticker) return;
    dialog.close();
    el("rule-status").textContent = rule.ticker + " alert saved · Crosses " + rule.direction + " $" + rule.level;
  } catch (error) {
    el("rule-error").textContent = error.message;
  } finally {
    for (const field of fields) field.disabled = false;
  }
};
chart.subscribeCrosshairMove((e) =>
  quote(bars.get(e.time) ?? state?.bars.at(-1)),
);
app.ontoolinput = (p) => {
  if (p.arguments?.ticker) el("ticker").value = p.arguments.ticker;
};
app.ontoolresult = result => {
  if (result.structuredContent?.launch) {
    app.callServerTool({name:"show_chart", arguments:{}})
      .then(r => { if (!requestNumber) display(r); })
      .catch(err => { el("list-status").textContent = err.message; });
  } else if (!requestNumber) display(result);
};
function highlightSelection() {
  for (const button of el("watchlist").querySelectorAll("[data-symbol]"))
    button.setAttribute("aria-current", String(button.dataset.symbol === state?.ticker));
}

function renderWatchlist(symbols) {
  el("symbols").replaceChildren(...symbols.map(s => new Option(s, s)));
  el("watchlist").replaceChildren();
  for (const ticker of symbols) {
    const row = document.createElement("div");
    row.className = "watch-row";
    const select = document.createElement("button");
    select.textContent = select.dataset.symbol = ticker;
    select.onclick = () => { el("ticker").value = ticker; reload(); };
    const remove = document.createElement("button");
    remove.className = "remove-symbol";
    remove.textContent = "×";
    remove.title = "Remove " + ticker;
    remove.setAttribute("aria-label", remove.title);
    remove.onclick = () => editWatchlist("remove", ticker);
    row.append(select, remove);
    el("watchlist").append(row);
  }
  highlightSelection();
  el("list-status").textContent = symbols.length ? "" : "Your watchlist is empty.";
}

let editing = false;
async function editWatchlist(action, ticker) {
  if (editing) return;
  editing = true;
  try {
    const result = await app.callServerTool({name:"edit_chart_watchlist", arguments:{action,ticker}});
    if (result.isError) throw Error(result.content[0].text);
    renderWatchlist(result.structuredContent.symbols);
    if (action === "add") {
      el("new-symbol").value = "";
      el("ticker").value = ticker.trim().toUpperCase();
      reload();
    }
  } catch (err) {
    el("list-status").textContent = err.message;
  } finally {
    editing = false;
  }
}

const symbolInput = el("new-symbol");
const matches = el("symbol-matches");
let trackedSymbols = [];
let activeOption = -1;

function closeMatches() {
  matches.hidden = true;
  symbolInput.setAttribute("aria-expanded", "false");
  symbolInput.removeAttribute("aria-activedescendant");
  activeOption = -1;
}

function suggestSymbols() {
  closeMatches();
  const prefix = symbolInput.value.trim().toUpperCase();
  const tickers = prefix ? trackedSymbols.filter(symbol => symbol.startsWith(prefix)) : [];
  matches.replaceChildren(...tickers.map((ticker, index) => {
    const option = document.createElement("div");
    option.id = "symbol-match-" + index;
    option.setAttribute("role", "option");
    option.setAttribute("aria-selected", "false");
    option.textContent = ticker;
    option.onmousedown = event => event.preventDefault();
    option.onclick = () => chooseSymbol(ticker);
    return option;
  }));
  matches.hidden = tickers.length === 0;
  symbolInput.setAttribute("aria-expanded", String(!matches.hidden));
}

function chooseSymbol(ticker) {
  symbolInput.value = ticker;
  closeMatches();
  editWatchlist("add", ticker);
}

symbolInput.oninput = symbolInput.onfocus = suggestSymbols;
symbolInput.onblur = closeMatches;
symbolInput.onkeydown = event => {
  if (event.key === "Escape") return closeMatches();
  if (matches.hidden) return;
  if (event.key === "Enter" && activeOption >= 0) {
    event.preventDefault();
    chooseSymbol(matches.children[activeOption].textContent);
    return;
  }
  if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
  event.preventDefault();
  const count = matches.children.length;
  if (activeOption >= 0) matches.children[activeOption].setAttribute("aria-selected", "false");
  activeOption = event.key === "ArrowDown" ? (activeOption + 1) % count
    : (activeOption <= 0 ? count - 1 : activeOption - 1);
  const option = matches.children[activeOption];
  option.setAttribute("aria-selected", "true");
  symbolInput.setAttribute("aria-activedescendant", option.id);
  option.scrollIntoView({block:"nearest"});
};

el("add-symbol").onsubmit = event => {
  event.preventDefault();
  chooseSymbol(symbolInput.value);
};
const connection = app.connect();
const priceRules = document.documentElement.hasAttribute("data-readonly") ? {draw() {}, load() {}} : mountRules(connection, app, candles);
mountStockAlerts(connection, app, (alert, timeframe, label) => {
  el("heading").focus({ preventScroll: true });
  el("heading").scrollIntoView({ block: "start" });
  const priceRule = alert.alert_type === "price_level" ? alert : null;
  reload({ ticker: alert.ticker, date: alert.date, timeframe, label, priceRule });
});
connection.then(async () => {
  const result = await app.callServerTool({ name:"list_chart_symbols", arguments:{} });
  if (result.isError) throw Error(result.content[0].text);
  trackedSymbols = result.structuredContent.trackedSymbols ?? [];
  alertSymbols = new Set(result.structuredContent.alertSymbols);
  updateAlertButton();
  if (document.activeElement === symbolInput) suggestSymbols();
  renderWatchlist(result.structuredContent.symbols);
}).catch(err => { el("list-status").textContent = err.message; });
