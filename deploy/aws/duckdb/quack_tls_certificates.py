"""Create and renew the private CA's atomic TLS certificate/key bundle."""
import argparse
import fcntl
import grp
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def command(*args):
    return subprocess.run(["openssl", *map(str, args)], check=True, capture_output=True).stdout


def atomic(path, data, mode, group=None):
    handle, name = tempfile.mkstemp(dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        temporary.chmod(mode)
        if group is not None:
            os.chown(temporary, -1, group)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def ensure_certificate(directory, dns, ip=None, *, renew_before=30 * 86400, group=None):
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", dns):
        raise ValueError("Invalid certificate DNS name")
    if ip is not None:
        ip = str(ipaddress.ip_address(ip))
    gid = grp.getgrnam(group).gr_gid if group else None
    directory = Path(directory)
    directory.mkdir(mode=0o750, parents=True, exist_ok=True)
    if gid is not None:
        os.chown(directory, -1, gid)
    with (directory / "renew.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ca, ca_key, bundle = [directory / name for name in ("ca.crt", "ca.key", "server.pem")]
        if ca.exists() != ca_key.exists():
            raise RuntimeError("Incomplete CA; existing trust must be recovered, not overwritten")
        with tempfile.TemporaryDirectory(dir=directory) as work:
            work = Path(work)
            if not ca.exists():
                command("req", "-x509", "-newkey", "rsa:3072", "-sha256", "-nodes",
                        "-days", "3650", "-subj", "/CN=Groundhog Quack Private CA",
                        "-addext", "basicConstraints=critical,CA:true,pathlen:0",
                        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                        "-keyout", work / "ca.key", "-out", work / "ca.crt")
                atomic(ca_key, (work / "ca.key").read_bytes(), 0o600)
                atomic(ca, (work / "ca.crt").read_bytes(), 0o644, gid)
            command("x509", "-in", ca, "-noout", "-checkend", 397 * 86400)
            if bundle.exists():
                try:
                    command("x509", "-in", bundle, "-noout", "-checkend", renew_before)
                    command("verify", "-CAfile", ca, "-verify_hostname", dns, bundle)
                    if ip:
                        command("verify", "-CAfile", ca, "-verify_ip", ip, bundle)
                    command("verify", "-CAfile", ca, bundle)
                    return False
                except subprocess.CalledProcessError:
                    pass
            command("req", "-new", "-newkey", "rsa:3072", "-sha256", "-nodes",
                    "-subj", "/CN=" + dns, "-keyout", work / "server.key",
                    "-out", work / "server.csr")
            san = "DNS:" + dns + (",IP:" + ip if ip else "")
            (work / "extensions.cnf").write_text(
                "basicConstraints=critical,CA:false\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                "extendedKeyUsage=serverAuth\nsubjectAltName=" + san + "\n")
            command("x509", "-req", "-sha256", "-days", "397", "-in", work / "server.csr",
                    "-CA", ca, "-CAkey", ca_key, "-set_serial", "0x" + os.urandom(16).hex(),
                    "-extfile", work / "extensions.cnf", "-out", work / "server.crt")
            command("verify", "-CAfile", ca, work / "server.crt")
            atomic(bundle, (work / "server.crt").read_bytes() + (work / "server.key").read_bytes(),
                   0o640 if gid is not None else 0o600, gid)
            return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--dns", required=True)
    parser.add_argument("--ip")
    parser.add_argument("--group")
    parser.add_argument("--reload-service")
    args = parser.parse_args()
    changed = ensure_certificate(args.directory, args.dns, args.ip, group=args.group)
    if changed and args.reload_service:
        subprocess.run(["systemctl", "try-reload-or-restart", args.reload_service], check=True)
    print(json.dumps({"certificate_renewed": changed}))


if __name__ == "__main__":
    main()
