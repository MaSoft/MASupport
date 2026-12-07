"""Correo entrante → tickets.

- Respuesta a un ticket: el asunto lleva «[#número]» o el correo responde a uno nuestro (In-Reply-To/References) Y el
  remitente es el contacto del ticket o alguien de su empresa → se añade al ticket (no crea otro).
- Remitente conocido (contacto activo) → ticket nuevo con la prioridad de «correo».
- Remitente desconocido → bandeja «Por revisar» (nadie se da de alta solo; protege del spam). Si su dominio está en
  «Dominios de correo» de una empresa, se crea el contacto en esa empresa y el ticket directamente.
- Bucles: se ignoran respuestas automáticas (Auto-Submitted, Precedence, X-Autoreply), los correos del propio buzón y
  más de 20 correos por hora del mismo remitente. Un Message-ID ya procesado no se repite.
- Suplantación: si el servidor de correo marca el mensaje como no auténtico (DMARC fallido, o SPF y DKIM fallidos en
  «Authentication-Results»), no se fía del remitente y va a «Por revisar» aunque parezca de un contacto.
- HTML saneado con nh3 (sin scripts, sin estilos ni imágenes externas); se quita el texto citado de respuestas.
"""

from __future__ import annotations

import email
import email.policy
import imaplib
import logging
import re
import ssl
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr

import nh3
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.servicios.buzones import config_buzon
from app.modelos import Buzon, Contacto, CorreoPendiente, CorreoProcesado, Empresa, Mensaje, Tenant, Ticket
from app.seguridad.cifrado import descifrar_json
from app.servicios import adjuntos as adj
from app.servicios import tickets as svc

log = logging.getLogger("masupport.correo")
_NUMERO = re.compile(r"\[#(\d{1,9})\]")
# Código con el formato elegido por la empresa (p. ej. «[INC-001000]», «[#001000]»; servicios/numeracion.py).
_CODIGO = re.compile(r"\[((?:#|[A-Za-z][A-Za-z0-9-]{0,9})\d{1,9})\]")
_CORTE = re.compile(r"^(-{2,}\s*(Mensaje original|Original Message)|El .{5,80} escribió:|On .{5,80} wrote:|De: .+|From: .+)\s*$",
                    re.IGNORECASE | re.MULTILINE)
ETIQUETAS = {"a", "abbr", "b", "blockquote", "br", "code", "div", "em", "h1", "h2", "h3", "h4", "hr", "i", "li", "ol", "p",
             "pre", "span", "strong", "table", "tbody", "td", "th", "thead", "tr", "u", "ul"}
MAX_POR_HORA = 20


def sanear_html(html: str) -> str:
    # Se recorta ANTES de sanear: recortar lo ya saneado podía dejar una etiqueta a medias («<a href="…) que el navegador
    # completaba con el HTML de la página. nh3 cierra lo que quede abierto.
    return nh3.clean((html or "")[:200_000], tags=ETIQUETAS, attributes={"a": {"href"}, "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan"}},
                     url_schemes={"http", "https", "mailto"}, link_rel="noopener noreferrer nofollow")


def html_a_texto(html: str) -> str:
    texto = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", html or "")
    texto = re.sub(r"<[^>]+>", "", texto)
    import html as h
    return re.sub(r"\n{3,}", "\n\n", h.unescape(texto)).strip()


def quitar_citado(texto: str) -> str:
    m = _CORTE.search(texto or "")
    limpio = texto[:m.start()] if m else texto
    lineas = [ln for ln in limpio.splitlines() if not ln.lstrip().startswith(">")]
    return "\n".join(lineas).strip() or (texto or "").strip()


def es_automatico(cabeceras: dict[str, str]) -> bool:
    c = {k.lower(): (v or "").lower() for k, v in cabeceras.items()}
    if c.get("auto-submitted", "no") not in ("", "no"):
        return True
    if c.get("precedence", "") in ("bulk", "junk", "list", "auto_reply"):
        return True
    return any(k in c for k in ("x-autoreply", "x-autorespond", "x-auto-response-suppress-all"))


def sospechoso(cabeceras: dict[str, str]) -> bool:
    ar = " ".join(v.lower() for k, v in cabeceras.items() if k.lower() == "authentication-results")
    if not ar:
        return False
    return "dmarc=fail" in ar or ("spf=fail" in ar and "dkim=fail" in ar)


def _ya_procesado(db: Session, tenant_id, mid: str) -> bool:
    return bool(mid) and db.execute(select(CorreoProcesado.id).where(CorreoProcesado.tenant_id == tenant_id, CorreoProcesado.message_id == mid)).first() is not None


def _demasiados(db: Session, tenant_id, remitente: str) -> bool:
    hace = datetime.now(timezone.utc) - timedelta(hours=1)
    n = db.execute(select(func.count()).select_from(CorreoPendiente).where(
        CorreoPendiente.tenant_id == tenant_id, CorreoPendiente.remitente == remitente, CorreoPendiente.recibido > hace)).scalar()
    n += db.execute(select(func.count()).select_from(Mensaje).join(Contacto, Contacto.id == Mensaje.autor_contacto_id).where(
        Mensaje.tenant_id == tenant_id, Contacto.email == remitente, Mensaje.creado > hace, Mensaje.origen == "correo")).scalar()
    return n >= MAX_POR_HORA


def _ticket_al_que_responde(db: Session, tenant_id, asunto: str, referencias: list[str]) -> Ticket | None:
    # 1) El código tal cual sale en nuestros asuntos («[#12]», «[INC-001000]»).
    for codigo in _CODIGO.findall(asunto or ""):
        t = db.execute(select(Ticket).where(Ticket.tenant_id == tenant_id, func.upper(Ticket.codigo) == codigo.upper())).scalar_one_or_none()
        if t is not None:
            return t
    # 2) «[#12]» de un correo enviado antes de renumerar: el ticket que tenía ese número (nunca coincide con uno actual).
    m = _NUMERO.search(asunto or "")
    if m:
        n = int(m.group(1))
        t = db.execute(select(Ticket).where(Ticket.tenant_id == tenant_id, or_(Ticket.numero_anterior == n, Ticket.numero == n))
                       .order_by(Ticket.numero_anterior.is_(None))).scalars().first()
        if t is not None:
            return t
    refs = [r for r in referencias if r]
    if refs:
        t = db.execute(select(Ticket).where(Ticket.tenant_id == tenant_id, Ticket.correo_hilo.in_(refs))).scalars().first()
        if t is not None:
            return t
        m2 = db.execute(select(Mensaje).where(Mensaje.tenant_id == tenant_id, Mensaje.correo_message_id.in_(refs))).scalars().first()
        if m2 is not None:
            return db.get(Ticket, m2.ticket_id)
    return None


def _puede_responder(db: Session, t: Ticket, contacto: Contacto | None) -> bool:
    if contacto is None:
        return False
    if t.contacto_id == contacto.id:
        return True
    return bool(t.empresa_id and contacto.empresa_id == t.empresa_id)


def procesar(db: Session, tenant: Tenant, buzon: Buzon, *, remitente: str, nombre: str, asunto: str, texto: str, html: str,
             message_id: str, referencias: list[str], cabeceras: dict, archivos: list[tuple[str, bytes]]) -> str:
    """Devuelve lo que se ha hecho: respuesta | ticket | revisar | ignorado."""
    remitente = (remitente or "").strip().lower()
    if not remitente or "@" not in remitente:
        return "ignorado"
    if remitente == buzon.direccion.lower() or es_automatico(cabeceras) or _ya_procesado(db, tenant.id, message_id):
        return "ignorado"
    if _demasiados(db, tenant.id, remitente):
        log.warning("Demasiados correos de %s: se ignora", remitente.split("@")[-1])
        return "ignorado"
    if message_id:
        db.add(CorreoProcesado(tenant_id=tenant.id, message_id=message_id[:300]))
    limpio_html = sanear_html(html) if html else ""
    cuerpo = quitar_citado(texto or html_a_texto(limpio_html))
    falso = sospechoso(cabeceras)
    contacto = None if falso else db.execute(select(Contacto).where(Contacto.tenant_id == tenant.id, Contacto.email == remitente,
                                                                    Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None))).scalars().first()
    if contacto is None and not falso:
        dominio = remitente.split("@")[-1]
        empresa = next((e for e in db.execute(select(Empresa).where(Empresa.tenant_id == tenant.id, Empresa.activo.is_(True),
                                                                    Empresa.dominios_correo.ilike(f"%{dominio}%"))).scalars()
                        if dominio in [d.strip() for d in e.dominios_correo.split(",")]), None)
        if empresa is not None:
            contacto = Contacto(tenant_id=tenant.id, empresa_id=empresa.id, nombre=(nombre or remitente)[:120], email=remitente)
            db.add(contacto)
            db.flush()
    t = _ticket_al_que_responde(db, tenant.id, asunto, referencias)
    # Quien está en copia también puede contestar (si el correo no es sospechoso de suplantación).
    copia = svc.copia_por_email(db, t, remitente) if t is not None and not falso else None
    if t is not None and (_puede_responder(db, t, contacto) or copia is not None):
        if contacto is not None and not _puede_responder(db, t, contacto):
            contacto = None  # contacto de otra empresa en copia: responde como externo
        m = svc.responder(db, tenant, t, cuerpo, contacto=contacto, origen="correo", cuerpo_html="", message_id=message_id,
                          copia=copia if contacto is None else None)
        db.flush()
        _guardar_archivos(db, tenant, archivos, ticket_id=t.id, mensaje_id=m.id)
        return "respuesta"
    if contacto is None:
        p = CorreoPendiente(tenant_id=tenant.id, buzon_id=buzon.id, motivo="sospechoso" if falso else "desconocido",
                            remitente=remitente[:254], nombre_remitente=(nombre or "")[:160],
                            asunto=(asunto or "")[:250], cuerpo=cuerpo[:100_000], cuerpo_html=limpio_html, message_id=(message_id or "")[:300])
        db.add(p)
        db.flush()
        _guardar_archivos(db, tenant, archivos, correo_pendiente_id=p.id)
        from app.servicios import avisos
        avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id), "Correo de un remitente desconocido",
                                f"{remitente}: {asunto[:100]}", "/revisar")
        return "revisar"
    t = svc.crear_ticket(db, tenant, asunto=asunto or "(sin asunto)", cuerpo=cuerpo, origen="correo", contacto=contacto,
                         grupo_id=buzon.grupo_id, cuerpo_html=limpio_html, message_id=message_id, buzon_id=buzon.id)
    db.flush()
    primero = db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id)).scalars().first()
    _guardar_archivos(db, tenant, archivos, ticket_id=t.id, mensaje_id=primero.id if primero else None)
    return "ticket"


def _guardar_archivos(db: Session, tenant: Tenant, archivos, **destino) -> None:
    for nombre, datos in archivos[:15]:
        try:
            adj.guardar(db, tenant, nombre, datos, **destino)
        except adj.AdjuntoNoValido as e:
            log.info("Adjunto no admitido: %s", e)


# ---- IMAP ---------------------------------------------------------------------------------------------------------

def _partes(msg) -> tuple[str, str, list[tuple[str, bytes]]]:
    texto, html, archivos = "", "", []
    for parte in msg.walk():
        if parte.is_multipart():
            continue
        disp = (parte.get_content_disposition() or "").lower()
        tipo = parte.get_content_type()
        if disp == "attachment" or (parte.get_filename() and disp != "inline"):
            datos = parte.get_payload(decode=True) or b""
            archivos.append((parte.get_filename() or "adjunto", datos))
        elif tipo == "text/plain" and not texto:
            texto = parte.get_content()
        elif tipo == "text/html" and not html:
            html = parte.get_content()
    return texto, html, archivos


def leer_imap(db: Session, tenant: Tenant, buzon: Buzon, maximo: int = 25) -> dict:
    cfg = config_buzon(db, buzon)
    resumen = {"respuesta": 0, "ticket": 0, "revisar": 0, "ignorado": 0}
    contexto = ssl.create_default_context()
    puerto = int(cfg.get("imap_puerto") or 993)
    with imaplib.IMAP4_SSL(cfg.get("imap_host", ""), puerto, ssl_context=contexto, timeout=60) as c:
        c.login(cfg.get("usuario", ""), cfg.get("clave", ""))
        c.select(cfg.get("carpeta") or "INBOX")
        estado, datos = c.uid("search", None, "UNSEEN")
        if estado != "OK":
            raise RuntimeError("No se pudo buscar en el buzón")
        for uid in (datos[0].split() if datos and datos[0] else [])[:maximo]:
            estado, partes = c.uid("fetch", uid, "(RFC822)")
            if estado != "OK" or not partes or not isinstance(partes[0], tuple):
                continue
            msg = email.message_from_bytes(partes[0][1], policy=email.policy.default)
            nombre, remitente = parseaddr(str(msg.get("From", "")))
            texto, html, archivos = _partes(msg)
            refs = [r.strip() for r in re.split(r"\s+", f"{msg.get('In-Reply-To', '')} {msg.get('References', '')}") if r.strip()]
            cabeceras = {k: str(v) for k, v in msg.items() if k.lower() in ("auto-submitted", "precedence", "x-autoreply", "x-autorespond", "x-auto-response-suppress", "authentication-results")}
            try:
                hecho = procesar(db, tenant, buzon, remitente=remitente, nombre=nombre, asunto=str(msg.get("Subject", "")), texto=texto, html=html,
                                 message_id=str(msg.get("Message-ID", "")).strip(), referencias=refs, cabeceras=cabeceras, archivos=archivos)
                db.commit()
            except Exception:  # noqa: BLE001 - un correo raro no para el resto
                db.rollback()
                log.exception("Correo no procesado")
                hecho = "ignorado"
            resumen[hecho] += 1
            c.uid("store", uid, "+FLAGS", "(\\Seen)")
    return resumen


def leer_m365(db: Session, tenant: Tenant, buzon: Buzon) -> dict:
    from app.servicios import graph
    cfg = config_buzon(db, buzon)
    resumen = {"respuesta": 0, "ticket": 0, "revisar": 0, "ignorado": 0}
    for m in graph.no_leidos(cfg, buzon.direccion):
        cab = {h.get("name", ""): h.get("value", "") for h in (m.get("internetMessageHeaders") or [])}
        refs = [r for r in re.split(r"\s+", f"{cab.get('In-Reply-To', '')} {cab.get('References', '')}") if r]
        cuerpo = m.get("body") or {}
        html = cuerpo.get("content", "") if cuerpo.get("contentType") == "html" else ""
        texto = cuerpo.get("content", "") if cuerpo.get("contentType") == "text" else ""
        de = (m.get("from") or {}).get("emailAddress") or {}
        archivos = graph.adjuntos(cfg, buzon.direccion, m["id"]) if m.get("hasAttachments") else []
        try:
            hecho = procesar(db, tenant, buzon, remitente=de.get("address", ""), nombre=de.get("name", ""), asunto=m.get("subject") or "",
                             texto=texto, html=html, message_id=m.get("internetMessageId", ""), referencias=refs,
                             cabeceras={k: v for k, v in cab.items() if k.lower() in ("auto-submitted", "precedence", "x-autoreply", "x-autorespond", "authentication-results")},
                             archivos=archivos)
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("Correo no procesado")
            hecho = "ignorado"
        resumen[hecho] += 1
        graph.marcar_leido(cfg, buzon.direccion, m["id"])
    return resumen


def leer_buzon(db: Session, tenant: Tenant, buzon: Buzon) -> dict:
    try:
        r = leer_m365(db, tenant, buzon) if buzon.tipo == "m365" else leer_imap(db, tenant, buzon)
        buzon.ultimo_error = ""
    except Exception as e:  # noqa: BLE001
        db.rollback()
        buzon = db.get(Buzon, buzon.id)
        buzon.ultimo_error = str(e)[:500]
        r = {"error": str(e)}
    buzon.ultima_lectura = datetime.now(timezone.utc)
    db.commit()
    return r


def probar_imap(cfg: dict) -> None:
    with imaplib.IMAP4_SSL(cfg.get("imap_host", ""), int(cfg.get("imap_puerto") or 993), ssl_context=ssl.create_default_context(), timeout=30) as c:
        c.login(cfg.get("usuario", ""), cfg.get("clave", ""))
        estado, _ = c.select(cfg.get("carpeta") or "INBOX", readonly=True)
        if estado != "OK":
            raise RuntimeError("No existe la carpeta del buzón")

