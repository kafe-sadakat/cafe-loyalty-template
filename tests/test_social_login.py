"""
Google / Apple ile giriş (docs/SOCIAL_LOGIN.md): telefon yok, kimlik sağlayıcının imzaladığı ID token'dır.

- Belirteç imzası (RS256, sağlayıcının anahtarı), iss / aud / exp ve doğrulanmış e-posta denetlenir.
- Yeni kayıtta telefonla kayıttaki kurallar aynen geçerli: Aydınlatma teyidi, gerekiyorsa ad-soyad, hediye kilidi.
- Aynı doğrulanmış e-postayla Google ve Apple aynı hesaba bağlanır.
- KVKK silme / indirme telefonsuz hesapta e-postayla teyit edilir; silinen hesap geri dönünce hediye alamaz.
- Eski veritabanında customers.phone_e164 NOT NULL kısıtı veri kaybetmeden kalkar.
"""
import sqlite3
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from app.db import _make_customer_phone_nullable, get_db, init_db, set_setting
from app.main import app
from app.services import social_auth
from app.services.social_auth import SocialAuthError, verify_id_token

GOOGLE_AUD = "1234-web.apps.googleusercontent.com"
APPLE_AUD = "app.muhrum.mobile"
CONSENT = {"kvkk_read": True}
MANAGER = {"username": "mudur", "password": "Test-Mudur-2026"}

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def providers(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_IDS", f"{GOOGLE_AUD}, other-web.apps.googleusercontent.com")
    monkeypatch.setenv("APPLE_CLIENT_IDS", APPLE_AUD)
    # Ağ yok: sağlayıcının açık anahtarı yerine testin anahtarı
    monkeypatch.setattr(social_auth, "_signing_key", lambda provider, token: _KEY.public_key())


def token(provider="google", key=_KEY, alg="RS256", **overrides):
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com" if provider == "google" else "https://appleid.apple.com",
        "aud": GOOGLE_AUD if provider == "google" else APPLE_AUD,
        "sub": "g-1001" if provider == "google" else "a-2002",
        "email": "Ayse.Yilmaz@Example.com",
        "email_verified": True if provider == "google" else "true",
        "iat": now,
        "exp": now + 3600,
    }
    if provider == "google":
        claims["name"] = "Ayşe Yılmaz"
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    signing_key = key if alg == "RS256" else "x" * 32
    return jwt.encode(claims, signing_key, algorithm=alg, headers={"kid": "test"})


def fresh_nonce(c):
    """Uygulama gibi: girişten hemen önce bu sunucudan tek kullanımlık nonce alınır (docs/SOCIAL_LOGIN.md §Nonce)."""
    res = c.post("/api/auth/social/nonce").json()
    assert res["status"] == "success" and len(res["nonce"]) >= 32
    return res["nonce"]


def social(c, provider="google", consent=True, **kw):
    claims = dict(kw.pop("claims", {}))
    id_token = kw.pop("id_token", None)
    if id_token is None:
        claims.setdefault("nonce", fresh_nonce(c))
        id_token = token(provider, **claims)
    body = {"provider": provider, "id_token": id_token}
    if consent:
        body.update(CONSENT)
    body.update(kw)
    return c.post("/api/auth/social", json=body).json()


def new_client():
    return TestClient(app, base_url="https://testserver")


def customer_row(cid):
    with get_db() as conn:
        return conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()


def identities(cid):
    with get_db() as conn:
        return conn.execute(
            "SELECT provider, subject, email FROM customer_identities WHERE customer_id = ? ORDER BY id", (cid,)
        ).fetchall()


def customer_id_for(device_token):
    with get_db() as conn:
        from app.services.loyalty import get_customer_from_cookie
        return get_customer_from_cookie(conn, device_token)["id"]


# --- belirteç doğrulama ------------------------------------------------------------------------------------------------

def test_valid_google_token_gives_identity_with_lowercased_verified_email():
    ident = verify_id_token("google", token())
    assert (ident.provider, ident.subject, ident.email, ident.name) == ("google", "g-1001", "ayse.yilmaz@example.com",
                                                                         "Ayşe Yılmaz")


def test_apple_token_accepts_string_email_verified_and_has_no_name():
    ident = verify_id_token("apple", token("apple"))
    assert (ident.subject, ident.email, ident.name) == ("a-2002", "ayse.yilmaz@example.com", None)


def test_second_configured_google_client_id_is_accepted():
    assert verify_id_token("google", token(aud="other-web.apps.googleusercontent.com")).subject == "g-1001"


@pytest.mark.parametrize("bad", [
    {"aud": "baska-uygulama.apps.googleusercontent.com"},
    {"iss": "https://evil.example.com"},
    {"exp": int(time.time()) - 600, "iat": int(time.time()) - 4200},
    {"iat": int(time.time()) + 3600},
    {"sub": None},
    {"exp": None},
])
def test_invalid_claims_are_rejected(bad):
    with pytest.raises(SocialAuthError):
        verify_id_token("google", token(**bad))


def test_token_signed_with_another_key_is_rejected():
    with pytest.raises(SocialAuthError):
        verify_id_token("google", token(key=_OTHER_KEY))


def test_symmetric_and_unsigned_tokens_are_rejected():
    with pytest.raises(SocialAuthError):
        verify_id_token("google", token(alg="HS256"))
    unsigned = jwt.encode({"sub": "x", "aud": GOOGLE_AUD}, None, algorithm="none")
    with pytest.raises(SocialAuthError):
        verify_id_token("google", unsigned)


def test_google_token_cannot_be_used_as_apple_token():
    with pytest.raises(SocialAuthError):
        verify_id_token("apple", token("google"))


def test_unverified_email_is_rejected():
    with pytest.raises(SocialAuthError, match="doğrulanmamış"):
        verify_id_token("google", token(email_verified=False))


def test_provider_without_client_ids_is_disabled(monkeypatch):
    monkeypatch.delenv("APPLE_CLIENT_IDS")
    with pytest.raises(SocialAuthError, match="açık değil"):
        verify_id_token("apple", token("apple"))


def test_unknown_provider_and_garbage_are_rejected():
    for provider, tok in [("facebook", token()), ("google", "abc"), ("google", ""), ("google", "x" * 9000)]:
        with pytest.raises(SocialAuthError):
            verify_id_token(provider, tok)


def test_jwks_connection_failure_gives_retry_message(monkeypatch):
    class Down:
        def get_signing_key_from_jwt(self, tok):
            raise jwt.PyJWKClientConnectionError("ağ yok")

    monkeypatch.undo()
    monkeypatch.setenv("GOOGLE_CLIENT_IDS", GOOGLE_AUD)
    monkeypatch.setattr(social_auth, "_jwk_client", lambda provider: Down())
    with pytest.raises(SocialAuthError, match="biraz sonra"):
        verify_id_token("google", token())


# --- giriş / kayıt ucu -------------------------------------------------------------------------------------------------

def test_new_account_needs_privacy_notice_confirmation(client):
    res = social(client, consent=False)
    assert res["status"] == "consent_required"
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0


def test_google_signup_creates_phoneless_customer_with_email_and_welcome_gift(client):
    res = social(client)
    assert res["status"] == "success"
    assert res["device_token"] and res["email"] == "ayse.yilmaz@example.com" and res["auth_provider"] == "google"
    assert res["display_name"] == "Ayşe Yılmaz"
    assert res["welcome_gift"] is True and res["current_stamps"] == 1
    cid = customer_id_for(res["device_token"])
    row = customer_row(cid)
    assert row["phone_e164"] is None and row["email"] == "ayse.yilmaz@example.com" and row["kvkk_read_at"]
    assert [tuple(r) for r in identities(cid)] == [("google", "g-1001", "ayse.yilmaz@example.com")]


def test_bad_token_returns_error_and_creates_nothing(client):
    res = social(client, id_token=token(aud="baska"))
    assert res["status"] == "error" and res["message"]
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0


def test_returning_user_on_new_device_logs_in_without_consent_or_sms(client):
    first = social(client)
    second = social(new_client(), consent=False)
    assert second["status"] == "success" and second["welcome_gift"] is False
    assert second["device_token"] != first["device_token"]
    assert customer_id_for(second["device_token"]) == customer_id_for(first["device_token"])


def test_apple_with_same_verified_email_links_to_existing_account(client):
    g = social(client)
    a = social(new_client(), provider="apple", consent=False)
    assert a["status"] == "success"
    cid = customer_id_for(g["device_token"])
    assert customer_id_for(a["device_token"]) == cid
    assert [r["provider"] for r in identities(cid)] == ["google", "apple"]
    # Bağlandıktan sonra e-posta değişse de Apple hesabı aynı müşteriye gider
    again = social(new_client(), provider="apple", consent=False, claims={"email": "gizli@privaterelay.appleid.com"})
    assert customer_id_for(again["device_token"]) == cid
    assert customer_row(cid)["email"] == "gizli@privaterelay.appleid.com"


def test_different_accounts_stay_separate(client):
    a = social(client)
    b = social(new_client(), claims={"sub": "g-9999", "email": "baska@example.com", "name": "Mehmet Kaya"})
    assert customer_id_for(a["device_token"]) != customer_id_for(b["device_token"])


def test_name_rules_apply_to_social_signup(client):
    with get_db(immediate=True) as conn:
        set_setting(conn, "registration_requires_name", "1")
    # Apple belirtecinde ad yok ve uygulama ad yollamadı → ad istenir
    res = social(client, provider="apple")
    assert res["status"] == "error" and "ad" in res["message"].lower()
    res = social(client, provider="apple", full_name="Zeynep Demir")
    assert res["status"] == "success" and res["display_name"] == "Zeynep Demir"


def test_account_without_email_cannot_be_created(client):
    res = social(client, provider="apple", full_name="Zeynep Demir", claims={"email": None})
    assert res["status"] == "error" and "e-posta" in res["message"]


def test_existing_account_logs_in_even_if_apple_omits_email(client):
    first = social(client, provider="apple", full_name="Zeynep Demir")
    again = social(new_client(), provider="apple", consent=False, claims={"email": None})
    assert again["status"] == "success"
    assert customer_id_for(again["device_token"]) == customer_id_for(first["device_token"])


def test_home_data_lists_enabled_providers_and_customer_email(client, monkeypatch):
    res = social(client)
    data = client.get("/api/home-data", headers={"X-Device-Token": res["device_token"]}).json()
    assert data["auth_providers"] == ["google", "apple"]
    assert data["customer"]["email"] == "ayse.yilmaz@example.com"
    assert data["customer"]["phone_e164"] is None
    monkeypatch.delenv("APPLE_CLIENT_IDS")
    assert client.get("/api/home-data").json()["auth_providers"] == ["google"]


def test_phone_login_still_works_alongside(client):
    res = client.post("/api/auth/login", json={"phone": "0532 480 00 34", **CONSENT}).json()
    assert res["status"] == "success"


# --- KVKK: silme / indirme ---------------------------------------------------------------------------------------------

def test_export_of_phoneless_account_is_confirmed_by_email(client):
    tok = social(client)["device_token"]
    bad = client.post("/api/me/export", json={"email": "yanlis@example.com", "device_token": tok}).json()
    assert bad["status"] == "error"
    ok = client.post("/api/me/export", json={"email": " AYSE.YILMAZ@example.com ", "device_token": tok}).json()
    assert ok["status"] == "success"
    assert ok["data"]["profile"]["email"] == "ayse.yilmaz@example.com" and ok["data"]["profile"]["phone"] is None
    assert [m["provider"] for m in ok["data"]["sign_in_methods"]] == ["google"]
    assert "subject" not in ok["data"]["sign_in_methods"][0]


def test_phone_account_is_not_confirmed_by_email(client):
    tok = client.post("/api/auth/login", json={"phone": "0532 480 00 34", **CONSENT}).json()["device_token"]
    res = client.post("/api/me/export", json={"email": "ayse.yilmaz@example.com", "device_token": tok}).json()
    assert res["status"] == "error"


def test_delete_removes_email_and_links_and_locks_gifts_on_return(client):
    tok = social(client)["device_token"]
    cid = customer_id_for(tok)
    assert client.post("/api/delete-my-data", json={"email": "baska@example.com", "device_token": tok}).json()[
        "status"] == "error"
    res = client.post("/api/delete-my-data", json={"email": "ayse.yilmaz@example.com", "device_token": tok}).json()
    assert res["status"] == "success"
    row = customer_row(cid)
    assert row["deleted_at"] and row["email"] is None and row["phone_e164"] is None
    assert identities(cid) == []
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM deleted_customers_registry WHERE key_type = 'social'").fetchone()[0] == 1

    # Aynı Google hesabıyla geri dönüş: yeni hesap, yeniden onay, kayıt hediyesi yok
    assert social(new_client(), consent=False)["status"] == "consent_required"
    back = social(new_client())
    assert back["status"] == "success" and back["welcome_gift"] is False and back["welcome_locked"] is True
    assert customer_id_for(back["device_token"]) != cid


def test_two_phoneless_accounts_can_both_be_deleted(client):
    toks = [social(new_client(), claims={"sub": f"g-{i}", "email": f"k{i}@example.com"})["device_token"] for i in (1, 2)]
    for i, tok in zip((1, 2), toks):
        res = client.post("/api/delete-my-data", json={"email": f"k{i}@example.com", "device_token": tok}).json()
        assert res["status"] == "success"


# --- paneller telefonsuz müşteriyle bozulmaz ----------------------------------------------------------------------------

def test_manager_customer_list_and_search_handle_phoneless_customer(client):
    cid = customer_id_for(social(client)["device_token"])
    mgr = new_client()
    assert mgr.post("/panel/login", json=MANAGER).json()["status"] == "success"
    listing = mgr.get("/api/admin/customers")
    assert listing.status_code == 200
    rows = [c for c in listing.json()["customers"] if c["id"] == cid]
    assert rows and rows[0]["email"] == "ayse.yilmaz@example.com"
    assert [c["id"] for c in mgr.get("/api/admin/customers", params={"search": "AYSE.YILMAZ"}).json()["customers"]] == [cid]


def test_cashier_finds_phoneless_customer_by_email_and_sees_it_masked(client):
    cid = customer_id_for(social(client)["device_token"])
    kasa = new_client()
    assert kasa.post("/panel/login", json={"username": "kasa1", "password": "Test-Kasa-2026"}).json()["status"] == "success"
    res = kasa.post("/api/staff/search", json={"q": "Ayse.Yilmaz@"}).json()
    assert res["status"] == "success" and [c["id"] for c in res["customers"]] == [cid]
    assert res["customers"][0]["masked_email"] == "ay***@example.com" and res["customers"][0]["masked_phone"] == ""
    assert kasa.post("/api/staff/search", json={"q": "kimse@yok.com"}).json()["status"] == "not_found"


# --- eski veritabanı geçişi --------------------------------------------------------------------------------------------

def _force_old_schema(db_path):
    """customers.phone_e164'ü eski hâline (NOT NULL) döndürür; FK kapalı, veri korunur."""
    conn = sqlite3.connect(db_path)
    conn.isolation_level = None
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'customers'").fetchone()[0]
    old = sql.replace("phone_e164 TEXT UNIQUE,", "phone_e164 TEXT UNIQUE NOT NULL,").replace(
        "CREATE TABLE customers", "CREATE TABLE customers_old", 1)
    assert "NOT NULL," in old
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN")
    conn.execute(old)
    conn.execute("INSERT INTO customers_old SELECT * FROM customers")
    conn.execute("DROP TABLE customers")
    conn.execute("ALTER TABLE customers_old RENAME TO customers")
    conn.execute("COMMIT")
    conn.close()


def _notnull(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return {r[1]: r[3] for r in conn.execute("PRAGMA table_info(customers)")}["phone_e164"]
    finally:
        conn.close()


def test_old_database_is_migrated_without_losing_customers_or_their_stamps(client, setup_test_db):
    tok = client.post("/api/auth/login", json={"phone": "0532 480 00 34", **CONSENT}).json()["device_token"]
    with get_db() as conn:
        before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("customers", "devices", "stamps")}
        cid = conn.execute("SELECT id FROM customers").fetchone()[0]
    assert before["stamps"] == 1 and before["devices"] == 1

    _force_old_schema(setup_test_db)
    assert _notnull(setup_test_db) == 1
    init_db()
    assert _notnull(setup_test_db) == 0

    with get_db() as conn:
        after = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("customers", "devices", "stamps")}
        assert conn.execute("SELECT phone_e164 FROM customers WHERE id = ?", (cid,)).fetchone()[0] == "+905324800034"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        idx = {r[1] for r in conn.execute("PRAGMA index_list(customers)")}
    assert after == before
    assert {"idx_customers_phone", "idx_customers_email"} <= idx
    # Eski telefonla giriş ve yeni Google kaydı birlikte çalışır
    assert client.get("/api/home-data", headers={"X-Device-Token": tok}).json()["customer"]["id"] == cid
    assert social(new_client())["status"] == "success"
    # İkinci açılışta yeniden kurulum yapılmaz
    _make_customer_phone_nullable(setup_test_db)
    assert _notnull(setup_test_db) == 0


# --- tek kullanımlık nonce (docs/SOCIAL_LOGIN.md §Nonce) ----------------------------------------------------------------

def test_token_without_nonce_is_rejected():
    res = social(new_client(), claims={"nonce": None})
    assert res["status"] == "error" and res["code"] == "nonce_invalid"


def test_nonce_from_another_server_is_rejected():
    # Başka bir işletme sunucusunun verdiği nonce bu sunucunun kayıtlarında yoktur
    res = social(new_client(), claims={"nonce": "baska-sunucunun-verdigi-nonce-degeri-1234567890"})
    assert res["status"] == "error" and res["code"] == "nonce_invalid"


def test_same_token_cannot_be_replayed():
    c = new_client()
    tok = token(nonce=fresh_nonce(c))
    first = social(c, id_token=tok)
    assert first["status"] == "success"
    again = social(new_client(), id_token=tok)
    assert again["status"] == "error" and again["code"] == "nonce_invalid"


def test_expired_nonce_is_rejected(monkeypatch):
    from datetime import timedelta
    from app.routes import api as api_routes
    from app.utils import get_istanbul_now
    c = new_client()
    nonce = fresh_nonce(c)
    later = get_istanbul_now() + timedelta(seconds=social_auth.NONCE_TTL_SECONDS + 5)
    monkeypatch.setattr(api_routes, "get_istanbul_now", lambda: later)
    res = social(c, id_token=token(nonce=nonce))
    assert res["status"] == "error" and res["code"] == "nonce_invalid"


def test_nonces_are_stored_only_as_hashes():
    nonce = fresh_nonce(new_client())
    with get_db() as conn:
        rows = [r[0] for r in conn.execute("SELECT nonce_hash FROM social_nonces").fetchall()]
    assert rows and nonce not in rows


def test_nonce_can_be_disabled_for_legacy_clients(monkeypatch):
    monkeypatch.setenv("SOCIAL_NONCE_REQUIRED", "0")
    assert social(new_client(), claims={"nonce": None})["status"] == "success"
