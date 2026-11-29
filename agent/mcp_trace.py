"""Record allowlisted MCP stdio span metadata in Groundhog's local trace directory."""

import asyncio
import json
import os
import re
import runpy
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp import ClientSession
from mcp.shared.exceptions import MCPError
from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT, CallToolResult
from opentelemetry import trace
from opentelemetry.context import Context

from agent.trace_jsonl import TRACE_SCHEMA_VERSION, append_trace_record


_CHILD_CONTEXT = "GROUNDHOG_MCP_TRACE_CONTEXT"
_SPAN_LINE_PREFIX = "GROUNDHOG_MCP_SPAN "
_METHODS = {"initialize", "server/discover", "ping", "tools/list", "tools/call"}
_RPC_CODE = re.compile(r"-?[0-9]{1,10}\Z")
_VERSION = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_ID = re.compile(r"[0-9a-f]{32}\Z")
_PROVIDER_LOCK = Lock()
_provider = None


@dataclass(frozen=True)
class _TraceScope:
    request_id: str
    trace_id: int
    directory: Path
    report_spans: bool = False


_scope: ContextVar[_TraceScope | None] = ContextVar("groundhog_mcp_trace_scope", default=None)
_client_spans: ContextVar[list[dict] | None] = ContextVar("groundhog_mcp_client_spans", default=None)


def _write_record(scope: _TraceScope, record: dict) -> None:
    try:
        append_trace_record(scope.directory, record)
    except OSError:
        # Local tracing is best effort. A failed sink must not change the RPC outcome.
        pass
    if scope.report_spans and record["method"] == "tools/call":
        line = _SPAN_LINE_PREFIX + json.dumps(record, separators=(",", ":")) + "\n"
        try:
            # The client and its stdio subprocesses share this pipe. Each span fits in one write.
            os.write(sys.stderr.fileno(), line.encode("ascii"))
        except (AttributeError, OSError, ValueError):
            pass


def _span_record(span, scope: _TraceScope) -> dict | None:
    if (span.instrumentation_scope is None or span.instrumentation_scope.name != "mcp-python-sdk"
            or span.context is None or span.context.trace_id != scope.trace_id
            or span.kind not in (trace.SpanKind.CLIENT, trace.SpanKind.SERVER)):
        return None
    attributes = span.attributes or {}
    method = attributes.get("mcp.method.name")
    if method not in _METHODS:
        return None

    code = attributes.get("rpc.response.status_code")
    version = attributes.get("mcp.protocol.version")
    started_at = datetime.fromtimestamp(span.start_time / 1_000_000_000, timezone.utc)
    record = {
        "schema_version": TRACE_SCHEMA_VERSION,
        "type": "mcp_span",
        "request_id": scope.request_id,
        "trace_id": f"{span.context.trace_id:032x}",
        "span_id": f"{span.context.span_id:016x}",
        "parent_span_id": f"{span.parent.span_id:016x}" if span.parent is not None else None,
        "side": span.kind.name.lower(),
        "transport": "stdio",
        "method": method,
        "started_at": started_at.isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "duration_ms": round((span.end_time - span.start_time) / 1_000_000, 3),
        "outcome": "ok",
    }
    if isinstance(version, str) and _VERSION.fullmatch(version):
        record["protocol_version"] = version
    if isinstance(code, str) and _RPC_CODE.fullmatch(code):
        record["rpc_code"] = int(code)
        record["outcome"] = "rpc_error"
    elif span.status.status_code is trace.StatusCode.ERROR:
        record["outcome"] = "handler_error" if span.kind is trace.SpanKind.SERVER else "client_error"
    return record


class _LocalExporter:
    def export(self, spans):
        from opentelemetry.sdk.trace.export import SpanExportResult

        scope = _scope.get()
        if scope is not None:
            for span in spans:
                record = _span_record(span, scope)
                if record is None:
                    continue
                buffered = _client_spans.get() if span.kind is trace.SpanKind.CLIENT else None
                if buffered is None:
                    _write_record(scope, record)
                else:
                    buffered.append(record)
        return SpanExportResult.SUCCESS

    def shutdown(self):
        pass


def _local_provider():
    global _provider
    with _PROVIDER_LOCK:
        if _provider is None and isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider):
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import SimpleSpanProcessor
            from opentelemetry.sdk.trace.sampling import ALWAYS_ON

            provider = TracerProvider(resource=Resource({}), sampler=ALWAYS_ON, shutdown_on_exit=False)
            provider.add_span_processor(SimpleSpanProcessor(_LocalExporter()))
            trace.set_tracer_provider(provider)
            if trace.get_tracer_provider() is provider:
                _provider = provider
        return _provider


@contextmanager
def local_mcp_trace(request_id: str, trace_dir: Path, *, report_spans: bool = False):
    provider = None
    setting = os.environ.get("GROUNDHOG_MCP_TRACE_ENABLED", "1").strip().lower()
    if (setting not in {"", "0", "false", "no", "off"}
            and isinstance(request_id, str) and _ID.fullmatch(request_id) and isinstance(trace_dir, Path)):
        try:
            provider = _local_provider()
        except Exception:
            # Existing deployments can keep answering until the optional SDK or sink is available.
            pass
    if provider is None:
        yield
        return

    from agent.request_trace import cleanup_trace_logs

    directory = trace_dir.absolute() / "mcp"
    try:
        cleanup_trace_logs(directory)
    except OSError:
        pass
    with provider.get_tracer("groundhog").start_as_current_span(
        "Groundhog /ask", context=Context(), record_exception=False, set_status_on_exception=False,
    ) as root:
        token = _scope.set(_TraceScope(request_id, root.get_span_context().trace_id, directory, report_spans))
        try:
            yield
        finally:
            _scope.reset(token)


def traced_stdio_args(args: list[str], env: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    scope = _scope.get()
    if scope is None:
        return args, env
    child_env = {
        **env,
        _CHILD_CONTEXT: json.dumps([scope.request_id, f"{scope.trace_id:032x}", str(scope.directory), scope.report_spans]),
    }
    return [str(Path(__file__).resolve()), *args], child_env


class TracedClientSession(ClientSession):
    """Classify outcomes the SDK cannot see from the wire span alone, including EOF."""

    async def send_request(self, request, result_type, *args, **kwargs):
        scope = _scope.get()
        if scope is None:
            return await super().send_request(request, result_type, *args, **kwargs)

        records = []
        token = _client_spans.set(records)
        outcome = None
        try:
            result = await super().send_request(request, result_type, *args, **kwargs)
            if isinstance(result, CallToolResult) and result.is_error:
                outcome = "handler_error"
            return result
        except MCPError as error:
            outcome = {
                CONNECTION_CLOSED: "transport_error",
                REQUEST_TIMEOUT: "timeout",
            }.get(error.error.code, "rpc_error")
            raise
        except TimeoutError:
            outcome = "timeout"
            raise
        except OSError:
            outcome = "transport_error"
            raise
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            _client_spans.reset(token)
            for record in records:
                if outcome is not None and "rpc_code" not in record:
                    record["outcome"] = outcome
                _write_record(scope, record)


def _run_stdio() -> None:
    """Instrument a local child before running its existing script or module."""
    try:
        request_id, trace_id, directory, report_spans = json.loads(os.environ.pop(_CHILD_CONTEXT, "[]"))
        if _ID.fullmatch(request_id) and _ID.fullmatch(trace_id) and Path(directory).is_absolute():
            if _local_provider() is not None:
                _scope.set(_TraceScope(request_id, int(trace_id, 16), Path(directory), report_spans is True))
    except Exception:
        # Missing or invalid tracing configuration must not stop the MCP server.
        pass
    args = sys.argv[1:]
    if args[0] == "-m":
        sys.argv = args[1:]
        runpy.run_module(args[1], run_name="__main__", alter_sys=True)
    else:
        sys.argv = args
        runpy.run_path(args[0], run_name="__main__")


if __name__ == "__main__":
    _run_stdio()
