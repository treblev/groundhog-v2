import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import test from "node:test";

import { createProgressReply } from "./progress-reply.js";

const LOOKUP = "Looking up relevant data…";
const DRAFT = "Drafting an answer…";
const REVIEW = "Checking the answer…";
const FINAL = "Checked answer.";
const ctx = {
  channel: "telegram",
  to: "telegram:-10012345678",
  accountId: "test-account",
  messageThreadId: "17",
  config: {},
  isAuthorizedSender: true,
};

function transport() {
  const calls = [];
  return {
    calls,
    async sendMessageTelegram(target, text, options) {
      calls.push({ method: "send", target, text, account: options.accountId, thread: options.messageThreadId });
      return { chatId: "-10012345678", messageId: "42" };
    },
    async editMessageTelegram(chat, id, text, options) {
      calls.push({ method: "edit", chat, id, text, account: options.accountId });
    },
    async deleteMessageTelegram(chat, id) {
      calls.push({ method: "delete", chat, id });
    },
  };
}

test("fast replies and unknown stderr lines use the normal command path", async () => {
  const telegram = transport();
  const response = createProgressReply(telegram, ctx);
  response.report("synthetic private diagnostic");
  assert.deepEqual(await response.finish(FINAL), { text: FINAL });
  assert.deepEqual(telegram.calls, []);
});

test("a slow reply edits one message, using the same account and topic", async () => {
  const telegram = transport();
  const response = createProgressReply(telegram, ctx);
  response.report(LOOKUP);
  await setImmediate();
  response.report(DRAFT);
  await setImmediate();
  response.report(REVIEW);
  await setImmediate();
  assert.deepEqual(await response.finish(FINAL), { suppressReply: true });
  assert.deepEqual(telegram.calls, [
    { method: "send", target: ctx.to, text: LOOKUP, account: ctx.accountId, thread: 17 },
    ...[DRAFT, REVIEW, FINAL].map((text) => ({
      method: "edit", chat: "-10012345678", id: "42", text, account: ctx.accountId,
    })),
  ]);
});

test("queued stages collapse while a send is pending, and no edit follows the final answer", async () => {
  const telegram = transport();
  const send = telegram.sendMessageTelegram;
  let release;
  telegram.sendMessageTelegram = async (...args) => {
    await new Promise((resolve) => { release = resolve; });
    return send(...args);
  };
  const response = createProgressReply(telegram, ctx);
  response.report(LOOKUP);
  response.report(DRAFT);
  response.report(REVIEW);
  release();
  await setImmediate();
  response.report(REVIEW);
  const done = response.finish(FINAL);
  response.report(DRAFT);
  assert.deepEqual(await done, { suppressReply: true });
  assert.deepEqual(telegram.calls.map(({ text }) => text), [LOOKUP, REVIEW, FINAL]);
});

test("failed status delivery falls back to the normal answer", async () => {
  const telegram = transport();
  telegram.sendMessageTelegram = async () => { throw new Error("Send failed"); };
  const response = createProgressReply(telegram, ctx);
  response.report(DRAFT);
  assert.deepEqual(await response.finish(FINAL), { text: FINAL });
  assert.deepEqual(telegram.calls, []);
});

test("oversized answers and failed final edits fall back after removing the placeholder", async () => {
  for (const text of [FINAL, "a".repeat(4097)]) {
    const telegram = transport();
    telegram.editMessageTelegram = async () => { throw new Error("Edit failed"); };
    const response = createProgressReply(telegram, ctx);
    response.report(DRAFT);
    assert.deepEqual(await response.finish(text), { text });
    assert.deepEqual(telegram.calls.map(({ method }) => method), ["send", "delete"]);
  }
});

test("transport access is limited to an authorized Telegram command with a bound target", () => {
  const telegram = transport();
  for (const other of [{ channel: "webchat" }, { isAuthorizedSender: false }, { to: undefined }]) {
    assert.equal(createProgressReply(telegram, { ...ctx, ...other }), null);
  }
  assert.equal(createProgressReply(null, ctx), null);
});
