"""Anmeldung, Ersteinrichtung, eigenes Passwort."""

from __future__ import annotations

import re
import secrets

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from .. import APP_NAME, __version__
from ..auth import (COOKIE_NAME, Principal, authenticate, client_ip, cookie_secure, create_session, current,
                    delete_session, get_core, load_session, public_user)
from ..core import Core
from ..db import now
from ..security import hash_password, normalize_setup_code, password_problem, verify_password
from . import ApiError

router = APIRouter()
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{1,63}$")


class LoginIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=300)


class SetupIn(BaseModel):
    token: str = Field(max_length=100)
    username: str = Field(max_length=64)
    displayName: str = Field("", max_length=100)
    password: str = Field(max_length=300)


class PasswordIn(BaseModel):
    currentPassword: str = Field(max_length=300)
    newPassword: str = Field(max_length=300)


def _set_cookie(response: Response, core: Core, request: Request, token: str) -> None:
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="strict", secure=cookie_secure(core, request),
                        max_age=core.settings.session_max_hours * 3600, path="/")


@router.get("/session")
def session_info(request: Request, core: Core = Depends(get_core)):
    loaded = load_session(core, request.cookies.get(COOKIE_NAME))
    data = {"app": {"name": APP_NAME, "version": __version__}, "setupRequired": core.setup_token is not None and not core.db.scalar("SELECT COUNT(*) FROM users"),
            "user": None, "csrf": None}
    if loaded:
        session, user = loaded
        data["user"] = public_user(user)
        data["csrf"] = session["csrf_token"]
    return data


@router.post("/setup")
def setup(body: SetupIn, request: Request, response: Response, core: Core = Depends(get_core)):
    if core.setup_token is None or core.db.scalar("SELECT COUNT(*) FROM users"):
        raise ApiError("Die Einrichtung ist bereits abgeschlossen.", 409, code="setup_done")
    if not secrets.compare_digest(normalize_setup_code(body.token), normalize_setup_code(core.setup_token)):
        raise ApiError("Der Einrichtungscode ist falsch. Er steht im Protokoll des Servers.", 403,
                       {"token": "Code stimmt nicht."})
    if not USERNAME_RE.match(body.username.strip()):
        raise ApiError("Ungültiger Benutzername.", fields={"username": "2–64 Zeichen: Buchstaben, Ziffern, . _ @ -"})
    problem = password_problem(body.password, body.username)
    if problem:
        raise ApiError(problem, fields={"password": problem})
    ts = now()
    user_id = core.db.execute(
        "INSERT INTO users (username, display_name, password_hash, role, created_at, updated_at, last_login_at) "
        "VALUES (?, ?, ?, 'admin', ?, ?, ?)",
        (body.username.strip(), body.displayName.strip(), hash_password(body.password), ts, ts, ts))
    core.finish_setup()
    user = core.db.one("SELECT * FROM users WHERE id = ?", (user_id,))
    core.audit(user, "setup", "user", user_id, "Ersteinrichtung: Administrator angelegt", ip=client_ip(request))
    token, csrf = create_session(core, user_id, request)
    _set_cookie(response, core, request, token)
    return {"user": public_user(user), "csrf": csrf}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, core: Core = Depends(get_core)):
    user = authenticate(core, body.username, body.password, client_ip(request))
    token, csrf = create_session(core, user["id"], request)
    _set_cookie(response, core, request, token)
    core.audit(user, "login", "user", user["id"], "Angemeldet", ip=client_ip(request))
    return {"user": public_user(user), "csrf": csrf}


@router.post("/logout")
def logout(request: Request, response: Response, principal: Principal = Depends(current),
           core: Core = Depends(get_core)):
    delete_session(core, request.cookies.get(COOKIE_NAME))
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.post("/me/password")
def change_password(body: PasswordIn, request: Request, response: Response,
                    principal: Principal = Depends(current), core: Core = Depends(get_core)):
    user = principal.user
    if not verify_password(body.currentPassword, user["password_hash"]):
        raise ApiError("Das aktuelle Passwort ist falsch.", fields={"currentPassword": "Stimmt nicht."})
    problem = password_problem(body.newPassword, user["username"])
    if problem:
        raise ApiError(problem, fields={"newPassword": problem})
    if verify_password(body.newPassword, user["password_hash"]):
        raise ApiError("Das neue Passwort muss sich vom alten unterscheiden.", fields={"newPassword": "Unverändert."})
    core.db.execute("UPDATE users SET password_hash = ?, must_change_password = 0, updated_at = ? WHERE id = ?",
                    (hash_password(body.newPassword), now(), user["id"]))
    # Alle anderen Sitzungen beenden, aktuelle Sitzung erneuern
    core.db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
    token, csrf = create_session(core, user["id"], request)
    _set_cookie(response, core, request, token)
    core.audit(user, "password.change", "user", user["id"], "Eigenes Passwort geändert", ip=principal.ip)
    fresh = core.db.one("SELECT * FROM users WHERE id = ?", (user["id"],))
    return {"user": public_user(fresh), "csrf": csrf}
