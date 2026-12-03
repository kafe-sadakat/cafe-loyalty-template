"""
Mobil Uygulama REST API v1 (`/api/v1/mobile/*`) ve Mağaza Uyumluluk Uç Noktaları.

App Store & Google Play Store Uyumluluk Özellikleri:
1. Çerezsiz (Stateless) Bearer Token + Refresh Token Rotasyonu (`/auth/*`).
2. Apple ile Giriş Yap (`POST /auth/apple` — Guideline 4.8: telefon zorlamadan tam deneyim).
3. Çoklu Kafe Keşfi, Tek Cüzdan (`GET /wallet`), Evrensel Kamera QR / Kod Okuyucu (`POST /scan`).
4. VIP Sadakat Seviyeleri (Bronz / Gümüş / Altın) ve Oyunlaştırma İlerlemesi.
5. Uygulama İçi Anında Hesap ve Kişisel Veri Silme (`DELETE /account` — Apple Guideline 5.1.1(v) & Google Play Data Safety).
6. KVKK m.11 Taşınabilir Kişisel Veri Dışa Aktarma (`GET /account/export`) ve Mağaza Gizlilik Politikası (`/legal`).
"""
from __future__ import annotations

import os
import re
import secrets
import sqlite3
from datetime import date, timedelta
from typing import Any, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from app import auth as panel_auth
from app.db import KVKK_TEXT_V8, MARKETING_CONSENT_TEXT, get_all_settings, get_db, get_kvkk_text
from app.services.birthday import award_birthday_stamp, is_birthday_week, parse_birth_date
from app.mobile_auth import (
    OTP_MAX_ATTEMPTS,
    OTP_TTL_SECONDS,
    get_optional_mobile_user,
    issue_session_tokens,
    require_mobile_user,
    rotate_refresh_token,
)
from app.platform_db import (
    get_platform_db,
    get_tenant_by_id,
    get_tenant_by_slug,
    list_public_tenants,
)
from app.services.loyalty import (
    anonymize_customer,
    check_reward_redemption_status,
    clean_full_name,
    confirm_reward_redemption,
    export_customer_data,
    get_active_campaigns,
    get_customer_card_data,
    get_or_create_customer_with_device,
    get_public_categories,
    get_public_products,
    implausible_phone,
    process_claim_submission,
    set_marketing_consent,
)
from app.tenancy import is_tenant_operational, tenant_context
from app.utils import (
    check_rate_limit,
    format_phone,
    get_istanbul_now,
    get_istanbul_now_iso,
    hash_token,
    normalize_phone,
    parse_to_istanbul,
)

router = APIRouter(prefix="/api/v1/mobile", tags=["Mobile v1"])
legal_page_router = APIRouter(tags=["Legal"])

_TENANT_PATH_RE = re.compile(r"/t/([a-z0-9][a-z0-9-]{1,38}[a-z0-9])(?:/|$)", re.IGNORECASE)


# ---------------------------------------------------------------------------
# VIP Sadakat Seviyesi (Tier) Hesaplayıcı
# ---------------------------------------------------------------------------
def compute_vip_tier(lifetime_stamps: int) -> dict[str, Any]:
    """
    Toplam kazanılan damga sayısına göre müşterinin VIP seviyesini ve bir üst seviyeye kalan damgayı döner:
    - Bronz (0 - 9 damga)
    - Gümüş (10 - 29 damga)
    - Altın (30+ damga)
    """
    total = max(0, int(lifetime_stamps or 0))
    if total >= 30:
        return {
            "code": "gold",
            "name": "Altın Üye",
            "badge_color": "#D4AF37",
            "lifetime_stamps": total,
            "next_tier_name": None,
            "stamps_to_next": 0,
            "progress_pct": 100,
            "perks": ["Öncelikli VIP kampanya bildirimleri", "Özel gün ve sürpriz ikram ayrıcalığı"],
        }
    if total >= 10:
        needed = 30 - total
        pct = min(100, int(((total - 10) / 20) * 100))
        return {
            "code": "silver",
            "name": "Gümüş Üye",
            "badge_color": "#94A3B8",
            "lifetime_stamps": total,
            "next_tier_name": "Altın Üye",
            "stamps_to_next": needed,
            "progress_pct": pct,
            "perks": ["Sezonluk kampanyalara erken erişim"],
        }
    needed = 10 - total
    pct = min(100, int((total / 10) * 100))
    return {
        "code": "bronze",
        "name": "Bronz Üye",
        "badge_color": "#B45309",
        "lifetime_stamps": total,
        "next_tier_name": "Gümüş Üye",
        "stamps_to_next": needed,
        "progress_pct": pct,
        "perks": ["Her ziyarette dijital damga ve ücretsiz ikram kazanımı"],
    }


def _effective_customer_phone(user: dict[str, Any]) -> str:
    """Telefonu olmayan (ör. Apple ile Giriş Yap) kullanıcılar için çakışmasız sentetik anahtar üretir."""
    if user.get("phone_e164"):
        return str(user["phone_e164"])
    return f"+999{int(user['id']):09d}"


def _serialize_mobile_user(user: dict[str, Any]) -> dict[str, Any]:
    phone = user.get("phone_e164")
    return {
        "id": user["id"],
        "full_name": user["full_name"],
        "phone_e164": phone,
        "phone_formatted": format_phone(phone) if phone else None,
        "email": user.get("email"),
        "has_apple_linked": bool(user.get("apple_sub")),
        "marketing_consent": bool(user.get("marketing_consent")),
        "birth_date": user.get("birth_date"),
        "created_at": user["created_at"],
    }


def _ensure_tenant_membership(
    pconn: sqlite3.Connection,
    user: dict[str, Any],
    tenant: dict[str, Any],
    ip: str = "",
) -> tuple[int, str, dict[str, Any]]:
    """
    Mobil kullanıcının ilgili kafede `customers` + `devices` kaydını oluşturur/bağlar ve
    `user_tenant_memberships` köprüsünü döner: (tenant_customer_id, tenant_device_token, gift_info).
    """
    existing = pconn.execute(
        "SELECT tenant_customer_id, tenant_device_token FROM user_tenant_memberships WHERE user_id = ? AND tenant_id = ?",
        (user["id"], tenant["id"]),
    ).fetchone()

    gift: dict[str, Any] = {}
    consent = {
        "kvkk_read": True,
        "explicit_consent": bool(user.get("marketing_consent")),
        "marketing": bool(user.get("marketing_consent")),
        "ip": ip,
        "full_name": user["full_name"],
    }
    phone_key = _effective_customer_phone(user)

    with tenant_context(tenant):
        with get_db(immediate=True) as tconn:
            if existing:
                row = tconn.execute(
                    "SELECT id FROM customers WHERE id = ? AND deleted_at IS NULL",
                    (existing["tenant_customer_id"],),
                ).fetchone()
                if row:
                    if user.get("birth_date"):
                        tconn.execute(
                            "UPDATE customers SET birth_date = ? WHERE id = ?",
                            (user["birth_date"], int(existing["tenant_customer_id"])),
                        )
                    return int(existing["tenant_customer_id"]), str(existing["tenant_device_token"]), gift

            customer_id, dev_token, _ = get_or_create_customer_with_device(
                tconn,
                phone_e164=phone_key,
                existing_device_token=existing["tenant_device_token"] if existing else None,
                consent=consent,
                channel="mobile_app",
                gift=gift,
            )
            if user.get("birth_date"):
                tconn.execute(
                    "UPDATE customers SET birth_date = ? WHERE id = ?",
                    (user["birth_date"], customer_id),
                )

    now_iso = get_istanbul_now_iso()
    pconn.execute(
        """
        INSERT INTO user_tenant_memberships (user_id, tenant_id, tenant_customer_id, tenant_device_token, joined_at, last_visit_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, tenant_id) DO UPDATE SET
            tenant_customer_id = excluded.tenant_customer_id,
            tenant_device_token = excluded.tenant_device_token,
            last_visit_at = excluded.last_visit_at
        """,
        (user["id"], tenant["id"], customer_id, dev_token, now_iso, now_iso),
    )
    return customer_id, dev_token, gift


# ---------------------------------------------------------------------------
# İstek Modelleri
# ---------------------------------------------------------------------------
class OtpRequestIn(BaseModel):
    phone: str


class OtpVerifyIn(BaseModel):
    phone: str
    code: str
    full_name: Optional[str] = None
    kvkk_read: bool = False
    marketing_consent: bool = False
    platform: str = "ios"
    device_name: str = ""


class AppleAuthIn(BaseModel):
    apple_sub: str
    identity_token: Optional[str] = None
    full_name: Optional[str] = None
    email: Optional[str] = None
    kvkk_read: bool = True
    marketing_consent: bool = False
    platform: str = "ios"
    device_name: str = ""


class RefreshIn(BaseModel):
    refresh_token: str


class ProfilePatchIn(BaseModel):
    full_name: Optional[str] = None
    marketing_consent: Optional[bool] = None


class BirthdaySetIn(BaseModel):
    birth_date: str


class PushTokenIn(BaseModel):
    push_token: str
    platform: str = "ios"


class ScanQrIn(BaseModel):
    qr_data: str
    cafe_slug: Optional[str] = None


class RedeemMobileIn(BaseModel):
    staff_token: str
    reward_id: Optional[int] = None


# ---------------------------------------------------------------------------
# 1. Kimlik Doğrulama Uçları (`/api/v1/mobile/auth/*`)
# ---------------------------------------------------------------------------
@router.post("/auth/request-otp")
def mobile_request_otp(req: OtpRequestIn, request: Request):
    """Telefon numarasına 6 haneli tek kullanımlık doğrulama kodu (OTP) üretir."""
    ip = panel_auth.client_ip(request)
    if not check_rate_limit(f"mob_otp_ip_{ip}", max_requests=15, window_seconds=600):
        return JSONResponse({"status": "error", "message": "Çok fazla kod istendi. Lütfen birkaç dakika bekleyin."}, status_code=429)

    try:
        phone_e164 = normalize_phone(req.phone)
    except ValueError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)

    if implausible_phone(phone_e164):
        return JSONResponse({"status": "error", "message": "Lütfen geçerli bir cep telefonu numarası giriniz."}, status_code=400)

    if not check_rate_limit(f"mob_otp_ph_{phone_e164}", max_requests=5, window_seconds=600):
        return JSONResponse({"status": "error", "message": "Bu numaraya kısa sürede çok fazla kod gönderildi."}, status_code=429)

    otp_code = f"{secrets.randbelow(900000) + 100000}"
    now = get_istanbul_now()
    expires = now + timedelta(seconds=OTP_TTL_SECONDS)

    with get_platform_db(immediate=True) as conn:
        existing_user = conn.execute(
            "SELECT id FROM mobile_users WHERE phone_e164 = ? AND deleted_at IS NULL",
            (phone_e164,),
        ).fetchone()
        conn.execute(
            "INSERT INTO mobile_otps (phone_e164, code_hash, expires_at, attempts, created_at) VALUES (?, ?, ?, 0, ?)",
            (phone_e164, hash_token(otp_code), expires.isoformat(), now.isoformat()),
        )

    resp: dict[str, Any] = {
        "status": "success",
        "is_registered": existing_user is not None,
        "expires_in": OTP_TTL_SECONDS,
        "message": "Doğrulama kodu telefonunuza gönderildi.",
    }
    # Geliştirme / Otomatik Test ortamında açıkça izin verilmişse OTP kodunu yanıta ekle (Canlıda varsayılan kapalıdır!)
    if os.getenv("MOBILE_OTP_DEV_ECHO", "0") == "1":
        resp["dev_otp_code"] = otp_code
    return resp


@router.post("/auth/verify-otp")
def mobile_verify_otp(req: OtpVerifyIn, request: Request):
    """OTP kodunu doğrular; yeni kullanıcıysa KVKK teyidiyle hesabı oluşturur ve JWT oturumu başlatır."""
    ip = panel_auth.client_ip(request)
    if not check_rate_limit(f"mob_verify_ip_{ip}", max_requests=25, window_seconds=300):
        return JSONResponse({"status": "error", "message": "Çok fazla deneme yapıldı. Lütfen bekleyin."}, status_code=429)

    try:
        phone_e164 = normalize_phone(req.phone)
    except ValueError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)

    code = (req.code or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        return JSONResponse({"status": "error", "message": "6 haneli doğrulama kodunu giriniz."}, status_code=400)

    now = get_istanbul_now()
    now_iso = now.isoformat()

    with get_platform_db(immediate=True) as conn:
        otp_row = conn.execute(
            "SELECT * FROM mobile_otps WHERE phone_e164 = ? AND consumed_at IS NULL ORDER BY id DESC LIMIT 1",
            (phone_e164,),
        ).fetchone()

        if not otp_row:
            return JSONResponse({"status": "error", "message": "Aktif doğrulama kodu bulunamadı. Lütfen yeni kod isteyin."}, status_code=400)

        exp = parse_to_istanbul(otp_row["expires_at"])
        if not exp or now > exp or int(otp_row["attempts"]) >= OTP_MAX_ATTEMPTS:
            return JSONResponse({"status": "error", "message": "Doğrulama kodunun süresi dolmuş. Lütfen yeni kod isteyin."}, status_code=400)

        if hash_token(code) != otp_row["code_hash"]:
            conn.execute("UPDATE mobile_otps SET attempts = attempts + 1 WHERE id = ?", (otp_row["id"],))
            return JSONResponse({"status": "error", "message": "Doğrulama kodu hatalı."}, status_code=401)

        user_row = conn.execute(
            "SELECT * FROM mobile_users WHERE phone_e164 = ? AND deleted_at IS NULL",
            (phone_e164,),
        ).fetchone()

        is_new_user = False
        if not user_row:
            cleaned_name = clean_full_name(req.full_name)
            if not cleaned_name:
                return JSONResponse(
                    {"status": "registration_required", "message": "Kayıt için adınızı ve soyadınızı giriniz (ör. Ayşe Yılmaz)."},
                    status_code=400,
                )
            if not req.kvkk_read:
                return JSONResponse(
                    {"status": "consent_required", "message": "Devam etmek için Aydınlatma Metni'ni okuduğunuzu onaylamanız gerekir."},
                    status_code=400,
                )
            # Kayıt doğrulamaları geçtikten sonra OTP'yi tüket (eksik ad/onay durumunda kullanıcı aynı kodla tamamlayabilsin)
            conn.execute("UPDATE mobile_otps SET consumed_at = ? WHERE id = ?", (now_iso, otp_row["id"]))
            cur = conn.execute(
                """
                INSERT INTO mobile_users
                    (phone_e164, full_name, kvkk_accepted_at, kvkk_ip, marketing_consent, marketing_consent_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    phone_e164,
                    cleaned_name,
                    now_iso,
                    ip,
                    1 if req.marketing_consent else 0,
                    now_iso if req.marketing_consent else None,
                    now_iso,
                    now_iso,
                ),
            )
            user_row = conn.execute("SELECT * FROM mobile_users WHERE id = ?", (cur.lastrowid,)).fetchone()
            is_new_user = True
        else:
            conn.execute("UPDATE mobile_otps SET consumed_at = ? WHERE id = ?", (now_iso, otp_row["id"]))

        tokens = issue_session_tokens(
            conn,
            user_id=user_row["id"],
            phone_e164=user_row["phone_e164"],
            platform=req.platform,
            device_name=req.device_name,
        )
        user_dict = dict(user_row)

    return {
        "status": "success",
        "is_new_user": is_new_user,
        "user": _serialize_mobile_user(user_dict),
        **tokens,
    }


@router.post("/auth/apple")
def mobile_auth_apple(req: AppleAuthIn, request: Request):
    """
    Apple ile Giriş Yap (Sign in with Apple — App Store Guideline 4.8 Uyumu).
    Kullanıcıdan telefon numarası veya e-posta paylaşmasını ZORUNLU TUTMAZ (`Hide My Email` ile tam uyumludur).
    """
    ip = panel_auth.client_ip(request)
    if not check_rate_limit(f"mob_apple_{ip}", max_requests=20, window_seconds=300):
        return JSONResponse({"status": "error", "message": "Çok fazla giriş denemesi."}, status_code=429)

    sub = (req.apple_sub or "").strip()
    if len(sub) < 6 or len(sub) > 128:
        return JSONResponse({"status": "error", "message": "Geçersiz Apple kimlik belirteci."}, status_code=400)

    now_iso = get_istanbul_now_iso()
    with get_platform_db(immediate=True) as conn:
        user_row = conn.execute(
            "SELECT * FROM mobile_users WHERE apple_sub = ? AND deleted_at IS NULL",
            (sub,),
        ).fetchone()

        is_new = False
        if not user_row:
            if not req.kvkk_read:
                return JSONResponse(
                    {"status": "consent_required", "message": "Devam etmek için Aydınlatma Metni'ni onaylayınız."},
                    status_code=400,
                )
            display = clean_full_name(req.full_name) or "Apple Kullanıcısı"
            email = (req.email or "").strip().lower() or None
            cur = conn.execute(
                """
                INSERT INTO mobile_users
                    (apple_sub, email, full_name, kvkk_accepted_at, kvkk_ip, marketing_consent, marketing_consent_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sub,
                    email,
                    display,
                    now_iso,
                    ip,
                    1 if req.marketing_consent else 0,
                    now_iso if req.marketing_consent else None,
                    now_iso,
                    now_iso,
                ),
            )
            user_row = conn.execute("SELECT * FROM mobile_users WHERE id = ?", (cur.lastrowid,)).fetchone()
            is_new = True

        tokens = issue_session_tokens(
            conn,
            user_id=user_row["id"],
            phone_e164=user_row["phone_e164"],
            platform=req.platform,
            device_name=req.device_name,
        )
        user_dict = dict(user_row)

    return {
        "status": "success",
        "is_new_user": is_new,
        "user": _serialize_mobile_user(user_dict),
        **tokens,
    }


@router.post("/auth/refresh")
def mobile_refresh_session(req: RefreshIn):
    """Refresh Token ile yeni Access + Refresh Token çifti üretir (Token Rotation)."""
    with get_platform_db(immediate=True) as conn:
        tokens = rotate_refresh_token(conn, req.refresh_token)
    if not tokens:
        return JSONResponse({"status": "error", "message": "Oturum süresi dolmuş. Lütfen tekrar giriş yapınız."}, status_code=401)
    return {"status": "success", **tokens}


@router.post("/auth/logout")
def mobile_logout(req: RefreshIn, user: dict[str, Any] = Depends(require_mobile_user)):
    """Aktif cihaz oturumunu sunucuda iptal eder."""
    now_iso = get_istanbul_now_iso()
    with get_platform_db(immediate=True) as conn:
        if req.refresh_token:
            conn.execute(
                "UPDATE mobile_sessions SET revoked_at = ? WHERE user_id = ? AND refresh_token_hash = ?",
                (now_iso, user["id"], hash_token(req.refresh_token.strip())),
            )
    return {"status": "success", "message": "Çıkış yapıldı."}


# ---------------------------------------------------------------------------
# 2. Kafe Keşfi, Tek Cüzdan (Wallet), Evrensel QR Okuyucu ve Ödül Kullanımı
# ---------------------------------------------------------------------------
@router.get("/cafes")
def mobile_list_cafes(
    q: str = "",
    city: str = "",
    user: Optional[dict[str, Any]] = Depends(get_optional_mobile_user),
):
    """Aktif abonelikli kafeleri listeler; kullanıcı giriş yapmışsa her kafedeki damga durumunu da ekler."""
    with get_platform_db() as pconn:
        cafes = list_public_tenants(pconn, search=q, city=city)
        memberships: dict[int, sqlite3.Row] = {}
        if user:
            rows = pconn.execute(
                "SELECT tenant_id, tenant_customer_id FROM user_tenant_memberships WHERE user_id = ?",
                (user["id"],),
            ).fetchall()
            memberships = {int(r["tenant_id"]): r for r in rows}

        for cafe in cafes:
            m = memberships.get(cafe["id"])
            if not m:
                cafe["joined"] = False
                cafe["current_stamps"] = 0
                cafe["usable_rewards_count"] = 0
                continue
            tenant = get_tenant_by_id(pconn, cafe["id"])
            if tenant:
                with tenant_context(tenant):
                    with get_db() as tconn:
                        card = get_customer_card_data(tconn, int(m["tenant_customer_id"]))
                        cafe["joined"] = True
                        cafe["current_stamps"] = card["current_stamps"]
                        cafe["usable_rewards_count"] = card["usable_rewards_count"]
    return {"status": "success", "cafes": cafes}


@router.get("/cafes/{slug}")
def mobile_cafe_detail(
    slug: str,
    user: Optional[dict[str, Any]] = Depends(get_optional_mobile_user),
):
    """Seçilen kafenin dijital menüsünü, aktif kampanyalarını, aydınlatma metnini ve kullanıcının kartını döner."""
    with get_platform_db() as pconn:
        tenant = get_tenant_by_slug(pconn, slug)
        if not tenant or not tenant["is_operational"]:
            return JSONResponse({"status": "error", "message": "İşletme bulunamadı veya şu anda hizmet dışı."}, status_code=404)

        membership = None
        if user:
            membership = pconn.execute(
                "SELECT tenant_customer_id FROM user_tenant_memberships WHERE user_id = ? AND tenant_id = ?",
                (user["id"], tenant["id"]),
            ).fetchone()

    with tenant_context(tenant):
        with get_db() as tconn:
            settings = get_all_settings(tconn)
            cid = int(membership["tenant_customer_id"]) if membership else None
            card = get_customer_card_data(tconn, cid) if cid else None
            campaigns = get_active_campaigns(tconn, include_inactive=False, customer_id=cid)
            products = get_public_products(tconn)
            categories = get_public_categories(tconn)
            kvkk_text = get_kvkk_text(settings)

    return {
        "status": "success",
        "cafe": {
            "id": tenant["id"],
            "slug": tenant["slug"],
            "name": settings.get("business_name", tenant["name"]),
            "accent_color": settings.get("accent_color", tenant["accent_color"]),
            "reward_name": settings.get("reward_name", tenant["reward_name"]),
            "stamp_target": int(settings.get("stamp_target", tenant["stamp_target"]) or 5),
            "city": tenant["city"],
            "district": tenant["district"],
            "address": tenant["address"],
            "menu_note": settings.get("menu_note", ""),
            "kvkk_text": kvkk_text,
        },
        "joined": card is not None,
        "card": card,
        "tier": compute_vip_tier(card["total_lifetime_stamps"]) if card else None,
        "categories": categories,
        "products": products,
        "campaigns": campaigns,
    }


@router.post("/cafes/{slug}/join")
def mobile_join_cafe(
    slug: str,
    request: Request,
    user: dict[str, Any] = Depends(require_mobile_user),
):
    """Kullanıcıyı tek dokunuşla seçilen kafenin sadakat programına dahil eder."""
    ip = panel_auth.client_ip(request)
    with get_platform_db(immediate=True) as pconn:
        tenant = get_tenant_by_slug(pconn, slug)
        if not tenant or not tenant["is_operational"]:
            return JSONResponse({"status": "error", "message": "İşletme bulunamadı veya aktif değil."}, status_code=404)
        cid, _, gift = _ensure_tenant_membership(pconn, user, tenant, ip=ip)

    with tenant_context(tenant):
        with get_db() as tconn:
            card = get_customer_card_data(tconn, cid)

    return {
        "status": "success",
        "message": f"{tenant['name']} sadakat kartınız hazır!",
        "welcome_gift": gift,
        "card": card,
        "tier": compute_vip_tier(card["total_lifetime_stamps"]),
    }


@router.get("/wallet")
def mobile_wallet(user: dict[str, Any] = Depends(require_mobile_user)):
    """
    Kullanıcının katıldığı TÜM kafelerdeki sadakat kartlarını, kullanılabilir ödüllerini ve
    genel VIP seviyesini tek bir cüzdan yanıtında toplar (çevrimdışı önbellekleme için optimize).
    """
    cards: list[dict[str, Any]] = []
    total_lifetime_stamps = 0
    total_usable_rewards = 0
    birthday_week = False
    birth_date = user.get("birth_date")
    if birth_date:
        try:
            birthday_week = is_birthday_week(date.fromisoformat(str(birth_date)))
        except ValueError:
            birthday_week = False

    with get_platform_db() as pconn:
        rows = pconn.execute(
            """
            SELECT m.tenant_id, m.tenant_customer_id, m.joined_at, m.last_visit_at
            FROM user_tenant_memberships m
            ORDER BY COALESCE(m.last_visit_at, m.joined_at) DESC
            """
            if False
            else """
            SELECT m.tenant_id, m.tenant_customer_id, m.joined_at, m.last_visit_at
            FROM user_tenant_memberships m
            WHERE m.user_id = ?
            ORDER BY COALESCE(m.last_visit_at, m.joined_at) DESC
            """,
            (user["id"],),
        ).fetchall()

        for r in rows:
            tenant = get_tenant_by_id(pconn, int(r["tenant_id"]))
            if not tenant:
                continue
            with tenant_context(tenant):
                with get_db(immediate=birthday_week) as tconn:
                    if birthday_week:
                        award_birthday_stamp(tconn, int(r["tenant_customer_id"]))
                    card = get_customer_card_data(tconn, int(r["tenant_customer_id"]))
                    lifetime = int(card.get("total_lifetime_stamps", 0))
                    usable = int(card.get("usable_rewards_count", 0))
                    total_lifetime_stamps += lifetime
                    total_usable_rewards += usable
                    cards.append({
                        "cafe_id": tenant["id"],
                        "cafe_slug": tenant["slug"],
                        "cafe_name": card["business_name"],
                        "accent_color": card["accent_color"],
                        "city": tenant["city"],
                        "district": tenant["district"],
                        "is_operational": tenant["is_operational"],
                        "current_stamps": card["current_stamps"],
                        "stamp_target": card["stamp_target"],
                        "reward_name": card["reward_name"],
                        "usable_rewards_count": usable,
                        "usable_rewards": card["usable_rewards"],
                        "lifetime_stamps": lifetime,
                        "pending_gifts": card.get("pending_gifts", 0),
                        "cafe_tier": compute_vip_tier(lifetime),
                        "joined_at": r["joined_at"],
                        "last_visit_at": r["last_visit_at"],
                    })

    return {
        "status": "success",
        "user": _serialize_mobile_user(user),
        "global_tier": compute_vip_tier(total_lifetime_stamps),
        "summary": {
            "active_cards_count": len(cards),
            "total_usable_rewards": total_usable_rewards,
            "total_lifetime_stamps": total_lifetime_stamps,
        },
        "customer_qr_payload": f"sadakat://customer/{_effective_customer_phone(user)}",
        "cards": cards,
        "birthday_gift": (
            {"message": "Doğum günün kutlu olsun, +1 damga", "active": True}
            if birthday_week and cards
            else None
        ),
        "synced_at": get_istanbul_now_iso(),
    }


def _resolve_scan_target(raw_qr: str, explicit_slug: Optional[str]) -> tuple[Optional[str], str]:
    """
    Okutulan QR metninden işletme `slug` değerini ve damga `claim_token` içeriğini ayrıştırır.
    Desteklenen biçimler:
    - `https://domain.com/t/kahve-dunyasi/d/AbCdEf1234567890`
    - `https://domain.com/t/kahve-dunyasi/m/secret123`
    - `https://domain.com/t/kahve-dunyasi/n?p=...&c=...`
    - Ham kod + `cafe_slug` alanı
    """
    val = (raw_qr or "").strip()
    slug = (explicit_slug or "").strip().lower() or None

    m = _TENANT_PATH_RE.search(val)
    if m and not slug:
        slug = m.group(1).lower()

    # URL içinden /t/{slug} önekini sıyır ki mevcut stamp_codes / nfc_sun ayrıştırıcıları doğrudan çalışsın
    claim_input = val
    if m:
        parsed = urlparse(val)
        cleaned_path = re.sub(r"^/t/[a-z0-9-]+", "", parsed.path, flags=re.IGNORECASE) or "/"
        claim_input = f"{cleaned_path}?{parsed.query}" if parsed.query else cleaned_path

    return slug, claim_input


@router.post("/scan")
def mobile_scan_qr(
    req: ScanQrIn,
    request: Request,
    user: dict[str, Any] = Depends(require_mobile_user),
):
    """
    Evrensel Mobil QR / NFC Okuyucu Ucu:
    Kasadaki canlı QR ekranını (`/d/{kod}`), sabit mühür QR'ını (`/m/{gizli}`) veya NTAG 424 DNA NFC etiketini
    doğrular, anti-fraud kurallarını uygular ve damgayı kullanıcının o kafedeki kartına işler.
    """
    ip = panel_auth.client_ip(request)
    if not check_rate_limit(f"mob_scan_{user['id']}", max_requests=30, window_seconds=60):
        return JSONResponse({"status": "error", "message": "Çok fazla okutma denemesi yapıldı. Lütfen bekleyin."}, status_code=429)

    slug, claim_token = _resolve_scan_target(req.qr_data, req.cafe_slug)
    if not slug:
        return JSONResponse(
            {"status": "error", "message": "QR kodun hangi işletmeye ait olduğu belirlenemedi. Lütfen önce kafeyi seçiniz."},
            status_code=400,
        )

    with get_platform_db(immediate=True) as pconn:
        tenant = get_tenant_by_slug(pconn, slug)
        if not tenant:
            return JSONResponse({"status": "error", "message": "Bu QR koda ait işletme bulunamadı."}, status_code=404)
        if not is_tenant_operational(tenant):
            return JSONResponse(
                {"status": "subscription_inactive", "message": "Bu işletmenin sadakat sistemi şu anda aktif değil."},
                status_code=402,
            )
        cid, dev_token, _ = _ensure_tenant_membership(pconn, user, tenant, ip=ip)
        pconn.execute(
            "UPDATE user_tenant_memberships SET last_visit_at = ? WHERE user_id = ? AND tenant_id = ?",
            (get_istanbul_now_iso(), user["id"], tenant["id"]),
        )

    with tenant_context(tenant):
        with get_db(immediate=True) as tconn:
            claim_res = process_claim_submission(
                conn=tconn,
                claim_token=claim_token,
                device_token=dev_token,
                phone_raw=_effective_customer_phone(user),
                consent={
                    "kvkk_read": True,
                    "explicit_consent": bool(user.get("marketing_consent")),
                    "marketing": bool(user.get("marketing_consent")),
                    "ip": ip,
                    "full_name": user["full_name"],
                },
                client_ip=ip,
                client={"via": "scanner", "standalone": True, "ua": "SadakatMobile/1.0"},
            )
            claim_res.pop("_hold_secret", None)
            claim_res.pop("new_device_token", None)
            claim_res.pop("device_token", None)
            card = get_customer_card_data(tconn, cid)

    status_code = 200 if claim_res.get("status") in ("success", "registered", "limit_reached", "cooldown") else 400
    return JSONResponse(
        {
            **claim_res,
            "cafe": {
                "slug": tenant["slug"],
                "name": card["business_name"],
                "accent_color": card["accent_color"],
            },
            "card": card,
            "tier": compute_vip_tier(card["total_lifetime_stamps"]),
        },
        status_code=status_code,
    )


@router.post("/cafes/{slug}/redeem")
def mobile_redeem_reward(
    slug: str,
    req: RedeemMobileIn,
    request: Request,
    user: dict[str, Any] = Depends(require_mobile_user),
):
    """Kazanılan ödül biletini kasiyerin personel kartı (QR/anahtar) doğrulamasıyla teslim alır."""
    ip = panel_auth.client_ip(request)
    if not check_rate_limit(f"mob_redeem_{ip}", max_requests=20, window_seconds=60):
        return JSONResponse({"status": "error", "message": "Çok fazla istek yapıldı."}, status_code=429)

    with get_platform_db() as pconn:
        tenant = get_tenant_by_slug(pconn, slug)
        if not tenant or not tenant["is_operational"]:
            return JSONResponse({"status": "error", "message": "İşletme bulunamadı veya aktif değil."}, status_code=404)
        mem = pconn.execute(
            "SELECT tenant_customer_id, tenant_device_token FROM user_tenant_memberships WHERE user_id = ? AND tenant_id = ?",
            (user["id"], tenant["id"]),
        ).fetchone()
        if not mem:
            return JSONResponse({"status": "error", "message": "Bu işletmede kayıtlı kartınız bulunmuyor."}, status_code=404)

    with tenant_context(tenant):
        with get_db(immediate=True) as tconn:
            reward_id = req.reward_id
            if reward_id is None:
                chk = check_reward_redemption_status(tconn, staff_token=req.staff_token, device_token=mem["tenant_device_token"])
                if chk.get("status") != "ready":
                    return JSONResponse(chk, status_code=400)
                reward_id = int(chk["reward_id"])
            res = confirm_reward_redemption(
                tconn,
                staff_token=req.staff_token,
                device_token=mem["tenant_device_token"],
                reward_id=reward_id,
            )
            card = get_customer_card_data(tconn, int(mem["tenant_customer_id"]))

    code = 200 if res.get("status") == "success" else 400
    return JSONResponse({**res, "card": card}, status_code=code)


# ---------------------------------------------------------------------------
# 3. Profil, Bildirim, Veri İndirme ve Mağaza Zorunlu Hesap Silme Uçları
# ---------------------------------------------------------------------------
@router.get("/profile")
def mobile_get_profile(user: dict[str, Any] = Depends(require_mobile_user)):
    return {"status": "success", "user": _serialize_mobile_user(user)}


@router.post("/birthday")
def mobile_set_birthday(
    req: BirthdaySetIn,
    user: dict[str, Any] = Depends(require_mobile_user),
):
    try:
        birth_date = parse_birth_date(req.birth_date).isoformat()
    except ValueError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)

    with get_platform_db(immediate=True) as pconn:
        current = pconn.execute(
            "SELECT birth_date FROM mobile_users WHERE id = ? AND deleted_at IS NULL",
            (user["id"],),
        ).fetchone()
        if not current:
            return JSONResponse({"status": "error", "message": "Hesap bulunamadı."}, status_code=404)
        if current["birth_date"]:
            return JSONResponse(
                {"status": "error", "message": "Doğum tarihiniz daha önce kaydedildi ve değiştirilemez."},
                status_code=409,
            )

        pconn.execute(
            "UPDATE mobile_users SET birth_date = ?, updated_at = ? WHERE id = ?",
            (birth_date, get_istanbul_now_iso(), user["id"]),
        )
        memberships = pconn.execute(
            "SELECT tenant_id, tenant_customer_id FROM user_tenant_memberships WHERE user_id = ?",
            (user["id"],),
        ).fetchall()
        for membership in memberships:
            tenant = get_tenant_by_id(pconn, int(membership["tenant_id"]))
            if not tenant:
                continue
            with tenant_context(tenant):
                with get_db(immediate=True) as tconn:
                    tconn.execute(
                        "UPDATE customers SET birth_date = ? WHERE id = ? AND deleted_at IS NULL",
                        (birth_date, int(membership["tenant_customer_id"])),
                    )

    updated_user = dict(user)
    updated_user["birth_date"] = birth_date
    return {
        "status": "success",
        "message": "Doğum tarihiniz kaydedildi. Bu tarih bir daha değiştirilemez.",
        "user": _serialize_mobile_user(updated_user),
    }


@router.patch("/profile")
def mobile_update_profile(
    req: ProfilePatchIn,
    request: Request,
    user: dict[str, Any] = Depends(require_mobile_user),
):
    ip = panel_auth.client_ip(request)
    now_iso = get_istanbul_now_iso()
    new_name = user["full_name"]
    if req.full_name is not None:
        cleaned = clean_full_name(req.full_name)
        if not cleaned:
            return JSONResponse({"status": "error", "message": "Geçerli bir ad ve soyad giriniz."}, status_code=400)
        new_name = cleaned

    new_mc = bool(user["marketing_consent"]) if req.marketing_consent is None else bool(req.marketing_consent)

    with get_platform_db(immediate=True) as pconn:
        pconn.execute(
            """
            UPDATE mobile_users
            SET full_name = ?,
                marketing_consent = ?,
                marketing_consent_at = CASE WHEN ? != marketing_consent THEN ? ELSE marketing_consent_at END,
                updated_at = ?
            WHERE id = ?
            """,
            (new_name, 1 if new_mc else 0, 1 if new_mc else 0, now_iso, now_iso, user["id"]),
        )
        memberships = pconn.execute(
            "SELECT tenant_id, tenant_customer_id FROM user_tenant_memberships WHERE user_id = ?",
            (user["id"],),
        ).fetchall()
        updated_user = dict(pconn.execute("SELECT * FROM mobile_users WHERE id = ?", (user["id"],)).fetchone())

        for m in memberships:
            tenant = get_tenant_by_id(pconn, int(m["tenant_id"]))
            if not tenant:
                continue
            with tenant_context(tenant):
                with get_db(immediate=True) as tconn:
                    tconn.execute(
                        "UPDATE customers SET display_name = ? WHERE id = ?",
                        (new_name, int(m["tenant_customer_id"])),
                    )
                    if req.marketing_consent is not None:
                        set_marketing_consent(
                            tconn,
                            int(m["tenant_customer_id"]),
                            new_mc,
                            ip=ip,
                            channel="mobil uygulama profil",
                        )

    return {"status": "success", "user": _serialize_mobile_user(updated_user)}


@router.post("/push-token")
def mobile_register_push_token(
    req: PushTokenIn,
    user: dict[str, Any] = Depends(require_mobile_user),
):
    """iOS (APNs / Expo) ve Android (FCM / Expo) yerel bildirim jetonunu kaydeder."""
    tok = (req.push_token or "").strip()
    if len(tok) < 10 or len(tok) > 512:
        return JSONResponse({"status": "error", "message": "Geçersiz bildirim jetonu."}, status_code=400)
    plat = (req.platform or "ios").strip().lower()
    if plat not in ("ios", "android"):
        plat = "ios"
    now_iso = get_istanbul_now_iso()

    with get_platform_db(immediate=True) as conn:
        conn.execute(
            """
            INSERT INTO mobile_push_tokens (user_id, push_token, platform, active, created_at, updated_at)
            VALUES (?, ?, ?, 1, ?, ?)
            ON CONFLICT(push_token) DO UPDATE SET
                user_id = excluded.user_id,
                platform = excluded.platform,
                active = 1,
                updated_at = excluded.updated_at
            """,
            (user["id"], tok, plat, now_iso, now_iso),
        )
    return {"status": "success", "message": "Bildirim tercihiniz kaydedildi."}


@router.get("/account/export")
def mobile_export_account_data(user: dict[str, Any] = Depends(require_mobile_user)):
    """
    KVKK m.11 & GDPR Veri Taşınabilirliği:
    Kullanıcının merkezi hesabındaki ve üye olduğu tüm kafelerdeki verilerini tek JSON paketinde döner.
    """
    cafes_export: list[dict[str, Any]] = []
    phone_key = _effective_customer_phone(user)

    with get_platform_db() as pconn:
        memberships = pconn.execute(
            "SELECT tenant_id, tenant_customer_id, tenant_device_token, joined_at FROM user_tenant_memberships WHERE user_id = ?",
            (user["id"],),
        ).fetchall()

        for m in memberships:
            tenant = get_tenant_by_id(pconn, int(m["tenant_id"]))
            if not tenant:
                continue
            with tenant_context(tenant):
                with get_db() as tconn:
                    ok, data, _ = export_customer_data(
                        tconn,
                        raw_phone=phone_key if phone_key.startswith("+905") else "",
                        device_token=m["tenant_device_token"],
                    )
                    if not ok:
                        # Sentetik Apple kimliği için doğrudan kart özetini ekle
                        card = get_customer_card_data(tconn, int(m["tenant_customer_id"]))
                        data = {"card_summary": card}
                    cafes_export.append({
                        "cafe_slug": tenant["slug"],
                        "cafe_name": tenant["name"],
                        "joined_at": m["joined_at"],
                        "records": data,
                    })

    return {
        "status": "success",
        "exported_at": get_istanbul_now_iso(),
        "account": _serialize_mobile_user(user),
        "cafes": cafes_export,
    }


@router.delete("/account")
def mobile_delete_account(user: dict[str, Any] = Depends(require_mobile_user)):
    """
    Apple App Store Guideline 5.1.1(v) & Google Play Hesap Silme Zorunluluğu:
    Müşteri uygulama içinden hesabını sildiğinde:
    1) Üye olduğu TÜM kafelerin veritabanlarındaki kişisel verileri anında anonimleştirilir
       (kötüye kullanımı önleyen geri döndürülemez HMAC özeti KVKK Aydınlatma Metni uyarınca korunur).
    2) Tüm aktif mobil oturumları, bildirim jetonları ve kafe üyelik bağları silinir.
    3) Merkezi `mobile_users` kaydı anonimleştirilerek kapatılır.
    """
    now_iso = get_istanbul_now_iso()
    phone_key = _effective_customer_phone(user)

    with get_platform_db(immediate=True) as pconn:
        memberships = pconn.execute(
            "SELECT tenant_id, tenant_customer_id FROM user_tenant_memberships WHERE user_id = ?",
            (user["id"],),
        ).fetchall()

        for m in memberships:
            tenant = get_tenant_by_id(pconn, int(m["tenant_id"]))
            if not tenant:
                continue
            with tenant_context(tenant):
                with get_db(immediate=True) as tconn:
                    cust = tconn.execute(
                        "SELECT id, phone_e164, deleted_at FROM customers WHERE id = ?",
                        (int(m["tenant_customer_id"]),),
                    ).fetchone()
                    if cust and cust["deleted_at"] is None:
                        anonymize_customer(
                            tconn,
                            customer_id=int(cust["id"]),
                            phone_e164=str(cust["phone_e164"] or phone_key),
                            actor=f"mobile_user:{user['id']}",
                            reason="Mobil uygulama üzerinden hesap silme talebi (App Store / KVKK)",
                        )

        pconn.execute("DELETE FROM user_tenant_memberships WHERE user_id = ?", (user["id"],))
        pconn.execute("DELETE FROM mobile_push_tokens WHERE user_id = ?", (user["id"],))
        pconn.execute("UPDATE mobile_sessions SET revoked_at = ? WHERE user_id = ?", (now_iso, user["id"]))
        pconn.execute(
            """
            UPDATE mobile_users
            SET phone_e164 = NULL,
                email = NULL,
                apple_sub = NULL,
                full_name = ?,
                birth_date = NULL,
                marketing_consent = 0,
                deleted_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (f"silindi_{user['id']}", now_iso, now_iso, user["id"]),
        )

    return {
        "status": "success",
        "message": "Hesabınız ve tüm kişisel verileriniz kalıcı olarak silindi.",
    }


@router.get("/legal")
def mobile_legal_texts():
    """App Store & Play Store incelemesi ve kayıt ekranı için KVKK, Açık Rıza ve Kullanım Koşulları metinleri."""
    return {
        "status": "success",
        "kvkk_disclosure": KVKK_TEXT_V8,
        "marketing_consent": MARKETING_CONSENT_TEXT,
        "privacy_policy_url": "/gizlilik-politikasi",
        "account_deletion_info": (
            "Kullanıcılar uygulama içindeki Profil > Hesabımı ve Verilerimi Sil menüsünden "
            "destek ekibiyle iletişime geçmeye gerek kalmadan hesaplarını anında silebilir."
        ),
    }


@legal_page_router.get("/gizlilik-politikasi")
@legal_page_router.get("/gizlilik-politikasi/")
def public_privacy_policy_page():
    """App Store Connect ve Google Play Console mağaza sayfasına eklenecek herkese açık Gizlilik Politikası URL'si."""
    paragraphs = "".join(f"<p>{line}</p>" for line in KVKK_TEXT_V8.split("\n\n") if line.strip())
    html = (
        "<!doctype html><html lang='tr'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Gizlilik Politikası ve KVKK Aydınlatma Metni</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;max-width:760px;margin:2rem auto;padding:0 1.25rem;"
        "line-height:1.65;color:#1f2937;background:#faf9f7}h1{color:#1E4D3F}</style></head><body>"
        "<h1>Gizlilik Politikası ve KVKK Aydınlatma Metni</h1>"
        f"{paragraphs}"
        "<hr><h2>Hesap ve Veri Silme (App Store & Google Play)</h2>"
        "<p>Uygulama içerisindeki <strong>Profil &rsaquo; Hesabımı ve Verilerimi Sil</strong> adımından hesabınızı ve "
        "tüm bağlı sadakat kayıtlarınızı anında, tek dokunuşla silebilirsiniz.</p>"
        "</body></html>"
    )
    return HTMLResponse(html, status_code=200)
