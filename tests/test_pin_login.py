"""
Telefonla girişte 4 haneli PIN — SMS göndermeden hesap koruması (docs/PIN.md).

- Yeni kayıt PIN belirlenmeden oluşmaz; zayıf PIN reddedilir; PIN düz yazılmaz.
- Kayıtlı numara yeni cihazdan → PIN; bağlı cihaz PIN istemez. 5 hatada 15 dakika kilit; IP başına toplam sınır.
- PIN'i olmayan eski hesap yeni cihazdan giremez → kasada / müdür panelinde sıfırlama → 15 dakika içinde yeni PIN.
- Girişli müşteri /api/me/pin ile PIN belirler / değiştirir (PIN'i varsa mevcut PIN istenir).
- PIN_MODE=auto: SMS doğrulaması (OTP) açıkken PIN istenmez.
"""
from datetime import timedelta

import pytest
from starlette.testclient import TestClient

from app.config import validate_otp_config
from app.db import get_db
from app.main import app
from app.services import pin as pin_service
from app.utils import get_istanbul_now

PHONE = "0532 480 00 77"
PHONE_E164 = "+905324800077"
CONSENT = {"kvkk_read": True}
GOOD_PIN = "4826"
STAFF_CREDS = {"username": "kasa1", "password": "Test-Kasa-2026"}
MANAGER_CREDS = {"username": "mudur", "password": "Test-Mudur-2026"}


class Clock:
    def __init__(self):
        self.now = get_istanbul_now()

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now = self.now + timedelta(seconds=seconds)


@pytest.fixture(autouse=True)
def pin_on(monkeypatch):
    monkeypatch.setenv("PIN_MODE", "required")


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(pin_service, "_now", c)
    return c


def _device(ip="testclient"):
    return TestClient(app, base_url="https://testserver", client=(ip, 50000))


def _login(client, phone=PHONE, **extra):
    return client.post("/api/auth/login", json={"phone": phone, **CONSENT, **extra}).json()


def _register(phone=PHONE, pin=GOOD_PIN):
    c = _device()
    r = _login(c, phone=phone, pin=pin)
    assert r["status"] == "success", r
    return c, r["device_token"]


def _panel(creds):
    c = TestClient(app, base_url="https://testserver")
    assert c.post("/panel/login", json=creds).json()["status"] == "success"
    return c


def _customer_id(phone_e164=PHONE_E164):
    with get_db() as conn:
        return conn.execute("SELECT id FROM customers WHERE phone_e164 = ?", (phone_e164,)).fetchone()[0]


def _customer_count():
    with get_db() as conn:
        return conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]


def _pin_row(cid):
    with get_db() as conn:
        return conn.execute("SELECT * FROM customer_pins WHERE customer_id = ?", (cid,)).fetchone()


# ------------------------------------------------------------------ yeni kayıt
def test_new_registration_requires_pin_and_creates_nothing_without_it():
    before = _customer_count()
    r = _login(_device())
    assert r["status"] == "pin_setup_required" and r["pin_length"] == 4
    assert "PIN" in r["message"] and "SMS gönderilmez" in r["message"]
    assert _customer_count() == before


@pytest.mark.parametrize("weak", ["1234", "4321", "0000", "7777", "123", "12345", "12a4", "١٢٣٤"])
def test_weak_or_malformed_pin_is_rejected_on_registration(weak):
    r = _login(_device(), pin=weak)
    assert r["status"] == "pin_weak", (weak, r)
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM customers WHERE phone_e164 = ?", (PHONE_E164,)).fetchone()[0] == 0


def test_registration_with_pin_stores_only_a_salted_hash():
    _register()
    row = _pin_row(_customer_id())
    assert row["pin_hash"].startswith("pbkdf2_sha256$") and GOOD_PIN not in row["pin_hash"]
    # Aynı PIN'li iki müşterinin özetleri farklıdır (müşteri başına tuz)
    _register(phone="0532 480 00 78")
    assert _pin_row(_customer_id("+905324800078"))["pin_hash"] != row["pin_hash"]


def test_consent_is_checked_before_pin():
    r = _device().post("/api/auth/login", json={"phone": PHONE}).json()
    assert r["status"] == "consent_required"


# ------------------------------------------------------------------ kayıtlı numara
def test_linked_device_needs_no_pin_but_new_device_does():
    c, token = _register()
    assert _login(c, device_token=token)["status"] == "success"
    r = _login(_device())
    assert r["status"] == "pin_required" and "başka bir cihazda" in r["message"]
    ok = _login(_device(), pin=GOOD_PIN)
    assert ok["status"] == "success" and ok["device_token"] != token


def test_card_lookup_and_identify_use_the_same_gate():
    _register()
    assert _device().post("/api/card-lookup", json={"phone": PHONE}).json()["status"] == "pin_required"
    assert _device().post("/api/me/identify", json={"phone": PHONE}).json()["status"] == "pin_required"
    assert _device().post("/api/card-lookup", json={"phone": PHONE, "pin": GOOD_PIN}).json()["status"] == "success"


def test_wrong_pin_counts_down_then_locks_for_15_minutes(clock):
    _register()
    for left in (4, 3, 2, 1):
        r = _login(_device(), pin="9999")
        assert r["status"] == "pin_invalid" and r["attempts_left"] == left
    r = _login(_device(), pin="9999")
    assert r["status"] == "pin_locked" and r["retry_after"] == 900
    # Kilitliyken doğru PIN de geçmez
    assert _login(_device(), pin=GOOD_PIN)["status"] == "pin_locked"
    clock.advance(901)
    assert _login(_device(), pin=GOOD_PIN)["status"] == "success"
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'pin_locked'").fetchone()[0] == 1


def test_correct_pin_resets_the_failure_counter():
    _register()
    _login(_device(), pin="9999")
    _login(_device(), pin="9999")
    assert _login(_device(), pin=GOOD_PIN)["status"] == "success"
    assert _pin_row(_customer_id())["failed_count"] == 0
    assert _login(_device(), pin="9999")["attempts_left"] == 4


def test_guessing_across_many_numbers_from_one_connection_is_stopped(monkeypatch):
    monkeypatch.setattr(pin_service, "IP_FAIL_LIMIT", 3)
    phones = [f"0532 480 01 {i:02d}" for i in range(4)]
    for p in phones:
        _register(phone=p)
    attacker = "203.0.113.9"
    for p in phones[:3]:
        assert _login(_device(attacker), phone=p, pin="9999")["status"] == "pin_invalid"
    r = _login(_device(attacker), phone=phones[3], pin=GOOD_PIN)
    assert r["status"] == "pin_locked"
    # Başka bağlantıdan müşterinin kendisi etkilenmez
    assert _login(_device("198.51.100.4"), phone=phones[3], pin=GOOD_PIN)["status"] == "success"


# ------------------------------------------------------------------ PIN'i olmayan eski hesap / kasada sıfırlama
def _legacy_account(monkeypatch):
    """PIN özelliğinden önce açılmış hesap: PIN satırı yok, cihaz bağlı."""
    monkeypatch.setenv("PIN_MODE", "off")
    c, token = _register(pin=None)
    monkeypatch.setenv("PIN_MODE", "required")
    return c, token


def test_legacy_account_without_pin_cannot_be_taken_over_from_a_new_device(monkeypatch):
    c, token = _legacy_account(monkeypatch)
    r = _login(_device(), pin="4826")
    assert r["status"] == "pin_not_set" and "kasada" in r["message"]
    # Kendi (bağlı) cihazı girmeye devam eder ve PIN belirleyebilir
    assert _login(c, device_token=token)["status"] == "success"
    home = c.get("/api/home-data", headers={"X-Device-Token": token}).json()
    assert home["pin_enabled"] is True and home["customer"]["pin_set"] is False
    res = c.post("/api/me/pin", json={"new_pin": GOOD_PIN, "device_token": token}).json()
    assert res["status"] == "success" and res["pin_set"] is True
    assert _login(_device(), pin=GOOD_PIN)["status"] == "success"


def test_staff_reset_opens_a_15_minute_window_for_a_new_pin(clock):
    _register()
    staff = _panel(STAFF_CREDS)
    card = staff.post("/api/staff/search", json={"q": "5324800077"}).json()["customers"][0]
    assert card["pin_enabled"] is True
    r = staff.post("/api/staff/pin-reset", json={"customer_id": card["id"]}).json()
    assert r["status"] == "success" and "15 dakika" in r["message"]
    # Eski PIN artık geçmez; yeni PIN belirlenir
    r = _login(_device())
    assert r["status"] == "pin_setup_required" and "sıfırlandı" in r["message"]
    assert _login(_device(), pin="1111")["status"] == "pin_weak"
    assert _login(_device(), pin="5937")["status"] == "success"
    assert _login(_device(), pin=GOOD_PIN)["status"] == "pin_invalid"
    assert _login(_device(), pin="5937")["status"] == "success"
    with get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action = 'pin_reset' AND actor LIKE 'staff:%'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM staff_audit_logs WHERE action = 'pin_reset'").fetchone()[0] == 1


def test_reset_window_expires(clock):
    _register()
    mgr = _panel(MANAGER_CREDS)
    cid = _customer_id()
    listing = mgr.get("/api/admin/customers").json()
    assert listing["pin_enabled"] is True and all(c["pin_enabled"] for c in listing["customers"])
    assert mgr.post(f"/api/admin/customers/{cid}/pin-reset").json()["status"] == "success"
    clock.advance(16 * 60)
    assert _login(_device(), pin="5937")["status"] == "pin_not_set"


def test_reset_endpoints_need_panel_login():
    _register()
    cid = _customer_id()
    assert _device().post(f"/api/admin/customers/{cid}/pin-reset").status_code == 401
    assert _device().post("/api/staff/pin-reset", json={"customer_id": cid}).status_code == 401
    assert _panel(STAFF_CREDS).post(f"/api/admin/customers/{cid}/pin-reset").status_code == 401


def test_customer_registered_at_the_counter_sets_pin_from_the_app(clock):
    staff = _panel(STAFF_CREDS)
    r = staff.post("/api/staff/register", json={"phone": PHONE, "display_name": "Kasa Müşterisi",
                                                "consent_confirmed": True}).json()
    assert r["status"] == "success" and "PIN" in r["message"]
    assert _login(_device())["status"] == "pin_setup_required"
    assert _login(_device(), pin="5937")["status"] == "success"


def test_counter_registration_window_also_expires(clock):
    staff = _panel(STAFF_CREDS)
    staff.post("/api/staff/register", json={"phone": PHONE, "consent_confirmed": True})
    clock.advance(16 * 60)
    assert _login(_device(), pin="5937")["status"] == "pin_not_set"


# ------------------------------------------------------------------ /api/me/pin
def test_changing_pin_requires_the_current_pin():
    c, token = _register()
    headers = {"X-Device-Token": token}
    assert c.post("/api/me/pin", json={"new_pin": "5937"}, headers=headers).json()["status"] == "pin_required"
    r = c.post("/api/me/pin", json={"new_pin": "5937", "current_pin": "9999"}, headers=headers).json()
    assert r["status"] == "pin_invalid" and r["attempts_left"] == 4
    weak = c.post("/api/me/pin", json={"new_pin": "1234", "current_pin": GOOD_PIN}, headers=headers).json()
    assert weak["status"] == "pin_weak"
    ok = c.post("/api/me/pin", json={"new_pin": "5937", "current_pin": GOOD_PIN}, headers=headers).json()
    assert ok["status"] == "success"
    assert _login(_device(), pin="5937")["status"] == "success"


def test_me_pin_needs_a_logged_in_phone_account():
    assert _device().post("/api/me/pin", json={"new_pin": "5937"}).json()["status"] == "device_not_found"


# ------------------------------------------------------------------ silme / kip
def test_deleting_the_account_removes_the_pin():
    c, token = _register()
    cid = _customer_id()
    res = c.post("/api/delete-my-data", json={"phone": PHONE}, headers={"X-Device-Token": token}).json()
    assert res["status"] == "success"
    assert _pin_row(cid) is None


def test_auto_mode_uses_pin_only_without_sms(monkeypatch):
    monkeypatch.setenv("PIN_MODE", "auto")
    monkeypatch.delenv("OTP_MODE", raising=False)
    assert pin_service.is_enabled() is True
    monkeypatch.setenv("OTP_MODE", "new_device")
    assert pin_service.is_enabled() is False
    monkeypatch.setenv("PIN_MODE", "required")
    assert pin_service.is_enabled() is True
    monkeypatch.setenv("PIN_MODE", "off")
    monkeypatch.delenv("OTP_MODE", raising=False)
    assert pin_service.is_enabled() is False


def test_invalid_pin_mode_stops_startup(monkeypatch):
    monkeypatch.setenv("PIN_MODE", "belki")
    with pytest.raises(RuntimeError, match="PIN_MODE"):
        validate_otp_config()


def test_pin_off_keeps_the_old_behaviour(monkeypatch):
    monkeypatch.setenv("PIN_MODE", "off")
    assert _login(_device())["status"] == "success"
    assert _login(_device())["status"] == "success"


def test_web_card_and_panels_have_pin_ui():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "app" / "templates"
    pwa = (root / "app_pwa.html").read_text(encoding="utf-8")
    assert 'id="pin-modal"' in pwa and "openPinDialog" in pwa and "isPinStatus(res.status)" in pwa
    assert "api/staff/pin-reset" in (root / "personel.html").read_text(encoding="utf-8")
    assert '"/pin-reset"' in (root / "mudur.html").read_text(encoding="utf-8")
