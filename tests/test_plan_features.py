"""PLAN_FEATURES (docs/PLAN_FEATURES.md): abonelik planında olmayan özelliğin uçları 403, panel kilit kartı, NFC damgası yok.

Varsayılan (değişken yok / all): her şey açık — kendi sunucusunu kuran işletme etkilenmez.
"""
import pytest
from starlette.testclient import TestClient

from app import config as app_config
from app.db import get_db, set_setting
from app.main import app
from app.services import nfc_sun

MANAGER = {"username": "mudur", "password": "Test-Mudur-2026"}
CONSENT = {"kvkk_read": True}
META = bytes.fromhex("00112233445566778899AABBCCDDEEFF")
FILE = bytes.fromhex("F0E1D2C3B4A5968778695A4B3C2D1E0F")
UID = bytes.fromhex("04DE5F1EACC040")


def _client():
    return TestClient(app, base_url="https://testserver")


def _manager():
    m = _client()
    assert m.post("/panel/login", json=MANAGER).json()["status"] == "success"
    return m


def _member(phone="0532 400 00 11"):
    c = _client()
    assert c.post("/api/auth/login", json={"phone": phone, **CONSENT}).json()["status"] == "success"
    return c


def _nfc_ready():
    with get_db(immediate=True) as conn:
        set_setting(conn, "nfc_sdm_meta_key", META.hex().upper())
        set_setting(conn, "nfc_sdm_file_key", FILE.hex().upper())
        set_setting(conn, "daily_limit", "5")


def _stamp_count():
    with get_db() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM stamps WHERE voided_at IS NULL AND COALESCE(source, '') != 'welcome'"
        ).fetchone()[0]


def test_default_all_features_open(monkeypatch):
    monkeypatch.delenv("PLAN_FEATURES", raising=False)
    assert app_config.get_plan_features() == frozenset({"nfc", "push", "student", "reports"})
    m = _manager()
    assert m.get("/api/admin/reports/months").json()["status"] == "success"
    assert m.get("/api/admin/student-verifications").json()["status"] == "success"
    page = m.get("/mudur").text
    assert "data-plan-locked=" not in page and 'class="plan-lock" role' not in page
    data = _member().get("/api/home-data").json()
    assert data["plan_features"] == ["nfc", "push", "reports", "student"]


def test_none_locks_manager_endpoints_with_clear_message(monkeypatch):
    monkeypatch.setenv("PLAN_FEATURES", "none")
    m = _manager()
    checks = [
        m.get("/api/admin/reports/months"),
        m.get("/api/admin/reports/monthly-export?format=xlsx"),
        m.get("/api/admin/student-verifications"),
        m.get("/api/admin/push/preview"),
        m.post("/api/admin/push/send", json={"title": "Hafta sonu", "body": "Çift damga!", "audience": "all"}),
        m.post("/api/admin/nfc-tags/1", json={"label": "Kasa", "active": True}),
        m.post("/api/admin/stamp-security", json={"nfc_meta_key": META.hex().upper(), "nfc_file_key": FILE.hex().upper()}),
    ]
    for resp in checks:
        assert resp.status_code == 403, resp.request.url
        body = resp.json()
        assert body["error"] == "plan_feature" and "mevcut planınızda yok" in body["message"]
    # Basılı QR anahtarı plana bağlı değil: NFC anahtarı gönderilmeden kaydedilir
    assert m.post("/api/admin/stamp-security", json={"static_qr_stamps": False}).json()["message"] == "Kaydedildi."


def test_unauthenticated_still_gets_401_not_plan_message(monkeypatch):
    monkeypatch.setenv("PLAN_FEATURES", "none")
    assert _client().get("/api/admin/reports/months").status_code == 401


def test_panel_shows_lock_cards_and_upgrade_link(monkeypatch):
    monkeypatch.setenv("PLAN_FEATURES", "nfc")
    monkeypatch.setenv("PLAN_UPGRADE_URL", "https://hesap.ornek.test/hesap")
    page = _manager().get("/mudur").text
    for feature in ("push", "student", "reports"):
        assert f'data-plan-locked="{feature}"' in page
    assert 'data-plan-locked="nfc"' not in page
    assert "Bildirim kampanyaları</strong> mevcut planınızda yok" in page
    assert 'href="https://hesap.ornek.test/hesap"' in page
    assert 'const PLAN_FEATURES = new Set(["nfc"])' in page


def test_customer_student_upload_locked_and_home_data_lists_features(monkeypatch):
    monkeypatch.setenv("PLAN_FEATURES", "nfc,push")
    c = _member()
    resp = c.get("/api/me/student-verification")
    assert resp.status_code == 403 and resp.json()["feature"] == "student"
    up = c.post("/api/me/student-verification", files={"file": ("belge.pdf", b"%PDF-1.4 deneme", "application/pdf")})
    assert up.status_code == 403
    assert c.get("/api/home-data").json()["plan_features"] == ["nfc", "push"]


def test_nfc_tap_gives_no_stamp_when_plan_lacks_nfc(monkeypatch):
    monkeypatch.setenv("PLAN_FEATURES", "push,reports")
    _nfc_ready()
    c = _member()
    query = nfc_sun.build_query(META, FILE, UID, 10)
    page = c.get("/k/n?" + query)
    result = c.post("/api/claim", json={"claim_token": page.headers.get("x-claim-token")}).json()
    assert result["status"] == "nfc_unavailable" and "QR" in result["message"]
    assert _stamp_count() == 0

    monkeypatch.setenv("PLAN_FEATURES", "all")  # plan yükseltilince aynı etiket çalışır
    page = c.get("/k/n?" + nfc_sun.build_query(META, FILE, UID, 11))
    assert c.post("/api/claim", json={"claim_token": page.headers.get("x-claim-token")}).json()["status"] == "success"
    assert _stamp_count() == 1


def test_partial_plan_only_locks_missing_feature(monkeypatch):
    monkeypatch.setenv("PLAN_FEATURES", "push,student")
    m = _manager()
    assert m.get("/api/admin/push/preview").status_code == 200
    assert m.get("/api/admin/student-verifications").status_code == 200
    assert m.get("/api/admin/reports/months").status_code == 403


@pytest.mark.parametrize("value", ["nfc,fax", "hepsi", "all,none"])
def test_invalid_value_stops_startup(monkeypatch, value):
    monkeypatch.setenv("PLAN_FEATURES", value)
    with pytest.raises(RuntimeError, match="PLAN_FEATURES"):
        app_config.validate_plan_features()


@pytest.mark.parametrize("value", ["", "all", "none", "nfc, push ,REPORTS"])
def test_valid_values_accepted(monkeypatch, value):
    monkeypatch.setenv("PLAN_FEATURES", value)
    app_config.validate_plan_features()
