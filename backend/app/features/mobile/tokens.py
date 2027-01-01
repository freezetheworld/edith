"""Pairing codes and device tokens: how they are made, how they are hashed, and what is never written down.

A code is 20 characters from a 31-letter alphabet with no look-alikes (no 0/O, 1/I/L): about 99 bits, shown as
XXXXX-XXXXX-XXXXX-XXXXX so it can be read off a screen. It is single use, lives five minutes, a new one cancels any
earlier unused one, and five wrong guesses lock an address out for ten minutes, so it cannot be guessed online. A token is 32 bytes of urlsafe randomness. Neither is ever stored or logged: only `HMAC-SHA256(pepper,
"<kind>\\0<value>")` is, which is what `tokens.keyed_hash` computes.

The pepper lives in `settings.mobile_token_pepper` when set (for example in the server's env file), otherwise in
`backend/.mobile-pepper`, generated once on first use with mode 0600 and gitignored. Where that file cannot be written (a
container's read-only code folder, rebuilt on every deploy) pairing refuses with `PepperMissing` rather than keep a pepper
that the next deploy would lose. Rotating it invalidates every paired device and every outstanding code, which is
the point of a pepper.
"""

import hashlib
import hmac
import os
import secrets
from pathlib import Path

from app.foundation.config import settings

# No 0/O or 1/I/L: a code read off a phone screen or typed from a printout must not be ambiguous.
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 20
GROUP = 5  # shown in groups of five
CODE_TTL_S = 300  # five minutes
PEPPER_FILE = Path(__file__).resolve().parents[3] / ".mobile-pepper"  # backend/.mobile-pepper

_pepper: bytes | None = None


class PepperMissing(RuntimeError):
    """No pepper is configured and none can be kept here. Set SANCTUARY_MOBILE_TOKEN_PEPPER."""


def _load_pepper() -> bytes:
    """The configured pepper, or the file's, generating it on first use. Never logged, never returned by an API."""
    global _pepper
    if _pepper is not None:
        return _pepper
    configured = (settings.mobile_token_pepper or "").strip()
    if configured:
        _pepper = configured.encode()
        return _pepper
    try:
        _pepper = PEPPER_FILE.read_bytes().strip()
    except FileNotFoundError:
        _pepper = b""
    if not _pepper:
        fresh = secrets.token_bytes(32)
        # 0600 from the first byte: O_CREAT's mode is subject to the umask, so set it explicitly afterwards too.
        try:
            fd = os.open(PEPPER_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as error:
            _pepper = None
            raise PepperMissing(
                "No pairing key is configured and none can be saved here. Set SANCTUARY_MOBILE_TOKEN_PEPPER in the backend's environment."
            ) from error
        try:
            os.write(fd, fresh)
        finally:
            os.close(fd)
        os.chmod(PEPPER_FILE, 0o600)
        _pepper = fresh
    return _pepper


def keyed_hash(kind: str, value: str) -> str:
    """`HMAC-SHA256(pepper, "<kind>\\0<value>")`, hex. The kind prefix keeps a code hash from ever matching a token."""
    return hmac.new(_load_pepper(), f"{kind}\0{value}".encode(), hashlib.sha256).hexdigest()


def code_hash(code: str) -> str:
    return keyed_hash("pair", normalize_code(code))


def token_hash(token: str) -> str:
    return keyed_hash("token", token)


def new_pairing_code() -> str:
    """Twenty characters, no separator. Shown as XXXXX-XXXXX-XXXXX-XXXXX; hashing normalizes both forms."""
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def new_token() -> str:
    return secrets.token_urlsafe(32)


def normalize_code(raw: str) -> str:
    """Accept what a person types: lower case, spaces or dashes anywhere."""
    return "".join(ch for ch in str(raw).upper() if ch.isalnum())


def display_code(code: str) -> str:
    """XXXXX-XXXXX-XXXXX-XXXXX, the form the dashboard and the CLI show."""
    clean = normalize_code(code)
    if len(clean) != CODE_LENGTH:
        return clean
    return "-".join(clean[i : i + GROUP] for i in range(0, CODE_LENGTH, GROUP))


def constant_time_equal(left: str, right: str) -> bool:
    """Both are hex digests of equal length; compare_digest keeps the comparison from leaking a prefix."""
    return hmac.compare_digest(left.encode(), right.encode())


def reset_pepper_cache() -> None:
    """Tests change the pepper between cases; the process keeps the loaded one otherwise."""
    global _pepper
    _pepper = None
