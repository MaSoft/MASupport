"""Cola de correo saliente. Se envía con el buzón de la empresa (SMTP o Microsoft 365) o, si no tiene, con el de la
plataforma. Solo texto plano: nada de HTML que pueda esconder enlaces o rastreadores. Como mucho un PDF adjunto (los
informes aprobados).
"""

from __future__ import annotations

import logging
import smtplib
import ssl
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.servicios.buzones import config_buzon
from app.config import ajustes
from app.modelos import Buzon, CorreoSaliente, Tenant
from app.seguridad.cifrado import descifrar_json

log = logging.getLogger("masupport.correo")
MAX_INTENTOS = 8


def encolar(db: Session, tenant_id: uuid.UUID, para: str, asunto: str, cuerpo: str, automatico: bool = True,
            en_respuesta_a: str = "", message_id: str = "", adjunto_ruta: str = "", adjunto_nombre: str = "") -> str:
    """Añade un correo a la cola y devuelve su Message-ID (para enlazar las respuestas al ticket)."""
    para = (para or "").strip()
    if not para or "@" not in para:
        return ""
    dominio = para.split("@")[-1]
    mid = message_id or make_msgid(domain="masupport")
    cab = {"Message-ID": mid}
    if en_respuesta_a:
        cab["In-Reply-To"] = en_respuesta_a
        cab["References"] = en_respuesta_a
    if automatico:
        # RFC 3834: así los contestadores automáticos no responden y no se forman bucles.
        cab["Auto-Submitted"] = "auto-generated"
    db.add(CorreoSaliente(tenant_id=tenant_id, para=para[:254], asunto=asunto[:300].replace("\n", " "),
                          cuerpo=cuerpo, cabeceras=cab, adjunto_ruta=adjunto_ruta or "", adjunto_nombre=(adjunto_nombre or "")[:200]))
    log.debug("Correo en cola para %s", dominio)
    return mid


def _buzon_envio(db: Session, tenant_id) -> Buzon | None:
    return db.execute(select(Buzon).where(Buzon.tenant_id == tenant_id, Buzon.activo.is_(True), Buzon.para_envio.is_(True))
                      .order_by(Buzon.nombre)).scalars().first()


def _smtp(host: str, puerto: int, usuario: str | None, clave: str | None, seguridad: str, msg: EmailMessage) -> None:
    contexto = ssl.create_default_context()
    if seguridad == "ssl":
        with smtplib.SMTP_SSL(host, puerto, context=contexto, timeout=30) as c:
            if usuario:
                c.login(usuario, clave or "")
            c.send_message(msg)
    else:
        with smtplib.SMTP(host, puerto, timeout=30) as c:
            if seguridad == "starttls":
                c.starttls(context=contexto)
            if usuario:
                c.login(usuario, clave or "")
            c.send_message(msg)


def _adjunto(correo: CorreoSaliente) -> tuple[str, bytes] | None:
    if not correo.adjunto_ruta:
        return None
    from app.servicios.adjuntos import ruta_absoluta
    return correo.adjunto_nombre or "documento.pdf", ruta_absoluta(correo.adjunto_ruta).read_bytes()


def enviar_uno(db: Session, tenant: Tenant, correo: CorreoSaliente) -> None:
    buzon = _buzon_envio(db, tenant.id)
    nombre = tenant.nombre
    adjunto = _adjunto(correo)
    if buzon is not None and buzon.tipo == "m365":
        from app.servicios import graph
        cfg = config_buzon(db, buzon)
        graph.enviar(cfg, buzon.direccion, nombre, correo.para, correo.asunto, correo.cuerpo, correo.cabeceras, adjunto)
        return
    msg = EmailMessage()
    msg["To"] = correo.para
    msg["Subject"] = correo.asunto
    for k, v in (correo.cabeceras or {}).items():
        msg[k] = v
    msg.set_content(correo.cuerpo)
    if adjunto:
        msg.add_attachment(adjunto[1], maintype="application", subtype="pdf", filename=adjunto[0])
    if buzon is not None:
        cfg = config_buzon(db, buzon)
        msg["From"] = formataddr((nombre, buzon.direccion))
        _smtp(cfg.get("smtp_host", ""), int(cfg.get("smtp_puerto") or 587), cfg.get("smtp_usuario") or cfg.get("usuario"),
              cfg.get("smtp_clave") or cfg.get("clave"), cfg.get("smtp_seguridad", "starttls"), msg)
        return
    a = ajustes()
    if not a.smtp_host or not a.smtp_remitente:
        raise RuntimeError("La empresa no tiene buzón de envío y la plataforma no tiene SMTP configurado")
    msg["From"] = formataddr((nombre, a.smtp_remitente))
    _smtp(a.smtp_host, a.smtp_puerto, a.smtp_usuario, a.smtp_clave, a.smtp_seguridad, msg)


def procesar_cola(db: Session, tenant: Tenant, limite: int = 50) -> int:
    enviados = 0
    pendientes = db.execute(select(CorreoSaliente).where(
        CorreoSaliente.tenant_id == tenant.id, CorreoSaliente.enviado_en.is_(None),
        CorreoSaliente.intentos < MAX_INTENTOS).order_by(CorreoSaliente.creado).limit(limite)).scalars().all()
    for c in pendientes:
        try:
            enviar_uno(db, tenant, c)
            c.enviado_en = datetime.now(timezone.utc)
            c.ultimo_error = ""
            enviados += 1
        except Exception as e:  # noqa: BLE001 - se reintenta en el siguiente ciclo
            c.intentos += 1
            c.ultimo_error = str(e)[:500]
            log.warning("Correo no enviado (intento %s): %s", c.intentos, e)
        db.commit()
    return enviados
