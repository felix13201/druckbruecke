"""Verwaltung: Benutzer, SSH-Schlüssel, Einstellungen (nur Administratoren)."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import Principal, admin, current, get_core, public_user
from ..builder import DEFAULT_PREFIXES
from ..core import Core
from ..db import now
from ..printers import DEFAULTS as PRINTER_DEFAULTS, DUPLEX_MODES, PAPER_SIZES
from ..security import generate_ed25519, hash_password, load_private_key, password_problem, ssh_fingerprint
from ..text import clean_prefix
from . import ApiError
from .session import USERNAME_RE

router = APIRouter()


# --------------------------------------------------------------------------- Benutzer

class UserIn(BaseModel):
    username: str = Field(max_length=64)
    displayName: str = Field("", max_length=100)
    role: Literal["admin", "technician"] = "technician"
    password: str = Field(max_length=300)


class UserPatch(BaseModel):
    displayName: str | None = Field(None, max_length=100)
    role: Literal["admin", "technician"] | None = None
    active: bool | None = None


class PasswordReset(BaseModel):
    password: str = Field(max_length=300)


def _active_admins(core: Core, excluding: int | None = None) -> int:
    return core.db.scalar("SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1 AND id != ?",
                          (excluding or 0,))


@router.get("/users")
def list_users(principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    return {"users": [public_user(u) for u in core.db.all("SELECT * FROM users ORDER BY lower(username)")]}


@router.post("/users")
def create_user(body: UserIn, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    username = body.username.strip()
    if not USERNAME_RE.match(username):
        raise ApiError("Ungültiger Benutzername.", fields={"username": "2–64 Zeichen: Buchstaben, Ziffern, . _ @ -"})
    problem = password_problem(body.password, username)
    if problem:
        raise ApiError(problem, fields={"password": problem})
    ts = now()
    try:
        user_id = core.db.execute(
            "INSERT INTO users (username, display_name, password_hash, role, must_change_password, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (username, body.displayName.strip(), hash_password(body.password), body.role, ts, ts))
    except sqlite3.IntegrityError:
        raise ApiError("Diesen Benutzernamen gibt es bereits.", 409, {"username": "Bereits vergeben."})
    core.audit(principal.user, "user.create", "user", user_id, f"Benutzer {username} angelegt ({body.role})",
               ip=principal.ip)
    return {"user": public_user(core.db.one("SELECT * FROM users WHERE id = ?", (user_id,)))}


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserPatch, principal: Principal = Depends(admin),
                core: Core = Depends(get_core)):
    user = core.db.one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not user:
        raise ApiError("Benutzer nicht gefunden.", 404)
    demotes = (body.role == "technician" and user["role"] == "admin") or (body.active is False and user["role"] == "admin")
    if demotes and _active_admins(core, excluding=user_id) == 0:
        raise ApiError("Es muss mindestens ein aktiver Administrator bleiben.", 409)
    changes = []
    if body.displayName is not None:
        core.db.execute("UPDATE users SET display_name = ?, updated_at = ? WHERE id = ?",
                        (body.displayName.strip(), now(), user_id))
        changes.append("Anzeigename")
    if body.role is not None and body.role != user["role"]:
        core.db.execute("UPDATE users SET role = ?, updated_at = ? WHERE id = ?", (body.role, now(), user_id))
        changes.append(f"Rolle → {body.role}")
    if body.active is not None and bool(body.active) != bool(user["active"]):
        core.db.execute("UPDATE users SET active = ?, updated_at = ? WHERE id = ?",
                        (1 if body.active else 0, now(), user_id))
        if not body.active:
            core.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        changes.append("aktiviert" if body.active else "deaktiviert")
    if changes:
        core.audit(principal.user, "user.update", "user", user_id,
                   f"Benutzer {user['username']}: {', '.join(changes)}", ip=principal.ip)
    return {"user": public_user(core.db.one("SELECT * FROM users WHERE id = ?", (user_id,)))}


@router.post("/users/{user_id}/password")
def reset_password(user_id: int, body: PasswordReset, principal: Principal = Depends(admin),
                   core: Core = Depends(get_core)):
    user = core.db.one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not user:
        raise ApiError("Benutzer nicht gefunden.", 404)
    problem = password_problem(body.password, user["username"])
    if problem:
        raise ApiError(problem, fields={"password": problem})
    core.db.execute("UPDATE users SET password_hash = ?, must_change_password = 1, failed_logins = 0, "
                    "locked_until = NULL, updated_at = ? WHERE id = ?", (hash_password(body.password), now(), user_id))
    core.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    core.audit(principal.user, "user.password_reset", "user", user_id,
               f"Passwort von {user['username']} zurückgesetzt", ip=principal.ip)
    return {"ok": True}


# --------------------------------------------------------------------------- SSH-Schlüssel

class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    mode: Literal["generate", "import"] = "generate"
    privateKey: str = Field("", max_length=20000)
    passphrase: str = Field("", max_length=300)


def _key_out(row: dict, usage: int) -> dict:
    return {"id": row["id"], "name": row["name"], "type": row["key_type"], "publicKey": row["public_key"],
            "fingerprint": row["fingerprint"], "createdAt": row["created_at"], "siteCount": usage}


@router.get("/ssh-keys")
def list_keys(principal: Principal = Depends(current), core: Core = Depends(get_core)):
    rows = core.db.all("SELECT k.*, (SELECT COUNT(*) FROM sites s WHERE s.ssh_key_id = k.id) AS usage "
                       "FROM ssh_keys k ORDER BY lower(k.name)")
    return {"keys": [_key_out(r, r["usage"]) for r in rows]}


@router.post("/ssh-keys")
def create_key(body: KeyIn, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    name = body.name.strip()
    if body.mode == "generate":
        private, public = generate_ed25519(f"druckbruecke-{name}".replace(" ", "-"))
        key_type = "ssh-ed25519"
    else:
        try:
            private, key_type, public = load_private_key(body.privateKey, body.passphrase or None)
        except ValueError as exc:
            raise ApiError(str(exc), fields={"privateKey": str(exc)})
        public = f"{public} druckbruecke-{name}".replace("  ", " ")
    try:
        key_id = core.db.execute(
            "INSERT INTO ssh_keys (name, key_type, public_key, fingerprint, private_key_enc, created_at, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, key_type, public, ssh_fingerprint(public), core.box.encrypt(private), now(), principal.user["id"]))
    except sqlite3.IntegrityError:
        raise ApiError("Einen Schlüssel mit diesem Namen gibt es bereits.", 409, {"name": "Bereits vergeben."})
    core.audit(principal.user, "sshkey.create", "ssh_key", key_id,
               f"SSH-Schlüssel {name} {'erzeugt' if body.mode == 'generate' else 'importiert'}", ip=principal.ip)
    return {"key": _key_out(core.db.one("SELECT * FROM ssh_keys WHERE id = ?", (key_id,)), 0)}


@router.delete("/ssh-keys/{key_id}")
def delete_key(key_id: int, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    row = core.db.one("SELECT * FROM ssh_keys WHERE id = ?", (key_id,))
    if not row:
        raise ApiError("Schlüssel nicht gefunden.", 404)
    if core.db.scalar("SELECT COUNT(*) FROM sites WHERE ssh_key_id = ?", (key_id,)):
        raise ApiError("Der Schlüssel wird noch von Standorten verwendet.", 409)
    core.db.execute("DELETE FROM ssh_keys WHERE id = ?", (key_id,))
    core.audit(principal.user, "sshkey.delete", "ssh_key", key_id, f"SSH-Schlüssel {row['name']} gelöscht",
               ip=principal.ip)
    return {"ok": True}


# --------------------------------------------------------------------------- Einstellungen

class SettingsIn(BaseModel):
    printerPrefix: str = Field(max_length=40)
    driverPrefix: str = Field(max_length=40)
    protocol: Literal["RAW", "LPR"] = "RAW"
    portNumber: int = Field(9100, ge=1, le=65535)
    snmp: bool = True
    snmpCommunity: str = Field("public", max_length=64)
    paperSize: str = "A4"
    duplex: str = ""
    color: bool | None = None


def read_settings(core: Core) -> dict:
    prefixes = {**DEFAULT_PREFIXES, **(core.db.get_setting("prefixes", {}) or {})}
    defaults = {**PRINTER_DEFAULTS, **(core.db.get_setting("printerDefaults", {}) or {})}
    return {"printerPrefix": prefixes["printer"], "driverPrefix": prefixes["driver"], **defaults,
            "paperSizes": PAPER_SIZES, "duplexModes": DUPLEX_MODES}


@router.get("/settings")
def get_settings(principal: Principal = Depends(current), core: Core = Depends(get_core)):
    return read_settings(core)


@router.put("/settings")
def put_settings(body: SettingsIn, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    printer_prefix, driver_prefix = clean_prefix(body.printerPrefix), clean_prefix(body.driverPrefix)
    if printer_prefix == driver_prefix:
        raise ApiError("Drucker- und Treiberpakete brauchen unterschiedliche Präfixe.",
                       fields={"driverPrefix": "Muss sich vom Druckerpräfix unterscheiden."})
    if body.paperSize not in PAPER_SIZES or body.duplex not in DUPLEX_MODES:
        raise ApiError("Ungültige Voreinstellung.")
    core.db.set_setting("prefixes", {"printer": printer_prefix, "driver": driver_prefix})
    core.db.set_setting("printerDefaults", {
        "protocol": body.protocol, "portNumber": body.portNumber, "snmp": body.snmp,
        "snmpCommunity": body.snmpCommunity.strip() or "public", "paperSize": body.paperSize,
        "duplex": body.duplex, "color": body.color})
    core.audit(principal.user, "settings.update", "settings", "", "Einstellungen geändert", ip=principal.ip)
    return read_settings(core)
