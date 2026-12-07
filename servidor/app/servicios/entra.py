"""Inicio de sesión con Microsoft (Entra ID): OpenID Connect con código + PKCE, validación del id_token con las claves
públicas de Microsoft (firma, emisor, audiencia, caducidad y nonce).

Reglas (CLAUDE.md, «Seguridad»): se identifica a la persona por ``tid`` + ``oid`` (no por el correo, que en cuentas
de otras organizaciones no es fiable). Solo el personal del inquilino configurado puede entrar la primera vez por su
UPN; clientes y externos deben VINCULAR antes la cuenta desde su perfil.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import urlencode

import httpx
import jwt

AUTORIDAD = "https://login.microsoftonline.com/organizations"
_jwks: dict[str, jwt.PyJWKClient] = {}


def pkce() -> tuple[str, str]:
    verificador = secrets.token_urlsafe(48)
    reto = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
    return verificador, reto


def url_autorizar(client_id: str, redirect_uri: str, estado: str, nonce: str, reto: str) -> str:
    return f"{AUTORIDAD}/oauth2/v2.0/authorize?" + urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": redirect_uri, "response_mode": "query",
        "scope": "openid profile email", "state": estado, "nonce": nonce, "code_challenge": reto,
        "code_challenge_method": "S256", "prompt": "select_account"})


def canjear_codigo(client_id: str, secreto: str, codigo: str, redirect_uri: str, verificador: str) -> dict:
    r = httpx.post(f"{AUTORIDAD}/oauth2/v2.0/token", data={
        "client_id": client_id, "client_secret": secreto, "grant_type": "authorization_code", "code": codigo,
        "redirect_uri": redirect_uri, "code_verifier": verificador, "scope": "openid profile email"}, timeout=20)
    if r.status_code != 200:
        raise ValueError("Microsoft no ha aceptado el inicio de sesión")
    return r.json()


def validar_id_token(id_token: str, client_id: str, nonce: str) -> dict:
    sin_verificar = jwt.decode(id_token, options={"verify_signature": False})
    tid = sin_verificar.get("tid", "")
    if not tid or not all(c in "0123456789abcdef-" for c in tid.lower()):
        raise ValueError("Token de Microsoft no válido")
    cliente = _jwks.setdefault(tid, jwt.PyJWKClient(f"https://login.microsoftonline.com/{tid}/discovery/v2.0/keys"))
    clave = cliente.get_signing_key_from_jwt(id_token)
    datos = jwt.decode(id_token, clave.key, algorithms=["RS256"], audience=client_id,
                       issuer=f"https://login.microsoftonline.com/{tid}/v2.0", options={"require": ["exp", "iat", "aud", "iss"]})
    if not secrets.compare_digest(str(datos.get("nonce", "")), nonce):
        raise ValueError("Respuesta de Microsoft no válida (nonce)")
    return datos
