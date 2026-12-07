"""Microsoft 365 por Microsoft Graph (lectura y envío del buzón de soporte, sin usuario conectado).

Seguridad: los permisos de aplicación de Graph concedidos en Entra ID valen para TODOS los buzones del inquilino.
Por eso la guía indica NO concederlos en Entra y dar solo «Application Mail.ReadWrite» y «Application Mail.Send»
con «RBAC para aplicaciones» de Exchange Online limitado al buzón de soporte (New-ServicePrincipal,
New-ManagementScope, New-ManagementRoleAssignment, Test-ServicePrincipalAuthorization). Microsoft indica que este
método sustituye a las Application Access Policies (learn.microsoft.com, «Role Based Access Control for Applications
in Exchange Online», comprobado el 16/10/2026).
El secreto se guarda cifrado (cifrado.py). Llamadas mínimas: 25 mensajes por lectura, solo los no leídos.
"""

from __future__ import annotations

import base64
import time
from urllib.parse import quote

import httpx

GRAPH = "https://graph.microsoft.com/v1.0"
_tokens: dict[tuple[str, str], tuple[str, float]] = {}


def token(cfg: dict) -> str:
    clave = (cfg.get("entra_tenant_id", ""), cfg.get("client_id", ""))
    actual = _tokens.get(clave)
    if actual and actual[1] > time.time() + 60:
        return actual[0]
    r = httpx.post(f"https://login.microsoftonline.com/{quote(clave[0])}/oauth2/v2.0/token", data={
        "client_id": clave[1], "client_secret": cfg.get("client_secret", ""), "grant_type": "client_credentials",
        "scope": "https://graph.microsoft.com/.default"}, timeout=20)
    if r.status_code != 200:
        raise RuntimeError("Microsoft no ha dado acceso (revisa el inquilino, el id de la aplicación y el secreto)")
    datos = r.json()
    _tokens[clave] = (datos["access_token"], time.time() + int(datos.get("expires_in", 3000)))
    return datos["access_token"]


def _cab(cfg: dict) -> dict:
    return {"Authorization": f"Bearer {token(cfg)}"}


def probar(cfg: dict, buzon: str) -> None:
    r = httpx.get(f"{GRAPH}/users/{quote(buzon)}/mailFolders/inbox", headers=_cab(cfg), timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"No se puede leer el buzón {buzon} (código {r.status_code}). Revisa la asignación «Application Mail.ReadWrite» de RBAC para aplicaciones.")


def no_leidos(cfg: dict, buzon: str, maximo: int = 25) -> list[dict]:
    r = httpx.get(f"{GRAPH}/users/{quote(buzon)}/mailFolders/inbox/messages", headers=_cab(cfg), timeout=30, params={
        "$filter": "isRead eq false", "$top": str(maximo),
        "$select": "id,internetMessageId,subject,from,body,hasAttachments,internetMessageHeaders,receivedDateTime"})
    if r.status_code != 200:
        raise RuntimeError(f"Error al leer el buzón (código {r.status_code})")
    return r.json().get("value", [])


def adjuntos(cfg: dict, buzon: str, mensaje_id: str) -> list[tuple[str, bytes]]:
    r = httpx.get(f"{GRAPH}/users/{quote(buzon)}/messages/{quote(mensaje_id)}/attachments", headers=_cab(cfg), timeout=60)
    if r.status_code != 200:
        return []
    salida = []
    for a in r.json().get("value", []):
        if a.get("@odata.type") == "#microsoft.graph.fileAttachment" and a.get("contentBytes") and not a.get("isInline"):
            salida.append((a.get("name", "adjunto"), base64.b64decode(a["contentBytes"])))
    return salida


def marcar_leido(cfg: dict, buzon: str, mensaje_id: str) -> None:
    httpx.patch(f"{GRAPH}/users/{quote(buzon)}/messages/{quote(mensaje_id)}", headers=_cab(cfg), json={"isRead": True}, timeout=20)


def enviar(cfg: dict, buzon: str, nombre: str, para: str, asunto: str, cuerpo: str, cabeceras: dict,
           adjunto: tuple[str, bytes] | None = None) -> None:
    extra = [{"name": k, "value": v} for k, v in (cabeceras or {}).items() if k.lower().startswith("x-")]
    mensaje = {"subject": asunto, "body": {"contentType": "Text", "content": cuerpo},
               "toRecipients": [{"emailAddress": {"address": para}}], "from": {"emailAddress": {"address": buzon, "name": nombre}}}
    if adjunto:
        # Adjunto en línea (fileAttachment en base64): pensado para archivos pequeños como un informe en PDF.
        import base64
        mensaje["attachments"] = [{"@odata.type": "#microsoft.graph.fileAttachment", "name": adjunto[0],
                                   "contentType": "application/pdf", "contentBytes": base64.b64encode(adjunto[1]).decode()}]
    if extra:
        mensaje["internetMessageHeaders"] = extra
    r = httpx.post(f"{GRAPH}/users/{quote(buzon)}/sendMail", headers=_cab(cfg), json={"message": mensaje, "saveToSentItems": True}, timeout=30)
    if r.status_code not in (200, 202):
        raise RuntimeError(f"Microsoft no ha enviado el correo (código {r.status_code})")
