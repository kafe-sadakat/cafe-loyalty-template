from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime

from app.services.loyalty import issue_stamp
from app.utils import get_istanbul_now, get_istanbul_now_iso

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOCAL_DATE_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")


def parse_birth_date(value: str, today: date | None = None) -> date:
    raw = value.strip() if isinstance(value, str) else ""
    try:
        if _ISO_DATE_RE.fullmatch(raw):
            birthday = date.fromisoformat(raw)
        elif _LOCAL_DATE_RE.fullmatch(raw):
            birthday = datetime.strptime(raw, "%d.%m.%Y").date()
        else:
            raise ValueError
    except ValueError as exc:
        raise ValueError("Doğum tarihini GG.AA.YYYY biçiminde giriniz.") from exc

    reference = today or get_istanbul_now().date()
    if birthday > reference:
        raise ValueError("Doğum tarihi gelecekte olamaz.")
    try:
        oldest = reference.replace(year=reference.year - 100)
    except ValueError:
        oldest = date(reference.year - 100, 2, 28)
    if birthday < oldest:
        raise ValueError("Doğum tarihi 100 yıldan eski olamaz.")
    return birthday


def is_birthday_week(birthday: date, today: date | None = None) -> bool:
    reference = today or get_istanbul_now().date()
    try:
        this_year_birthday = birthday.replace(year=reference.year)
    except ValueError:
        this_year_birthday = date(reference.year, 2, 28)
    current_week = reference.isocalendar()[:2]
    return this_year_birthday.isocalendar()[:2] == current_week


def award_birthday_stamp(conn: sqlite3.Connection, customer_id: int) -> bool:
    row = conn.execute(
        "SELECT birth_date FROM customers WHERE id = ? AND deleted_at IS NULL",
        (customer_id,),
    ).fetchone()
    if not row or not row["birth_date"]:
        return False

    today = get_istanbul_now().date()
    try:
        birthday = date.fromisoformat(str(row["birth_date"]))
    except ValueError:
        return False
    if not is_birthday_week(birthday, today):
        return False

    year = today.year
    already_awarded = conn.execute(
        """
        SELECT 1 FROM stamps
        WHERE customer_id = ? AND source = 'birthday'
          AND substr(created_at, 1, 4) = ?
        LIMIT 1
        """,
        (customer_id, str(year)),
    ).fetchone()
    if already_awarded:
        return False

    seal = conn.execute("SELECT id FROM seals WHERE token = 'birthday-gift'").fetchone()
    if not seal:
        cursor = conn.execute(
            "INSERT INTO seals (token, label, active) VALUES ('birthday-gift', 'Doğum günü ikramı', 0)"
        )
        seal_id = int(cursor.lastrowid)
    else:
        seal_id = int(seal["id"])

    issue_stamp(
        conn,
        customer_id,
        seal_id=seal_id,
        now_iso=get_istanbul_now_iso(),
        source="birthday",
        actor="system",
        note=f"Doğum günü ikramı {year}",
    )
    return True
