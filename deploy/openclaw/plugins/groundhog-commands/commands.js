import { registerAsk } from "./ask/index.js";
import { registerSpending } from "./spending/index.js";
import { registerStockNotes } from "./stock-notes/index.js";
import { registerWeeklyReview } from "./weekly-review/index.js";

export function registerCommands(api) {
  const config = api.pluginConfig ?? {};
  const appDir = config.appDir || "/home/openclaw/apps/groundhog";
  const python = config.python || `${appDir}/venv/bin/python`;
  const dbPath = config.dbPath || "/home/openclaw/data/groundhog/groundhog.duckdb";
  const options = { appDir, python, dbPath, config };
  registerAsk(api, options);
  registerSpending(api, options);
  registerStockNotes(api, options);
  registerWeeklyReview(api, options);
}
