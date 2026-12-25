"""Create a local demo password and a TLS certificate for localhost."""

import argparse
import getpass
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1] / ".local-auth"


def write_private(path: Path, value: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as output:
        output.write(value)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", action="store_true", help="Choose the demo password interactively")
    args = parser.parse_args()
    ROOT.mkdir(mode=0o700, exist_ok=True)
    certs = ROOT / "tls"
    certs.mkdir(mode=0o700, exist_ok=True)

    config = ROOT / "api.env"
    password_file = ROOT / "password"
    if not config.exists():
        if args.prompt:
            password = getpass.getpass("Demo password (at least 12 characters): ")
            if not 12 <= len(password) <= 256 or password != getpass.getpass("Repeat password: "):
                parser.error("Password must be 12–256 characters and both entries must match")
        elif password_file.exists():
            password = password_file.read_text().rstrip("\n")
        else:
            password = secrets.token_urlsafe(24)
            write_private(password_file, password + "\n")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, dklen=32,
                                maxmem=256 * 1024**2)
        write_private(config, f"CLIENT_PASSWORD_HASH={salt.hex()}:{digest.hex()}\n")

    cert, key = certs / "localhost.crt", certs / "localhost.key"
    if cert.exists() != key.exists():
        parser.error("The TLS directory contains only one of localhost.crt and localhost.key")
    if not cert.exists():
        openssl = shutil.which("openssl")
        if not openssl and os.name == "nt":
            git_root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git"
            for bundled in (git_root / "mingw64/bin/openssl.exe", git_root / "usr/bin/openssl.exe"):
                if bundled.is_file():
                    openssl = str(bundled)
                    break
        if not openssl:
            parser.error("OpenSSL не найден. Установите OpenSSL или Git for Windows.")
        with tempfile.TemporaryDirectory(dir=certs) as temp:
            pending = Path(temp)
            subprocess.run([
                openssl, "req", "-x509", "-newkey", "rsa:3072", "-sha256", "-nodes", "-days", "365",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                "-addext", "basicConstraints=critical,CA:FALSE",
                "-addext", "extendedKeyUsage=serverAuth",
                "-keyout", str(pending / key.name), "-out", str(pending / cert.name),
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            (pending / key.name).chmod(0o600)
            (pending / key.name).rename(key)
            (pending / cert.name).rename(cert)
    print("Demo client: CLI-237683")
    if password_file.exists():
        print(f"Demo password file: {password_file}")
    print(f"TLS certificate: {cert}")


if __name__ == "__main__":
    main()
