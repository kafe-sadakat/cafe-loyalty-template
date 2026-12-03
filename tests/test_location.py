"""docs/LOCATION.md — işletme konumu (il / ilçe / adres / iğne) + işletme türü; home-data ve /api/public-info."""
import json

import pytest
from starlette.testclient import TestClient

from app.db import get_db, set_setting
from app.main import MANAGER_CONTENT_SECURITY_POLICY, app
from app.services import location as loc

MANAGER = {"username": "mudur", "password": "Test-Mudur-2026"}
KADIKOY = {"city": "İstanbul", "district": "Kadıköy", "address": "Caferağa Mah. Moda Cad. No: 84",
           "lat": 40.9839, "lng": 29.0268, "sector": "food_coffee"}


def _manager():
    c = TestClient(app, base_url="https://testserver")
    assert c.post("/panel/login", json=MANAGER).json()["status"] == "success"
    return c


# ---------------------------------------------------------------- veri dosyası
def test_province_data_is_complete():
    data = loc.provinces()
    assert len(data) == 81
    assert [p["plaka"] for p in data] == list(range(1, 82))
    assert sum(len(p["ilceler"]) for p in data) == 973
    for p in data:
        assert len(set(p["ilceler"])) == len(p["ilceler"]), p["il"]
        assert loc.LAT_MIN <= p["lat"] <= loc.LAT_MAX and loc.LNG_MIN <= p["lng"] <= loc.LNG_MAX, p["il"]


# ---------------------------------------------------------------- doğrulama
def test_validate_accepts_full_location():
    v = loc.validate(**{k: KADIKOY[k] for k in ("city", "district", "address", "lat", "lng", "sector")})
    assert v == {
        "location_city": "İstanbul", "location_district": "Kadıköy",
        "location_address": "Caferağa Mah. Moda Cad. No: 84",
        "location_lat": "40.983900", "location_lng": "29.026800", "business_sector": "food_coffee",
    }


def test_validate_city_and_district_without_pin():
    v = loc.validate("Ankara", "Çankaya", "", None, None, "")
    assert v["location_city"] == "Ankara" and v["location_lat"] == "" and v["location_lng"] == ""


@pytest.mark.parametrize("args, msg", [
    (("Gotham", "Merkez", "", None, None, ""), "il seçin"),
    (("İstanbul", "", "", None, None, ""), "İlçe seçin"),
    (("İstanbul", "Çankaya", "", None, None, ""), "bağlı bir ilçe değil"),
    (("İstanbul", "Kadıköy", "", 40.98, None, ""), "birlikte"),
    (("İstanbul", "Kadıköy", "", 48.85, 2.35, ""), "Türkiye sınırları dışında"),
    (("İstanbul", "Kadıköy", "", "abc", "29", ""), "sayı"),
    (("İstanbul", "Kadıköy", "", None, None, "bar"), "türü geçersiz"),
])
def test_validate_rejects(args, msg):
    with pytest.raises(loc.LocationError) as exc:
        loc.validate(*args)
    assert msg in str(exc.value)


def test_validate_all_empty_clears_location_keeps_sector():
    v = loc.validate("", "", "", None, None, "local_shop")
    assert v["location_city"] == "" and v["location_lat"] == "" and v["business_sector"] == "local_shop"


def test_address_is_trimmed_and_capped():
    v = loc.validate("İzmir", "Konak", "  Kültür   Mah.\n 1382 Sk.  " + "x" * 400, None, None, "")
    assert v["location_address"].startswith("Kültür Mah. 1382 Sk. x")
    assert len(v["location_address"]) == loc.ADDRESS_MAX


def test_public_location_requires_city_and_district():
    assert loc.public_location({}) is None
    assert loc.public_location({"location_city": "İstanbul"}) is None
    out = loc.public_location({"location_city": "İstanbul", "location_district": "Kadıköy", "location_lat": "40.98"})
    assert out == {"city": "İstanbul", "district": "Kadıköy", "address": "", "lat": None, "lng": None}


# ---------------------------------------------------------------- müdür API'si
def test_manager_saves_and_reads_location():
    mgr = _manager()
    r = mgr.post("/api/admin/location", json=KADIKOY).json()
    assert r["status"] == "success", r
    assert r["location"]["district"] == "Kadıköy" and r["location"]["lat"] == pytest.approx(40.9839)
    got = mgr.get("/api/admin/location").json()["location"]
    assert got["city"] == "İstanbul" and got["sector"] == "food_coffee"
    assert {s["value"] for s in got["sectors"]} == {"food_coffee", "local_shop"}


def test_manager_invalid_location_is_not_saved():
    mgr = _manager()
    assert mgr.post("/api/admin/location", json=KADIKOY).json()["status"] == "success"
    bad = mgr.post("/api/admin/location", json={**KADIKOY, "district": "Çankaya"}).json()
    assert bad["status"] == "error" and "ilçe" in bad["message"]
    assert mgr.get("/api/admin/location").json()["location"]["district"] == "Kadıköy"  # eski değer korunur


def test_manager_can_clear_location():
    mgr = _manager()
    mgr.post("/api/admin/location", json=KADIKOY)
    r = mgr.post("/api/admin/location", json={"sector": "food_coffee"}).json()
    assert r["status"] == "success"
    assert r["location"]["city"] == "" and r["location"]["lat"] is None and r["location"]["sector"] == "food_coffee"


def test_location_endpoints_require_manager(client):
    assert client.get("/api/admin/location").status_code == 401
    assert client.post("/api/admin/location", json=KADIKOY).status_code == 401


def test_location_survives_restart_migration():
    """Eski 'address' anahtarını silen açılış temizliği yeni anahtarlara dokunmamalı."""
    from app.db import init_db
    mgr = _manager()
    mgr.post("/api/admin/location", json=KADIKOY)
    init_db()
    assert mgr.get("/api/admin/location").json()["location"]["address"] == KADIKOY["address"]


# ---------------------------------------------------------------- müşteri tarafı
def test_home_data_exposes_location_and_sector(client):
    info = client.get("/api/home-data").json()["info"]
    assert info["location"] is None and info["sector"] == ""
    _manager().post("/api/admin/location", json=KADIKOY)
    info = client.get("/api/home-data").json()["info"]
    assert info["sector"] == "food_coffee"
    assert info["location"] == {"city": "İstanbul", "district": "Kadıköy", "address": KADIKOY["address"],
                                "lat": pytest.approx(40.9839), "lng": pytest.approx(29.0268)}


def test_public_info_is_lean_and_public(client):
    _manager().post("/api/admin/location", json=KADIKOY)
    with get_db(immediate=True) as conn:
        set_setting(conn, "logo_url", "static/uploads/logo-abc.webp")
        set_setting(conn, "reward_name", "1 Kahve")
    r = client.get("/api/public-info")
    data = r.json()
    assert data["status"] == "success"
    assert data["location"]["district"] == "Kadıköy" and data["sector"] == "food_coffee"
    assert data["logo_url"].startswith("http") and data["logo_url"].endswith("/static/uploads/logo-abc.webp")
    assert data["reward_name"] == "1 Kahve" and data["stamp_target"] == 5 and data["supports_nfc"] is False
    body = json.dumps(data, ensure_ascii=False)
    for secret in ("kvkk", "phone", "customer", "device_token", "products"):
        assert secret not in body
    assert "set-cookie" not in {k.lower() for k in r.headers}


def test_public_info_is_rate_limited(client):
    for _ in range(60):
        assert client.get("/api/public-info").json()["status"] == "success"
    assert client.get("/api/public-info").json()["status"] == "error"


# ---------------------------------------------------------------- güvenlik başlıkları
def test_map_tiles_and_geolocation_only_on_manager_page(client):
    mudur = client.get("/mudur")
    assert "https://tile.openstreetmap.org" in mudur.headers["content-security-policy"]
    assert "geolocation=(self)" in mudur.headers["permissions-policy"]
    assert mudur.headers["content-security-policy"] == MANAGER_CONTENT_SECURITY_POLICY
    for path in ("/kart/", "/misafir", "/giris", "/personel", "/api/home-data"):
        h = client.get(path).headers
        assert "openstreetmap" not in h.get("content-security-policy", ""), path
        assert "geolocation=()" in h.get("permissions-policy", ""), path


def test_manager_page_has_location_card(client):
    html = _manager().get("/mudur").text
    assert 'id="card-location"' in html and "location_picker.js" in html
    assert client.get("/static/data/tr_il_ilce.json").status_code == 200
