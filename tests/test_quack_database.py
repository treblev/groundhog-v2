import http.client
import secrets
import shutil
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb

from config import database
from config.quack import QuackConnection
from scripts import verify_quack


class QuackDatabaseTests(unittest.TestCase):
    def test_no_plaintext_token_on_public_network(self):
        with self.assertRaisesRegex(ValueError, "loopback"):
            QuackConnection("quack:example.org:9494", "sample", disable_ssl=True,
                            read_only=False, timeout=5)

    def test_missing_private_ca_is_rejected_before_connecting(self):
        with self.assertRaisesRegex(ValueError, "CA_FILE"):
            QuackConnection("quack:example.org:9494", "sample", disable_ssl=False,
                            read_only=True, timeout=5, ca_file="/missing/quack-ca.pem")

    def test_quack_rejects_local_file_as_uri(self):
        with self.assertRaisesRegex(ValueError, "URI"):
            QuackConnection("file.duckdb", "sample", disable_ssl=False,
                            read_only=False, timeout=5)

    def test_remote_mode_does_not_redirect_memory_or_other_local_paths(self):
        fake = unittest.mock.Mock()
        db_path = Path("/tmp/groundhog-quack-test.duckdb")
        with (
            patch.object(database, "DB_BACKEND", "quack"),
            patch.object(database, "DB_PATH", db_path),
            patch.object(database, "DB_QUACK_URI", "quack:127.0.0.1:9494"),
            patch.object(database, "DB_QUACK_TOKEN", "test-token"),
            patch.object(database.duckdb, "connect", return_value=fake) as connect_mock,
        ):
            database.connect(":memory:").close()
            database.connect(db_path.with_name("other.duckdb")).close()

        self.assertEqual(connect_mock.call_count, 2)
        self.assertEqual(connect_mock.call_args_list[0].args, (":memory:",))
        self.assertEqual(connect_mock.call_args_list[1].args, (str(db_path.with_name("other.duckdb").resolve()),))

    def test_remote_mode_requires_uri_and_token(self):
        with (
            patch.object(database, "DB_BACKEND", "quack"),
            patch.object(database, "DB_PATH", Path("/tmp/groundhog-quack-test.duckdb")),
            patch.object(database, "DB_QUACK_URI", ""),
            patch.object(database, "DB_QUACK_TOKEN", ""),
            patch.object(database.duckdb, "connect") as connect_mock,
        ):
            with self.assertRaisesRegex(RuntimeError, "GROUNDHOG_DB_QUACK_URI"):
                database.connect(Path("/tmp/groundhog-quack-test.duckdb"))
        connect_mock.assert_not_called()

    def test_unknown_backend_fails_instead_of_silently_using_local_database(self):
        with (
            patch.object(database, "DB_BACKEND", "quak"),
            patch.object(database, "DB_PATH", Path("/tmp/groundhog-quack-test.duckdb")),
            patch.object(database.duckdb, "connect") as connect_mock,
        ):
            with self.assertRaisesRegex(RuntimeError, "GROUNDHOG_DB_BACKEND"):
                database.connect(Path("/tmp/groundhog-quack-test.duckdb"))
        connect_mock.assert_not_called()


class LiveExtensionTests(unittest.TestCase):
    """Offline integration with a disposable server and the signed Quack client."""

    def setUp(self):
        self.server = duckdb.connect(":memory:")
        self.addCleanup(self.server.close)
        extensions = dict(self.server.execute(
            "SELECT extension_name, extension_version FROM duckdb_extensions() "
            "WHERE installed AND extension_name IN ('quack', 'httpfs')"
        ).fetchall())
        if "httpfs" not in extensions or extensions.get("quack") != "e48975a":
            self.skipTest("Install the pinned Quack client to run the session checks")
        self.server.execute("LOAD quack")
        self.server.execute("CREATE TABLE parent(id INT PRIMARY KEY, created TIMESTAMP DEFAULT now())")
        self.server.execute("CREATE TABLE child(parent_id INT REFERENCES parent(id))")
        self.server.execute("CREATE TABLE stock_watchlist (ticker VARCHAR)")
        self.server.execute("INSERT INTO stock_watchlist VALUES ('TEST')")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            uri = f"quack:127.0.0.1:{sock.getsockname()[1]}"
        self.uri = uri
        token = secrets.token_hex(24)
        self.server.execute("CALL quack_serve(?, token => ?)", [uri, token])
        self.addCleanup(self.server.execute, "CALL quack_stop(?)", [uri])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "should-not-exist.duckdb"
        self.enterContext(patch.multiple(
            database, DB_BACKEND="quack", DB_PATH=self.path, DB_QUACK_URI=uri,
            DB_QUACK_TOKEN=token, DB_QUACK_DISABLE_SSL=True,
        ))

    def test_real_probe_with_defaults_and_foreign_keys(self):
        with patch.multiple(verify_quack, DB_BACKEND="quack", DB_PATH=self.path):
            verify_quack.verify_quack()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.server.execute("SHOW TABLES").fetchall(),
                         [("child",), ("parent",), ("stock_watchlist",)])

    def test_binding_rollback_on_close_and_read_only(self):
        marker = "don't replace '?' or ?; DROP TABLE parent; --"
        with database.connect(self.path) as con:
            con.execute("INSERT INTO stock_watchlist VALUES (?)", [marker])
            self.assertEqual(con.execute(
                "SELECT ticker, '?' FROM stock_watchlist WHERE ticker = ?", [marker]
            ).fetchone(), (marker, "?"))
            con.execute("BEGIN")
            con.execute("DELETE FROM stock_watchlist")
        with database.connect(self.path, read_only=True) as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM stock_watchlist").fetchone(), (2,))
            with self.assertRaises(duckdb.PermissionException):
                reader.execute("DELETE FROM stock_watchlist")
            with self.assertRaises(duckdb.PermissionException):
                reader.execute("COMMIT")
            with self.assertRaises(ValueError):
                reader.execute("SELECT 1; DELETE FROM stock_watchlist")

    def test_bad_token_never_opens_local_file_or_leaks_secret(self):
        invalid = secrets.token_hex(24)
        with patch.object(database, "DB_QUACK_TOKEN", invalid):
            with self.assertRaises(duckdb.Error) as raised:
                database.connect(self.path)
        self.assertNotIn(invalid, str(raised.exception))
        self.assertFalse(self.path.exists())

    def tls_endpoint(self):
        """Wrap only the disposable test server, using a private one-day certificate."""
        if not shutil.which("openssl"):
            self.skipTest("openssl is required for real TLS handshake checks")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        certificate = Path(directory.name) / "localhost.pem"
        key = Path(directory.name) / "localhost.key"
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(certificate), "-days", "1",
            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        upstream_port = int(self.uri.rsplit(":", 1)[1])

        class Proxy(BaseHTTPRequestHandler):
            def forward(self):
                size = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(size) if size else None
                upstream = http.client.HTTPConnection("127.0.0.1", upstream_port, timeout=10)
                try:
                    upstream.request(self.command, self.path, body=body,
                                     headers=dict(self.headers))
                    response = upstream.getresponse()
                    payload = response.read()
                    self.send_response(response.status)
                    for name, value in response.getheaders():
                        if name.lower() not in {"content-length", "transfer-encoding", "connection"}:
                            self.send_header(name, value)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                finally:
                    upstream.close()

            do_GET = do_POST = do_PUT = do_DELETE = forward

            def log_message(self, *args):
                pass

        proxy = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(certificate), str(key))
        proxy.socket = context.wrap_socket(proxy.socket, server_side=True)
        self.addCleanup(proxy.server_close)
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(proxy.shutdown)
        return proxy.server_address[1], certificate

    def test_trusted_tls_runs_the_real_connector_probe(self):
        port, certificate = self.tls_endpoint()
        with (
            patch.multiple(database, DB_QUACK_CA_FILE=certificate),
            patch.multiple(database, DB_QUACK_URI=f"quack:localhost:{port}",
                           DB_QUACK_DISABLE_SSL=False),
            patch.multiple(verify_quack, DB_BACKEND="quack", DB_PATH=self.path),
        ):
            verify_quack.verify_quack()
        self.assertFalse(self.path.exists())

    def test_trusted_tls_batches_sample_types_and_duplicate_keys(self):
        from ingestion.garmin import _upsert_samples

        port, certificate = self.tls_endpoint()
        at = datetime(2025, 1, 6, 12, 0)
        rows = [
            ["synthetic", at, "heart_rate", 100.0, "bpm"],
            ["synthetic", at, "heart_rate", 110.0, "bpm"],
            ["synthetic", at, "cadence", None, None],
        ]
        with (
            patch.multiple(database, DB_QUACK_CA_FILE=certificate),
            patch.multiple(database, DB_QUACK_URI=f"quack:localhost:{port}",
                           DB_QUACK_DISABLE_SSL=False),
        ):
            with database.connect(self.path) as con:
                con.execute("""CREATE TABLE garmin_activity_samples (
                    activity_id VARCHAR, sample_timestamp TIMESTAMP, metric_name VARCHAR,
                    value DOUBLE, units VARCHAR,
                    PRIMARY KEY (activity_id, sample_timestamp, metric_name))""")
                _upsert_samples(con, rows)
                _upsert_samples(con, [["synthetic", at, "heart_rate", 120.0, "bpm"]])
            with database.connect(self.path, read_only=True) as con:
                self.assertEqual(con.execute(
                    "SELECT metric_name, value, units FROM garmin_activity_samples ORDER BY metric_name"
                ).fetchall(), [("cadence", None, None), ("heart_rate", 120.0, "bpm")])
        self.assertFalse(self.path.exists())

    def test_tls_rejects_an_untrusted_certificate_without_local_fallback(self):
        port, _ = self.tls_endpoint()
        with patch.multiple(database, DB_QUACK_URI=f"quack:localhost:{port}",
                            DB_QUACK_DISABLE_SSL=False):
            with self.assertRaises(duckdb.Error):
                database.connect(self.path)
        self.assertFalse(self.path.exists())

    def test_tls_rejects_a_hostname_mismatch_without_local_fallback(self):
        port, certificate = self.tls_endpoint()
        with (
            patch.multiple(database, DB_QUACK_CA_FILE=certificate),
            patch.multiple(database, DB_QUACK_URI=f"quack:127.0.0.1:{port}",
                           DB_QUACK_DISABLE_SSL=False),
        ):
            with self.assertRaises(duckdb.Error):
                database.connect(self.path)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
