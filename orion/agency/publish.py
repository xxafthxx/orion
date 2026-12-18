"""Put a redesign preview on the owner's own website, so an email can carry a link instead of an attachment.

Plain FTP over TLS (what shared cPanel hosting offers), standard library only. The password is never sent in the
clear: the connection is encrypted before login and the server's certificate is verified. Each preview gets a
folder name nobody can guess, the page itself says noindex, and the previews folder gets an empty index page so
the server cannot list what is in it. Removal only ever deletes a folder this module created.
"""
from __future__ import annotations

import ftplib
import re
import secrets
import ssl
from pathlib import Path

from .. import config, control

BLANK = b'<!doctype html><meta name="robots" content="noindex"><title></title>'


class _FTPS(ftplib.FTP_TLS):
    """FTP over TLS that (a) checks the certificate against the name it was issued for, which on shared hosting is
    the provider's server name and not the customer's domain, and (b) reuses the TLS session for file transfers,
    which many servers insist on."""
    tls_name = ""

    def auth(self):
        self.host, real = self.tls_name or self.host, self.host
        try:
            return super().auth()
        finally:
            self.host = real

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.tls_name or self.host, session=self.sock.session)
        return conn, size


def settings() -> dict:
    """Where previews go. Raises a plain explanation when something is not filled in yet."""
    p = dict(config.get("leads.preview", {}) or {})
    user, password = config.secret("PREVIEW_FTP_USER"), config.secret("PREVIEW_FTP_PASSWORD")
    missing = [what for what, have in (("leads.preview.host in config.yaml", p.get("host")),
                                       ("leads.preview.base_url in config.yaml", p.get("base_url")),
                                       ("PREVIEW_FTP_USER in the .env file", user),
                                       ("PREVIEW_FTP_PASSWORD in the .env file", password)) if not have]
    if missing:
        raise RuntimeError("Preview upload is not set up yet. Missing: " + "; ".join(missing) + ".")
    return {"host": p["host"], "port": int(p.get("port", 21)), "tls": p.get("tls", True) is not False,
            "tls_name": p.get("tls_name", ""), "remote_dir": str(p.get("remote_dir") or "").strip("/"),
            "base_url": str(p["base_url"]).rstrip("/"), "user": user, "password": password}


def new_slug(name: str) -> str:
    """'frank-w-dobby-co-3fa91c2e': readable for the business, impossible to guess for anyone else."""
    words = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "preview"
    return f"{words}-{secrets.token_hex(4)}"


def _safe(slug: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{8,60}", slug or ""):
        raise RuntimeError("That is not a preview folder ORION made.")
    return slug


def _connect(s: dict):
    control.check()
    if s["tls"]:
        ftp = _FTPS(timeout=40, context=ssl.create_default_context())
        ftp.tls_name = s["tls_name"]
    else:                                                  # only for a test server on this PC
        if s["host"] not in ("127.0.0.1", "localhost"):
            raise RuntimeError("Unencrypted FTP is refused for anything but this PC. Set leads.preview.tls to true.")
        ftp = ftplib.FTP(timeout=40)
    try:
        ftp.connect(s["host"], s["port"])
        ftp.login(s["user"], s["password"])                # FTP_TLS secures the connection before it logs in
        if s["tls"]:
            ftp.prot_p()
    except ssl.SSLCertVerificationError as e:
        ftp.close()
        raise RuntimeError(f"The server's certificate is not valid for {s['tls_name'] or s['host']} "
                           f"({e.verify_message}). Set leads.preview.tls_name to the server name your host gives "
                           "for FTP.") from e
    except ftplib.error_perm as e:
        ftp.close()
        raise RuntimeError(f"The hosting server refused the login: {str(e)[:120]}") from e
    return ftp


def _into(ftp, path: str) -> None:
    """Change into a folder below the current one, creating what is missing."""
    for part in [p for p in path.split("/") if p]:
        try:
            ftp.cwd(part)
        except ftplib.error_perm:
            ftp.mkd(part)
            ftp.cwd(part)


def upload(folder: Path, slug: str, s: dict, say=lambda text: None) -> int:
    """Copy a redesign folder to <remote_dir>/<slug>/ on the server. Returns the number of files sent."""
    _safe(slug)
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    if not (folder / "index.html").exists():
        raise RuntimeError("There is no redesign to upload.")
    ftp = _connect(s)
    try:
        _into(ftp, s["remote_dir"])
        root = ftp.pwd()
        if "index.html" not in _names(ftp):                # so nobody can list the previews by opening the folder
            _store(ftp, "index.html", BLANK)
        _into(ftp, slug)
        base = ftp.pwd()
        for i, f in enumerate(files, 1):
            control.check()
            rel = f.relative_to(folder).as_posix()
            ftp.cwd(base)
            _into(ftp, "/".join(rel.split("/")[:-1]))
            with f.open("rb") as fh:
                ftp.storbinary(f"STOR {f.name}", fh)
            if i % 8 == 0 or i == len(files):
                say(f"Uploaded {i} of {len(files)} files")
        ftp.cwd(root)
    finally:
        _bye(ftp)
    return len(files)


def remove(slug: str, s: dict) -> int:
    """Delete <remote_dir>/<slug>/ and everything in it. Returns the number of files deleted."""
    _safe(slug)
    ftp = _connect(s)
    try:
        _into(ftp, s["remote_dir"])
        if slug not in _names(ftp):
            return 0
        return _wipe(ftp, slug)
    finally:
        _bye(ftp)


def _names(ftp) -> list[str]:
    try:
        return [n.rsplit("/", 1)[-1] for n in ftp.nlst()]
    except ftplib.error_perm:                              # some servers answer "no files" as an error
        return []


def _store(ftp, name: str, data: bytes) -> None:
    import io
    ftp.storbinary(f"STOR {name}", io.BytesIO(data))


def _wipe(ftp, name: str) -> int:
    """Delete one folder below the current one, depth first."""
    count = 0
    ftp.cwd(name)
    for entry in _names(ftp):
        if entry in (".", ".."):
            continue
        try:
            ftp.delete(entry)
            count += 1
        except ftplib.error_perm:                          # a folder
            count += _wipe(ftp, entry)
    ftp.cwd("..")
    ftp.rmd(name)
    return count


def _bye(ftp) -> None:
    try:
        ftp.quit()
    except Exception:  # noqa: BLE001
        ftp.close()
