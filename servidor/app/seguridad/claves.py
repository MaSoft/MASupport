"""Contraseñas, tokens de un uso, doble factor (TOTP) y códigos de recuperación."""

from __future__ import annotations

import hashlib
import hmac
import secrets

import bcrypt
import pyotp

_BCRYPT_MAX = 72
MIN_LONGITUD = 12
# Las más usadas (lista corta: la comprobación fuerte es la longitud mínima).
_COMUNES = {
    "123456789012", "contraseña123", "password1234", "qwertyuiopas", "000000000000", "111111111111",
    "123456123456", "abcdefghijkl", "masupport123", "soporte12345", "contrasena123", "administrador",
}


def problema_contrasena(clave: str, email: str = "", nombre: str = "") -> str | None:
    """Texto del problema o None si vale. Política: 12+ caracteres, no común, sin el correo ni el nombre."""
    if len(clave) < MIN_LONGITUD:
        return f"Debe tener al menos {MIN_LONGITUD} caracteres"
    if len(clave.encode("utf-8")) > _BCRYPT_MAX:
        return "Es demasiado larga (máximo 72 bytes)"
    baja = clave.lower()
    if baja in _COMUNES or len(set(baja)) < 4:
        return "Es demasiado fácil de adivinar"
    usuario = email.split("@")[0].lower()
    if len(usuario) >= 4 and usuario in baja:
        return "No puede contener tu correo"
    for parte in nombre.lower().split():
        if len(parte) >= 4 and parte in baja:
            return "No puede contener tu nombre"
    return None


def hash_contrasena(clave: str) -> str:
    datos = clave.encode("utf-8")
    if len(datos) > _BCRYPT_MAX:
        raise ValueError("Contraseña demasiado larga")
    return bcrypt.hashpw(datos, bcrypt.gensalt(rounds=12)).decode("ascii")


def comprobar_contrasena(clave: str, guardada: str | None) -> bool:
    if not guardada:
        return False
    try:
        return bcrypt.checkpw(clave.encode("utf-8")[:_BCRYPT_MAX], guardada.encode("ascii"))
    except ValueError:
        return False


# Mismo coste exista o no el usuario: el tiempo de respuesta no revela qué correos están dados de alta.
_SENUELO = hash_contrasena("masupport-senuelo-sin-uso")


def coste_senuelo(clave: str) -> None:
    comprobar_contrasena(clave, _SENUELO)


def token_seguro(n: int = 32) -> str:
    return secrets.token_urlsafe(n)


def huella(valor: str) -> str:
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()


def iguales(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# ---- Doble factor -------------------------------------------------------------------------------------------------

def nueva_semilla_totp() -> str:
    return pyotp.random_base32()


def uri_totp(semilla: str, email: str, emisor: str) -> str:
    return pyotp.TOTP(semilla).provisioning_uri(name=email, issuer_name=emisor)


def comprobar_totp(semilla: str | None, codigo: str) -> bool:
    if not semilla:
        return False
    codigo = "".join(c for c in codigo if c.isdigit())
    if len(codigo) != 6:
        return False
    # Una ventana de 30 s antes y después (reloj del móvil algo desajustado).
    return pyotp.TOTP(semilla).verify(codigo, valid_window=1)


_ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def nuevos_codigos_recuperacion(n: int = 10) -> list[str]:
    return ["-".join("".join(secrets.choice(_ALFABETO) for _ in range(4)) for _ in range(2)) for _ in range(n)]


def normalizar_codigo(c: str) -> str:
    c = "".join(ch for ch in c.upper() if ch.isalnum())
    return f"{c[:4]}-{c[4:8]}" if len(c) == 8 else c
