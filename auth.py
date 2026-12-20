"""
auth.py — VisionTrack Authentication, Password Security & Cryptographic Signing
- Per-installation secret key loaded from JWT_SECRET_KEY env (or auto-generated in database/.jwt_secret)
- Never falls back to a public hardcoded secret
- Constant-time PBKDF2-HMAC-SHA256 password verification
- Password complexity enforcement (>= 8 chars, letter + digit)
- Token version support for immediate revocation on password change
- Cryptographic HMAC-SHA256 signing & verification for PDF transcript QR codes
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
import jwt
from config import BASE_DIR, DATABASE_DIR, JWT_SECRET_FILE


def _load_dotenv_file():
    """Load simple KEY=VALUE lines from local .env if present (without overriding existing env)."""
    env_path = os.path.join(BASE_DIR, ".env")
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


_load_dotenv_file()


def _load_or_create_secret_key() -> str:
    """
    Resolve JWT signing secret without ANY hardcoded public fallback:
    1. Use JWT_SECRET_KEY environment variable (if non-empty and not placeholder).
    2. Otherwise read/generate a 256-bit cryptographically random secret stored locally
       in database/.jwt_secret (which is gitignored and never included in backups).
    """
    env_key = (os.environ.get("JWT_SECRET_KEY") or "").strip()
    if env_key and env_key not in (
        "super-secret-visiontrack-key-change-in-production",
        "replace-with-a-long-random-secret-key",
    ):
        return env_key

    os.makedirs(DATABASE_DIR, exist_ok=True)
    if os.path.isfile(JWT_SECRET_FILE):
        try:
            stored = open(JWT_SECRET_FILE, "r", encoding="utf-8").read().strip()
            if len(stored) >= 32:
                return stored
        except Exception:
            pass

    generated = secrets.token_hex(32)
    try:
        with open(JWT_SECRET_FILE, "w", encoding="utf-8") as f:
            f.write(generated)
        try:
            os.chmod(JWT_SECRET_FILE, 0o600)
        except Exception:
            pass
    except Exception:
        pass
    return generated


SECRET_KEY = _load_or_create_secret_key()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.environ.get("ACCESS_TOKEN_EXPIRE_MINUTES", 480))  # 8 hours
MIN_PASSWORD_LENGTH = 8


def validate_password_strength(password: str) -> tuple[bool, str]:
    """Enforce >= 8 chars with at least one letter and one digit."""
    pwd = (password or "").strip()
    if len(pwd) < MIN_PASSWORD_LENGTH:
        return False, f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
    if not re.search(r"[A-Za-z]", pwd) or not re.search(r"\d", pwd):
        return False, "Password must contain at least one letter and one number."
    return True, ""


def generate_initial_password(prefix: str = "Vt") -> str:
    """Generate a cryptographically random strong initial password (>= 12 chars, letters + digits)."""
    return f"{prefix}{secrets.token_hex(5)}9"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Constant-time PBKDF2-HMAC-SHA256 verification."""
    try:
        if not plain_password or not hashed_password or "$" not in hashed_password:
            return False
        salt_hex, key_hex = hashed_password.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        key = hashlib.pbkdf2_hmac("sha256", plain_password.encode("utf-8"), salt, 100000)
        return hmac.compare_digest(key.hex(), key_hex)
    except Exception:
        return False


def get_password_hash(password: str) -> str:
    salt = os.urandom(32)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100000)
    return f"{salt.hex()}${key.hex()}"


def create_access_token(data: dict, expires_minutes: int | None = None):
    to_encode = data.copy()
    mins = expires_minutes if expires_minutes is not None else ACCESS_TOKEN_EXPIRE_MINUTES
    expire = datetime.now(timezone.utc) + timedelta(minutes=mins)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


# ── Cryptographic HMAC-SHA256 Transcript QR Signing & Verification ────────────
def _qr_hmac_key() -> bytes:
    return hashlib.sha256(f"visiontrack-qr-v1:{SECRET_KEY}".encode("utf-8")).digest()


def sign_transcript_payload(payload: dict) -> str:
    """
    Create a compact, tamper-evident HMAC-SHA256 signed token for PDF QR codes.
    Format: <base64url(canonical_json)>.<base64url(hmac_sha256_tag)>
    """
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    sig = hmac.new(_qr_hmac_key(), b64_payload.encode("ascii"), hashlib.sha256).digest()
    b64_sig = base64.urlsafe_b64encode(sig[:16]).rstrip(b"=").decode("ascii")  # 128-bit MAC
    return f"{b64_payload}.{b64_sig}"


def verify_transcript_token(token: str) -> tuple[bool, dict | None, str]:
    """
    Cryptographically verify a signed transcript QR token.
    Returns (is_valid, decoded_payload_or_None, message).
    """
    try:
        if not token or "." not in token:
            return False, None, "Malformed verification token."
        b64_payload, b64_sig = token.strip().split(".", 1)
        expected_sig = hmac.new(_qr_hmac_key(), b64_payload.encode("ascii"), hashlib.sha256).digest()[:16]
        expected_b64 = base64.urlsafe_b64encode(expected_sig).rstrip(b"=").decode("ascii")
        if not hmac.compare_digest(b64_sig, expected_b64):
            return False, None, "Invalid cryptographic signature (document may be forged or altered)."

        padded = b64_payload + "=" * ((4 - len(b64_payload) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(payload, dict) or "roll_no" not in payload:
            return False, None, "Corrupted verification payload."
        return True, payload, "Cryptographic HMAC-SHA256 signature verified."
    except Exception:
        return False, None, "Unable to parse or verify token."
