"""
Telefonla girişte 4 haneli PIN — SMS göndermeden hesap koruması (docs/PIN.md).

Sorun: SMS doğrulaması kapalıyken (OTP_MODE=off) numarayı bilen herkes o müşterinin hesabına girip damgalarını ve
ödüllerini kullanabilirdi. Kural (PIN_MODE=auto iken OTP kapalıysa, PIN_MODE=required iken her zaman):
- YENİ kayıt (ve silinmiş hesabın geri dönüşü) 4 haneli PIN belirlenmeden oluşturulmaz (`pin_setup_required`).
- KAYITLI müşterinin numarası ona bağlı OLMAYAN bir cihazdan girilirse PIN istenir (`pin_required`); bağlı cihaz istemez.
- Hatalı PIN: müşteri başına 5 denemede 15 dakika kilit (`pin_locked`); aynı bağlantıdan saatte 20 hatalı deneme
  (farklı numaralara yayılan tahmin) de durdurulur.
- PIN'i unutan / PIN'i olmayan eski hesap: kasada görevli "PIN'i sıfırla" der (kimliği görerek); 15 dakika içinde
  müşteri herhangi bir cihazdan yeni PIN belirler. PIN'i olmayan eski hesap kendi (bağlı) cihazından da belirleyebilir.

Saklama: PIN asla düz yazılmaz; müşteri başına tuz + sunucu anahtarı (SECRET_KEY, "biber") ile PBKDF2-SHA256. Veritabanı
tek başına sızsa bile 4 haneli PIN'ler anahtar olmadan denenemez. Karşılaştırma sabit zamanlıdır.

Kapı, OTP kapısıyla aynı sözleşmeyi kullanır: PinRequired, OtpRequired'ın alt sınıfıdır; müşteri giriş uçları onu zaten
yakalar, işlemi COMMIT eder (deneme sayacı kalıcı olsun) ve `exc.response`u istemciye döner. İstemci AYNI isteği `pin`
alanıyla yeniden gönderir.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Optional

from app.config import SECRET_KEY, get_otp_mode, get_pin_mode
from app.db import log_audit
from app.services.otp import OtpContext, OtpRequired, device_linked
from app.utils import get_istanbul_now, rate_limit_blocked, rate_limit_record

PIN_LENGTH = 4
MAX_FAILED = 5                     # müşteri başına art arda hatalı deneme → kilit
LOCK_SECONDS = 15 * 60
RESET_WINDOW_SECONDS = 15 * 60     # kasada sıfırlamadan sonra yeni PIN belirleme süresi
IP_FAIL_LIMIT = 20                 # aynı bağlantıdan (tüm numaralar) saatlik hatalı PIN sınırı
IP_FAIL_WINDOW = 3600
_PBKDF2_ROUNDS = 120_000

MSG_SETUP = ("Hesabını korumak için 4 haneli bir PIN belirle. Başka bir telefondan girerken bu PIN sorulur; "
             "SMS gönderilmez.")
MSG_SETUP_AFTER_RESET = "PIN'in kasada sıfırlandı. Yeni 4 haneli PIN'ini belirle."
MSG_REQUIRED = "Bu numara başka bir cihazda kayıtlı. Devam etmek için hesabının 4 haneli PIN'ini gir."
MSG_INVALID = "PIN hatalı. {left} deneme hakkın kaldı."
MSG_LOCKED = "Çok fazla hatalı PIN denendi. {wait} sonra tekrar dene ya da kasada PIN'ini sıfırlat."
MSG_IP_LOCKED = "Bu bağlantıdan çok fazla hatalı PIN denendi. Lütfen {wait} sonra tekrar dene."
MSG_NOT_SET = ("Bu hesabın PIN'i yok. Güvenliğin için kasada görevliye PIN'ini sıfırlatıp yeni PIN belirleyebilirsin "
               "ya da hesabın açık olan telefonundan Profil > PIN bölümünden belirleyebilirsin.")
MSG_WEAK = "PIN 4 rakamdan oluşmalı. 1234, 1111 gibi kolay tahmin edilen PIN'ler kabul edilmez."
MSG_CURRENT_WRONG = "Mevcut PIN hatalı. {left} deneme hakkın kaldı."
MSG_CHANGED = "PIN'in kaydedildi. Başka bir telefondan girerken bu PIN sorulur."


class PinRequired(OtpRequired):
    """Cihaz bağlanamaz / hesap açılamaz: `response` istemciye aynen döner (pin_required / pin_invalid / ...)."""


# ------------------------------------------------------------------ durum
def _now() -> datetime:
    """Şimdiki zaman (testler kilit süresini denemek için bu işlevi değiştirir)."""
    return get_istanbul_now()


def is_enabled() -> bool:
    mode = get_pin_mode()
    if mode == "off":
        return False
    if mode == "required":
        return True
    return get_otp_mode() not in ("new_device", "always")   # auto: SMS doğrulaması yoksa PIN


def is_pin_status(status: Any) -> bool:
    return isinstance(status, str) and status.startswith("pin_")


def normalize_new_pin(raw: Any) -> Optional[str]:
    """Yeni PIN tam 4 rakam olmalı ve kolay tahmin edilmemeli (hepsi aynı / ardışık / sık kullanılan); değilse None."""
    if not isinstance(raw, str):
        return None
    pin = raw.strip()
    if len(pin) != PIN_LENGTH or not pin.isascii() or not pin.isdigit():
        return None
    if len(set(pin)) == 1:
        return None
    digits = [int(c) for c in pin]
    steps = {digits[i + 1] - digits[i] for i in range(len(digits) - 1)}
    if steps in ({1}, {-1}):                      # 1234, 4321, 6789 ...
        return None
    if pin in {"1212", "2121", "1122", "1004", "2000", "2580", "0852", "1010", "6969", "1313"}:
        return None
    return pin


def _clean_input(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    pin = raw.strip()
    return pin if pin and len(pin) <= 12 else None


def _hash(pin: str, salt: bytes) -> str:
    key = hmac.new(SECRET_KEY.encode("utf-8"), b"customer-pin:" + salt, hashlib.sha256).digest()
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), key, _PBKDF2_ROUNDS).hex()


def _encode(pin: str) -> str:
    salt = secrets.token_bytes(16)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt.hex()}${_hash(pin, salt)}"


def _matches(pin: str, stored: str) -> bool:
    try:
        algo, rounds, salt_hex, digest = stored.split("$")
        if algo != "pbkdf2_sha256" or int(rounds) != _PBKDF2_ROUNDS:
            return False
        return hmac.compare_digest(_hash(pin, bytes.fromhex(salt_hex)), digest)
    except (ValueError, AttributeError):
        return False


def _row(conn: sqlite3.Connection, customer_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM customer_pins WHERE customer_id = ?", (customer_id,)).fetchone()


def has_pin(conn: sqlite3.Connection, customer_id: int) -> bool:
    row = _row(conn, customer_id)
    return bool(row and row["pin_hash"])


def _secs_until(iso: Optional[str], now: datetime) -> int:
    if not iso:
        return 0
    try:
        return max(0, math.ceil((datetime.fromisoformat(iso) - now).total_seconds()))
    except ValueError:
        return 0


def _human_wait(seconds: int) -> str:
    if seconds >= 60:
        return f"{math.ceil(seconds / 60)} dakika"
    return f"{max(1, seconds)} saniye"


def _ip_key(ip: str) -> str:
    return f"pin_fail_{ip or '-'}"


# ------------------------------------------------------------------ yazma
def set_pin(conn: sqlite3.Connection, customer_id: int, pin: str) -> None:
    """Yeni PIN'i kaydeder (önceden normalize_new_pin ile denetlenmiş olmalı); sayaç, kilit ve sıfırlama penceresi temizlenir."""
    now_iso = _now().isoformat()
    conn.execute(
        """
        INSERT INTO customer_pins (customer_id, pin_hash, failed_count, locked_until, reset_until, updated_at)
        VALUES (?, ?, 0, NULL, NULL, ?)
        ON CONFLICT(customer_id) DO UPDATE SET pin_hash = excluded.pin_hash, failed_count = 0, locked_until = NULL,
            reset_until = NULL, updated_at = excluded.updated_at
        """,
        (customer_id, _encode(pin), now_iso),
    )


def clear(conn: sqlite3.Connection, customer_id: int) -> None:
    """Hesap silinince / anonimleştirilince PIN izi de silinir."""
    conn.execute("DELETE FROM customer_pins WHERE customer_id = ?", (customer_id,))


def reset(conn: sqlite3.Connection, customer_id: int, actor: str) -> dict[str, Any]:
    """
    Kasada / müdür panelinde "PIN'i sıfırla" (müşteri yanındayken, kimliği görülerek): mevcut PIN ve kilit silinir,
    15 dakika boyunca müşteri herhangi bir cihazdan yeni PIN belirleyebilir. Denetim günlüğüne yazılır.
    """
    now = _now()
    until = (now + timedelta(seconds=RESET_WINDOW_SECONDS)).isoformat()
    conn.execute(
        """
        INSERT INTO customer_pins (customer_id, pin_hash, failed_count, locked_until, reset_until, updated_at)
        VALUES (?, NULL, 0, NULL, ?, ?)
        ON CONFLICT(customer_id) DO UPDATE SET pin_hash = NULL, failed_count = 0, locked_until = NULL,
            reset_until = excluded.reset_until, updated_at = excluded.updated_at
        """,
        (customer_id, until, now.isoformat()),
    )
    log_audit(conn, actor, "pin_reset", f"Müşteri #{customer_id} PIN'i sıfırlandı (yeni PIN için 15 dakika).")
    return {"reset_until": until, "window_seconds": RESET_WINDOW_SECONDS}


def open_setup_window(conn: sqlite3.Connection, customer_id: int) -> None:
    """
    Kasada / müdür panelinde yeni eklenen müşterinin PIN'i yoktur (panel kaydı PIN sormaz): 15 dakika boyunca müşteri
    uygulamadan numarasını girip PIN belirleyebilir; sonra PIN'siz hesaba yeni cihazdan giriş için kasada sıfırlama gerekir.
    """
    if not is_enabled() or has_pin(conn, customer_id):
        return
    now = _now()
    conn.execute(
        """
        INSERT INTO customer_pins (customer_id, pin_hash, failed_count, locked_until, reset_until, updated_at)
        VALUES (?, NULL, 0, NULL, ?, ?)
        ON CONFLICT(customer_id) DO UPDATE SET reset_until = excluded.reset_until, updated_at = excluded.updated_at
        """,
        (customer_id, (now + timedelta(seconds=RESET_WINDOW_SECONDS)).isoformat(), now.isoformat()),
    )


# ------------------------------------------------------------------ yanıtlar
def _resp(status: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"status": status, "message": message, "pin_length": PIN_LENGTH, **extra}


def _setup(after_reset: bool = False) -> PinRequired:
    return PinRequired(_resp("pin_setup_required", MSG_SETUP_AFTER_RESET if after_reset else MSG_SETUP))


def _check_ip(ip: str) -> None:
    if rate_limit_blocked(_ip_key(ip), IP_FAIL_LIMIT, IP_FAIL_WINDOW):
        raise PinRequired(_resp("pin_locked", MSG_IP_LOCKED.format(wait="1 saat"), retry_after=IP_FAIL_WINDOW))


def _verify(conn: sqlite3.Connection, customer_id: int, row: sqlite3.Row, pin: str, ip: str,
            wrong_msg: str = MSG_INVALID) -> None:
    """PIN doğruysa sayaç sıfırlanır; değilse sayaç artar (5'te kilit) ve PinRequired fırlatılır."""
    now = _now()
    if _matches(pin, row["pin_hash"]):
        if row["failed_count"] or row["locked_until"]:
            conn.execute("UPDATE customer_pins SET failed_count = 0, locked_until = NULL WHERE customer_id = ?",
                         (customer_id,))
        return
    rate_limit_record(_ip_key(ip))
    failed = int(row["failed_count"] or 0) + 1
    if failed >= MAX_FAILED:
        until = (now + timedelta(seconds=LOCK_SECONDS)).isoformat()
        conn.execute("UPDATE customer_pins SET failed_count = 0, locked_until = ? WHERE customer_id = ?",
                     (until, customer_id))
        log_audit(conn, "system", "pin_locked", f"Müşteri #{customer_id}: {MAX_FAILED} hatalı PIN, 15 dakika kilit.")
        raise PinRequired(_resp("pin_locked", MSG_LOCKED.format(wait=_human_wait(LOCK_SECONDS)),
                                retry_after=LOCK_SECONDS))
    conn.execute("UPDATE customer_pins SET failed_count = ? WHERE customer_id = ?", (failed, customer_id))
    left = MAX_FAILED - failed
    raise PinRequired(_resp("pin_invalid", wrong_msg.format(left=left), attempts_left=left))


def _raise_if_locked(row: sqlite3.Row) -> None:
    wait = _secs_until(row["locked_until"], _now())
    if wait > 0:
        raise PinRequired(_resp("pin_locked", MSG_LOCKED.format(wait=_human_wait(wait)), retry_after=wait))


# ------------------------------------------------------------------ giriş kapısı
def gate_existing(conn: sqlite3.Connection, customer_id: int, device_token: Optional[str],
                  ctx: Optional[OtpContext]) -> None:
    """
    Kayıtlı (silinmemiş) müşterinin numarası girildiğinde, HERHANGİ bir yazmadan önce çağrılır
    (loyalty.get_or_create_customer_with_device). Geçebiliyorsa None döner: PIN kapalı / bağlam yok (kasiyer-müdür
    paneli) / cihaz zaten bu müşteriye bağlı / PIN doğru / sıfırlama penceresinde yeni PIN belirlendi.
    Aksi halde PinRequired fırlatır; çağıran işlemi COMMIT etmelidir.
    """
    if ctx is None or not is_enabled():
        return
    if device_linked(conn, customer_id, device_token):
        return
    row = _row(conn, customer_id)
    if not row or not row["pin_hash"]:
        if row and _secs_until(row["reset_until"], _now()) > 0:
            new_pin = normalize_new_pin(ctx.pin)
            if new_pin is None:
                if ctx.pin:
                    raise PinRequired(_resp("pin_weak", MSG_WEAK))
                raise _setup(after_reset=True)
            set_pin(conn, customer_id, new_pin)
            log_audit(conn, f"customer:{customer_id}", "pin_set", "Kasada sıfırlamadan sonra yeni PIN belirlendi.")
            return
        raise PinRequired(_resp("pin_not_set", MSG_NOT_SET))
    _raise_if_locked(row)
    _check_ip(ctx.ip)
    pin = _clean_input(ctx.pin)
    if pin is None:
        raise PinRequired(_resp("pin_required", MSG_REQUIRED))
    _verify(conn, customer_id, row, pin, ctx.ip)


def gate_new_registration(ctx: Optional[OtpContext]) -> Optional[str]:
    """
    YENİ müşteri (ya da silinmiş hesabın geri dönüşü) oluşturulmadan ÖNCE çağrılır. PIN gerekiyorsa denetlenmiş PIN'i
    döner (müşteri oluşturulunca set_pin ile yazılır); PIN yoksa / zayıfsa PinRequired. Kapalıysa ya da bağlam yoksa None.
    """
    if ctx is None or not is_enabled():
        return None
    new_pin = normalize_new_pin(ctx.pin)
    if new_pin is None:
        if ctx.pin:
            raise PinRequired(_resp("pin_weak", MSG_WEAK))
        raise _setup()
    return new_pin


# ------------------------------------------------------------------ oturum açıkken PIN belirleme / değiştirme
def change_pin(conn: sqlite3.Connection, customer_id: int, current_pin: Any, new_pin: Any, ip: str) -> dict[str, Any]:
    """
    Girişli müşteri (kendi bağlı cihazı) PIN belirler ya da değiştirir. PIN'i varsa mevcut PIN istenir (telefonu kısa
    süreliğine eline alan biri PIN'i değiştirip hesabı ele geçiremesin); hatalı denemeler girişteki kilide sayılır.
    """
    normalized = normalize_new_pin(new_pin)
    if normalized is None:
        return _resp("pin_weak", MSG_WEAK)
    row = _row(conn, customer_id)
    if row and row["pin_hash"]:
        try:
            _raise_if_locked(row)
            _check_ip(ip)
            current = _clean_input(current_pin)
            if current is None:
                return _resp("pin_required", "Önce mevcut PIN'ini gir.")
            _verify(conn, customer_id, row, current, ip, wrong_msg=MSG_CURRENT_WRONG)
        except PinRequired as exc:
            return exc.response
    set_pin(conn, customer_id, normalized)
    log_audit(conn, f"customer:{customer_id}", "pin_set", "Müşteri PIN'ini belirledi / değiştirdi.")
    return {"status": "success", "message": MSG_CHANGED, "pin_set": True}
