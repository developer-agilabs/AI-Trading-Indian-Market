from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.config import APP_AUTH_PASS, APP_AUTH_USER, APP_ENCRYPTION_KEY, APP_SESSION_SECRET, DATA_DIR

logger = logging.getLogger(__name__)

ENC_PREFIX = "enc:v1:"
SESSION_COOKIE_NAME = "compounder_session"
SESSION_TTL_SEC = 60 * 60 * 24 * 14  # 14 days
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_UPLOAD_EXTS = {".csv", ".xlsx", ".xls", ".xlsm"}

# ---------- Secret Encryption at Rest (Fernet) ----------
_fernet_lock = threading.Lock()
_fernet_instance: Fernet | None = None


def _get_fernet() -> Fernet:
    global _fernet_instance
    with _fernet_lock:
        if _fernet_instance is not None:
            return _fernet_instance
        raw_key = (APP_ENCRYPTION_KEY or "").strip()
        if raw_key:
            try:
                _fernet_instance = Fernet(raw_key.encode("utf-8"))
                return _fernet_instance
            except Exception:
                # Derive valid Fernet key deterministically from arbitrary passphrase
                digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
                _fernet_instance = Fernet(base64.urlsafe_b64encode(digest))
                return _fernet_instance

        key_file = DATA_DIR / ".fernet.key"
        if key_file.exists():
            k = key_file.read_bytes().strip()
            _fernet_instance = Fernet(k)
        else:
            k = Fernet.generate_key()
            key_file.write_bytes(k)
            try:
                os.chmod(key_file, 0o600)
            except Exception:
                pass
            _fernet_instance = Fernet(k)
        return _fernet_instance


def encrypt_secret(value: str | None) -> str:
    s = (value or "").strip()
    if not s:
        return ""
    if s.startswith(ENC_PREFIX):
        return s
    token = _get_fernet().encrypt(s.encode("utf-8")).decode("utf-8")
    return f"{ENC_PREFIX}{token}"


def decrypt_secret(value: str | None) -> str:
    s = (value or "").strip()
    if not s:
        return ""
    if not s.startswith(ENC_PREFIX):
        return s  # legacy plaintext; will be encrypted on next save
    raw_token = s[len(ENC_PREFIX):].encode("utf-8")
    try:
        return _get_fernet().decrypt(raw_token).decode("utf-8")
    except InvalidToken:
        logger.warning("Failed to decrypt stored secret — encryption key may have changed.")
        return ""


def mask_secret(value: str | None) -> str:
    v = value or ""
    if not v:
        return ""
    return f"••••{v[-4:]}" if len(v) >= 6 else "••••"


# ---------- Optional Authentication & Rate Limiting ----------
_session_secret_cache: str | None = None
_login_attempts: dict[str, list[float]] = {}
_login_lock = threading.Lock()
_RATE_WINDOW_SEC = 300.0
_RATE_MAX_ATTEMPTS = 8


def is_auth_enabled() -> bool:
    return bool((APP_AUTH_PASS or "").strip())


def _get_session_secret() -> bytes:
    global _session_secret_cache
    if _session_secret_cache:
        return _session_secret_cache.encode("utf-8")
    if (APP_SESSION_SECRET or "").strip():
        _session_secret_cache = APP_SESSION_SECRET.strip()
    else:
        secret_file = DATA_DIR / ".session.key"
        if secret_file.exists():
            _session_secret_cache = secret_file.read_text(encoding="utf-8").strip()
        else:
            _session_secret_cache = secrets.token_hex(32)
            secret_file.write_text(_session_secret_cache, encoding="utf-8")
            try:
                os.chmod(secret_file, 0o600)
            except Exception:
                pass
    return _session_secret_cache.encode("utf-8")


def verify_credentials(username: str, password: str) -> bool:
    expected_user = (APP_AUTH_USER or "admin").strip()
    expected_pass = (APP_AUTH_PASS or "").strip()
    if not expected_pass:
        return True
    u_ok = hmac.compare_digest((username or "").strip(), expected_user)
    p_ok = hmac.compare_digest(password or "", expected_pass)
    return u_ok and p_ok


def check_login_rate_limit(client_ip: str) -> bool:
    """Return True if attempt allowed, False if rate-limited."""
    now = time.time()
    ip = client_ip or "unknown"
    with _login_lock:
        recent = [t for t in _login_attempts.get(ip, []) if (now - t) < _RATE_WINDOW_SEC]
        if len(recent) >= _RATE_MAX_ATTEMPTS:
            _login_attempts[ip] = recent
            return False
        recent.append(now)
        _login_attempts[ip] = recent
        return True


def reset_login_rate_limit(client_ip: str) -> None:
    with _login_lock:
        _login_attempts.pop(client_ip or "unknown", None)


def create_session_token(username: str) -> str:
    exp = int(time.time()) + SESSION_TTL_SEC
    nonce = secrets.token_hex(8)
    payload = f"{username}|{exp}|{nonce}".encode("utf-8")
    b64 = base64.urlsafe_b64encode(payload).decode("utf-8").rstrip("=")
    sig = hmac.new(_get_session_secret(), b64.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected_sig = hmac.new(_get_session_secret(), b64.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8")
        username, exp_str, _ = decoded.split("|", 2)
        if int(exp_str) < int(time.time()):
            return None
        return username
    except Exception:
        return None


# ---------- Safe File Upload Sanitization ----------
def sanitize_upload_filename(raw_name: str | None) -> tuple[str, str]:
    """
    Validate extension and return (display_name, safe_disk_name) immune to path traversal.
    Raises ValueError on disallowed extension.
    """
    base = Path((raw_name or "upload.csv").replace("\\", "/")).name
    ext = Path(base).suffix.lower()
    if ext not in ALLOWED_UPLOAD_EXTS:
        raise ValueError(f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_UPLOAD_EXTS))}.")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(base).stem).strip("._-")[:60] or "screener"
    safe_disk = f"{uuid.uuid4().hex[:12]}_{stem}{ext}"
    return base, safe_disk
