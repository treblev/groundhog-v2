const alertTypes = {
  price_level: ["Price level", ""],
  golden_cross: ["Golden Cross", "bullish"],
  death_cross: ["Death Cross", "bearish"],
  supertrend_weekly_bullish: ["Weekly Supertrend · Bullish", "bullish"],
  supertrend_weekly_bearish: ["Weekly Supertrend · Bearish", "bearish"],
};

function textElement(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function alertRow(alert, openChart) {
  const row = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "open-alert";
  const heading = document.createElement("span");
  heading.className = "stock-alert-meta";
  const [label, direction] = alertTypes[alert.alert_type] ?? [alert.alert_type, ""];
  const type = textElement("span", "stock-alert-type", label);
  type.dataset.direction = direction || (alert.direction === "above" ? "bullish" : "bearish");
  const date = textElement("time", "stock-alert-date", alert.date);
  date.dateTime = alert.date;
  heading.append(textElement("strong", "stock-alert-ticker", alert.ticker), type, date);
  const timeframe = alert.alert_type.startsWith("supertrend_weekly_") ? "weekly" : "daily";
  button.setAttribute("aria-label", `Open ${alert.ticker} ${timeframe} chart for ${label} on ${alert.date}`);
  button.onclick = () => openChart(alert, timeframe, label);
  button.append(heading, textElement("span", "stock-alert-message", alert.message));
  row.append(button);
  return row;
}

export function mountStockAlerts(connection, app, openChart) {
  const title = document.getElementById("stock-alert-title");
  const items = document.getElementById("stock-alert-items");
  const status = document.getElementById("stock-alert-status");
  const refresh = document.getElementById("refresh-stock-alerts");
  const older = document.getElementById("older-stock-alerts");
  const runStatus = document.getElementById("run-status");
  let run;
  function renderRun() {
    if (!run) return;
    const local = value => new Date(value).toLocaleString(undefined, {
      weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    });
    const minutes = run.success ? Math.max(0, Math.floor((Date.now() - Date.parse(run.success)) / 60000)) : 0;
    const ago = minutes < 1 ? "just now" : new Intl.RelativeTimeFormat().format(
      -Math.floor(minutes / (minutes >= 1440 ? 1440 : minutes >= 60 ? 60 : 1)),
      minutes >= 1440 ? "day" : minutes >= 60 ? "hour" : "minute"
    );
    const last = run.success ? "Last successful run " + local(run.success) + " (" + ago + ")" : "No successful run recorded";
    runStatus.dataset.state = run.status;
    let summary = "Run finished";
    if (run.count === 0) summary += ", no new alerts";
    else if (run.count != null) summary += ", " + run.count + (run.count === 1 ? " alert" : " alerts");
    if (run.status === "failed") summary = "Last run failed at " + local(run.failed);
    if (run.status === "stale") summary = "No successful run since " + run.due + " at 5 PM Phoenix. Data may be out of date";
    runStatus.textContent = summary + " · " + last;
  }
  setInterval(renderRun, 60000);
  let nextBefore = null;
  const form = document.getElementById("alert-filters");
  const { ticker, from_date: from, to_date: to } = form.elements;
  const initial = new URLSearchParams(window.name);
  from.value = initial.get("from_date") ?? "";
  to.value = initial.get("to_date") ?? "";
  const selected = initial.get("ticker");
  if (selected) ticker.add(new Option(selected, selected, false, true));
  for (const [value, [label]] of Object.entries(alertTypes)) {
    const option = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.name = "alert_types";
    box.value = value;
    box.checked = initial.getAll("alert_types").includes(value);
    option.append(box, label);
    form.querySelector("fieldset").append(option);
  }

  let request = 0;
  form.onchange = () => load();
  form.querySelector("button").onclick = () => {
    form.reset();
    load();
  };
  form.onsubmit = event => {
    event.preventDefault();
    load();
  };

  async function load(before = null) {
    const id = ++request;
    const filters = {};
    for (const field of [ticker, from, to]) {
      if (field.value) filters[field.name] = field.value;
    }
    const types = new FormData(form).getAll("alert_types");
    if (types.length) filters.alert_types = types;
    if (!before) {
      items.replaceChildren();
      nextBefore = null;
      older.hidden = true;
    }
    refresh.setAttribute("aria-disabled", "true");
    older.setAttribute("aria-disabled", "true");
    status.textContent = before ? "Loading older alerts…" : "Loading stock alerts…";
    try {
      await connection;
      if (id !== request) return;
      const result = await app.callServerTool({
        name: "list_chart_alerts",
        arguments: before ? { ...filters, before } : filters,
      });
      if (id !== request) return;
      if (result.isError) throw Error(result.content[0].text);
      const { alerts, next_before: cursor } = result.structuredContent;
      if (!before) {
        run = result.structuredContent.run;
        renderRun();
        const symbols = result.structuredContent.tickers;
        ticker.replaceChildren(new Option("All tickers", ""),
          ...symbols.map(symbol => new Option(symbol, symbol)));
        if (filters.ticker && !symbols.includes(filters.ticker)) {
          const missing = new Option("Unavailable ticker", filters.ticker);
          missing.hidden = true;
          ticker.add(missing);
        }
        ticker.value = filters.ticker ?? "";
      }
      const rows = alerts.map(alert => alertRow(alert, openChart));
      if (before) {
        items.append(...rows);
      } else {
        items.replaceChildren(...rows);
      }
      nextBefore = cursor;
      if (before && document.activeElement === older) {
        (rows[0]?.querySelector("button") ?? title).focus();
      }
      older.hidden = !cursor;
      status.textContent = "";
      if (from.value && to.value && from.value > to.value) {
        status.textContent = "Choose a start date on or before the end date.";
      } else if (!items.childElementCount) {
        status.textContent = Object.keys(filters).length
          ? "No alerts match these filters." : "No weekday stock alerts yet.";
      }
    } catch (error) {
      if (id !== request) return;
      status.textContent = "Couldn’t load stock alerts. " + error.message;
    } finally {
      if (id !== request) return;
      refresh.removeAttribute("aria-disabled");
      older.removeAttribute("aria-disabled");
    }
  }

  document.getElementById("jump-to-stock-alerts").onclick = () => {
    title.focus({ preventScroll: true });
    title.closest(".stock-alert-feed").scrollIntoView({ block: "start" });
  };
  refresh.onclick = () => load();
  older.onclick = () => {
    if (nextBefore && !older.hasAttribute("aria-disabled")) load(nextBefore);
  };
  load();
}
