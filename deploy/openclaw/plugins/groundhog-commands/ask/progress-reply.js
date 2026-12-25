const STAGES = new Set([
  "Looking up relevant data…",
  "Drafting an answer…",
  "Checking the answer…",
]);
const TELEGRAM_TEXT_LIMIT = 4096;
const DELIVERY_TIMEOUT_MS = 5000;

export function createProgressReply(telegram, ctx) {
  if (!telegram || ctx.channel !== "telegram" || !ctx.isAuthorizedSender || !ctx.to?.startsWith("telegram:")) {
    return null;
  }

  const threadId = Number(ctx.messageThreadId);
  const sendOptions = {
    cfg: ctx.config,
    accountId: ctx.accountId,
    ...(Number.isSafeInteger(threadId) && threadId > 0 ? { messageThreadId: threadId } : {}),
  };
  const editOptions = { cfg: ctx.config, accountId: ctx.accountId, textMode: "markdown" };
  let message;
  let pending;
  let queued;
  let displayed;
  let stopped = false;

  async function update() {
    while (queued && !stopped) {
      const text = queued;
      queued = undefined;
      if (text === displayed) continue;
      try {
        const signal = AbortSignal.timeout(DELIVERY_TIMEOUT_MS);
        if (message) {
          await telegram.editMessageTelegram(message.chatId, message.messageId, text, { ...editOptions, signal });
        } else {
          message = await telegram.sendMessageTelegram(ctx.to, text, { ...sendOptions, signal });
        }
        displayed = text;
      } catch {
        // Use the normal command reply if status delivery is unavailable.
        stopped = true;
      }
    }
  }

  function startUpdate() {
    pending ??= update().finally(() => {
      pending = undefined;
      if (!stopped && queued) startUpdate();
    });
  }

  return {
    report(stage) {
      if (stopped || !STAGES.has(stage)) return;
      queued = stage;
      startUpdate();
    },

    async finish(text) {
      stopped = true;
      await pending;
      if (message) {
        try {
          if (text.length <= TELEGRAM_TEXT_LIMIT) {
            await telegram.editMessageTelegram(message.chatId, message.messageId, text, {
              ...editOptions, signal: AbortSignal.timeout(DELIVERY_TIMEOUT_MS),
            });
            return { suppressReply: true };
          }
        } catch {
          // Let OpenClaw deliver or chunk the answer through the standard command path.
        }
        try {
          await telegram.deleteMessageTelegram(message.chatId, message.messageId, {
            cfg: ctx.config, accountId: ctx.accountId, signal: AbortSignal.timeout(DELIVERY_TIMEOUT_MS),
          });
        } catch {
          // Failure to remove an old status must not withhold the answer.
        }
      }
      return { text };
    },
  };
}
