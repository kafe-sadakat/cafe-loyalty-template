"""
Öğrenci hesabı doğrulaması: müşteri öğrenci belgesini (fotoğraf veya PDF) uygulamadan yükler, müdür panelden
onaylar ya da reddeder.

KVKK (veri minimizasyonu ve güvenli saklama):
- Belge herkese açık `static/` klasörüne DEĞİL, sunucudaki özel klasöre (STUDENT_DOC_DIR, varsayılan
  `data/private/student_docs`) rastgele adla yazılır; yalnızca müdür oturumu indirebilir.
- Görseller Pillow ile yeniden kodlanır (EXIF / konum meta verisi atılır, en fazla 2000 px JPEG). PDF yalnızca dosya
  imzası (%PDF-) ve boyut denetimiyle kabul edilir; müdüre `attachment` + `nosniff` ile verilir (tarayıcıda çalışmaz).
- Belge incelendikten (onay / ret) hemen sonra diskten silinir; yalnızca durum ve tarih kalır.
- İncelenmeyen belge PENDING_DOC_DAYS gün sonra saklama görevinde silinir (durum `expired`).
- Hesap silinince / anonimleştirilince (anonymize_customer) belge ve kayıt silinir.
"""
from __future__ import annotations

import io
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageOps

import app.config as app_config
from app.db import log_audit, run_after_commit
from app.utils import get_istanbul_now_iso, mask_phone_for_log

MAX_DOC_BYTES = 5 * 1024 * 1024
MAX_IMAGE_SIDE = 2000
PENDING_DOC_DAYS = 30
REJECT_REASON_MAX = 200

_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
_PDF_MAGIC = b"%PDF-"
_STATUSES = {"pending", "approved", "rejected", "expired"}
_FORMAT_ERROR = "Yalnızca JPG, PNG, WEBP görsel veya PDF belge yükleyebilirsiniz."


class StudentDocError(ValueError):
    """Kullanıcıya gösterilebilir belge hatası."""


def _doc_dir() -> Path:
    path = Path(app_config.STUDENT_DOC_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_doc(file_name: Optional[str]) -> Optional[Path]:
    """Kayıttaki dosya adını özel klasör içinde güvenle çözer (yol geçişi yok)."""
    if not file_name or "/" in file_name or "\\" in file_name or ".." in file_name:
        return None
    base = Path(app_config.STUDENT_DOC_DIR).resolve()
    target = (base / file_name).resolve()
    if target.parent != base:
        return None
    return target


def _unlink_quietly(file_name: Optional[str]) -> None:
    target = _resolve_doc(file_name)
    if target is None:
        return
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass


def _delete_after_commit(conn: sqlite3.Connection, file_name: Optional[str]) -> None:
    """Dosyayı işlem kesinleştikten sonra siler (geri alınırsa kayıt ile dosya tutarlı kalır)."""
    if not file_name:
        return
    if not run_after_commit(conn, lambda _path: _unlink_quietly(file_name)):
        _unlink_quietly(file_name)


def prepare_document(data: bytes) -> tuple[bytes, str, str]:
    """
    Yüklenen belgeyi doğrular ve saklanacak hale getirir. Dönüş: (içerik, uzantı, MIME).
    Görsel → EXIF'siz JPEG; PDF → olduğu gibi (imza + boyut denetimi). Diğer her şey reddedilir.
    """
    if not data:
        raise StudentDocError("Dosya boş.")
    if len(data) > MAX_DOC_BYTES:
        raise StudentDocError("Dosya çok büyük (en fazla 5 MB).")
    if data.startswith(_PDF_MAGIC):
        return data, ".pdf", "application/pdf"
    try:
        probe = Image.open(io.BytesIO(data))
        probe.verify()
        img = Image.open(io.BytesIO(data))
        fmt = (img.format or "").upper()
        img.load()
    except Exception:
        raise StudentDocError(_FORMAT_ERROR)
    if fmt not in _IMAGE_FORMATS:
        raise StudentDocError(_FORMAT_ERROR)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85, optimize=True)
    return out.getvalue(), ".jpg", "image/jpeg"


def _row(conn: sqlite3.Connection, customer_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM student_verifications WHERE customer_id = ?", (customer_id,)).fetchone()


def status_payload(row: Optional[sqlite3.Row]) -> dict[str, Any]:
    """Müşteriye gösterilen durum (dosya adı / inceleyen kişi verilmez)."""
    if row is None:
        return {"state": "none", "submitted_at": None, "reviewed_at": None, "reject_reason": None}
    return {
        "state": row["status"],
        "submitted_at": row["submitted_at"],
        "reviewed_at": row["reviewed_at"],
        "reject_reason": row["reject_reason"] if row["status"] == "rejected" else None,
    }


def get_status(conn: sqlite3.Connection, customer_id: int) -> dict[str, Any]:
    return status_payload(_row(conn, customer_id))


def submit_document(conn: sqlite3.Connection, customer_id: int, data: bytes) -> dict[str, Any]:
    """Belgeyi kaydeder ve durumu 'pending' yapar. Önceki (bekleyen/reddedilen) belge yerine geçer."""
    existing = _row(conn, customer_id)
    if existing is not None and existing["status"] == "approved":
        raise StudentDocError("Öğrenci hesabınız zaten doğrulandı.")
    content, ext, mime = prepare_document(data)
    file_name = f"{uuid.uuid4().hex}{ext}"
    (_doc_dir() / file_name).write_bytes(content)
    now_iso = get_istanbul_now_iso()
    try:
        if existing is None:
            conn.execute(
                """
                INSERT INTO student_verifications (customer_id, status, file_name, mime, size_bytes, submitted_at)
                VALUES (?, 'pending', ?, ?, ?, ?)
                """,
                (customer_id, file_name, mime, len(content), now_iso),
            )
        else:
            conn.execute(
                """
                UPDATE student_verifications
                SET status = 'pending', file_name = ?, mime = ?, size_bytes = ?, submitted_at = ?,
                    reviewed_at = NULL, reviewed_by = NULL, reject_reason = NULL
                WHERE customer_id = ?
                """,
                (file_name, mime, len(content), now_iso, customer_id),
            )
    except Exception:
        _unlink_quietly(file_name)
        raise
    if existing is not None:
        _delete_after_commit(conn, existing["file_name"])
    log_audit(conn, f"customer:{customer_id}", "student_doc_submitted", "Öğrenci belgesi incelemeye gönderildi.")
    return get_status(conn, customer_id)


def list_for_review(conn: sqlite3.Connection, status: str = "pending") -> list[dict[str, Any]]:
    """Müdür listesi: müşteri adı + maskeli telefon + durum (en eski bekleyen önce)."""
    if status not in _STATUSES:
        status = "pending"
    rows = conn.execute(
        """
        SELECT v.id, v.customer_id, v.status, v.mime, v.size_bytes, v.submitted_at, v.reviewed_at, v.reviewed_by,
               v.reject_reason, v.file_name, c.display_name, c.phone_e164
        FROM student_verifications v JOIN customers c ON c.id = v.customer_id
        WHERE v.status = ? AND c.deleted_at IS NULL
        ORDER BY v.submitted_at ASC
        LIMIT 500
        """,
        (status,),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "customer_id": r["customer_id"],
            "display_name": r["display_name"] or "Misafir",
            "masked_phone": mask_phone_for_log(r["phone_e164"]),
            "status": r["status"],
            "mime": r["mime"],
            "size_bytes": r["size_bytes"],
            "submitted_at": r["submitted_at"],
            "reviewed_at": r["reviewed_at"],
            "reviewed_by": r["reviewed_by"],
            "reject_reason": r["reject_reason"],
            "has_document": bool(r["file_name"]),
        }
        for r in rows
    ]


def document_for_review(conn: sqlite3.Connection, verification_id: int) -> Optional[tuple[Path, str]]:
    """Bekleyen belgenin dosya yolu ve MIME türü (yalnızca müdür ucu kullanır)."""
    row = conn.execute(
        "SELECT file_name, mime FROM student_verifications WHERE id = ? AND status = 'pending'", (verification_id,)
    ).fetchone()
    if row is None:
        return None
    target = _resolve_doc(row["file_name"])
    if target is None or not target.is_file():
        return None
    return target, row["mime"] or "application/octet-stream"


def review(
    conn: sqlite3.Connection,
    verification_id: int,
    action: str,
    reviewer: str,
    reason: str = "",
    audit_actor: str = "mudur",
) -> dict[str, Any]:
    """'approve' | 'reject'. Karar sonrası belge silinir (yalnızca durum kalır)."""
    if action not in ("approve", "reject"):
        return {"status": "error", "message": "Geçersiz işlem."}
    row = conn.execute("SELECT * FROM student_verifications WHERE id = ?", (verification_id,)).fetchone()
    if row is None or row["status"] != "pending":
        return {"status": "error", "message": "Bekleyen öğrenci belgesi bulunamadı."}
    clean_reason = (reason or "").strip()[:REJECT_REASON_MAX] or None
    new_status = "approved" if action == "approve" else "rejected"
    conn.execute(
        """
        UPDATE student_verifications
        SET status = ?, reviewed_at = ?, reviewed_by = ?, reject_reason = ?, file_name = NULL
        WHERE id = ?
        """,
        (new_status, get_istanbul_now_iso(), reviewer[:80], clean_reason if new_status == "rejected" else None,
         verification_id),
    )
    _delete_after_commit(conn, row["file_name"])
    log_audit(
        conn, audit_actor, f"student_doc_{new_status}",
        f"Müşteri #{row['customer_id']} öğrenci belgesi {'onaylandı' if new_status == 'approved' else 'reddedildi'}.",
    )
    return {
        "status": "success",
        "message": "Öğrenci hesabı onaylandı." if new_status == "approved" else "Öğrenci belgesi reddedildi.",
    }


def delete_for_customer(conn: sqlite3.Connection, customer_id: int) -> None:
    """Hesap silme / anonimleştirme: belge dosyası ve doğrulama kaydı silinir."""
    row = _row(conn, customer_id)
    if row is None:
        return
    conn.execute("DELETE FROM student_verifications WHERE customer_id = ?", (customer_id,))
    _delete_after_commit(conn, row["file_name"])


def purge_stale(conn: sqlite3.Connection, cutoff_iso: str) -> int:
    """cutoff'tan önce gönderilip incelenmemiş belgeleri siler (durum 'expired'). Silinen belge sayısını döner."""
    rows = conn.execute(
        "SELECT id, file_name FROM student_verifications WHERE status = 'pending' AND submitted_at < ?", (cutoff_iso,)
    ).fetchall()
    for r in rows:
        conn.execute("UPDATE student_verifications SET status = 'expired', file_name = NULL WHERE id = ?", (r["id"],))
        _delete_after_commit(conn, r["file_name"])
    return len(rows)
