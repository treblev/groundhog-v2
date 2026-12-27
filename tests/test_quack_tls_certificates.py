import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from deploy.aws.duckdb.quack_tls_certificates import ensure_certificate


@unittest.skipUnless(shutil.which("openssl"), "openssl is required for real certificate checks")
class QuackCertificateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "tls"

    def check(self, *args):
        return subprocess.run(["openssl", *map(str, args)], capture_output=True)

    def test_initial_chain_and_repeat_are_valid_and_idempotent(self):
        self.assertTrue(ensure_certificate(self.directory, "localhost", "127.0.0.1"))
        ca = self.directory / "ca.crt"
        bundle = self.directory / "server.pem"
        self.assertEqual(self.check("verify", "-CAfile", ca, "-verify_hostname", "localhost", bundle).returncode, 0)
        self.assertEqual(self.check("verify", "-CAfile", ca, "-verify_ip", "127.0.0.1", bundle).returncode, 0)
        before = {name: (self.directory / name).read_bytes() for name in ("ca.crt", "ca.key", "server.pem")}
        self.assertFalse(ensure_certificate(self.directory, "localhost", "127.0.0.1"))
        self.assertEqual(before, {name: (self.directory / name).read_bytes() for name in before})
        self.assertEqual(stat.S_IMODE((self.directory / "ca.key").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(bundle.stat().st_mode), 0o600)

    def test_renewal_replaces_bundle_without_changing_client_trust(self):
        ensure_certificate(self.directory, "localhost")
        ca = (self.directory / "ca.crt").read_bytes()
        before = (self.directory / "server.pem").read_bytes()
        self.assertTrue(ensure_certificate(self.directory, "localhost", renew_before=398 * 86400))
        self.assertEqual(ca, (self.directory / "ca.crt").read_bytes())
        self.assertNotEqual(before, (self.directory / "server.pem").read_bytes())
        self.assertEqual(self.check("verify", "-CAfile", self.directory / "ca.crt", self.directory / "server.pem").returncode, 0)

    def test_hostname_change_renews_the_leaf(self):
        ensure_certificate(self.directory, "before.example")
        ca = (self.directory / "ca.crt").read_bytes()
        self.assertTrue(ensure_certificate(self.directory, "after.example"))
        self.assertEqual(ca, (self.directory / "ca.crt").read_bytes())
        result = self.check("verify", "-CAfile", self.directory / "ca.crt", "-verify_hostname", "after.example", self.directory / "server.pem")
        self.assertEqual(result.returncode, 0)

    def test_incomplete_ca_fails_instead_of_replacing_trust(self):
        self.directory.mkdir()
        (self.directory / "ca.key").write_bytes(b"existing-key-placeholder")
        with self.assertRaisesRegex(RuntimeError, "Incomplete CA"):
            ensure_certificate(self.directory, "localhost")
        self.assertEqual((self.directory / "ca.key").read_bytes(), b"existing-key-placeholder")

    def test_invalid_subject_is_rejected_before_writing(self):
        with self.assertRaisesRegex(ValueError, "DNS"):
            ensure_certificate(self.directory, "bad.example; command")
        self.assertFalse(self.directory.exists())


if __name__ == "__main__":
    unittest.main()
