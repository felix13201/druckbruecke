"""Anmeldung, Sitzungen, CSRF-Schutz und Rollen."""

from __future__ import annotations

import datetime as _dt
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, Request

from .core import Core
from .db import now
from .security import DUMMY_HASH, new_token, token_hash, verify_password

COOKIE_NAME = "druckbruecke_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_FAILED = 5
LOCK_MINUTES = 10


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401, code: str = "unauthorized"):
        super().__init__(message)
        self.status = status
        self.code = code


def _utc(dt_text: str | None) -> _dt.datetime | None:
    return _dt.datetime.fromisoformat(dt_text) if dt_text else None


def _now_dt() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


class IpThrottle:
    """Begrenzt Anmeldeversuche je IP-Adresse (gleitendes Fenster, im Speicher)."""

    def __init__(self, limit: int = 30, window: float = 600):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def hit(self, ip: str) -> bool:
        t = time.monotonic()
        with self.lock:
            q = self.hits[ip]
            while q and t - q[0] > self.window:
                q.popleft()
            q.append(t)
            return len(q) <= self.limit


login_throttle = IpThrottle()


def public_user(user: dict) -> dict:
    return {
        "id": user["id"], "username": user["username"], "displayName": user["display_name"] or user["username"],
        "role": user["role"], "active": bool(user["active"]), "mustChangePassword": bool(user["must_change_password"]),
        "lastLoginAt": user.get("last_login_at"), "createdAt": user.get("created_at"),
    }


def authenticate(core: Core, username: str, password: str, ip: str) -> dict:
    if not login_throttle.hit(ip):
        raise AuthError("Zu viele Anmeldeversuche. Bitte einige Minuten warten.", 429, "throttled")
    user = core.db.one("SELECT * FROM users WHERE username = ?", (username.strip(),))
    if not user:
        verify_password(password, DUMMY_HASH)
        raise AuthError("Benutzername oder Passwort ist falsch.")
    locked = _utc(user["locked_until"])
    if locked and locked > _now_dt():
        raise AuthError("Das Konto ist nach mehreren Fehlversuchen vorübergehend gesperrt.", 423, "locked")
    if not verify_password(password, user["password_hash"]):
        failed = user["failed_logins"] + 1
        lock_until = (_now_dt() + _dt.timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds") \
            if failed >= MAX_FAILED else None
        core.db.execute("UPDATE users SET failed_logins = ?, locked_until = ? WHERE id = ?",
                        (0 if lock_until else failed, lock_until, user["id"]))
        if lock_until:
            core.audit(user, "login.locked", "user", user["id"], "Konto nach Fehlversuchen gesperrt", ip=ip)
        raise AuthError("Benutzername oder Passwort ist falsch.")
    if not user["active"]:
        raise AuthError("Das Konto ist deaktiviert.", 403, "inactive")
    core.db.execute("UPDATE users SET failed_logins = 0, locked_until = NULL, last_login_at = ? WHERE id = ?",
                    (now(), user["id"]))
    return core.db.one("SELECT * FROM users WHERE id = ?", (user["id"],))


def create_session(core: Core, user_id: int, request: Request) -> tuple[str, str]:
    token = new_token()
    csrf = new_token(24)
    created = _now_dt()
    expires = created + _dt.timedelta(hours=core.settings.session_max_hours)
    core.db.execute(
        "INSERT INTO sessions (id, user_id, csrf_token, created_at, last_seen_at, expires_at, user_agent, ip) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (token_hash(token), user_id, csrf, created.isoformat(timespec="seconds"),
         created.isoformat(timespec="seconds"), expires.isoformat(timespec="seconds"),
         (request.headers.get("user-agent") or "")[:300], client_ip(request)))
    core.db.execute("DELETE FROM sessions WHERE expires_at < ?", (created.isoformat(timespec="seconds"),))
    return token, csrf


def delete_session(core: Core, token: str | None) -> None:
    if token:
        core.db.execute("DELETE FROM sessions WHERE id = ?", (token_hash(token),))


def load_session(core: Core, token: str | None) -> tuple[dict, dict] | None:
    if not token:
        return None
    session = core.db.one("SELECT * FROM sessions WHERE id = ?", (token_hash(token),))
    if not session:
        return None
    t = _now_dt()
    idle_limit = _utc(session["last_seen_at"]) + _dt.timedelta(minutes=core.settings.session_idle_minutes)
    if _utc(session["expires_at"]) < t or idle_limit < t:
        core.db.execute("DELETE FROM sessions WHERE id = ?", (session["id"],))
        return None
    user = core.db.one("SELECT * FROM users WHERE id = ?", (session["user_id"],))
    if not user or not user["active"]:
        return None
    if (t - _utc(session["last_seen_at"])).total_seconds() > 60:
        core.db.execute("UPDATE sessions SET last_seen_at = ? WHERE id = ?",
                        (t.isoformat(timespec="seconds"), session["id"]))
    return session, user


def cookie_secure(core: Core, request: Request) -> bool:
    mode = core.settings.cookie_secure
    if mode in ("true", "1", "yes"):
        return True
    if mode in ("false", "0", "no"):
        return False
    return request.url.scheme == "https"


# --------------------------------------------------------------------------- FastAPI-Abhängigkeiten

def get_core(request: Request) -> Core:
    return request.app.state.core


class Principal:
    def __init__(self, user: dict, session: dict, ip: str):
        self.user = user
        self.session = session
        self.ip = ip

    @property
    def is_admin(self) -> bool:
        return self.user["role"] == "admin"


PASSWORD_CHANGE_ALLOWED = {"/api/session", "/api/logout", "/api/me/password"}


def current(request: Request, core: Core = Depends(get_core)) -> Principal:
    loaded = load_session(core, request.cookies.get(COOKIE_NAME))
    if not loaded:
        raise AuthError("Bitte anmelden.")
    session, user = loaded
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not sent or not secrets.compare_digest(sent, session["csrf_token"]):
            raise AuthError("Sicherheitsprüfung fehlgeschlagen. Bitte die Seite neu laden.", 403, "csrf")
    if user["must_change_password"] and request.url.path not in PASSWORD_CHANGE_ALLOWED:
        raise AuthError("Bitte zuerst ein neues Passwort festlegen.", 403, "password_change_required")
    return Principal(user, session, client_ip(request))


def admin(principal: Principal = Depends(current)) -> Principal:
    if not principal.is_admin:
        raise AuthError("Dafür sind Administratorrechte nötig.", 403, "forbidden")
    return principal
