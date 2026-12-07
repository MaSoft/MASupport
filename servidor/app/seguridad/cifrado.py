"""Cifrado de secretos guardados en la base de datos (contraseñas de buzones, secreto de Graph/Entra, semilla TOTP).

RGPD art. 32.1.a: cifrado. La clave se deriva de APP_SECRET_KEY con HKDF (nunca se guarda) y cada uso lleva su
propio «contexto», así un valor cifrado para un fin no se puede descifrar como otro.
"""

from __future__ import annotations

import base64
import json
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import ajustes


@lru_cache(maxsize=16)
def _fernet(contexto: str) -> Fernet:
    clave = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"masupport-secretos-v1", info=contexto.encode()).derive(
        ajustes().app_secret_key.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(clave))


def cifrar(valor: str, contexto: str) -> str:
    return _fernet(contexto).encrypt(valor.encode("utf-8")).decode("ascii")


def descifrar(valor: str | None, contexto: str) -> str | None:
    if not valor:
        return None
    try:
        return _fernet(contexto).decrypt(valor.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def cifrar_bytes(datos: bytes, contexto: str) -> bytes:
    return _fernet(contexto).encrypt(datos)


def descifrar_bytes(datos: bytes, contexto: str) -> bytes | None:
    try:
        return _fernet(contexto).decrypt(datos)
    except (InvalidToken, ValueError):
        return None


def cifrar_json(datos: dict, contexto: str) -> str:
    return cifrar(json.dumps(datos, ensure_ascii=False), contexto)


def descifrar_json(valor: str | None, contexto: str) -> dict:
    texto = descifrar(valor, contexto)
    if not texto:
        return {}
    try:
        return json.loads(texto)
    except ValueError:
        return {}
