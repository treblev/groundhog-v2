import secrets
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


if __name__ == "__main__":
    unittest.main()
