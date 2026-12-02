"""
Öğrenci hesabı doğrulaması (mobil Hesabım › "Dosya Seç"): belge yükleme, özel klasörde saklama, EXIF temizliği,
müdür onayı/reddi sonrası belgenin silinmesi, KVKK silme/kopya ve saklama süresi.
"""
import io
from datetime import timedelta

import pytest
from PIL import Image
from starlette.testclient import TestClient

from app import config as app_config
from app.db import get_db
from app.main import app
from app.services.retention import run_retention
from app.services.student_verification import MAX_DOC_BYTES, PENDING_DOC_DAYS
from app.utils import get_istanbul_now

CONSENT = {"kvkk_read": True}
MANAGER = {"username": "mudur", "password": "Test-Mudur-2026"}
STAFF = {"username": "kasa1", "password": "Test-Kasa-2026"}
PHONE = "0532 610 00 01"
PHONE_E164 = "+905326100001"
URL = "/api/me/student-verification"


@pytest.fixture(autouse=True)
def doc_dir(tmp_path, monkeypatch):
    path = tmp_path / "student_docs"
    monkeypatch.setattr(app_config, "STUDENT_DOC_DIR", path)
    return path


def _client():
    return TestClient(app, base_url="https://testserver")


def _customer(phone=PHONE):
    c = _client()
    r = c.post("/api/auth/login", json={"phone": phone, **CONSENT}).json()
    assert r["status"] == "success", r
    c.headers["X-Device-Token"] = r["device_token"]
    return c


def _manager():
    c = _client()
    assert c.post("/panel/login", json=MANAGER).json()["status"] == "success"
    return c


def _png(size=(40, 30), color=(200, 80, 20)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _jpeg_with_exif() -> bytes:
    img = Image.new("RGB", (32, 32), (10, 120, 200))
    exif = Image.Exif()
    exif[0x010F] = "GizliKameraMarkasi"  # Make
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _upload(c, data, name="belge.png", mime="image/png"):
    return c.post(URL, files={"file": (name, data, mime)}).json()


def _stored_files(doc_dir):
    return sorted(p for p in doc_dir.glob("*") if p.is_file()) if doc_dir.exists() else []


def test_status_is_none_before_upload_and_requires_device():
    assert _client().get(URL).json()["status"] == "device_not_found"
    res = _customer().get(URL).json()
    assert res["status"] == "success"
    assert res["verification"]["state"] == "none"


def test_upload_requires_identified_device(doc_dir):
    assert _upload(_client(), _png())["status"] == "device_not_found"
    assert _stored_files(doc_dir) == []


def test_image_upload_is_reencoded_to_private_dir_without_exif(doc_dir):
    c = _customer()
    res = _upload(c, _jpeg_with_exif(), name="kimlik.jpg", mime="image/jpeg")
    assert res["status"] == "success", res
    assert res["verification"]["state"] == "pending"
    files = _stored_files(doc_dir)
    assert len(files) == 1 and files[0].suffix == ".jpg"
    # Kullanıcının dosya adı yola karışmaz; belge herkese açık static/uploads altında değil
    assert "kimlik" not in files[0].name
    assert app_config.UPLOAD_DIR not in files[0].parents
    with Image.open(files[0]) as stored:
        assert stored.format == "JPEG"
        assert 0x010F not in stored.getexif()
    assert c.get(URL).json()["verification"]["state"] == "pending"


def test_pdf_is_accepted(doc_dir):
    c = _customer()
    res = _upload(c, b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF", name="belge.pdf", mime="application/pdf")
    assert res["status"] == "success", res
    assert [p.suffix for p in _stored_files(doc_dir)] == [".pdf"]


@pytest.mark.parametrize(
    "payload,name,mime",
    [
        (b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "x.svg", "image/svg+xml"),
        (b"<html><script>alert(1)</script></html>", "x.png", "image/png"),
        (b"MZ\x90\x00binary", "x.pdf", "application/pdf"),
        (b"", "bos.png", "image/png"),
    ],
)
def test_non_document_uploads_are_rejected(doc_dir, payload, name, mime):
    c = _customer()
    res = _upload(c, payload, name=name, mime=mime)
    assert res["status"] == "error"
    assert _stored_files(doc_dir) == []
    assert c.get(URL).json()["verification"]["state"] == "none"


def test_oversized_upload_is_rejected(doc_dir):
    c = _customer()
    res = _upload(c, b"%PDF-" + b"0" * MAX_DOC_BYTES, name="buyuk.pdf", mime="application/pdf")
    assert res["status"] == "error"
    assert "5 MB" in res["message"]
    assert _stored_files(doc_dir) == []


def test_phone_photo_sized_upload_passes_body_limit(doc_dir):
    """Genel 1 MB gövde sınırı bu uçta 6 MB'tır: ~3 MB'lık bir telefon fotoğrafı/PDF kabul edilir."""
    c = _customer()
    res = _upload(c, b"%PDF-1.7\n" + b"0" * (3 * 1024 * 1024), name="tarama.pdf", mime="application/pdf")
    assert res["status"] == "success", res


def test_other_endpoints_keep_one_megabyte_body_limit():
    r = _client().post("/api/auth/login", content=b"{" + b" " * (1024 * 1024 + 10) + b"}",
                       headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_resubmission_replaces_previous_file(doc_dir):
    c = _customer()
    assert _upload(c, _png())["status"] == "success"
    first = _stored_files(doc_dir)
    assert _upload(c, _png(color=(1, 2, 3)))["status"] == "success"
    second = _stored_files(doc_dir)
    assert len(second) == 1 and second != first


def test_manager_lists_downloads_and_approves_then_file_is_deleted(doc_dir):
    c = _customer()
    _upload(c, _png())
    m = _manager()
    listed = m.get("/api/admin/student-verifications").json()
    assert listed["status"] == "success"
    item = listed["items"][0]
    assert item["has_document"] is True
    assert PHONE_E164 not in item["masked_phone"]

    doc = m.get(f"/api/admin/student-verifications/{item['id']}/document")
    assert doc.status_code == 200
    assert doc.headers["content-type"] == "image/jpeg"
    assert doc.headers["content-disposition"].startswith("attachment")
    assert doc.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in doc.headers["cache-control"]

    res = m.post(f"/api/admin/student-verifications/{item['id']}/review", json={"action": "approve"}).json()
    assert res["status"] == "success"
    assert res["items"] == []
    assert _stored_files(doc_dir) == []
    assert c.get(URL).json()["verification"]["state"] == "approved"
    # Onaylı hesap yeniden belge göndermez; incelenmiş belge tekrar indirilemez
    assert _upload(c, _png())["status"] == "error"
    assert _stored_files(doc_dir) == []
    assert m.get(f"/api/admin/student-verifications/{item['id']}/document").status_code == 404


def test_reject_keeps_reason_and_allows_new_upload(doc_dir):
    c = _customer()
    _upload(c, _png())
    m = _manager()
    vid = m.get("/api/admin/student-verifications").json()["items"][0]["id"]
    res = m.post(
        f"/api/admin/student-verifications/{vid}/review", json={"action": "reject", "reason": "Belge okunmuyor"}
    ).json()
    assert res["status"] == "success"
    assert _stored_files(doc_dir) == []
    status = c.get(URL).json()["verification"]
    assert status["state"] == "rejected"
    assert status["reject_reason"] == "Belge okunmuyor"
    assert _upload(c, _png())["status"] == "success"
    assert c.get(URL).json()["verification"]["state"] == "pending"


def test_invalid_review_action_is_refused(doc_dir):
    c = _customer()
    _upload(c, _png())
    m = _manager()
    vid = m.get("/api/admin/student-verifications").json()["items"][0]["id"]
    res = m.post(f"/api/admin/student-verifications/{vid}/review", json={"action": "delete"}).json()
    assert res["status"] == "error"
    assert len(_stored_files(doc_dir)) == 1


def test_staff_customer_and_anonymous_cannot_use_manager_endpoints():
    c = _customer()
    _upload(c, _png())
    staff = _client()
    assert staff.post("/panel/login", json=STAFF).json()["status"] == "success"
    for client in (staff, _client(), c):
        assert client.get("/api/admin/student-verifications").status_code in (401, 403)
        assert client.get("/api/admin/student-verifications/1/document").status_code in (401, 403)
        assert client.post(
            "/api/admin/student-verifications/1/review", json={"action": "approve"}
        ).status_code in (401, 403)


def test_account_deletion_removes_document_and_record(doc_dir):
    c = _customer()
    _upload(c, _png())
    assert len(_stored_files(doc_dir)) == 1
    token = c.headers["X-Device-Token"]
    res = c.post("/api/delete-my-data", json={"phone": PHONE, "device_token": token}).json()
    assert res["status"] == "success", res
    assert _stored_files(doc_dir) == []
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM student_verifications").fetchone()[0] == 0


def test_export_contains_status_but_not_file(doc_dir):
    c = _customer()
    _upload(c, _png())
    token = c.headers["X-Device-Token"]
    res = c.post("/api/me/export", json={"phone": PHONE, "device_token": token}).json()
    assert res["status"] == "success"
    rows = res["data"]["student_verification"]
    assert rows and rows[0]["status"] == "pending"
    assert "file_name" not in rows[0]


def test_retention_expires_unreviewed_documents(doc_dir):
    c = _customer()
    _upload(c, _png())
    with get_db(immediate=True) as conn:
        result = run_retention(conn, now=get_istanbul_now() + timedelta(days=PENDING_DOC_DAYS + 1))
    assert result.get("student_docs_expired") == 1
    assert _stored_files(doc_dir) == []
    assert c.get(URL).json()["verification"]["state"] == "expired"
    # Süresi dolan kişi yeniden gönderebilir
    assert _upload(c, _png())["status"] == "success"
