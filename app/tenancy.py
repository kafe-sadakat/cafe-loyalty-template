"""
Çoklu İşletme (Multi-Tenant SaaS) Bağlam Yöneticisi ve ASGI Ara Katmanı.

Mimari:
- Her kafe fiziksel olarak izole bir SQLite veritabanına (`data/tenants/{slug}.db`) sahiptir (KVKK veri sorumlusu ayrımı +
  sıfır çapraz veri sızıntısı).
- Varsayılan (tek işletme / geriye uyumlu) kipte `current_tenant` None'dır ve `app.config.DB_PATH` kullanılır.
- `/t/{slug}/...` adresleri veya `X-Tenant-Slug: {slug}` başlığı geldiğinde ilgili kafenin veritabanı `ContextVar` ile
  yalnızca o isteğe bağlanır; abonelik süresi bitmiş veya askıya alınmış işletmelerde damga/kampanya/yönetim yazma
  işlemleri 402 Payment Required ile durdurulur, ancak müşterilerin KVKK veri indirme ve hesap silme hakları her koşulda
  açık kalır (Apple App Store Guideline 5.1.1 & KVKK m.11 uyumu).
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any, Generator, Optional

from fastapi.responses import HTMLResponse, JSONResponse

from app.utils import ISTANBUL_TZ, get_istanbul_now, parse_to_istanbul

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$")

RESERVED_SLUGS = frozenset({
    "api", "static", "uploads", "k", "t", "mudur", "yonetim", "personel", "giris",
    "kart", "ekran", "misafir", "indir", "m", "d", "n", "saas", "v1", "v2",
    "health", "admin", "login", "logout", "panel", "www", "app", "mobile",
})

_TR_MAP = str.maketrans({
    "ş": "s", "Ş": "s",
    "ğ": "g", "Ğ": "g",
    "ü": "u", "Ü": "u",
    "ö": "o", "Ö": "o",
    "ç": "c", "Ç": "c",
    "ı": "i", "İ": "i",
})

_current_tenant: ContextVar[Optional[dict[str, Any]]] = ContextVar("current_tenant", default=None)

# Aboneliği sona ermiş/askıdaki işletmede müşterinin KVKK hakları ve salt-okunur erişimi korunur;
# ticari operasyon uçları (yeni damga, kampanya, personel/ürün ekleme) 402 ile engellenir.
_ALLOWED_WHEN_INACTIVE_SUFFIXES = (
    "/api/delete-my-data",
    "/api/me/export",
    "/api/auth/logout",
    "/panel/login",
    "/panel/logout",
)


def slugify_cafe_name(raw: str) -> str:
    """İşletme adından URL-güvenli slug üretir (ör. 'Kahve Dükkanım Moda' -> 'kahve-dukkanim-moda')."""
    cleaned = (raw or "").translate(_TR_MAP).lower().strip()
    cleaned = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    return cleaned[:40].rstrip("-")


def is_valid_slug(slug: str) -> bool:
    s = (slug or "").strip().lower()
    return bool(SLUG_RE.fullmatch(s)) and s not in RESERVED_SLUGS


def get_current_tenant() -> Optional[dict[str, Any]]:
    return _current_tenant.get()


def get_current_tenant_slug() -> str:
    tenant = _current_tenant.get()
    return str(tenant["slug"]) if tenant and tenant.get("slug") else ""


def get_current_db_path() -> Optional[Path]:
    tenant = _current_tenant.get()
    if tenant and tenant.get("db_path"):
        return Path(tenant["db_path"])
    return None


@contextmanager
def tenant_context(tenant: Optional[dict[str, Any]]) -> Generator[Optional[dict[str, Any]], None, None]:
    """Servis katmanında veya mobil API'de belirli bir kafenin veritabanı bağlamına güvenli geçiş sağlar."""
    token = _current_tenant.set(tenant)
    try:
        yield tenant
    finally:
        _current_tenant.reset(token)


def compute_effective_subscription_status(tenant: dict[str, Any], now: Optional[datetime] = None) -> str:
    """
    Veritabanındaki `subscription_status` ve bitiş tarihlerine göre canlı abonelik durumunu hesaplar.
    Dönüş: 'active' | 'trial' | 'past_due' | 'expired' | 'suspended' | 'canceled'
    """
    now = (now or get_istanbul_now()).astimezone(ISTANBUL_TZ)
    raw_status = (tenant.get("subscription_status") or "trial").strip().lower()
    if raw_status in ("suspended", "canceled"):
        return raw_status

    if raw_status == "trial":
        ends = parse_to_istanbul(tenant.get("trial_ends_at") or "")
        if ends and now > ends:
            return "expired"
        return "trial"

    if raw_status in ("active", "past_due"):
        ends = parse_to_istanbul(tenant.get("current_period_end") or "")
        if ends and now > ends:
            return "expired"
        return raw_status

    return "expired"


def is_tenant_operational(tenant: dict[str, Any], now: Optional[datetime] = None) -> bool:
    """İşletme aktif olarak damga verebilir ve yönetim/kampanya işlemi yapabilir mi?"""
    eff = compute_effective_subscription_status(tenant, now=now)
    return eff in ("active", "trial", "past_due")


def _extract_tenant_from_path(path: str) -> tuple[Optional[str], str, str]:
    """
    `/t/{slug}/...` veya `/k/t/{slug}/...` yolunu ayrıştırır.
    Dönüş: (slug | None, yeni_yol, tenant_prefix)
    """
    prefix = ""
    working = path
    if working.startswith("/k/t/"):
        prefix = "/k"
        working = working[2:]  # '/t/...'
    if not working.startswith("/t/"):
        return None, path, ""

    rest = working[3:]  # '{slug}' veya '{slug}/...'
    slug, sep, remainder = rest.partition("/")
    slug = slug.strip().lower()
    if not slug:
        return None, path, ""
    new_path = f"{prefix}/{remainder}" if sep else (prefix or "/")
    return slug, new_path, f"/t/{slug}"


def _get_header(scope: dict, header_name: bytes) -> str:
    for k, v in scope.get("headers") or []:
        if k.lower() == header_name:
            return v.decode("latin-1", errors="ignore").strip()
    return ""


class TenancyMiddleware:
    """
    ASGI Çoklu İşletme Ara Katmanı:
    1) `/t/{slug}/...` adreslerini yakalar, kafenin DB bağlamını kurar ve iç yolu `/...` olarak yönlendirir
       (`/t/{slug}/static/...` dahil — böylece tüm PWA ve panel varlıkları sorunsuz çalışır).
    2) `/api/saas/*` ve `/api/v1/mobile/*` dışındaki uçlarda `X-Tenant-Slug` başlığı varsa ilgili kafenin DB bağlamını kurar.
    3) Aboneliği sona ermiş/askıya alınmış işletmelerde yazma (POST/PUT/PATCH/DELETE) işlemlerini (KVKK silme/indirme hariç)
       HTTP 402 ile durdurur.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "") or "/"

        # SaaS yönetim ve Mobil v1 API kendi kiracı doğrulamasını doğrudan yapar
        if path.startswith("/api/saas") or path.startswith("/api/v1/mobile"):
            await self.app(scope, receive, send)
            return

        slug, rewritten_path, tenant_prefix = _extract_tenant_from_path(path)
        header_slug = ""
        if not slug:
            header_slug = _get_header(scope, b"x-tenant-slug").lower()
            if header_slug:
                slug = header_slug

        if not slug:
            await self.app(scope, receive, send)
            return

        if not is_valid_slug(slug):
            resp = JSONResponse(
                {"status": "error", "message": "Geçersiz işletme adresi."},
                status_code=404,
            )
            await resp(scope, receive, send)
            return

        from app.platform_db import get_platform_db, get_tenant_by_slug
        with get_platform_db() as pconn:
            tenant = get_tenant_by_slug(pconn, slug)

        if not tenant:
            accept = _get_header(scope, b"accept")
            if "text/html" in accept and not rewritten_path.startswith("/api/"):
                resp = HTMLResponse(
                    "<!doctype html><html lang='tr'><meta charset='utf-8'><title>İşletme Bulunamadı</title>"
                    "<body style='font-family:sans-serif;padding:2rem;text-align:center'>"
                    "<h2>İşletme Bulunamadı</h2><p>Aradığınız sadakat programı mevcut değil veya kaldırılmış.</p></body></html>",
                    status_code=404,
                )
            else:
                resp = JSONResponse(
                    {"status": "error", "message": "İşletme bulunamadı."},
                    status_code=404,
                )
            await resp(scope, receive, send)
            return

        # Abonelik kontrolü: abonelik pasifse yazma işlemlerini (KVKK hakları ve giriş/çıkış hariç) engelle
        method = (scope.get("method") or "GET").upper()
        if method in ("POST", "PUT", "PATCH", "DELETE") and not is_tenant_operational(tenant):
            if not any(rewritten_path.endswith(sfx) for sfx in _ALLOWED_WHEN_INACTIVE_SUFFIXES):
                eff = compute_effective_subscription_status(tenant)
                resp = JSONResponse(
                    {
                        "status": "subscription_inactive",
                        "subscription_status": eff,
                        "message": (
                            "Bu işletmenin abonelik süresi sona ermiş veya askıya alınmıştır. "
                            "İşlemlere devam etmek için işletme panelinden aboneliğinizi yenileyiniz."
                        ),
                    },
                    status_code=402,
                )
                await resp(scope, receive, send)
                return

        if tenant_prefix:
            scope = dict(scope)
            scope["tenant_prefix"] = tenant_prefix
            scope["path"] = rewritten_path
            if "raw_path" in scope:
                scope["raw_path"] = rewritten_path.encode("utf-8")

        with tenant_context(tenant):
            await self.app(scope, receive, send)
