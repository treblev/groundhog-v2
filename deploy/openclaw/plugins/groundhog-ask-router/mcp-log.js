const PREFIX = "GROUNDHOG_MCP_SPAN ";
const TRACE_ID = /^[a-f0-9]{32}$/;
const SPAN_ID = /^[a-f0-9]{16}$/;
const OUTCOMES = new Set(["ok", "handler_error", "rpc_error", "transport_error", "timeout", "cancelled", "client_error"]);

function readSpan(line) {
  if (!line.startsWith(PREFIX) || line.length > 1024) return null;
  let span;
  try {
    span = JSON.parse(line.slice(PREFIX.length));
  } catch {
    return null;
  }
  if (span?.type !== "mcp_span" || span.method !== "tools/call" || span.transport !== "stdio"
      || !["client", "server"].includes(span.side) || !OUTCOMES.has(span.outcome)
      || typeof span.request_id !== "string" || !TRACE_ID.test(span.request_id)
      || typeof span.trace_id !== "string" || !TRACE_ID.test(span.trace_id)
      || typeof span.span_id !== "string" || !SPAN_ID.test(span.span_id)
      || (span.side === "server" && (typeof span.parent_span_id !== "string" || !SPAN_ID.test(span.parent_span_id)))
      || !Number.isFinite(span.duration_ms) || span.duration_ms < 0) return null;
  return span;
}

export function createMcpLog(logger) {
  const clients = new Map();
  const servers = new Map();
  const logged = new Set();

  function write(key, client, server) {
    logged.add(key);
    clients.delete(key);
    servers.delete(key);
    const summary = {
      request_id: client.request_id,
      trace_id: client.trace_id,
      span_id: client.span_id,
      client_ms: client.duration_ms,
      server_ms: server?.duration_ms ?? null,
      outcome: client.outcome,
      server_outcome: server?.outcome ?? null,
    };
    const code = [client.rpc_code, server?.rpc_code].find(
      (value) => Number.isInteger(value) && value >= -2147483648 && value <= 2147483647,
    );
    if (code !== undefined) summary.rpc_code = code;
    try {
      const level = client.outcome === "ok" && (!server || server.outcome === "ok") ? "info" : "warn";
      logger[level](`groundhog-mcp ${JSON.stringify(summary)}`);
    } catch {
      // Logging must not interrupt progress updates or answer delivery.
    }
  }

  return {
    read(line) {
      const span = readSpan(line);
      if (!span) return;
      const id = span.side === "client" ? span.span_id : span.parent_span_id;
      const key = `${span.request_id}:${span.trace_id}:${id}`;
      if (logged.has(key)) return;
      (span.side === "client" ? clients : servers).set(key, span);
      if (clients.has(key) && servers.has(key)) write(key, clients.get(key), servers.get(key));
    },
    finish() {
      for (const [key, client] of clients) write(key, client);
      servers.clear();
    },
  };
}
