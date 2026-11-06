"""Sign-in with the existing accounts (bcrypt hashes imported from Open WebUI) and cookie sessions.

- The cookie holds a random token; the database only keeps its sha256, so a copied database opens no session.
- HttpOnly (no script can read it) and SameSite=Lax; Secure only behind HTTPS (see config.secure_cookies).
- Every request that changes something must carry the X-Mia header (see main.py): a page on another site
  cannot add it without the browser asking this server first, and this server never allows it.
"""
import hashlib
import secrets

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

COOKIE = "mia_session"
# bcrypt only reads 72 bytes, and Open WebUI refuses longer passwords at sign-up (utils/auth.py,
# PASSWORD_BCRYPT_MAX_BYTES): no imported account can have one, so a longer one is simply wrong.
MAX_PASSWORD_BYTES = 72
# Compared against when the account does not exist, so a wrong name takes as long as a wrong password.
_DUMMY_HASH = bcrypt.hashpw(b"mia", bcrypt.gensalt())


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_login(login: str, domain: str) -> str:
    login = login.strip().lower()
    return login if "@" in login else f"{login}@{domain}"


def public_user(request: Request, row) -> dict:
    from .settings import colours_of, text_size_of, personalization
    p = request.app.state.family.for_user(row)
    stored = request.app.state.store.get_settings(row["id"])
    return {"text_size": text_size_of(p, stored), "id": row["id"], "name": row["name"], "email": row["email"], "role": row["role"], "locale": row["locale"],
            **colours_of(p, stored), **personalization(stored),
            "must_change_password": bool(row["must_change_password"]),
            "display_name": row["display_name"] or p.display_name or row["name"], "hello": list(p.hello), "hello_sub": list(p.hello_sub)}


def current_user(request: Request):
    token = request.cookies.get(COOKIE)
    row = request.app.state.store.session_user(_token_hash(token)) if token else None
    if row is None:
        raise HTTPException(401, "not signed in")
    if row["must_change_password"] and request.url.path not in {"/api/me", "/api/account/password"}:
        raise HTTPException(403, "password change required")
    return row


class Login(BaseModel):
    login: str
    password: str


router = APIRouter(prefix="/api")


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    settings, store = request.app.state.settings, request.app.state.store
    domain = settings.login_domain or next(iter(request.app.state.family._people), "user@example.org").split("@")[-1]
    account = normalize_login(body.login, domain)
    limits = request.app.state.login_limits
    keys = limits.begin(account, request.client.host if request.client else "unknown")
    row = store.user_by_email(account)
    password = body.password.encode()
    too_long = len(password) > MAX_PASSWORD_BYTES
    stored = row["password_hash"].encode() if row and not too_long else _DUMMY_HASH
    # Always one bcrypt check, so the answer takes as long whatever is wrong.
    ok = False
    try:
        ok = bcrypt.checkpw(password[:MAX_PASSWORD_BYTES], stored) and row is not None and bool(row["active"]) and not too_long
    finally:
        limits.end(keys, ok)
    if not ok or row is None or too_long:
        raise HTTPException(401, "wrong name or password")
    token = secrets.token_urlsafe(32)
    try:
        store.add_session(_token_hash(token), row["id"], settings.session_days, expected_hash=row["password_hash"])
    except ValueError:
        raise HTTPException(401, "wrong name or password") from None
    response.set_cookie(COOKIE, token, max_age=settings.session_days * 86400, httponly=True,
                        samesite="lax", secure=settings.secure_cookies, path="/")
    return public_user(request, row)


@router.post("/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        request.app.state.store.drop_session(_token_hash(token))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request, user=Depends(current_user)):
    return public_user(request, user)
