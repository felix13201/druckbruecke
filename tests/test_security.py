import pytest

from druckbruecke.security import (SecretBox, generate_ed25519, hash_password, load_private_key, password_problem,
                                   ssh_fingerprint, verify_password)


def test_password_hash_roundtrip():
    h = hash_password("Richtig-langes-Passwort")
    assert h.startswith("scrypt$")
    assert verify_password("Richtig-langes-Passwort", h)
    assert not verify_password("falsch", h)
    assert not verify_password("x", "kaputt")
    assert hash_password("a") != hash_password("a")  # Salz


def test_password_policy():
    assert password_problem("kurz")
    assert password_problem("aaaaaaaaaaaa")
    assert password_problem("Benutzer123", "benutzer123")
    assert password_problem("Gutes-Passwort-42") is None


def test_secret_box():
    box = SecretBox("schluessel")
    token = box.encrypt("geheim")
    assert "geheim" not in token
    assert box.decrypt(token) == "geheim"
    with pytest.raises(ValueError):
        SecretBox("anderer").decrypt(token)


def test_generate_and_import_key():
    private, public = generate_ed25519("druckbruecke-test")
    assert public.startswith("ssh-ed25519 ") and public.endswith("druckbruecke-test")
    assert ssh_fingerprint(public).startswith("SHA256:")
    pem, key_type, pub2 = load_private_key(private)
    assert key_type == "ssh-ed25519"
    assert pub2.split()[1] == public.split()[1]
    with pytest.raises(ValueError):
        load_private_key("-----BEGIN OPENSSH PRIVATE KEY-----\nmüll\n-----END OPENSSH PRIVATE KEY-----")
