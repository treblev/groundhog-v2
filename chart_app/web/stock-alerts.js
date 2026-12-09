const alertTypes = {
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

function alertRow(alert) {
  const row = document.createElement("li");
  const heading = document.createElement("div");
  heading.className = "stock-alert-meta";
  const [label, direction] = alertTypes[alert.alert_type] ?? [alert.alert_type, ""];
  const type = textElement("span", "stock-alert-type", label);
  type.dataset.direction = direction;
  const date = textElement("time", "stock-alert-date", alert.date);
  date.dateTime = alert.date;
  heading.append(textElement("strong", "stock-alert-ticker", alert.ticker), type, date);
  row.append(heading, textElement("p", "stock-alert-message", alert.message));
  return row;
}

export function mountStockAlerts(connection, app) {
  const title = document.getElementById("stock-alert-title");
  const items = document.getElementById("stock-alert-items");
  const status = document.getElementById("stock-alert-status");
  const refresh = document.getElementById("refresh-stock-alerts");
  const older = document.getElementById("older-stock-alerts");
  let nextBefore = null;
  let loading = false;

  async function load(before = null) {
    if (loading) return;
    loading = true;
    refresh.setAttribute("aria-disabled", "true");
    older.setAttribute("aria-disabled", "true");
    status.textContent = before ? "Loading older alerts…" : "Loading stock alerts…";
    try {
      await connection;
      const result = await app.callServerTool({
        name: "list_chart_alerts",
        arguments: before ? { before } : {},
      });
      if (result.isError) throw Error(result.content[0].text);
      const { alerts, next_before: cursor } = result.structuredContent;
      const rows = alerts.map(alertRow);
      if (before) {
        items.append(...rows);
      } else {
        items.replaceChildren(...rows);
      }
      nextBefore = cursor;
      if (before && document.activeElement === older) {
        const nextFocus = rows[0] ?? title;
        nextFocus.tabIndex = -1;
        nextFocus.focus();
      }
      older.hidden = !cursor;
      status.textContent = items.childElementCount ? "" : "No weekday stock alerts yet.";
    } catch (error) {
      status.textContent = "Couldn’t load stock alerts. " + error.message;
    } finally {
      loading = false;
      refresh.removeAttribute("aria-disabled");
      older.removeAttribute("aria-disabled");
    }
  }

  document.getElementById("jump-to-stock-alerts").onclick = () => {
    title.focus({ preventScroll: true });
    title.closest("section").scrollIntoView({ block: "start" });
  };
  refresh.onclick = () => load();
  older.onclick = () => load(nextBefore);
  load();
}
