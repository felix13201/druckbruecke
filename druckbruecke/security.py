"""Passwörter, Tokens, Verschlüsselung gespeicherter Geheimnisse und SSH-Schlüssel."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes

# scrypt: ~64 MiB Speicher, ~100 ms – angemessen für eine Verwaltungsanwendung
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 15, 8, 1
MIN_PASSWORD_LENGTH = 10


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P,
                            maxmem=128 * 1024 * 1024, dklen=32)
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N, _SCRYPT_R, _SCRYPT_P,
        base64.b64encode(salt).decode(), base64.b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(hash_b64)
        digest = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt_b64), n=int(n), r=int(r),
                                p=int(p), maxmem=128 * 1024 * 1024, dklen=len(expected))
        return hmac.compare_digest(digest, expected)
    except (ValueError, TypeError):
        return False


# Für Benutzer, die es nicht gibt: gleiche Rechenzeit wie bei echten Konten (kein Ausspähen von Namen)
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def password_problem(password: str, username: str = "") -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein."
    if username and password.lower() == username.lower():
        return "Das Passwort darf nicht dem Benutzernamen entsprechen."
    if len(set(password)) < 5:
        return "Das Passwort ist zu einfach."
    return None


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


SETUP_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # ohne leicht verwechselbare Zeichen (0/O, 1/I/L)


def new_setup_code() -> str:
    """Einrichtungscode zum Abtippen von der Konsole, z. B. K7QM-4XPA-HR2D-9WTE (ca. 79 Bit)."""
    raw = "".join(secrets.choice(SETUP_ALPHABET) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def normalize_setup_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SecretBox:
    """Verschlüsselt Geheimnisse (SSH-Schlüssel) mit einem aus dem Anwendungsschlüssel abgeleiteten Fernet-Schlüssel."""

    def __init__(self, secret_key: str):
        derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"druckbruecke", info=b"secret-box-v1").derive(
            secret_key.encode("utf-8"))
        self._fernet = Fernet(base64.urlsafe_b64encode(derived))

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken:
            raise ValueError("Gespeicherter Schlüssel kann nicht entschlüsselt werden – wurde DRUCKBRUECKE_SECRET_KEY geändert?")


def ssh_fingerprint(public_key_line: str) -> str:
    """SHA256-Fingerabdruck wie bei ssh-keygen -l."""
    parts = public_key_line.split()
    blob = base64.b64decode(parts[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def generate_ed25519(comment: str) -> tuple[str, str]:
    """Erzeugt ein Ed25519-Schlüsselpaar. Gibt (privater Schlüssel im OpenSSH-Format, öffentliche Zeile) zurück."""
    key = ed25519.Ed25519PrivateKey.generate()
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                serialization.NoEncryption()).decode("ascii")
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    return private, f"{public} {comment}".strip()


def load_private_key(text: str, passphrase: str | None = None) -> tuple[str, str, str]:
    """Liest einen privaten Schlüssel (OpenSSH oder PEM), gibt (unverschlüsseltes OpenSSH-PEM, Typ, öffentliche Zeile) zurück."""
    data = text.strip().encode("utf-8") + b"\n"
    pw = passphrase.encode("utf-8") if passphrase else None
    try:
        key = serialization.load_ssh_private_key(data, password=pw)
    except ValueError:
        try:
            key = serialization.load_pem_private_key(data, password=pw)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Schlüssel kann nicht gelesen werden: {exc}")
    except TypeError:
        raise ValueError("Der Schlüssel ist mit einer Passphrase geschützt – bitte Passphrase angeben.")
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                serialization.NoEncryption()).decode("ascii")
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    return private, public.split()[0], public
