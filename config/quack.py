"""Stateful DuckDB 1.5 Quack sessions for Groundhog's DB-API callers."""

from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path
import math
import re
import ssl
from uuid import UUID

import duckdb


def _argument(value):
    """Render one EXECUTE argument. DuckDB quotes strings and typed constants."""
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_argument(item) for item in value) + "]"
    if isinstance(value, float):
        # A decimal literal otherwise loses the DOUBLE type, including in vectors.
        return f"{duckdb.ConstantExpression(str(float(value)))}::DOUBLE"
    if isinstance(value, str) and "\0" in value:
        return f"decode(from_hex('{value.encode().hex()}'))"
    if value is not None and not isinstance(value, (str, bytes, int, date, time, timedelta, Decimal, UUID)):
        raise TypeError(f"Unsupported Quack parameter type: {type(value).__name__}")
    return str(duckdb.ConstantExpression(value))


class QuackConnection:
    """Run every statement on one remote session, including transaction control."""

    def __init__(self, uri, token, *, disable_ssl, read_only, timeout, ca_file=None):
        if not uri or not token:
            raise RuntimeError("Quack requires GROUNDHOG_DB_QUACK_URI and GROUNDHOG_DB_QUACK_TOKEN.")
        endpoint = re.fullmatch(r"quack:(?://)?([\w.-]+|\[[0-9a-fA-F:]+\])(?::(\d+))?", uri)
        if not endpoint or not 0 < int(endpoint[2] or 9494) <= 65535:
            raise ValueError("Invalid GROUNDHOG_DB_QUACK_URI. Use quack:host:port.")
        if disable_ssl and endpoint[1] not in ("localhost", "127.0.0.1", "[::1]"):
            raise ValueError("Unencrypted Quack connections require a loopback endpoint.")
        if not disable_ssl and ca_file is not None and not Path(ca_file).is_file():
            raise ValueError("GROUNDHOG_DB_QUACK_CA_FILE must name an existing CA certificate file.")
        self._read_only = read_only
        self._prepared = None
        self._client = client = duckdb.connect(":memory:")
        try:
            client.execute("LOAD httpfs")
            client.execute("LOAD quack")
            client.execute("SET http_timeout = ?", [max(1, math.ceil(timeout))])
            client.execute("SET http_retries = 0")  # A lost reply may follow a committed write.
            client.execute("SET httpfs_connection_caching = true")
            if not disable_ssl:
                client.execute("SET enable_server_cert_verification = true")
                client.execute("SET enable_curl_server_cert_verification = true")
                ca_file = str(ca_file) if ca_file is not None else ssl.get_default_verify_paths().cafile
                if ca_file:
                    client.execute("SET ca_cert_file = ?", [ca_file])
            client.execute("CREATE SECRET gh_auth (TYPE quack, TOKEN ?, SCOPE ?)", [token, uri])
            # 1.5 binds defaults such as CURRENT_TIMESTAMP against the alias
            # before publishing it. Reserve that name until ATTACH replaces it.
            client.execute("ATTACH ':memory:' AS gh_remote")
            client.execute(
                f"ATTACH OR REPLACE '{uri}' AS gh_remote (TYPE quack, DISABLE_SSL {disable_ssl})"
            )
            zone = client.execute("SELECT current_setting('TimeZone')").fetchone()[0]
            self._send(f"SET TimeZone = {duckdb.ConstantExpression(zone)}")
            if read_only:
                self._send("BEGIN TRANSACTION READ ONLY")
        except BaseException:
            client.close()
            raise

    def _send(self, sql):
        self._client.execute("FROM quack_query_by_name('gh_remote', ?)", [sql])

    def execute(self, query, parameters=None):
        statements = self._client.extract_statements(query)
        if len(statements) != 1:
            raise ValueError("Quack requires a single SQL statement.")
        statement = statements[0]
        if self._read_only and statement.type not in (duckdb.StatementType.SELECT, duckdb.StatementType.EXPLAIN):
            raise duckdb.PermissionException("This Quack connection is read-only.")
        if not parameters:
            self._prepared = None
            self._send(query)
            return self

        # Quack accepts SQL text only. Let the server bind markers in the
        # original SQL, keeping all data in the separate EXECUTE argument list.
        if isinstance(parameters, dict):
            if set(parameters) != statement.named_parameters:
                raise ValueError("Quack parameter names do not match the query.")
            args = []
            for key, value in parameters.items():
                quoted = key.replace('"', '""')
                args.append(f'"{quoted}" := {_argument(value)}')
        else:
            args = [_argument(value) for value in parameters]
        if query != self._prepared:
            self._prepared = None
            self._send("PREPARE gh_query AS " + query)
            self._prepared = query
        self._send(f"EXECUTE gh_query({', '.join(args)})")
        return self

    def executemany(self, query, parameters):
        rows = iter(parameters)
        first = next(rows, None)
        if first is None:
            raise duckdb.InvalidInputException("executemany requires at least one parameter set.")
        self.execute(query, first)
        for row in rows:
            self.execute(query, row)
        return self

    def __getattr__(self, name):
        # Do not let cursor(), sql(), etc. silently run in the local database.
        if name in {"description", "fetchone", "fetchmany", "fetchall", "df", "fetchdf", "rowcount"}:
            return getattr(self._client, name)
        raise AttributeError(name)

    def close(self):
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
