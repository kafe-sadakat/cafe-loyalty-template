"""
OTP_MODE=always (docs/OTP.md): yeni kayıt da telefon numarasına giden SMS koduyla doğrulanmadan oluşturulmaz.
Kayıtlı numara + bağlı olmayan cihaz kuralı (new_device) aynen geçerlidir; zaten bağlı cihaz kod istemez.
"""
import re
from datetime import datetime, timedelta

import pytest
from starlette.testclient import TestClient

from app.config import validate_otp_config
from app.db import get_db
from app.main import app
from app.services import otp as otp_service
from app.services import otp_providers
from app.services.stamp_codes import create_stamp_code
from app.utils import ISTANBUL_TZ, get_istanbul_now

PHONE = "0532 480 00 34"
PHONE_E164 = "+905324800034"
SIGNUP = {"phone": PHONE, "full_name": "Ayşe Yılmaz", "kvkk_read": True}


class FakeProvider:
    def __init__(self):
        self.sent = []

    def send(self, phone_e164, text):
        self.sent.append((phone_e164, text))

    @property
    def last_code(self):
        return re.search(r"(\d{6})", self.sent[-1][1]).group(1)


class Clock:
    def __init__(self):
        today = get_istanbul_now()
        self.now = datetime(today.year, today.month, today.day, 12, 0, tzinfo=ISTANBUL_TZ)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now = self.now + timedelta(seconds=seconds)


@pytest.fixture
def sms(monkeypatch):
    monkeypatch.setenv("OTP_MODE", "always")
    monkeypatch.setenv("OTP_PROVIDER", "console")
    monkeypatch.setenv("OTP_ALLOW_CONSOLE", "1")
    fake = FakeProvider()
    monkeypatch.setitem(otp_providers.PROVIDERS, "console", lambda: fake)
    return fake


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(otp_service, "_now", c)
    return c


def _device(ip="testclient"):
    return TestClient(app, base_url="https://testserver", client=(ip, 50000))


def _customer(phone_e164=PHONE_E164):
    with get_db() as conn:
        row = conn.execute("SELECT id, display_name FROM customers WHERE phone_e164 = ?", (phone_e164,)).fetchone()
        return dict(row) if row else None


def _stamp_count(phone_e164=PHONE_E164):
    with get_db() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM stamps s JOIN customers c ON c.id = s.customer_id "
            "WHERE c.phone_e164 = ? AND s.voided_at IS NULL", (phone_e164,),
        ).fetchone()[0]


def _other(code):
    return "000000" if code != "000000" else "111111"


def _signup(client, sms):
    r = client.post("/api/auth/login", json=SIGNUP).json()
    assert r["status"] == "otp_required", r
    r = client.post("/api/auth/login", json={**SIGNUP, "otp_challenge_id": r["challenge_id"],
                                             "otp_code": sms.last_code}).json()
    assert r["status"] == "success", r
    return r["device_token"]


def test_new_registration_requires_sms_code_before_account_exists(sms, clock):
    c = _device()
    r = c.post("/api/auth/login", json=SIGNUP).json()
    assert r["status"] == "otp_required", r
    assert r["masked_phone"] == "+90 5** *** ** 34"
    assert "device_token" not in r
    assert _customer() is None                           # kod doğrulanmadan müşteri OLUŞMAZ
    assert len(sms.sent) == 1 and sms.sent[0][0] == PHONE_E164

    r = c.post("/api/auth/login", json={**SIGNUP, "otp_challenge_id": r["challenge_id"],
                                        "otp_code": sms.last_code}).json()
    assert r["status"] == "success" and r["device_token"]
    assert _customer()["display_name"] == "Ayşe Yılmaz"  # ad-soyad + doğrulanmış telefonla kayıt


def test_wrong_code_creates_no_account(sms, clock):
    c = _device()
    r = c.post("/api/auth/login", json=SIGNUP).json()
    r = c.post("/api/auth/login", json={**SIGNUP, "otp_challenge_id": r["challenge_id"],
                                        "otp_code": _other(sms.last_code)}).json()
    assert r["status"] == "otp_invalid" and r["attempts_left"] == 2
    assert _customer() is None


def test_incomplete_form_sends_no_sms(sms, clock):
    # Aydınlatma metni onayı yok → kayıt reddedilir, boşuna SMS gitmez
    r = _device().post("/api/auth/login", json={"phone": PHONE, "full_name": "Ayşe Yılmaz"}).json()
    assert r["status"] != "otp_required"
    assert sms.sent == [] and _customer() is None


def test_linked_device_is_not_asked_again(sms, clock):
    c = _device()
    token = _signup(c, sms)
    sent = len(sms.sent)
    r = c.post("/api/auth/login", json={"phone": PHONE, "device_token": token}).json()
    assert r["status"] == "success" and r["device_token"] == token
    assert len(sms.sent) == sent


def test_registered_and_new_numbers_get_the_same_neutral_answer(sms, clock):
    _signup(_device(), sms)
    known = _device("10.0.0.2").post("/api/auth/login", json={"phone": PHONE}).json()
    fresh = _device("10.0.0.3").post(
        "/api/auth/login", json={"phone": "0532 480 00 56", "full_name": "Ali Kaya", "kvkk_read": True}).json()
    assert known["status"] == fresh["status"] == "otp_required"
    assert "başka bir cihazda" not in known["message"]
    # Numaranın kayıtlı olup olmadığı metinden anlaşılmaz
    assert known["message"].replace(known["masked_phone"], "#") == fresh["message"].replace(fresh["masked_phone"], "#")


def test_cookieless_app_registers_and_gets_stamp_after_code(sms, clock):
    with get_db(immediate=True) as conn:
        code = create_stamp_code(conn, created_by="test")["code"]
    app_client = _device()
    body = {"claim_token": "/d/" + code, **SIGNUP}
    r = app_client.post("/api/claim", json=body).json()
    assert r["status"] == "otp_required", r
    assert _customer() is None
    app_client.cookies.clear()          # yerel uygulama sadakat_stamp_hold çerezini saklamaz
    r = app_client.post("/api/claim", json={**body, "otp_challenge_id": r["challenge_id"],
                                            "otp_code": sms.last_code}).json()
    assert r["status"] == "success", r
    assert r["device_token"] and _customer() is not None and _stamp_count() >= 1


def test_new_device_mode_keeps_signup_without_code(monkeypatch):
    monkeypatch.setenv("OTP_MODE", "new_device")
    monkeypatch.setenv("OTP_PROVIDER", "console")
    monkeypatch.setenv("OTP_ALLOW_CONSOLE", "1")
    fake = FakeProvider()
    monkeypatch.setitem(otp_providers.PROVIDERS, "console", lambda: fake)
    r = _device().post("/api/auth/login", json=SIGNUP).json()
    assert r["status"] == "success" and fake.sent == []


def test_config_accepts_always_but_requires_a_provider(monkeypatch):
    monkeypatch.setenv("OTP_MODE", "always")
    monkeypatch.delenv("OTP_PROVIDER", raising=False)
    with pytest.raises(RuntimeError, match="OTP_MODE=always için OTP_PROVIDER"):
        validate_otp_config()
    monkeypatch.setenv("OTP_PROVIDER", "console")
    monkeypatch.setenv("OTP_ALLOW_CONSOLE", "1")
    validate_otp_config()
