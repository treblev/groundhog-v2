import { createWeeklyReviewHandler } from "./core.js";

function timeoutFrom(value) {
  return Number.isFinite(value) && value > 0 ? value : 12 * 60 * 1000;
}

export function registerWeeklyReview(api, { appDir, python, dbPath, config }) {
  const timeoutMs = timeoutFrom(config.timeoutMs);
  api.registerCommand({
    name: "weekly-review",
    description: "Create a local weekly review: /weekly-review [YYYY-MM-DD Saturday]",
    acceptsArgs: true,
    channels: ["telegram"],
    handler: createWeeklyReviewHandler({ python, appDir, dbPath, timeoutMs, logger: api.logger }),
  });
}
