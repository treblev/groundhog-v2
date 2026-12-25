import assert from "node:assert/strict";
import test from "node:test";
import { createMcpLog } from "./mcp-log.js";

const request = "a".repeat(32);
const trace = "b".repeat(32);
const clientId = "1".repeat(16);
const serverId = "2".repeat(16);

function fixture(side, overrides = {}) {
  return "GROUNDHOG_MCP_SPAN " + JSON.stringify({
    type: "mcp_span",
    transport: "stdio",
    method: "tools/call",
    request_id: request,
    trace_id: trace,
    span_id: side === "client" ? clientId : serverId,
    parent_span_id: side === "server" ? clientId : null,
    duration_ms: side === "client" ? 820 : 790,
    outcome: "ok",
    side,
    ...overrides,
  });
}

function capture() {
  const lines = [];
  return {
    lines,
    log: createMcpLog({
      info: (line) => lines.push(["info", line]),
      warn: (line) => lines.push(["warn", line]),
    }),
  };
}

function parse(line) {
  assert.ok(line.startsWith("groundhog-mcp "));
  return JSON.parse(line.slice("groundhog-mcp ".length));
}

test("pairs spans in either order and logs one summary without private fields", () => {
  for (const order of [["client", "server"], ["server", "client"]]) {
    const { log, lines } = capture();
    log.read(fixture(order[0], { arguments: "private", prompt: "private" }));
    assert.equal(lines.length, 0);
    log.read(fixture(order[1], { result: "private", error: "private" }));
    log.read(fixture("server"));
    log.read(fixture("client"));
    log.finish();
    assert.equal(lines.length, 1);
    assert.equal(lines[0][0], "info");
    assert.deepEqual(parse(lines[0][1]), {
      request_id: request, trace_id: trace, span_id: clientId,
      client_ms: 820, server_ms: 790, outcome: "ok", server_outcome: "ok",
    });
    assert.ok(!lines[0][1].includes("private"));
  }
});

test("summarizes transport failures without inventing a server time", () => {
  const { log, lines } = capture();
  log.read(fixture("server", { trace_id: "c".repeat(32) }));
  log.read(fixture("client", { outcome: "transport_error" }));
  log.finish();
  assert.equal(lines.length, 1);
  assert.equal(lines[0][0], "warn");
  assert.equal(parse(lines[0][1]).outcome, "transport_error");
  assert.equal(parse(lines[0][1]).server_ms, null);
});

test("logs typed RPC errors and ignores invalid metadata or raw stderr", () => {
  const { log, lines } = capture();
  log.read("raw Python stderr with sensitive details");
  log.read("GROUNDHOG_MCP_SPAN {invalid-json}");
  log.read(fixture("client", { request_id: "private" }));
  log.read(fixture("client", { duration_ms: "private" }));
  log.read(fixture("server", { outcome: "rpc_error", rpc_code: -32603 }));
  log.read(fixture("client", { outcome: "rpc_error", rpc_code: "private" }));
  log.finish();
  assert.equal(lines.length, 1);
  assert.equal(lines[0][0], "warn");
  assert.equal(parse(lines[0][1]).server_outcome, "rpc_error");
  assert.ok(!lines[0][1].includes("private"));
  assert.equal(parse(lines[0][1]).rpc_code, -32603);

  const valid = capture();
  valid.log.read(fixture("client", { outcome: "rpc_error", rpc_code: -32603 }));
  valid.log.finish();
  assert.equal(parse(valid.lines[0][1]).rpc_code, -32603);
});

test("a failing gateway logger does not block command delivery", () => {
  const log = createMcpLog({
    info() { throw new Error("log unavailable"); },
  });
  log.read(fixture("server"));
  assert.doesNotThrow(() => log.read(fixture("client")));
  assert.doesNotThrow(() => log.finish());
});
