"""Avisos permanentes al administrador de los escalados por «Situación de conflicto» (orden del usuario, 18/10/2026).

- Se crean al escalar con ese tipo (servicios/marcas.escalar) y avisan a los administradores.
- No desaparecen aunque coordinación atienda el escalado, se resuelva el ticket o se borre: la aplicación no tiene permiso
  de borrado sobre la tabla (migración 0024).
- Si el ticket se borra (retención u otro borrado del ORM), antes se guarda una CAPTURA de todo lo que tenía: datos,
  conversación completa (también notas internas), escalados y tiempo registrado. El administrador la ve solo en el aviso.
- Mientras el ticket exista, el aviso enlaza al ticket normal y muestra lo hecho después del escalado por el técnico y
  por coordinación, para seguir su actuación.
- Supresión de un contacto (RGPD art. 17) cuyos datos están en una captura: se avisa al administrador y él decide en ese
  momento (orden del usuario, 18/10/2026): ANONIMIZAR sus datos en la captura (irreversible) o CONSERVARLOS porque hacen
  falta para la formulación, el ejercicio o la defensa de reclamaciones (art. 17.3.e, comprobado en el BOE,
  DOUE-L-2016-80807). Conservar se puede cambiar después a anonimizar. Queda en `avisos_conflicto.rgpd` y en auditoría.
"""

from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.modelos import (
    AvisoConflicto, Contacto, Empresa, Escalado, Mensaje, RegistroTiempo, Tenant, Ticket, Usuario,
)

TEXTO_SUPRIMIDO = "[Contenido eliminado por supresión de datos]"
DECISIONES = {"anonimizar": "Anonimizados", "conservar": "Conservados para reclamaciones (RGPD art. 17.3.e)"}


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def crear(db: Session, tenant: Tenant, ticket: Ticket, e: Escalado, autor: Usuario) -> AvisoConflicto:
    empresa = db.get(Empresa, ticket.empresa_id) if ticket.empresa_id else None
    tecnico = db.get(Usuario, ticket.asignado_id) if ticket.asignado_id else None
    db.flush()  # el escalado necesita su id
    aviso = AvisoConflicto(tenant_id=tenant.id, ticket_id=ticket.id, escalado_id=e.id, ticket_codigo=ticket.codigo,
                           ticket_asunto=ticket.asunto, empresa_nombre=empresa.nombre if empresa else "",
                           tecnico_nombre=tecnico.nombre if tecnico else "", por_id=autor.id, por_nombre=autor.nombre,
                           motivo=e.motivo, revisado_por_nombre="")
    db.add(aviso)
    from app.servicios import avisos
    admins = list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.activo.is_(True),
                                                   Usuario.rol == "admin")).scalars())
    avisos.notificar_varios(db, tenant, admins, f"Situación de conflicto en {ticket.codigo}", f"{autor.nombre}: {e.motivo[:300]}",
                            "/coordinacion#conflictos", urgente=True, excepto=autor.id)
    return aviso


def _iso(v):
    return v.isoformat() if v else None


def captura_de(db: Session, t: Ticket) -> dict:
    """Todo lo del ticket, en texto, para que el administrador lo vea aunque el ticket ya no exista."""
    personas = {u.id: u.nombre for u in db.execute(select(Usuario).where(Usuario.tenant_id == t.tenant_id)).scalars()}
    empresa = db.get(Empresa, t.empresa_id) if t.empresa_id else None
    mensajes = db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id).order_by(Mensaje.creado)).scalars().all()
    escalados = db.execute(select(Escalado).where(Escalado.ticket_id == t.id).order_by(Escalado.creado)).scalars().all()
    regs = db.execute(select(RegistroTiempo).where(RegistroTiempo.ticket_id == t.id).order_by(RegistroTiempo.inicio)).scalars().all()
    return {
        "ticket": {"codigo": t.codigo, "contacto_id": str(t.contacto_id) if t.contacto_id else None, "asunto": t.asunto, "estado": t.estado, "prioridad": t.prioridad, "tipo": t.tipo,
                   "empresa": empresa.nombre if empresa else "", "tecnico": personas.get(t.asignado_id, ""),
                   "creado": _iso(t.creado), "resuelto_en": _iso(t.resuelto_en), "cerrado_en": _iso(t.cerrado_en),
                   "satisfaccion": t.satisfaccion, "satisfaccion_comentario": t.satisfaccion_comentario},
        "mensajes": [{"creado": _iso(m.creado), "autor": m.autor_nombre or personas.get(m.autor_usuario_id, ""), "tipo": m.tipo,
                      "cuerpo": m.cuerpo[:20000], "contacto_id": str(m.autor_contacto_id) if m.autor_contacto_id else None}
                     for m in mensajes],
        "escalados": [{"creado": _iso(x.creado), "tipo": x.tipo, "motivo": x.motivo, "por": personas.get(x.por_id, ""),
                       "atendido_en": _iso(x.atendido_en), "atendido_por": personas.get(x.atendido_por_id, ""),
                       "respuesta": x.respuesta} for x in escalados],
        "tiempo": [{"inicio": _iso(r.inicio), "persona": personas.get(r.usuario_id, ""), "minutos": r.minutos, "estado": r.estado,
                    "nota": r.nota} for r in regs],
    }


@event.listens_for(Session, "before_flush")
def _capturar_antes_de_borrar(sesion: Session, _contexto, _instancias) -> None:
    borrados = [o for o in sesion.deleted if isinstance(o, Ticket)]
    if not borrados:
        return
    with sesion.no_autoflush:
        for t in borrados:
            avisos_t = sesion.execute(select(AvisoConflicto).where(AvisoConflicto.ticket_id == t.id)).scalars().all()
            if not avisos_t:
                continue
            captura = captura_de(sesion, t)
            for a in avisos_t:
                a.captura, a.capturado_en, a.ticket_id = captura, ahora(), None
            # Contactos ya suprimidos (bloqueados, aún sin destruir) que quedan en la captura: decide el administrador.
            ids = {t.contacto_id} | set(sesion.execute(select(Mensaje.autor_contacto_id).where(
                Mensaje.ticket_id == t.id, Mensaje.autor_contacto_id.is_not(None))).scalars())
            ids.discard(None)
            if ids:
                bloqueados = sesion.execute(select(Contacto).where(Contacto.id.in_(ids), Contacto.bloqueado_en.is_not(None),
                                                                   Contacto.email != "")).scalars().all()
                anotados = [a for a in avisos_t for c in bloqueados if _anotar(a, c)]
                if anotados:
                    _avisar(sesion, sesion.get(Tenant, t.tenant_id), anotados)


# ---- Supresión de contactos (RGPD) -------------------------------------------------------------------------------

def _en_captura(captura: dict, c: Contacto) -> bool:
    cid = str(c.id)
    mensajes = captura.get("mensajes") or []
    if (captura.get("ticket") or {}).get("contacto_id") == cid or any(m.get("contacto_id") == cid for m in mensajes):
        return True
    # Capturas sin identificador de contacto (anteriores a la 0.19.1): por su nombre como autor o su correo en el texto.
    nombre, email = (c.nombre or "").strip().lower(), (c.email or "").strip().lower()
    return any("contacto_id" not in m and ((nombre and (m.get("autor") or "").strip().lower() == nombre)
                                           or (email and email in (m.get("cuerpo") or "").lower())) for m in mensajes)


def _anotar(a: AvisoConflicto, c: Contacto) -> bool:
    """Deja la decisión pendiente en el aviso; False si ese contacto ya estaba anotado o no aparece en la captura."""
    if not a.captura or not _en_captura(a.captura, c):
        return False
    entradas = [dict(x) for x in (a.rgpd or [])]
    if any(x.get("contacto_id") == str(c.id) for x in entradas):
        return False
    entradas.append({"contacto_id": str(c.id), "nombre": c.nombre, "email": c.email or "", "telefono": c.telefono or "",
                     "desde": ahora().isoformat(), "decision": "", "por": "", "en": None})
    a.rgpd = entradas  # lista nueva: el ORM no detecta cambios dentro del JSON
    return True


def _avisar(db: Session, tenant: Tenant, lista_avisos: list[AvisoConflicto]) -> None:
    from app.servicios import avisos
    admins = list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.activo.is_(True),
                                                   Usuario.rol == "admin")).scalars())
    for a in {x.id: x for x in lista_avisos}.values():
        avisos.notificar_varios(db, tenant, admins, f"Supresión de datos: decide sobre la captura de {a.ticket_codigo}",
                                "Un contacto que ha pedido la supresión aparece en la captura de una situación de conflicto. "
                                "Elige si se anonimizan sus datos o se conservan para posibles reclamaciones.",
                                f"/coordinacion/conflictos/{a.id}", urgente=True)


def marcar_supresion(db: Session, tenant: Tenant, c: Contacto) -> int:
    """Al suprimir un contacto: anota la decisión pendiente en cada captura con sus datos y avisa a los administradores."""
    anotados = [a for a in db.execute(select(AvisoConflicto).where(AvisoConflicto.tenant_id == tenant.id,
                                                                   AvisoConflicto.captura.is_not(None))).scalars()
                if _anotar(a, c)]
    if anotados:
        _avisar(db, tenant, anotados)
    return len(anotados)


def pendientes_rgpd(a: AvisoConflicto) -> list[dict]:
    return [x for x in (a.rgpd or []) if not x.get("decision")]


def _limpiador(terminos: list[str]):
    patrones = []
    for x in sorted({(x or "").strip() for x in terminos if x and len(x.strip()) >= 3}, key=len, reverse=True):
        inicio = r"\b" if re.match(r"\w", x) else ""
        fin = r"\b" if re.search(r"\w$", x) else ""
        patrones.append(re.compile(inicio + re.escape(x) + fin, re.IGNORECASE))

    def limpiar(texto):
        t = texto or ""
        for p in patrones:
            t = p.sub("[suprimido]", t)
        return t
    return limpiar


def anonimizar_captura(captura: dict, contacto_id: str, terminos: list[str]) -> dict:
    """Quita de la captura lo de ese contacto: sus mensajes, su comentario de la valoración y su nombre, correo y teléfono
    en el resto de textos. El resto de la captura (lo hecho por el equipo) se mantiene."""
    cap = copy.deepcopy(captura)
    limpiar = _limpiador(terminos)
    nombres = {(x or "").strip().lower() for x in terminos}
    for m in cap.get("mensajes") or []:
        suyo = m.get("contacto_id") == contacto_id or ("contacto_id" not in m and (m.get("autor") or "").strip().lower() in nombres)
        if suyo:
            m["cuerpo"], m["autor"] = TEXTO_SUPRIMIDO, "Contacto suprimido"
        else:
            m["cuerpo"], m["autor"] = limpiar(m.get("cuerpo")), limpiar(m.get("autor"))
    k = cap.get("ticket") or {}
    if k.get("contacto_id") == contacto_id:
        k["satisfaccion_comentario"] = ""
    k["asunto"] = limpiar(k.get("asunto"))
    for x in cap.get("escalados") or []:
        x["motivo"], x["respuesta"] = limpiar(x.get("motivo")), limpiar(x.get("respuesta"))
    for r in cap.get("tiempo") or []:
        r["nota"] = limpiar(r.get("nota"))
    return cap


def decidir(db: Session, a: AvisoConflicto, contacto_id: str, decision: str, actor: Usuario) -> None:
    """Decisión del administrador. Anonimizar no tiene vuelta atrás; conservar se puede cambiar luego a anonimizar."""
    if decision not in DECISIONES:
        raise ValueError("Elige anonimizar o conservar")
    entradas = [dict(x) for x in (a.rgpd or [])]
    x = next((e for e in entradas if e.get("contacto_id") == contacto_id), None)
    if x is None:
        raise ValueError("Ese contacto no tiene datos pendientes en esta captura")
    if x.get("decision") == "anonimizar":
        raise ValueError("Sus datos ya se anonimizaron")
    if decision == "anonimizar":
        c = db.get(Contacto, uuid.UUID(contacto_id))
        terminos = [x.get("nombre"), x.get("email"), x.get("telefono")] + ([c.nombre, c.email, c.telefono] if c else [])
        terminos = [t for t in terminos if t and t != "Contacto suprimido"]
        if a.captura:
            a.captura = anonimizar_captura(a.captura, contacto_id, terminos)
        limpiar = _limpiador(terminos)
        a.ticket_asunto, a.motivo = limpiar(a.ticket_asunto)[:250], limpiar(a.motivo)
        x.update(nombre="Contacto suprimido", email="", telefono="")
    x.update(decision=decision, por=actor.nombre, en=ahora().isoformat())
    a.rgpd = entradas


def lista(db: Session, tenant: Tenant) -> list[dict]:
    """Todos los avisos (los no revisados primero) con lo hecho después del escalado si el ticket sigue existiendo."""
    personas = {u.id: u for u in db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id)).scalars()}
    filas = db.execute(select(AvisoConflicto).where(AvisoConflicto.tenant_id == tenant.id)
                       .order_by(AvisoConflicto.revisado_en.is_not(None), AvisoConflicto.creado.desc())).scalars().all()
    res = []
    for a in filas:
        t = db.get(Ticket, a.ticket_id) if a.ticket_id else None
        e = db.get(Escalado, a.escalado_id) if a.escalado_id else None
        res.append({"a": a, "t": t, "e": e, "atendido_por": personas.get(e.atendido_por_id) if e else None,
                    "tecnico": personas.get(t.asignado_id) if t else None, "acciones": acciones(db, a, t, personas) if t else []})
    return res


def acciones(db: Session, a: AvisoConflicto, t: Ticket, personas: dict) -> list[dict]:
    """Lo escrito o cambiado en el ticket desde el escalado, con quién: técnico del ticket, coordinación, cliente o sistema."""
    res = []
    for m in db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id, Mensaje.creado >= a.creado).order_by(Mensaje.creado)
                        .limit(60)).scalars():
        u = personas.get(m.autor_usuario_id)
        if m.tipo == "sistema":
            papel = "Sistema"
        elif u is None:
            papel = "Cliente" if m.autor_contacto_id else "—"
        elif u.id == t.asignado_id:
            papel = "Técnico"
        elif u.rol in ("admin", "coordinador", "supervisor"):
            papel = "Coordinación"
        else:
            papel = "Equipo"
        res.append({"m": m, "papel": papel})
    return res
