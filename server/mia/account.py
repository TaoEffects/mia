"""Account management. Passwords never appear in responses or logs; mutations use short transactions."""
import sqlite3
import unicodedata

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, SecretStr

from .auth import COOKIE, MAX_PASSWORD_BYTES, _token_hash, current_user, normalize_login, public_user
from .db import new_id, now

router = APIRouter(prefix="/api")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


def display_name(value: str) -> str:
    if any(unicodedata.category(c).startswith("C") for c in value):
        raise HTTPException(422, "Le nom ne doit pas contenir de caractères de contrôle.")
    value = value.strip()
    if not 1 <= len(value) <= 40:
        raise HTTPException(422, "Le nom doit contenir 1 à 40 caractères, sans caractères de contrôle.")
    return value


def new_password(first: SecretStr, second: SecretStr) -> bytes:
    value = first.get_secret_value()
    if value != second.get_secret_value() or not value or len(value.encode()) > MAX_PASSWORD_BYTES:
        raise HTTPException(422, "Les mots de passe doivent être identiques, non vides et au plus 72 octets.")
    return value.encode()


class Password(Input):
    current_password: SecretStr
    password: SecretStr
    confirmation: SecretStr


@router.post("/account/password")
def change_password(body: Password, request: Request, user=Depends(current_user)):
    password = new_password(body.password, body.confirmation)
    limits = request.app.state.login_limits
    keys = limits.begin(user["email"], request.client.host if request.client else "unknown")
    current = body.current_password.get_secret_value().encode()
    ok = False
    try:
        ok = len(current) <= MAX_PASSWORD_BYTES and bcrypt.checkpw(current, user["password_hash"].encode())
        if not ok:
            raise HTTPException(400, "Le mot de passe actuel est incorrect.")
        if current == password:
            raise HTTPException(422, "Choisis un mot de passe différent du mot de passe actuel.")
        hashed = bcrypt.hashpw(password, bcrypt.gensalt()).decode()
        store = request.app.state.store
        with store.connect() as c:
            c.execute("begin immediate")
            # A simultaneous password change or deactivation must invalidate this stale verification.
            result = c.execute("update users set password_hash = ?, must_change_password = 0 "
                               "where id = ? and password_hash = ? and active = 1",
                               (hashed, user["id"], user["password_hash"]))
            if result.rowcount != 1:
                raise HTTPException(409, "Le compte a changé. Reconnecte-toi.")
            token = _token_hash(request.cookies[COOKIE])
            if not c.execute("select 1 from sessions where token_hash = ? and user_id = ? and expires_at > ?",
                             (token, user["id"], now())).fetchone():
                raise HTTPException(401, "not signed in")
            c.execute("delete from sessions where user_id = ? and token_hash != ?", (user["id"], token))
    finally:
        limits.end(keys, ok)
    return public_user(request, store.user_by_email(user["email"]))


class Name(Input):
    display_name: str


@router.put("/account/name")
def change_name(body: Name, request: Request, user=Depends(current_user)):
    name = display_name(body.display_name)
    store = request.app.state.store
    with store.connect() as c:
        c.execute("update users set display_name = ? where id = ?", (name, user["id"]))
    return public_user(request, store.user_by_email(user["email"]))


def admin(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "administrators only")
    return user


def members(request):
    family = request.app.state.family
    with request.app.state.store.connect() as c:
        return [{"id": r["id"], "login": r["email"].split("@")[0],
                 "display_name": r["display_name"] or family.for_user(r).display_name or r["name"],
                 "role": r["role"], "locale": r["locale"], "active": bool(r["active"]),
                 "last_login": r["last_login"]} for r in c.execute("select * from users order by created_at, name")]


@router.get("/admin/accounts")
def list_accounts(request: Request, user=Depends(admin)):
    return members(request)


class NewAccount(Name):
    login: str
    locale: str
    password: SecretStr
    confirmation: SecretStr
    must_change_password: bool = True


@router.post("/admin/accounts", status_code=201)
def add_account(body: NewAccount, request: Request, user=Depends(admin)):
    name = display_name(body.display_name)
    login = body.login.strip()
    # An identifier only, never a mailbox. Normalization is exactly the login route's.
    if not 1 <= len(login) <= 40 or any(not (ch.isalnum() or ch in "-_.") for ch in login):
        raise HTTPException(422, "Prénom invalide.")
    if body.locale not in ("fr", "ja"):
        raise HTTPException(422, "Langue invalide.")
    # the same identifier as the sign-in builds (auth.login): the domain falls back to the family's addresses
    domain = request.app.state.settings.login_domain or next(iter(request.app.state.family._people), "user@example.org").split("@")[-1]
    email = normalize_login(login, domain)
    password = new_password(body.password, body.confirmation)
    hashed = bcrypt.hashpw(password, bcrypt.gensalt()).decode()
    try:
        with request.app.state.store.connect() as c:
            c.execute("insert into users (id,email,name,display_name,role,locale,password_hash,created_at,must_change_password,managed_defaults) "
                      "values (?,?,?,?,?,?,?,?,?,1)", (new_id(), email, login, name, "user", body.locale + ("-FR" if body.locale == "fr" else "-JP"),
                                                     hashed, now(), int(body.must_change_password)))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Ce prénom est déjà utilisé.") from None
    return members(request)


class Active(Input):
    active: bool


@router.put("/admin/accounts/{account_id}/active")
def set_active(account_id: str, body: Active, request: Request, user=Depends(admin)):
    with request.app.state.store.connect() as c:
        c.execute("begin immediate")
        target = c.execute("select * from users where id = ?", (account_id,)).fetchone()
        if target is None:
            raise HTTPException(404, "Compte introuvable.")
        if not body.active:
            if account_id == user["id"]:
                raise HTTPException(409, "Tu ne peux pas désactiver ton propre compte.")
            if target["role"] == "admin" and target["active"] and c.execute(
                    "select count(*) from users where role = 'admin' and active = 1").fetchone()[0] <= 1:
                raise HTTPException(409, "Le dernier administrateur doit rester actif.")
            c.execute("delete from sessions where user_id = ?", (account_id,))
        c.execute("update users set active = ? where id = ?", (int(body.active), account_id))
    return members(request)
