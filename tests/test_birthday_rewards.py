import sqlite3
from datetime import date

import pytest

from app.db import get_db, init_db
from app.platform_db import init_platform_db
from app.services.birthday import is_birthday_week, parse_birth_date


def test_birth_date_parser_accepts_only_real_past_dates_up_to_100_years():
    today = date(2026, 12, 3)
    assert parse_birth_date("29.02.2000", today) == date(2000, 2, 29)
    assert parse_birth_date("1926-12-03", today) == date(1926, 12, 3)

    for invalid in ("31.02.1990", "03.12.2027", "1926-12-02", "1990-2-3"):
        with pytest.raises(ValueError):
            parse_birth_date(invalid, today)


def test_birthday_week_uses_calendar_week():
    today = date(2026, 12, 3)
    assert is_birthday_week(date(1990, 12, 1), today)
    assert not is_birthday_week(date(1990, 12, 7), today)


def test_customers_migration_adds_birth_date_without_losing_existing_rows(tmp_path):
    db_path = tmp_path / "legacy-cafe.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone_e164 TEXT UNIQUE NOT NULL,
            display_name TEXT NULL,
            created_at TEXT NOT NULL,
            deleted_at TEXT NULL,
            push_opt_in INTEGER NOT NULL DEFAULT 0,
            push_permission_at TEXT NULL,
            pwa_bonus_claimed INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        "INSERT INTO customers (phone_e164, display_name, created_at) VALUES (?, ?, ?)",
        ("+905321234567", "Eski Müşteri", "2024-01-01T10:00:00+03:00"),
    )
    conn.commit()
    conn.close()

    init_db(db_path=db_path)

    with get_db(db_path=db_path) as migrated:
        columns = {row["name"] for row in migrated.execute("PRAGMA table_info(customers)")}
        customer = migrated.execute("SELECT display_name, birth_date FROM customers WHERE id = 1").fetchone()
    assert "birth_date" in columns
    assert customer["display_name"] == "Eski Müşteri"
    assert customer["birth_date"] is None


def test_mobile_users_migration_adds_birth_date(tmp_path):
    db_path = tmp_path / "legacy-platform.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE mobile_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone_e164 TEXT UNIQUE NULL,
            email TEXT UNIQUE NULL COLLATE NOCASE,
            apple_sub TEXT UNIQUE NULL,
            full_name TEXT NOT NULL,
            kvkk_accepted_at TEXT NOT NULL,
            kvkk_ip TEXT NULL,
            marketing_consent INTEGER NOT NULL DEFAULT 0,
            marketing_consent_at TEXT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    init_platform_db(db_path=db_path)

    conn = sqlite3.connect(db_path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(mobile_users)")}
    conn.close()
    assert "birth_date" in columns
