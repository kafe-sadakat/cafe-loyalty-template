"""
SaaS Çoklu İşletme (Multi-Tenancy), Kiracı İzolasyonu, Oturum Ayrımı ve Abonelik / Webhook Testleri.
"""
import json

from app.routes.saas import sign_billing_webhook_payload


def _register_sample_cafe(client, slug="moda-roastery", name="Moda Roastery", email="info@modaroastery.com", phone="05324445566"):
    resp = client.post(
        "/api/saas/register-cafe",
        json={
            "business_name": name,
            "owner_name": "Murat Yılmaz",
            "owner_email": email,
            "owner_phone": phone,
            "manager_password": "Guclu-Parola-2026!",
            "slug": slug,
            "plan_code": "pro",
            "accent_color": "#2B5B44",
            "reward_name": "1 İkram V60 Kahve",
            "stamp_target": 6,
            "city": "İstanbul",
            "district": "Kadıköy",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_saas_plans_and_cafe_onboarding(client):
    plans_resp = client.get("/api/saas/plans")
    assert plans_resp.status_code == 200
    plans = plans_resp.json()["plans"]
    assert {p["code"] for p in plans} == {"starter", "pro", "enterprise"}

    reg = _register_sample_cafe(client)
    assert reg["status"] == "success"
    assert reg["tenant"]["slug"] == "moda-roastery"
    assert reg["tenant"]["effective_status"] == "trial"
    assert reg["tenant"]["is_operational"] is True
    assert reg["urls"]["manager_panel"] == "/t/moda-roastery/mudur"

    # Aynı slug veya e-posta ikinci kez kaydedilemez
    dup = client.post(
        "/api/saas/register-cafe",
        json={
            "business_name": "Başka Kafe",
            "owner_name": "Ali Demir",
            "owner_email": "info@modaroastery.com",
            "owner_phone": "05337778899",
            "manager_password": "Guclu-Parola-2026!",
            "slug": "baska-kafe",
        },
    )
    assert dup.status_code == 400


def test_strict_tenant_data_and_cookie_isolation(client):
    """Kafe A ve Kafe B veritabanları ve müdür oturum çerezleri birbirine ASLA erişemez."""
    _register_sample_cafe(client, slug="kafe-alfa", name="Kafe Alfa", email="alfa@example.com", phone="05324445561")
    _register_sample_cafe(client, slug="kafe-beta", name="Kafe Beta", email="beta@example.com", phone="05324445562")

    # Her iki kafenin müşteri ana verisi kendi markasını dönmeli
    alfa_home = client.get("/t/kafe-alfa/api/home-data").json()
    beta_home = client.get("/t/kafe-beta/api/home-data").json()
    assert alfa_home["business_name"] == "Kafe Alfa"
    assert beta_home["business_name"] == "Kafe Beta"

    # Kafe Alfa müdürü giriş yapar
    login_resp = client.post(
        "/t/kafe-alfa/panel/login",
        json={"username": "mudur", "password": "Guclu-Parola-2026!"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["status"] == "success"

    # Kafe Alfa yönetim uçlarına erişebilir ve ürün ekleyebilir
    prod_resp = client.post(
        "/t/kafe-alfa/api/admin/products/create",
        json={"name": "Alfa Espresso", "price": 95, "category": "Sıcak Kahveler"},
    )
    assert prod_resp.status_code == 200

    # AYNI çerezle Kafe Beta yönetim ucuna erişmeye çalışırsa 401 dönmelidir!
    cross_resp = client.get("/t/kafe-beta/api/admin/products")
    assert cross_resp.status_code == 401

    # Kafe Beta'nın ürün listesinde Alfa Espresso görünmemelidir
    beta_products = client.get("/t/kafe-beta/api/home-data").json()["products"]
    assert all(p["name"] != "Alfa Espresso" for p in beta_products)


def test_billing_webhook_signature_idempotency_and_suspension_guard(client, monkeypatch):
    """
    1) İmzasız / sahte imzalı webhook reddedilir (401).
    2) Geçerli HMAC imzalı `invoice.paid` aboneliği `active` yapar; aynı `event_id` tekrarlanmaz (idempotent).
    3) Abonelik `suspended` yapıldığında damga/yönetim yazma uçları 402 Payment Required dönerken,
       müşterinin KVKK veri silme / dışa aktarma uçları açık kalır.
    """
    monkeypatch.setenv("PLATFORM_ADMIN_KEY", "Super-Gizli-Platform-Anahtari-2026")
    _register_sample_cafe(client, slug="bomonti-kahve", name="Bomonti Kahve", email="bomonti@example.com")

    # Müşteri kaydı oluştur (aktifken)
    reg_cust = client.post(
        "/t/bomonti-kahve/api/card-lookup",
        json={
            "phone": "05356789123",
            "full_name": "Zeynep Kaya",
            "kvkk_read": True,
            "marketing_consent": False,
        },
    )
    assert reg_cust.status_code == 200
    assert reg_cust.json()["status"] == "success"

    # Sahte imzalı webhook reddedilmeli
    bad_wh = client.post(
        "/api/saas/billing/webhook",
        content=b'{"event_id":"ev_1","event_type":"invoice.paid","tenant_slug":"bomonti-kahve"}',
        headers={"Content-Type": "application/json", "X-Webhook-Signature": "deadbeef"},
    )
    assert bad_wh.status_code == 401

    # Geçerli imzalı ödeme webhook'u
    payload_bytes = json.dumps({
        "event_id": "evt_iyzico_001",
        "event_type": "invoice.paid",
        "tenant_slug": "bomonti-kahve",
        "plan_code": "pro",
        "billing_cycle": "yearly",
        "provider": "iyzico",
        "amount_try": 9990.0,
    }).encode("utf-8")
    sig = sign_billing_webhook_payload(payload_bytes)

    good_wh = client.post(
        "/api/saas/billing/webhook",
        content=payload_bytes,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": sig},
    )
    assert good_wh.status_code == 200
    body = good_wh.json()
    assert body["duplicate"] is False
    assert body["tenant"]["subscription_status"] == "active"
    assert body["tenant"]["billing_cycle"] == "yearly"

    # Aynı event_id tekrar gönderilirse idempotent olarak duplicate=True döner
    dup_wh = client.post(
        "/api/saas/billing/webhook",
        content=payload_bytes,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": sig},
    )
    assert dup_wh.status_code == 200
    assert dup_wh.json()["duplicate"] is True

    # Süper-admin işletmeyi askıya alır (suspended)
    susp = client.post(
        "/api/saas/admin/tenants/bomonti-kahve/status",
        json={"status": "suspended"},
        headers={"X-Platform-Admin-Key": "Super-Gizli-Platform-Anahtari-2026"},
    )
    assert susp.status_code == 200
    assert susp.json()["tenant"]["is_operational"] is False

    # Askıdaki işletmede damga talebi 402 Payment Required ile engellenmeli
    claim_blocked = client.post("/t/bomonti-kahve/api/claim", json={"claim_token": "qr"})
    assert claim_blocked.status_code == 402
    assert claim_blocked.json()["status"] == "subscription_inactive"

    # Ancak müşterinin KVKK veri indirme ve silme hakkı askıdaki işletmede dahi ÇALIŞMALIDIR!
    export_ok = client.post("/t/bomonti-kahve/api/me/export", json={"phone": "05356789123"})
    assert export_ok.status_code == 200
    assert export_ok.json()["status"] == "success"

    delete_ok = client.post("/t/bomonti-kahve/api/delete-my-data", json={"phone": "05356789123"})
    assert delete_ok.status_code == 200
    assert delete_ok.json()["status"] == "success"
