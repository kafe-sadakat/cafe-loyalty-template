"""
Google / Apple ile giriş: OpenID Connect kimlik belirtecinin (ID token) sunucuda doğrulanması (docs/SOCIAL_LOGIN.md).

Müşteri uygulaması belirteci Google / Apple'dan alır ve `POST /api/auth/social` ile yollar. Burada:
- imza sağlayıcının yayımladığı açık anahtarla (JWKS, `kid` ile seçilir) ve YALNIZCA RS256 ile doğrulanır
  (`alg: none` / HS256 anahtar karışıklığı saldırıları kapalı);
- `iss` sağlayıcının, `aud` bu kurulumun izin verdiği istemci kimliklerinden biri olmalıdır (config.get_social_client_ids);
- `exp` / `iat` denetlenir (60 sn saat kayması payı); `sub` zorunludur;
- e-posta varsa sağlayıcı tarafından DOĞRULANMIŞ olmalıdır (hesap e-postayla eşleştirildiği için).

Belirtecin kendisi ve e-posta günlüğe yazılmaz.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Optional

import jwt

from app.config import SOCIAL_PROVIDERS, get_social_client_ids

logger = logging.getLogger("sadakat")

_ISSUERS: dict[str, tuple[str, ...]] = {
    "google": ("https://accounts.google.com", "accounts.google.com"),
    "apple": ("https://appleid.apple.com",),
}
_JWKS_URLS: dict[str, str] = {
    "google": "https://www.googleapis.com/oauth2/v3/certs",
    "apple": "https://appleid.apple.com/auth/keys",
}
MAX_TOKEN_LENGTH = 8192
CLOCK_SKEW_SECONDS = 60
JWKS_TIMEOUT_SECONDS = 5
JWKS_CACHE_SECONDS = 3600

GENERIC_ERROR_MSG = "Giriş doğrulanamadı. Lütfen tekrar deneyin."
PROVIDER_DISABLED_MSG = "Bu işletmede bu yöntemle giriş açık değil."
EMAIL_UNVERIFIED_MSG = "Hesabınızın e-posta adresi doğrulanmamış. Lütfen önce e-postanızı doğrulayın."
KEYS_UNAVAILABLE_MSG = "Giriş şu an doğrulanamıyor. Lütfen biraz sonra tekrar deneyin."


class SocialAuthError(Exception):
    """Belirteç geçersiz / süresi dolmuş / bu kurulum için değil. Mesaj müşteriye gösterilebilir (ayrıntı içermez)."""


@dataclass(frozen=True)
class SocialIdentity:
    provider: str
    subject: str
    email: Optional[str]   # küçük harfli, sağlayıcı tarafından doğrulanmış; yoksa None
    name: Optional[str]    # belirteçteki ad (Google); Apple belirtecinde ad yoktur
    nonce: Optional[str] = None   # belirtecin taşıdığı nonce (bu sunucunun verdiği tek kullanımlık değer olmalı)


_jwk_clients: dict[str, jwt.PyJWKClient] = {}
_jwk_lock = threading.Lock()


def _jwk_client(provider: str) -> jwt.PyJWKClient:
    with _jwk_lock:
        client = _jwk_clients.get(provider)
        if client is None:
            client = jwt.PyJWKClient(
                _JWKS_URLS[provider], cache_jwk_set=True, lifespan=JWKS_CACHE_SECONDS, timeout=JWKS_TIMEOUT_SECONDS,
            )
            _jwk_clients[provider] = client
        return client


def _signing_key(provider: str, token: str) -> Any:
    """Belirtecin `kid`ine karşılık gelen açık anahtar (testlerde yerine sahte anahtar konur)."""
    try:
        return _jwk_client(provider).get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientConnectionError as exc:
        logger.warning("%s açık anahtarları alınamadı: %s", provider, exc)
        raise SocialAuthError(KEYS_UNAVAILABLE_MSG) from exc
    except (jwt.PyJWKClientError, jwt.InvalidTokenError) as exc:
        raise SocialAuthError(GENERIC_ERROR_MSG) from exc


def _is_true(value: Any) -> bool:
    # Google bool, Apple çoğunlukla "true" / "false" metni döner
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _clean_name(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    name = " ".join(raw.split())
    return name[:80] or None


def verify_id_token(provider: str, token: Any) -> SocialIdentity:
    """Belirteci doğrular ve kimliği döner; geçersizse SocialAuthError (müşteriye gösterilebilir mesajla)."""
    if provider not in SOCIAL_PROVIDERS:
        raise SocialAuthError(GENERIC_ERROR_MSG)
    audiences = get_social_client_ids(provider)
    if not audiences:
        raise SocialAuthError(PROVIDER_DISABLED_MSG)
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH:
        raise SocialAuthError(GENERIC_ERROR_MSG)
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as exc:
        raise SocialAuthError(GENERIC_ERROR_MSG) from exc
    if header.get("alg") != "RS256":
        raise SocialAuthError(GENERIC_ERROR_MSG)

    key = _signing_key(provider, token)
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=list(audiences),
            issuer=list(_ISSUERS[provider]),
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.InvalidTokenError as exc:
        logger.info("%s kimlik belirteci reddedildi: %s", provider, type(exc).__name__)
        raise SocialAuthError(GENERIC_ERROR_MSG) from exc

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 255:
        raise SocialAuthError(GENERIC_ERROR_MSG)

    email: Optional[str] = None
    raw_email = claims.get("email")
    if isinstance(raw_email, str) and raw_email.strip():
        if not _is_true(claims.get("email_verified")):
            raise SocialAuthError(EMAIL_UNVERIFIED_MSG)
        email = raw_email.strip().lower()[:254]

    return SocialIdentity(
        provider=provider,
        subject=subject.strip(),
        email=email,
        name=_clean_name(claims.get("name")) if provider == "google" else None,
        nonce=claims.get("nonce") if isinstance(claims.get("nonce"), str) else None,
    )


# ------------------------------------------------------------------ tek kullanımlık nonce
# Aynı Google Cloud istemcisini (aynı `aud`) kullanan TÜM işletme sunucuları aynı belirteci geçerli sayar: nonce olmadan
# bir sunucuya gönderilen belirteç (ör. kötü niyetli bir işletmeci tarafından) ~1 saat içinde başka bir işletme sunucusunda
# ya da aynı sunucuda yeniden kullanılabilirdi. Uygulama her girişten önce BU sunucudan nonce alır ve Google'a verir;
# Google onu imzalı belirtecin içine koyar. Sunucu yalnızca kendi verdiği, süresi dolmamış, kullanılmamış nonce'u kabul
# eder ve kabul edince tüketir.
NONCE_TTL_SECONDS = 600
NONCE_INVALID_MSG = "Giriş isteğinin süresi doldu. Lütfen tekrar deneyin."


def _nonce_hash(nonce: str) -> str:
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


def issue_nonce(conn: Any, now: datetime) -> str:
    """Yeni tek kullanımlık nonce üretir ve özetini saklar (süresi dolmuşlar bu sırada temizlenir)."""
    conn.execute("DELETE FROM social_nonces WHERE expires_at < ?", (now.isoformat(),))
    nonce = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO social_nonces (nonce_hash, created_at, expires_at) VALUES (?, ?, ?)",
        (_nonce_hash(nonce), now.isoformat(), (now + timedelta(seconds=NONCE_TTL_SECONDS)).isoformat()),
    )
    return nonce


def consume_nonce(conn: Any, nonce: Optional[str], now: datetime) -> bool:
    """Nonce bu sunucunun verdiği, süresi dolmamış ve kullanılmamış bir değerse tüketir ve True döner."""
    if not isinstance(nonce, str) or not nonce or len(nonce) > 128:
        return False
    cur = conn.execute(
        "UPDATE social_nonces SET used_at = ? WHERE nonce_hash = ? AND used_at IS NULL AND expires_at > ?",
        (now.isoformat(), _nonce_hash(nonce), now.isoformat()),
    )
    return cur.rowcount == 1
