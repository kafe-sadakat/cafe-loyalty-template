"""
Mobil Uygulama Kimlik Doğrulama Katmanı (JWT Benzeri HMAC Bearer Access Token + Refresh Token Rotasyonu).

- iOS ve Android yerel uygulamaları çerez (Cookie) yerine `Authorization: Bearer <access_token>` başlığı kullanır.
- Access Token 1 saat geçerlidir; Refresh Token 90 gün geçerlidir ve sunucuda yalnızca SHA-256 özeti (`mobile_sessions`)
  saklanır. Hesap silindiğinde veya çıkış yapıldığında tüm oturumlar anında iptal edilir.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from datetime import timedelta
from typing import Any, Optional

from fastapi import Header, HTTPException

from app.config import get_secret_key
from app.platform_db import get_platform_db
from app.utils import get_istanbul_now, hash_token, parse_to_istanbul

ACCESS_TOKEN_TTL_SECONDS = 3600          # 1 saat
REFRESH_TOKEN_TTL_DAYS = 90              # 90 gün
OTP_TTL_SECONDS = 300                    # 5 dakika
OTP_MAX_ATTEMPTS = 5


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signing_key() -> bytes:
    return hmac.new(get_secret_key().encode("utf-8"), b"sadakat_mobile_jwt_v1", hashlib.sha256).digest()


def create_access_token(user_id: int, phone_e164: Optional[str] = None) -> str:
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    now = int(time.time())
    payload_data: dict[str, Any] = {
        "sub": int(user_id),
        "iat": now,
        "exp": now + ACCESS_TOKEN_TTL_SECONDS,
        "typ": "mobile_access",
        "jti": secrets.token_hex(8),
    }
    if phone_e164:
        payload_data["ph"] = phone_e164
    payload = _b64url_encode(json.dumps(payload_data, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64url_encode(hmac.new(_signing_key(), signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def verify_access_token(token: Optional[str]) -> Optional[dict[str, Any]]:
    if not token or token.count(".") != 2 or len(token) > 2048:
        return None
    header_b64, payload_b64, sig_b64 = token.split(".")
    if not (header_b64.isascii() and payload_b64.isascii() and sig_b64.isascii()):
        return None
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = _b64url_encode(hmac.new(_signing_key(), signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(sig_b64, expected_sig):
        return None
    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        return None
    if payload.get("typ") != "mobile_access":
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def issue_session_tokens(
    conn: sqlite3.Connection,
    user_id: int,
    phone_e164: Optional[str],
    platform: str = "ios",
    device_name: str = "",
) -> dict[str, Any]:
    now = get_istanbul_now()
    expires = now + timedelta(days=REFRESH_TOKEN_TTL_DAYS)
    raw_refresh = f"mob_rt_{secrets.token_urlsafe(36)}"
    plat = (platform or "ios").strip().lower()
    if plat not in ("ios", "android", "web"):
        plat = "ios"

    conn.execute(
        """
        INSERT INTO mobile_sessions (user_id, refresh_token_hash, device_name, platform, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            int(user_id),
            hash_token(raw_refresh),
            (device_name or "")[:80],
            plat,
            now.isoformat(),
            expires.isoformat(),
        ),
    )
    access_token = create_access_token(user_id=user_id, phone_e164=phone_e164)
    return {
        "access_token": access_token,
        "refresh_token": raw_refresh,
        "token_type": "Bearer",
        "expires_in": ACCESS_TOKEN_TTL_SECONDS,
    }


def rotate_refresh_token(conn: sqlite3.Connection, raw_refresh_token: str) -> Optional[dict[str, Any]]:
    raw = (raw_refresh_token or "").strip()
    if not raw:
        return None
    rt_hash = hash_token(raw)
    row = conn.execute(
        """
        SELECT s.id, s.user_id, s.device_name, s.platform, s.expires_at, s.revoked_at,
               u.phone_e164, u.deleted_at
        FROM mobile_sessions s
        JOIN mobile_users u ON u.id = s.user_id
        WHERE s.refresh_token_hash = ?
        """,
        (rt_hash,),
    ).fetchone()
    if not row or row["revoked_at"] is not None or row["deleted_at"] is not None:
        return None

    now = get_istanbul_now()
    exp = parse_to_istanbul(row["expires_at"])
    if not exp or now > exp:
        return None

    # Eski refresh token'ı iptal et, yenisini üret (Token Rotation)
    conn.execute("UPDATE mobile_sessions SET revoked_at = ? WHERE id = ?", (now.isoformat(), row["id"]))
    return issue_session_tokens(
        conn,
        user_id=row["user_id"],
        phone_e164=row["phone_e164"],
        platform=row["platform"],
        device_name=row["device_name"],
    )


def extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None


def get_optional_mobile_user(
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> Optional[dict[str, Any]]:
    tok = extract_bearer_token(authorization)
    if not tok:
        return None
    claims = verify_access_token(tok)
    if not claims:
        return None
    uid = int(claims["sub"])
    with get_platform_db() as conn:
        row = conn.execute(
            "SELECT * FROM mobile_users WHERE id = ? AND deleted_at IS NULL",
            (uid,),
        ).fetchone()
    return dict(row) if row else None


def require_mobile_user(
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    user = get_optional_mobile_user(authorization)
    if not user:
        raise HTTPException(status_code=401, detail="Geçerli mobil oturum gerekli. Lütfen tekrar giriş yapınız.")
    return user
