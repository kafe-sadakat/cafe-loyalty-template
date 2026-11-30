import pytest
from fastapi.testclient import TestClient


def test_well_known_disabled_by_default(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-at-least-32-chars-long")
    monkeypatch.delenv("ANDROID_APP_PACKAGE", raising=False)
    monkeypatch.delenv("ANDROID_CERT_SHA256", raising=False)
    monkeypatch.delenv("IOS_APP_ID", raising=False)

    from app.main import app

    with TestClient(app) as client:
        assert client.get("/.well-known/assetlinks.json").status_code == 404
        assert client.get("/.well-known/apple-app-site-association").status_code == 404


def test_well_known_enabled_via_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-at-least-32-chars-long")
    monkeypatch.setenv("ANDROID_APP_PACKAGE", "app.kafesadakat.mobile")
    monkeypatch.setenv("ANDROID_CERT_SHA256", "AA:BB:CC:DD")
    monkeypatch.setenv("IOS_APP_ID", "TEAM123456.app.kafesadakat.mobile")

    from app.main import app

    with TestClient(app) as client:
        r_and = client.get("/.well-known/assetlinks.json")
        assert r_and.status_code == 200
        assert r_and.json()[0]["target"]["package_name"] == "app.kafesadakat.mobile"

        r_ios = client.get("/.well-known/apple-app-site-association")
        assert r_ios.status_code == 200
        assert r_ios.json()["applinks"]["details"][0]["appIDs"] == ["TEAM123456.app.kafesadakat.mobile"]

        r_home = client.get("/api/home-data")
        assert r_home.status_code == 200
        assert "accent_color" in r_home.json()
