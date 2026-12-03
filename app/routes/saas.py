"""
B2B SaaS İşletme Kayıt, Abonelik Paketleri ve Ödeme Webhook API'si (`/api/saas/*`).

Not (App Store Guideline 3.1.1 / Google Play Billing Uyumu):
Bu uç noktalar YALNIZCA B2B kafe/işletme sahiplerinin web yönetim portalı üzerinden abonelik
başlatması ve yenilemesi içindir. Son kullanıcı mobil uygulamasında harici ödeme bağlantısı gösterilmez.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import auth as panel_auth
from app.config import PUBLIC_BASE_URL, get_billing_webhook_secret, get_platform_admin_key
from app.platform_db import (
    authenticate_tenant_owner,
    get_platform_db,
    get_tenant_by_slug,
    list_plans,
    process_billing_event,
    register_cafe_tenant,
)
from app.utils import check_rate_limit, get_istanbul_now_iso

router = APIRouter(prefix="/api/saas", tags=["SaaS"])


class CafeRegisterRequest(BaseModel):
    business_name: str
    owner_name: str
    owner_email: str
    owner_phone: str
    manager_password: str
    slug: Optional[str] = None
    plan_code: str = "starter"
    accent_color: str = "#1E4D3F"
    reward_name: str = "1 İkram El Yapımı Kahve"
    stamp_target: int = 5
    city: str = ""
    district: str = ""
    address: str = ""
    manager_username: str = "mudur"


class OwnerSubscriptionQuery(BaseModel):
    email_or_slug: str
    password: str


class CheckoutSessionRequest(BaseModel):
    email_or_slug: str
    password: str
    plan_code: str
    billing_cycle: str = "monthly"  # monthly | yearly
    provider: str = "iyzico"        # iyzico | stripe


class AdminStatusUpdate(BaseModel):
    status: str  # active | suspended | canceled | trial
    plan_code: Optional[str] = None
    extend_days: Optional[int] = None


def _public_tenant_summary(tenant: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": tenant["id"],
        "slug": tenant["slug"],
        "name": tenant["name"],
        "accent_color": tenant["accent_color"],
        "reward_name": tenant["reward_name"],
        "stamp_target": tenant["stamp_target"],
        "city": tenant["city"],
        "district": tenant["district"],
        "plan_code": tenant["plan_code"],
        "plan": tenant.get("plan"),
        "subscription_status": tenant["subscription_status"],
        "effective_status": tenant["effective_status"],
        "is_operational": tenant["is_operational"],
        "billing_cycle": tenant["billing_cycle"],
        "trial_ends_at": tenant["trial_ends_at"],
        "current_period_end": tenant["current_period_end"],
        "created_at": tenant["created_at"],
    }


@router.get("/plans")
def saas_list_plans():
    """Kafe işletmeleri için güncel abonelik paketlerini ve özellik limitlerini döner."""
    with get_platform_db() as conn:
        return {"status": "success", "plans": list_plans(conn), "currency": "TRY", "trial_days": 14}


@router.post("/register-cafe")
def saas_register_cafe(req: CafeRegisterRequest, request: Request):
    """
    Self-servis yeni kafe kaydı:
    14 günlük ücretsiz deneme başlatır, izole SQLite veritabanını kurar ve yönetim adreslerini döner.
    """
    ip = panel_auth.client_ip(request)
    if not check_rate_limit(f"saas_reg_{ip}", max_requests=10, window_seconds=3600):
        return JSONResponse(
            {"status": "error", "message": "Çok fazla kayıt denemesi yapıldı. Lütfen daha sonra tekrar deneyiniz."},
            status_code=429,
        )

    try:
        with get_platform_db(immediate=True) as conn:
            tenant = register_cafe_tenant(
                conn,
                business_name=req.business_name,
                owner_name=req.owner_name,
                owner_email=req.owner_email,
                owner_phone=req.owner_phone,
                manager_password=req.manager_password,
                slug=req.slug,
                plan_code=req.plan_code,
                accent_color=req.accent_color,
                reward_name=req.reward_name,
                stamp_target=req.stamp_target,
                city=req.city,
                district=req.district,
                address=req.address,
                manager_username=req.manager_username,
            )
    except ValueError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)

    return {
        "status": "success",
        "message": "İşletmeniz başarıyla oluşturuldu! 14 günlük ücretsiz deneme süreniz başladı.",
        "tenant": _public_tenant_summary(tenant),
        "manager_username": tenant["manager_username"],
        "urls": tenant["urls"],
    }


@router.post("/subscription/status")
def saas_subscription_status(req: OwnerSubscriptionQuery, request: Request):
    """İşletme sahibinin abonelik durumunu, kalan süresini ve fatura geçmişini döner."""
    ip = panel_auth.client_ip(request)
    if not check_rate_limit(f"saas_sub_status_{ip}", max_requests=20, window_seconds=60):
        return JSONResponse({"status": "error", "message": "Çok fazla istek yapıldı."}, status_code=429)

    with get_platform_db() as conn:
        tenant = authenticate_tenant_owner(conn, req.email_or_slug, req.password)
        if not tenant:
            return JSONResponse({"status": "error", "message": "İşletme bilgisi veya parola hatalı."}, status_code=401)
        events = [
            dict(r)
            for r in conn.execute(
                "SELECT event_id, provider, event_type, amount_try, currency, processed_at "
                "FROM billing_events WHERE tenant_id = ? ORDER BY id DESC LIMIT 24",
                (tenant["id"],),
            ).fetchall()
        ]
    return {
        "status": "success",
        "tenant": _public_tenant_summary(tenant),
        "billing_history": events,
    }


@router.post("/billing/checkout")
def saas_create_checkout(req: CheckoutSessionRequest, request: Request):
    """
    İşletme sahibi için B2B abonelik ödeme oturumu (Iyzico / Stripe checkout referansı) hazırlar.
    Canlı ödeme sağlayıcısı webhook'u geldiğinde `/api/saas/billing/webhook` aboneliği otomatik aktifleştirir.
    """
    ip = panel_auth.client_ip(request)
    if not check_rate_limit(f"saas_checkout_{ip}", max_requests=15, window_seconds=60):
        return JSONResponse({"status": "error", "message": "Çok fazla istek yapıldı."}, status_code=429)

    cycle = (req.billing_cycle or "monthly").strip().lower()
    if cycle not in ("monthly", "yearly"):
        return JSONResponse({"status": "error", "message": "Geçersiz fatura dönemi (monthly veya yearly olmalı)."}, status_code=400)

    provider = (req.provider or "iyzico").strip().lower()
    if provider not in ("iyzico", "stripe", "paytr"):
        return JSONResponse({"status": "error", "message": "Desteklenmeyen ödeme sağlayıcısı."}, status_code=400)

    with get_platform_db() as conn:
        tenant = authenticate_tenant_owner(conn, req.email_or_slug, req.password)
        if not tenant:
            return JSONResponse({"status": "error", "message": "İşletme bilgisi veya parola hatalı."}, status_code=401)
        plan = conn.execute(
            "SELECT * FROM subscription_plans WHERE code = ? AND active = 1", (req.plan_code.strip().lower(),)
        ).fetchone()
        if not plan:
            return JSONResponse({"status": "error", "message": "Geçersiz abonelik paketi."}, status_code=400)

    amount = float(plan["yearly_price_try"] if cycle == "yearly" else plan["monthly_price_try"])
    checkout_token = f"chk_{secrets.token_urlsafe(18)}"
    return {
        "status": "success",
        "checkout": {
            "checkout_token": checkout_token,
            "provider": provider,
            "tenant_slug": tenant["slug"],
            "plan_code": plan["code"],
            "plan_name": plan["name"],
            "billing_cycle": cycle,
            "amount_try": amount,
            "currency": "TRY",
            "webhook_url": f"{PUBLIC_BASE_URL}/api/saas/billing/webhook",
            "created_at": get_istanbul_now_iso(),
        },
    }


def sign_billing_webhook_payload(raw_body: bytes, secret: Optional[str] = None) -> str:
    key = (secret or get_billing_webhook_secret()).encode("utf-8")
    return hmac.new(key, raw_body, hashlib.sha256).hexdigest()


@router.post("/billing/webhook")
async def saas_billing_webhook(
    request: Request,
    x_webhook_signature: Optional[str] = Header(default=None, alias="X-Webhook-Signature"),
):
    """
    Ödeme sağlayıcısı (Iyzico / Stripe) abonelik bildirim ucu.
    HMAC-SHA256 (`X-Webhook-Signature`) doğrulaması zorunludur; imzasız veya geçersiz imzalı istekler reddedilir.
    """
    raw_body = await request.body()
    expected_sig = sign_billing_webhook_payload(raw_body)
    provided_sig = (x_webhook_signature or "").strip()

    if not provided_sig or not hmac.compare_digest(provided_sig.lower(), expected_sig.lower()):
        return JSONResponse({"status": "error", "message": "Geçersiz webhook imzası."}, status_code=401)

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "message": "Geçersiz JSON gövdesi."}, status_code=400)

    try:
        with get_platform_db(immediate=True) as conn:
            result = process_billing_event(
                conn,
                event_id=str(payload.get("event_id") or ""),
                event_type=str(payload.get("event_type") or ""),
                tenant_slug=str(payload.get("tenant_slug") or ""),
                plan_code=payload.get("plan_code"),
                billing_cycle=payload.get("billing_cycle"),
                provider=str(payload.get("provider") or "iyzico"),
                amount_try=float(payload.get("amount_try") or 0.0),
                external_customer_id=payload.get("external_customer_id"),
                external_subscription_id=payload.get("external_subscription_id"),
                raw_payload=payload,
            )
    except LookupError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)

    return {
        "status": "success",
        "duplicate": result["duplicate"],
        "tenant": _public_tenant_summary(result["tenant"]),
    }


def _require_platform_admin(admin_key: Optional[str]) -> None:
    expected = get_platform_admin_key()
    if not expected:
        raise HTTPException(status_code=403, detail="Platform süper-yönetici anahtarı yapılandırılmamış.")
    if not admin_key or not hmac.compare_digest(admin_key.strip().encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Geçersiz süper-yönetici anahtarı.")


@router.get("/admin/tenants")
def saas_admin_list_tenants(x_platform_admin_key: Optional[str] = Header(default=None, alias="X-Platform-Admin-Key")):
    """Platform sahibinin tüm kayıtlı kafeleri ve abonelik durumlarını izleme ucu."""
    _require_platform_admin(x_platform_admin_key)
    with get_platform_db() as conn:
        rows = conn.execute("SELECT slug FROM tenants ORDER BY id DESC").fetchall()
        tenants = [_public_tenant_summary(get_tenant_by_slug(conn, r["slug"])) for r in rows]
    return {"status": "success", "count": len(tenants), "tenants": tenants}


@router.post("/admin/tenants/{slug}/status")
def saas_admin_update_tenant_status(
    slug: str,
    req: AdminStatusUpdate,
    x_platform_admin_key: Optional[str] = Header(default=None, alias="X-Platform-Admin-Key"),
):
    """Platform sahibinin bir işletmeyi manuel aktifleştirme / askıya alma ucu."""
    _require_platform_admin(x_platform_admin_key)
    allowed = ("active", "suspended", "canceled", "trial")
    new_status = (req.status or "").strip().lower()
    if new_status not in allowed:
        return JSONResponse({"status": "error", "message": "Geçersiz durum."}, status_code=400)

    from datetime import timedelta
    from app.utils import get_istanbul_now

    with get_platform_db(immediate=True) as conn:
        tenant = get_tenant_by_slug(conn, slug)
        if not tenant:
            return JSONResponse({"status": "error", "message": "İşletme bulunamadı."}, status_code=404)
        now = get_istanbul_now()
        period_end = tenant["current_period_end"]
        if req.extend_days is not None:
            period_end = (now + timedelta(days=int(req.extend_days))).isoformat()
        plan_code = req.plan_code if req.plan_code else tenant["plan_code"]
        conn.execute(
            "UPDATE tenants SET subscription_status = ?, plan_code = ?, current_period_end = ?, updated_at = ? WHERE id = ?",
            (new_status, plan_code, period_end, now.isoformat(), tenant["id"]),
        )
        updated = get_tenant_by_slug(conn, slug)

    return {"status": "success", "tenant": _public_tenant_summary(updated)}
