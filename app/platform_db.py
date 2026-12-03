"""
SaaS Merkezi Platform Veritabanı (`platform.db`).

Bu modül:
1. İşletme / Kafe kayıtlarını (`tenants`), abonelik paketlerini (`subscription_plans`) ve ödeme/fatura
   olaylarını (`billing_events` — idempotent webhook işleme) yönetir.
2. Her yeni kafe için fiziksel olarak izole bir SQLite veritabanı (`data/tenants/{slug}.db`) kurar,
   müdür hesabını, sadakat kurallarını ve gizli Damga QR token'ını hazırlar.
3. Mobil uygulama kullanıcılarının (`mobile_users`), oturumlarının (`mobile_sessions`), bildirim
   jetonlarının (`mobile_push_tokens`) ve kafelere üyelik köprülerinin (`user_tenant_memberships`)
   merkezi kaydını tutar.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any, Generator, Optional

import app.config as app_config
from app.db import init_db, set_setting
from app.services.accounts import MIN_PASSWORD_LEN, is_legacy_default_password
from app.services.staff import hash_password, verify_password
from app.services.stamp_codes import stamp_qr_token
from app.tenancy import (
    compute_effective_subscription_status,
    is_tenant_operational,
    is_valid_slug,
    slugify_cafe_name,
)
from app.utils import get_istanbul_now, get_istanbul_now_iso, normalize_phone

TRIAL_DAYS = 14
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,180}\.[^@\s]{2,24}$")
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULT_PLANS: list[dict[str, Any]] = [
    {
        "code": "starter",
        "name": "Başlangıç Paketi",
        "monthly_price_try": 499.0,
        "yearly_price_try": 4990.0,
        "max_customers": 500,
        "max_staff": 2,
        "push_enabled": 0,
        "nfc_enabled": 0,
        "reports_enabled": 0,
        "features": [
            "500 aktif müşteriye kadar dijital sadakat kartı",
            "Tek kullanımlık güvenli Kasa QR damga sistemi",
            "2 personel / kasiyer hesabı",
            "Dijital menü ve kampanya vitrini",
            "Mobil uygulama mağaza dizininde listelenme",
        ],
    },
    {
        "code": "pro",
        "name": "Profesyonel Paket",
        "monthly_price_try": 999.0,
        "yearly_price_try": 9990.0,
        "max_customers": 5000,
        "max_staff": 10,
        "push_enabled": 1,
        "nfc_enabled": 1,
        "reports_enabled": 1,
        "features": [
            "5.000 aktif müşteriye kadar dijital sadakat kartı",
            "NTAG 424 DNA kriptografik NFC + Canlı Kasa QR Ekranı",
            "10 personel hesabı ve denetim günlükleri",
            "Hedefli Push Bildirim kampanyaları",
            "Excel (.xlsx) ve PDF performans raporları",
            "VIP Seviye (Bronz / Gümüş / Altın) rozet sistemi",
        ],
    },
    {
        "code": "enterprise",
        "name": "Zincir & Kurumsal Paket",
        "monthly_price_try": 2499.0,
        "yearly_price_try": 24990.0,
        "max_customers": 100000,
        "max_staff": 100,
        "push_enabled": 1,
        "nfc_enabled": 1,
        "reports_enabled": 1,
        "features": [
            "100.000 müşteriye kadar sınırsız büyüme",
            "Çoklu şube ve 100 personel hesabı",
            "Tüm NFC, Canlı Kasa Ekranı, Push ve Anti-Fraud modülleri",
            "Öncelikli teknik destek ve özel kampanya kurguları",
        ],
    },
]


def get_platform_connection(db_path: Any = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path is not None else Path(app_config.PLATFORM_DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def get_platform_db(immediate: bool = False, db_path: Any = None) -> Generator[sqlite3.Connection, None, None]:
    conn = get_platform_connection(db_path)
    try:
        if immediate:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_platform_db(db_path: Any = None) -> None:
    """Merkezi SaaS ve Mobil Uygulama tablolarını oluşturur, varsayılan abonelik paketlerini tohumlar."""
    Path(app_config.TENANTS_DIR).mkdir(parents=True, exist_ok=True)
    now_iso = get_istanbul_now_iso()

    with get_platform_db(immediate=True, db_path=db_path) as conn:
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS subscription_plans (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                monthly_price_try REAL NOT NULL,
                yearly_price_try REAL NOT NULL,
                max_customers INTEGER NOT NULL DEFAULT 500,
                max_staff INTEGER NOT NULL DEFAULT 2,
                push_enabled INTEGER NOT NULL DEFAULT 0,
                nfc_enabled INTEGER NOT NULL DEFAULT 0,
                reports_enabled INTEGER NOT NULL DEFAULT 0,
                features_json TEXT NOT NULL DEFAULT '[]',
                active INTEGER NOT NULL DEFAULT 1
            );
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS tenants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                accent_color TEXT NOT NULL DEFAULT '#1E4D3F',
                reward_name TEXT NOT NULL DEFAULT '1 İkram Kahve',
                stamp_target INTEGER NOT NULL DEFAULT 5,
                logo_url TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                district TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '',
                latitude REAL NULL,
                longitude REAL NULL,
                owner_name TEXT NOT NULL,
                owner_email TEXT UNIQUE NOT NULL COLLATE NOCASE,
                owner_phone TEXT NOT NULL,
                owner_password_hash TEXT NOT NULL,
                plan_code TEXT NOT NULL DEFAULT 'starter',
                subscription_status TEXT NOT NULL DEFAULT 'trial',
                billing_cycle TEXT NOT NULL DEFAULT 'monthly',
                trial_ends_at TEXT NULL,
                current_period_end TEXT NULL,
                external_customer_id TEXT NULL,
                external_subscription_id TEXT NULL,
                db_filename TEXT NOT NULL,
                active_listed INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (plan_code) REFERENCES subscription_plans(code)
            );
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS billing_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                tenant_id INTEGER NOT NULL,
                provider TEXT NOT NULL,
                event_type TEXT NOT NULL,
                amount_try REAL NOT NULL DEFAULT 0,
                currency TEXT NOT NULL DEFAULT 'TRY',
                payload_json TEXT NOT NULL,
                processed_at TEXT NOT NULL,
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE
            );
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS mobile_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone_e164 TEXT UNIQUE NULL,
                email TEXT UNIQUE NULL COLLATE NOCASE,
                apple_sub TEXT UNIQUE NULL,
                full_name TEXT NOT NULL,
                kvkk_accepted_at TEXT NOT NULL,
                kvkk_ip TEXT NULL,
                marketing_consent INTEGER NOT NULL DEFAULT 0,
                marketing_consent_at TEXT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT NULL
            );
        """)
        mobile_user_columns = {row["name"] for row in cur.execute("PRAGMA table_info(mobile_users)")}
        if "birth_date" not in mobile_user_columns:
            cur.execute("ALTER TABLE mobile_users ADD COLUMN birth_date TEXT NULL")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS mobile_otps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone_e164 TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                consumed_at TEXT NULL,
                created_at TEXT NOT NULL
            );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_mobile_otps_phone ON mobile_otps(phone_e164, created_at);")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS mobile_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                refresh_token_hash TEXT UNIQUE NOT NULL,
                device_name TEXT NOT NULL DEFAULT '',
                platform TEXT NOT NULL DEFAULT 'ios',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT NULL,
                FOREIGN KEY (user_id) REFERENCES mobile_users(id) ON DELETE CASCADE
            );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_mobile_sessions_user ON mobile_sessions(user_id);")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS mobile_push_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                push_token TEXT UNIQUE NOT NULL,
                platform TEXT NOT NULL DEFAULT 'ios',
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES mobile_users(id) ON DELETE CASCADE
            );
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_tenant_memberships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                tenant_id INTEGER NOT NULL,
                tenant_customer_id INTEGER NOT NULL,
                tenant_device_token TEXT NOT NULL,
                joined_at TEXT NOT NULL,
                last_visit_at TEXT NULL,
                UNIQUE(user_id, tenant_id),
                FOREIGN KEY (user_id) REFERENCES mobile_users(id) ON DELETE CASCADE,
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE
            );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_memberships_user ON user_tenant_memberships(user_id);")

        # Varsayılan abonelik paketlerini ekle/güncelle
        for p in DEFAULT_PLANS:
            cur.execute(
                """
                INSERT INTO subscription_plans
                    (code, name, monthly_price_try, yearly_price_try, max_customers, max_staff,
                     push_enabled, nfc_enabled, reports_enabled, features_json, active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(code) DO UPDATE SET
                    name = excluded.name,
                    monthly_price_try = excluded.monthly_price_try,
                    yearly_price_try = excluded.yearly_price_try,
                    max_customers = excluded.max_customers,
                    max_staff = excluded.max_staff,
                    push_enabled = excluded.push_enabled,
                    nfc_enabled = excluded.nfc_enabled,
                    reports_enabled = excluded.reports_enabled,
                    features_json = excluded.features_json
                """,
                (
                    p["code"],
                    p["name"],
                    p["monthly_price_try"],
                    p["yearly_price_try"],
                    p["max_customers"],
                    p["max_staff"],
                    p["push_enabled"],
                    p["nfc_enabled"],
                    p["reports_enabled"],
                    json.dumps(p["features"], ensure_ascii=False),
                ),
            )


def list_plans(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM subscription_plans WHERE active = 1 ORDER BY monthly_price_try ASC"
    ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["features"] = json.loads(item.pop("features_json", "[]") or "[]")
        item["push_enabled"] = bool(item["push_enabled"])
        item["nfc_enabled"] = bool(item["nfc_enabled"])
        item["reports_enabled"] = bool(item["reports_enabled"])
        out.append(item)
    return out


def _enrich_tenant(conn: sqlite3.Connection, row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    if not row:
        return None
    d = dict(row)
    d["db_path"] = str(Path(app_config.TENANTS_DIR) / d["db_filename"])
    d["effective_status"] = compute_effective_subscription_status(d)
    d["is_operational"] = is_tenant_operational(d)
    plan_row = conn.execute("SELECT * FROM subscription_plans WHERE code = ?", (d["plan_code"],)).fetchone()
    if plan_row:
        plan = dict(plan_row)
        plan["features"] = json.loads(plan.pop("features_json", "[]") or "[]")
        d["plan"] = plan
    else:
        d["plan"] = None
    return d


def get_tenant_by_slug(conn: sqlite3.Connection, slug: str) -> Optional[dict[str, Any]]:
    s = (slug or "").strip().lower()
    if not s:
        return None
    row = conn.execute("SELECT * FROM tenants WHERE slug = ?", (s,)).fetchone()
    return _enrich_tenant(conn, row)


def get_tenant_by_id(conn: sqlite3.Connection, tenant_id: int) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM tenants WHERE id = ?", (int(tenant_id),)).fetchone()
    return _enrich_tenant(conn, row)


def sync_tenant_branding_from_settings(pconn: sqlite3.Connection, tenant_slug: str, settings: dict[str, str]) -> None:
    """Müdür panelinden işletme adı/rengi/ödülü güncellendiğinde merkezi dizini de senkron tutar."""
    try:
        stamp_target = int(settings.get("stamp_target", "5") or 5)
    except ValueError:
        stamp_target = 5
    pconn.execute(
        """
        UPDATE tenants
        SET name = COALESCE(NULLIF(TRIM(?), ''), name),
            accent_color = COALESCE(NULLIF(TRIM(?), ''), accent_color),
            reward_name = COALESCE(NULLIF(TRIM(?), ''), reward_name),
            stamp_target = ?,
            logo_url = COALESCE(?, logo_url),
            updated_at = ?
        WHERE slug = ?
        """,
        (
            settings.get("business_name", ""),
            settings.get("accent_color", ""),
            settings.get("reward_name", ""),
            stamp_target,
            settings.get("logo_url", ""),
            get_istanbul_now_iso(),
            tenant_slug,
        ),
    )


def register_cafe_tenant(
    conn: sqlite3.Connection,
    *,
    business_name: str,
    owner_name: str,
    owner_email: str,
    owner_phone: str,
    manager_password: str,
    slug: Optional[str] = None,
    plan_code: str = "starter",
    accent_color: str = "#1E4D3F",
    reward_name: str = "1 İkram El Yapımı Kahve",
    stamp_target: int = 5,
    city: str = "",
    district: str = "",
    address: str = "",
    manager_username: str = "mudur",
) -> dict[str, Any]:
    """
    Yeni bir kafe işletmesi kaydeder, 14 günlük deneme aboneliğini başlatır ve izole SQLite veritabanını kurar.
    """
    bname = " ".join((business_name or "").split()).strip()
    if not (2 <= len(bname) <= 80):
        raise ValueError("İşletme adı 2 ile 80 karakter arasında olmalıdır.")

    oname = " ".join((owner_name or "").split()).strip()
    if not (3 <= len(oname) <= 60):
        raise ValueError("Yetkili adı soyadı en az 3 karakter olmalıdır.")

    email = (owner_email or "").strip().lower()
    if not EMAIL_RE.fullmatch(email):
        raise ValueError("Geçerli bir e-posta adresi giriniz.")

    phone_e164 = normalize_phone(owner_phone)

    pw = (manager_password or "").strip()
    if len(pw) < MIN_PASSWORD_LEN or is_legacy_default_password(pw):
        raise ValueError(f"Yönetici parolası en az {MIN_PASSWORD_LEN} karakter olmalı ve yaygın bir parola olmamalıdır.")

    mgr_user = (manager_username or "mudur").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,32}", mgr_user):
        raise ValueError("Yönetici kullanıcı adı 3-32 karakter (harf, rakam, nokta, tire) olmalıdır.")

    final_slug = (slug or "").strip().lower() or slugify_cafe_name(bname)
    if not is_valid_slug(final_slug):
        raise ValueError(
            "İşletme kısa adresi (slug) geçersiz veya ayrılmış bir ad. Lütfen yalnızca küçük harf, rakam ve tire kullanınız."
        )

    color = (accent_color or "#1E4D3F").strip()
    if not HEX_COLOR_RE.fullmatch(color):
        color = "#1E4D3F"

    reward = " ".join((reward_name or "1 İkram Kahve").split()).strip()[:80] or "1 İkram Kahve"
    target = max(2, min(20, int(stamp_target or 5)))

    plan_row = conn.execute("SELECT code FROM subscription_plans WHERE code = ? AND active = 1", (plan_code,)).fetchone()
    if not plan_row:
        raise ValueError("Geçersiz abonelik paketi seçildi.")

    if conn.execute("SELECT 1 FROM tenants WHERE slug = ?", (final_slug,)).fetchone():
        raise ValueError("Bu işletme adresi (slug) zaten kullanımda. Lütfen farklı bir kısa ad seçiniz.")
    if conn.execute("SELECT 1 FROM tenants WHERE LOWER(owner_email) = ?", (email,)).fetchone():
        raise ValueError("Bu e-posta adresiyle kayıtlı bir işletme zaten bulunuyor.")

    tenants_dir = Path(app_config.TENANTS_DIR)
    tenants_dir.mkdir(parents=True, exist_ok=True)
    db_filename = f"{final_slug}.db"
    tenant_db_path = tenants_dir / db_filename

    now = get_istanbul_now()
    now_iso = now.isoformat()
    trial_ends_iso = (now + timedelta(days=TRIAL_DAYS)).isoformat()
    pw_hash = hash_password(pw)

    # 1. Kafenin izole SQLite veritabanını kur ve özelleştir
    init_db(db_path=tenant_db_path)
    from app.db import get_db
    with get_db(immediate=True, db_path=tenant_db_path) as tconn:
        set_setting(tconn, "business_name", bname)
        set_setting(tconn, "accent_color", color)
        set_setting(tconn, "reward_name", reward)
        set_setting(tconn, "stamp_target", str(target))
        set_setting(tconn, "kvkk_controller", bname)
        if address.strip():
            set_setting(tconn, "kvkk_address", address.strip()[:250])
        set_setting(tconn, "kvkk_contact", email)

        # Varsayılan 'mudur' hesabını işletme sahibinin bilgileriyle güncelle
        tconn.execute("DELETE FROM admin_users WHERE role = 'manager'")
        tconn.execute(
            """
            INSERT INTO admin_users (username, password_hash, role, display_name, active, created_at, created_by)
            VALUES (?, ?, 'manager', ?, 1, ?, 'saas_onboarding')
            """,
            (mgr_user, pw_hash, oname, now_iso),
        )
        tconn.execute(
            "INSERT OR IGNORE INTO seals (token, label, active) VALUES ('qr', 'Ana Kasa Mührü', 1)"
        )
        qr_secret = stamp_qr_token(tconn)

    # 2. Merkezi platform.db kaydını oluştur
    cur = conn.execute(
        """
        INSERT INTO tenants (
            slug, name, accent_color, reward_name, stamp_target,
            city, district, address, owner_name, owner_email, owner_phone,
            owner_password_hash, plan_code, subscription_status, billing_cycle,
            trial_ends_at, current_period_end, db_filename, active_listed,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'trial', 'monthly', ?, ?, ?, 1, ?, ?)
        """,
        (
            final_slug,
            bname,
            color,
            reward,
            target,
            city.strip()[:60],
            district.strip()[:60],
            address.strip()[:250],
            oname,
            email,
            phone_e164,
            pw_hash,
            plan_code,
            trial_ends_iso,
            trial_ends_iso,
            db_filename,
            now_iso,
            now_iso,
        ),
    )
    tenant = get_tenant_by_id(conn, cur.lastrowid)
    assert tenant is not None
    tenant["manager_username"] = mgr_user
    tenant["stamp_qr_token"] = qr_secret
    tenant["urls"] = {
        "manager_panel": f"/t/{final_slug}/mudur",
        "staff_panel": f"/t/{final_slug}/personel",
        "login": f"/t/{final_slug}/giris",
        "customer_pwa": f"/t/{final_slug}/kart/",
        "guest_menu": f"/t/{final_slug}/misafir",
        "counter_stamp_qr": f"/t/{final_slug}/m/{qr_secret}",
    }
    return tenant


def authenticate_tenant_owner(conn: sqlite3.Connection, email_or_slug: str, password: str) -> Optional[dict[str, Any]]:
    ident = (email_or_slug or "").strip().lower()
    if not ident or not password:
        return None
    row = conn.execute(
        "SELECT * FROM tenants WHERE slug = ? OR LOWER(owner_email) = ? LIMIT 1",
        (ident, ident),
    ).fetchone()
    if not row:
        return None
    if not verify_password(password, row["owner_password_hash"]):
        return None
    return _enrich_tenant(conn, row)


def list_public_tenants(conn: sqlite3.Connection, search: str = "", city: str = "") -> list[dict[str, Any]]:
    """Mobil uygulama 'Kafeleri Keşfet' ekranı için aktif abonelikli işletmeleri listeler."""
    sql = "SELECT * FROM tenants WHERE active_listed = 1"
    params: list[Any] = []
    if city and city.strip():
        sql += " AND LOWER(city) = LOWER(?)"
        params.append(city.strip())
    if search and search.strip():
        q = f"%{search.strip()}%"
        sql += " AND (name LIKE ? COLLATE NOCASE OR district LIKE ? COLLATE NOCASE OR city LIKE ? COLLATE NOCASE)"
        params.extend([q, q, q])
    sql += " ORDER BY id DESC LIMIT 200"

    rows = conn.execute(sql, params).fetchall()
    result = []
    for r in rows:
        t = _enrich_tenant(conn, r)
        if t and t["is_operational"]:
            result.append({
                "id": t["id"],
                "slug": t["slug"],
                "name": t["name"],
                "accent_color": t["accent_color"],
                "reward_name": t["reward_name"],
                "stamp_target": t["stamp_target"],
                "logo_url": t["logo_url"],
                "city": t["city"],
                "district": t["district"],
                "address": t["address"],
                "latitude": t["latitude"],
                "longitude": t["longitude"],
            })
    return result


def process_billing_event(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    event_type: str,
    tenant_slug: str,
    plan_code: Optional[str] = None,
    billing_cycle: Optional[str] = None,
    provider: str = "iyzico",
    amount_try: float = 0.0,
    external_customer_id: Optional[str] = None,
    external_subscription_id: Optional[str] = None,
    raw_payload: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Ödeme sağlayıcısından (Iyzico / Stripe / PayTR) gelen abonelik olayını idempotent olarak işler.
    Aynı `event_id` ikinci kez gelirse değişikliği tekrarlamaz (`duplicate=True` döner).
    """
    eid = (event_id or "").strip()
    if not eid:
        raise ValueError("event_id zorunludur.")

    existing = conn.execute("SELECT id FROM billing_events WHERE event_id = ?", (eid,)).fetchone()
    if existing:
        tenant = get_tenant_by_slug(conn, tenant_slug)
        return {"status": "success", "duplicate": True, "tenant": tenant}

    tenant = get_tenant_by_slug(conn, tenant_slug)
    if not tenant:
        raise LookupError(f"İşletme bulunamadı: {tenant_slug}")

    now = get_istanbul_now()
    now_iso = now.isoformat()
    cycle = (billing_cycle or tenant["billing_cycle"] or "monthly").strip().lower()
    if cycle not in ("monthly", "yearly"):
        cycle = "monthly"

    new_plan = (plan_code or tenant["plan_code"] or "starter").strip().lower()
    if not conn.execute("SELECT 1 FROM subscription_plans WHERE code = ?", (new_plan,)).fetchone():
        new_plan = tenant["plan_code"]

    etype = (event_type or "").strip().lower()
    new_status = tenant["subscription_status"]
    new_period_end = tenant["current_period_end"]

    if etype in ("subscription.activated", "invoice.paid", "subscription.renewed"):
        days = 365 if cycle == "yearly" else 30
        new_status = "active"
        new_period_end = (now + timedelta(days=days)).isoformat()
    elif etype == "invoice.payment_failed":
        # 3 günlük tahsilat hoşgörü süresi (past_due: kasa çalışmaya devam eder, işletme sahibine uyarı çıkar)
        new_status = "past_due"
        new_period_end = (now + timedelta(days=3)).isoformat()
    elif etype == "subscription.canceled":
        new_status = "canceled"
    elif etype == "subscription.suspended":
        new_status = "suspended"
    else:
        raise ValueError(f"Desteklenmeyen abonelik olayı: {event_type}")

    conn.execute(
        """
        UPDATE tenants
        SET plan_code = ?,
            billing_cycle = ?,
            subscription_status = ?,
            current_period_end = ?,
            external_customer_id = COALESCE(?, external_customer_id),
            external_subscription_id = COALESCE(?, external_subscription_id),
            updated_at = ?
        WHERE id = ?
        """,
        (
            new_plan,
            cycle,
            new_status,
            new_period_end,
            external_customer_id,
            external_subscription_id,
            now_iso,
            tenant["id"],
        ),
    )

    conn.execute(
        """
        INSERT INTO billing_events (event_id, tenant_id, provider, event_type, amount_try, currency, payload_json, processed_at)
        VALUES (?, ?, ?, ?, ?, 'TRY', ?, ?)
        """,
        (
            eid,
            tenant["id"],
            (provider or "iyzico")[:40],
            etype,
            float(amount_try or 0.0),
            json.dumps(raw_payload or {}, ensure_ascii=False),
            now_iso,
        ),
    )

    updated = get_tenant_by_id(conn, tenant["id"])
    return {"status": "success", "duplicate": False, "tenant": updated}
