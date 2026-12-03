"""
Mobil Uygulama REST API (`/api/v1/mobile/*`) ve App Store / Google Play Uyumluluk Testleri:
- Telefon + OTP kimlik doğrulama ve Refresh Token rotasyonu
- Sign in with Apple (Guideline 4.8 — telefonsuz tam kullanım)
- Çoklu kafe keşfi, cüzdan (Wallet), VIP Tier (Bronz/Gümüş/Altın), evrensel kamera QR damga okutma ve ödül teslimi
- KVKK veri dışa aktarma ve Apple Guideline 5.1.1(v) tek tıkla çoklu-kafe hesap silme
"""
from datetime import datetime

from app.db import get_db, set_setting
from app.platform_db import get_platform_db, get_tenant_by_slug
from app.services import stamp_codes
from app.services import birthday as birthday_service
from app.services import loyalty as loyalty_service
from app.tenancy import tenant_context
from app.utils import hash_token


def _create_cafe(client, slug: str, name: str, email: str, phone: str, target: int = 3):
    r = client.post(
        "/api/saas/register-cafe",
        json={
            "business_name": name,
            "owner_name": "Kafe Sahibi",
            "owner_email": email,
            "owner_phone": phone,
            "manager_password": "Kafe-Parola-2026!",
            "slug": slug,
            "plan_code": "pro",
            "stamp_target": target,
            "city": "İstanbul",
            "district": "Beşiktaş",
        },
    )
    assert r.status_code == 200, r.text
    # Testlerde günlük limiti yükselterek ardışık damga kazanımını ve ödül açılışını doğrula
    with get_platform_db() as pconn:
        tenant = get_tenant_by_slug(pconn, slug)
    with tenant_context(tenant):
        with get_db(immediate=True) as tconn:
            set_setting(tconn, "daily_limit", "10")
            set_setting(tconn, "min_interval_minutes", "0")
            set_setting(tconn, "gift_requires_visit", "0")
            tconn.execute(
                "INSERT INTO staff_cards (token_hash, label, active) VALUES (?, ?, 1)",
                (hash_token("mobil_test_barista"), "Test Barista"),
            )
    return tenant


def test_mobile_otp_flow_wallet_scan_redeem_and_account_deletion(client, monkeypatch):
    monkeypatch.setenv("MOBILE_OTP_DEV_ECHO", "1")
    cafe1 = _create_cafe(client, "besiktas-brew", "Beşiktaş Brew", "b1@brew.com", "05326112233", target=3)
    cafe2 = _create_cafe(client, "nisantasi-roast", "Nişantaşı Roast", "b2@roast.com", "05326112234", target=5)

    # 1. OTP iste ve doğrula
    otp_req = client.post("/api/v1/mobile/auth/request-otp", json={"phone": "05328417392"})
    assert otp_req.status_code == 200
    otp_code = otp_req.json()["dev_otp_code"]

    # KVKK onayı olmadan yeni kayıt reddedilmeli
    no_kvkk = client.post(
        "/api/v1/mobile/auth/verify-otp",
        json={"phone": "05328417392", "code": otp_code, "full_name": "Deniz Arslan", "kvkk_read": False},
    )
    assert no_kvkk.status_code == 400
    assert no_kvkk.json()["status"] == "consent_required"

    # KVKK onayı ile kayıt başarılı olmalı
    ver = client.post(
        "/api/v1/mobile/auth/verify-otp",
        json={
            "phone": "05328417392",
            "code": otp_code,
            "full_name": "Deniz Arslan",
            "kvkk_read": True,
            "marketing_consent": True,
            "platform": "ios",
            "device_name": "iPhone 16 Pro",
        },
    )
    assert ver.status_code == 200, ver.text
    auth_data = ver.json()
    access_token = auth_data["access_token"]
    refresh_token = auth_data["refresh_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    # 2. Kafeleri keşfet
    cafes_resp = client.get("/api/v1/mobile/cafes", headers=headers)
    assert cafes_resp.status_code == 200
    slugs = {c["slug"] for c in cafes_resp.json()["cafes"]}
    assert {"besiktas-brew", "nisantasi-roast"}.issubset(slugs)

    # 3. Kafe 2'ye tek dokunuşla katıl (+1 hoş geldin damgası)
    join2 = client.post("/api/v1/mobile/cafes/nisantasi-roast/join", headers=headers)
    assert join2.status_code == 200
    assert join2.json()["card"]["current_stamps"] == 1

    # 4. Kafe 1'in kasasında üretilen tek kullanımlık canlı QR kodlarını mobil kameradan okut
    # (İlk okutmada Kafe 1'e otomatik üyelik + hoş geldin hediyesi (+1) + QR damgası (+1) = 2 damga;
    # ikinci okutmada 3/3 tamamlanıp ücretsiz kahve ödülü açılır!)
    for _ in range(2):
        with tenant_context(cafe1):
            with get_db(immediate=True) as tconn:
                live = stamp_codes.create_stamp_code(
                    tconn,
                    origin="screen",
                    base_url="https://sadakat.app",
                    base_path="/t/besiktas-brew",
                )
        scan_resp = client.post(
            "/api/v1/mobile/scan",
            json={"qr_data": live["url"]},
            headers=headers,
        )
        assert scan_resp.status_code == 200, scan_resp.text

    # 5. Tek Cüzdan (Wallet) kontrolü: 2 aktif kart ve Kafe 1'de 1 kullanılabilir ödül olmalı!
    wallet = client.get("/api/v1/mobile/wallet", headers=headers).json()
    assert wallet["summary"]["active_cards_count"] == 2
    assert wallet["summary"]["total_usable_rewards"] == 1
    assert wallet["global_tier"]["code"] == "bronze"

    # 6. Kafe 1'deki kazanılan kahve ödülünü kasiyer kartıyla kullan
    redeem = client.post(
        "/api/v1/mobile/cafes/besiktas-brew/redeem",
        json={"staff_token": "mobil_test_barista"},
        headers=headers,
    )
    assert redeem.status_code == 200, redeem.text
    assert redeem.json()["card"]["usable_rewards_count"] == 0

    # 7. Refresh token rotasyonu çalışmalı ve eski refresh token iptal olmalı
    ref = client.post("/api/v1/mobile/auth/refresh", json={"refresh_token": refresh_token})
    assert ref.status_code == 200
    new_access = ref.json()["access_token"]
    old_ref_again = client.post("/api/v1/mobile/auth/refresh", json={"refresh_token": refresh_token})
    assert old_ref_again.status_code == 401

    headers = {"Authorization": f"Bearer {new_access}"}

    # 8. KVKK Veri Dışa Aktarma (tüm kafeler dahil)
    exp = client.get("/api/v1/mobile/account/export", headers=headers)
    assert exp.status_code == 200
    assert len(exp.json()["cafes"]) == 2

    # 9. Apple Guideline 5.1.1(v) Uygulama İçi Hesap Silme: tüm kafelerde anonimleştirilmeli ve oturum düşmeli
    del_resp = client.delete("/api/v1/mobile/account", headers=headers)
    assert del_resp.status_code == 200

    # Silinen hesapla cüzdana erişim 401 dönmeli
    after_del = client.get("/api/v1/mobile/wallet", headers=headers)
    assert after_del.status_code == 401


def test_sign_in_with_apple_without_phone_and_privacy_page(client):
    """Apple ile Giriş Yap (Guideline 4.8) telefon numarası zorlamadan tam cüzdan deneyimi sunmalıdır."""
    _create_cafe(client, "kadikoy-drip", "Kadıköy Drip", "drip@kafe.com", "05326998877", target=4)

    apple_login = client.post(
        "/api/v1/mobile/auth/apple",
        json={
            "apple_sub": "001234.abcdef9876543210.1234",
            "email": "privaterelay@appleid.com",
            "full_name": "Ece Demir",
            "kvkk_read": True,
        },
    )
    assert apple_login.status_code == 200, apple_login.text
    headers = {"Authorization": f"Bearer {apple_login.json()['access_token']}"}

    join = client.post("/api/v1/mobile/cafes/kadikoy-drip/join", headers=headers)
    assert join.status_code == 200
    assert join.json()["card"]["display_name"] == "Ece Demir"

    # Mağaza incelemesi için herkese açık Gizlilik Politikası sayfası 200 OK dönmeli
    priv = client.get("/gizlilik-politikasi")
    assert priv.status_code == 200
    assert "KVKK" in priv.text
    assert "Hesabımı ve Verilerimi Sil" in priv.text


def test_mobile_birthday_is_locked_and_awarded_once_without_daily_limit(client, monkeypatch):
    monkeypatch.setenv("MOBILE_OTP_DEV_ECHO", "1")
    cafe = _create_cafe(client, "birthday-brew", "Birthday Brew", "birthday@brew.com", "05326112235", target=5)

    otp = client.post("/api/v1/mobile/auth/request-otp", json={"phone": "05328417393"}).json()
    auth = client.post(
        "/api/v1/mobile/auth/verify-otp",
        json={
            "phone": "05328417393",
            "code": otp["dev_otp_code"],
            "full_name": "Deniz Arslan",
            "kvkk_read": True,
            "platform": "ios",
        },
    )
    assert auth.status_code == 200, auth.text
    headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}

    join = client.post("/api/v1/mobile/cafes/birthday-brew/join", headers=headers)
    assert join.status_code == 200, join.text
    with tenant_context(cafe):
        with get_db(immediate=True) as conn:
            set_setting(conn, "daily_limit", "1")

    fixed_now = datetime.fromisoformat("2026-12-03T12:00:00+03:00")
    monkeypatch.setattr(birthday_service, "get_istanbul_now", lambda: fixed_now)
    monkeypatch.setattr(birthday_service, "get_istanbul_now_iso", lambda: fixed_now.isoformat())
    monkeypatch.setattr(loyalty_service, "get_istanbul_now", lambda: fixed_now)
    invalid = client.post("/api/v1/mobile/birthday", headers=headers, json={"birth_date": "31.02.1990"})
    assert invalid.status_code == 400
    assert invalid.json()["status"] == "error"

    saved = client.post("/api/v1/mobile/birthday", headers=headers, json={"birth_date": "01.12.1990"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["user"]["birth_date"] == "1990-12-01"
    assert "bir daha değiştirilemez" in saved.json()["message"]

    changed = client.post("/api/v1/mobile/birthday", headers=headers, json={"birth_date": "02.12.1990"})
    assert changed.status_code == 409
    assert changed.json()["status"] == "error"

    exported = client.get("/api/v1/mobile/account/export", headers=headers)
    assert exported.status_code == 200
    assert exported.json()["account"]["birth_date"] == "1990-12-01"
    assert exported.json()["cafes"][0]["records"]["profile"]["birth_date"] == "1990-12-01"

    first_wallet = client.get("/api/v1/mobile/wallet", headers=headers)
    second_wallet = client.get("/api/v1/mobile/wallet", headers=headers)
    assert first_wallet.status_code == second_wallet.status_code == 200
    assert first_wallet.json()["birthday_gift"]["message"] == "Doğum günün kutlu olsun, +1 damga"
    with tenant_context(cafe):
        with get_db() as conn:
            customer_id = join.json()["card"]["customer_id"]
            awarded = conn.execute(
                "SELECT COUNT(*) FROM stamps WHERE customer_id = ? AND source = 'birthday'",
                (customer_id,),
            ).fetchone()[0]
            assert awarded == 1
            card = loyalty_service.get_customer_card_data(conn, customer_id)
            assert card["today_stamps"] == 0

    deleted = client.delete("/api/v1/mobile/account", headers=headers)
    assert deleted.status_code == 200
    with tenant_context(cafe):
        with get_db() as conn:
            row = conn.execute("SELECT birth_date, deleted_at FROM customers WHERE id = ?", (customer_id,)).fetchone()
            assert row["birth_date"] is None
            assert row["deleted_at"] is not None
