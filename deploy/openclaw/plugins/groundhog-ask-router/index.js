import { spawn } from "node:child_process";
import { realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { createProgressReply } from "./progress-reply.js";

function textFrom(value) {
  return typeof value === "string" ? value : "";
}

async function loadTelegram() {
  try {
    // Find the adapter in the same OpenClaw installation that is running this plugin.
    const require = createRequire(realpathSync(process.argv[1]));
    const entry = pathToFileURL(require.resolve("openclaw/plugin-sdk/plugin-entry"));
    const adapter = await import(new URL("../extensions/telegram/runtime-api.js", entry).href);
    if (typeof adapter.sendMessageTelegram === "function" && typeof adapter.editMessageTelegram === "function"
        && typeof adapter.deleteMessageTelegram === "function") return adapter;
  } catch {
    // Versions without this adapter still get the normal final command reply.
  }
  return null;
}

function run(python, appDir, question, report) {
  return new Promise((resolveRun, rejectRun) => {
    const args = ["-m", "scripts.ask_groundhog", ...(report ? ["--progress"] : []), "--", question];
    const child = spawn(python, args, {
      cwd: appDir,
      env: {
        ...process.env,
        GROUNDHOG_DB_PATH: "/home/openclaw/data/groundhog/groundhog.duckdb",
        GROUNDHOG_REQUEST_SOURCE: "telegram",
      },
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr = (stderr + chunk).slice(-8192); });
    if (report) {
      const progress = createInterface({ input: child.stderr, terminal: false, crlfDelay: Infinity });
      progress.on("line", report);
    }
    child.on("error", rejectRun);
    child.on("close", (code) => {
      const answer = stdout.trim();
      if (code === 0 && answer) return resolveRun(answer);
      const details = stderr.trim();
      const error = new Error(details || (code === 0 ? "Groundhog returned an empty answer." : `Groundhog exited ${code}`));
      error.details = details;
      rejectRun(error);
    });
  });
}

export default definePluginEntry({
  id: "groundhog-ask-router",
  name: "Groundhog ask router",
  description: "Deterministically routes /ask questions to the guarded local Groundhog agent.",
  register(api) {
    const config = api.pluginConfig ?? {};
    const appDir = textFrom(config.appDir) || "/home/openclaw/apps/groundhog";
    const python = textFrom(config.python) || `${appDir}/venv/bin/python`;
    let telegram;

    api.registerCommand({
      name: "ask",
      description: "Ask a question about local Groundhog data: /ask <question>",
      acceptsArgs: true,
      channels: ["telegram"],
      handler: async (ctx) => {
        const question = (ctx.args ?? "").trim();
        if (!question) return { text: "Usage: /ask <question about your Groundhog data>" };
        const progress = createProgressReply(await (telegram ??= loadTelegram()), ctx);
        let text;
        try {
          text = await run(python, appDir, question, progress?.report);
        } catch (error) {
          api.logger.error(`Groundhog ask failed: ${error.details || error.message}`);
          text = "Groundhog could not answer that question right now. Please try again.";
        }
        return progress ? await progress.finish(text) : { text };
      },
    });
  },
});
