const el = id => document.getElementById(id);

function actionButton(label, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.onclick = handler;
  return button;
}

export function mountRules(connection, app, series) {
  const list = el("rules-list");
  const message = el("rules-message");
  let rules = [];
  let lines = [];
  let ticker;
  let historical;
  let pending = 0;

  function draw(symbol, selected) {
    historical = selected;
    ticker = symbol;
    for (const line of lines) series.removePriceLine(line);
    lines = [];
    const visible = rules.filter(rule => rule.ticker === ticker && rule.status === "watching");
    if (selected && !visible.some(rule => rule.level === selected.level && rule.direction === selected.direction)) {
      visible.push(selected);
    }
    for (const rule of visible) {
      lines.push(series.createPriceLine({
        price: Number(rule.level), color: "#b5c8ea", lineStyle: 2, lineWidth: 1,
        title: (rule.direction === "above" ? "Above $" : "Below $") + rule.level,
      }));
    }
  }

  function row(rule) {
    const form = document.createElement("form");
    form.className = "controls";
    const symbol = document.createElement("strong");
    symbol.textContent = rule.ticker;
    const description = document.createElement("span");
    const status = { watching: "Watching", paused: "Paused", fired: "Fired" }[rule.status];
    description.textContent = "Crosses " + rule.direction + " $" + rule.level + " · " + status
      + (rule.tracked ? "" : " · not on watchlist");
    form.append(symbol, description);
    const update = (action, fields = {}) => load({ action, rule_id: rule.id, ...fields });
    const cancel = () => form.replaceWith(row(rule));
    if (rule.tracked) {
      form.append(actionButton("Edit", () => {
        const level = document.createElement("input");
        level.type = "number";
        level.min = level.step = "0.01";
        level.required = true;
        level.value = rule.level;
        level.setAttribute("aria-label", "Price");
        const direction = document.createElement("select");
        direction.setAttribute("aria-label", "Direction");
        direction.append(new Option("Crosses above", "above"), new Option("Crosses below", "below"));
        direction.value = rule.direction;
        const save = document.createElement("button");
        save.textContent = "Save";
        form.replaceChildren(symbol, direction, level, save, actionButton("Cancel", cancel));
        form.onsubmit = event => {
          event.preventDefault();
          update("edit", { level: level.valueAsNumber.toFixed(2), direction: direction.value });
        };
        level.focus();
      }));
      const [label, action] = {
        watching: ["Pause", "pause"], paused: ["Resume", "resume"], fired: ["Re-arm", "rearm"],
      }[rule.status];
      form.append(actionButton(label, () => update(action)));
    }
    form.append(actionButton("Delete", () => {
      const confirm = actionButton("Delete rule", () => update("delete"));
      form.replaceChildren(symbol, description, "Delete this rule?", confirm, actionButton("Cancel", cancel));
      confirm.focus();
    }));
    return form;
  }

  async function load(args = { action: "list" }) {
    const id = ++pending;
    list.inert = true;
    message.textContent = "Loading rules…";
    try {
      await connection;
      const result = await app.callServerTool({ name: "manage_price_rules", arguments: args });
      if (id !== pending) return;
      if (result.isError) throw Error(result.content[0].text);
      rules = result.structuredContent.rules;
      list.replaceChildren(...rules.map(row));
      message.textContent = rules.length ? "" : "No price rules yet.";
      draw(ticker, historical);
    } catch (error) {
      if (id === pending) message.textContent = error.message;
    } finally {
      if (id === pending) list.inert = false;
    }
  }

  function showRules(active) {
    el("alerts-panel").hidden = active;
    el("rules-panel").hidden = !active;
    el("alerts-tab").setAttribute("aria-pressed", String(!active));
    el("rules-tab").setAttribute("aria-pressed", String(active));
    if (active) load();
  }
  el("rules-tab").onclick = () => showRules(true);
  el("alerts-tab").onclick = () => showRules(false);
  el("jump-to-stock-alerts").addEventListener("click", () => showRules(false));
  load();
  return { draw, load };
}
