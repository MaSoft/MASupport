"""Ciclo de vida del ticket: alta, prioridad, plazos (SLA), reparto, respuestas, estados y avisos."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ajustes_empresa import ajuste
from app.config import ajustes
from app.modelos import (
    PRIORIDADES, Contacto, ContadorAsistencia, ContadorTicket, Empresa, Grupo, GrupoMiembro, Mensaje,
    PoliticaSla, Tenant, Ticket, TicketCopia, Usuario,
)
from app.servicios import avisos, correo_saliente, numeracion
from app.servicios.sla import Calendario, objetivo

from app.vocabulario import SegunTipo, como  # noqa: E402  (textos de IT interno solo al pintar sus páginas)

NOMBRES_ESTADO = SegunTipo({"nuevo": "Nuevo", "abierto": "Abierto", "pendiente": "Esperando al cliente", "tercero": "Esperando a un tercero",
                            "aparcado": "Aparcado", "resuelto": "Resuelto", "cerrado": "Cerrado"}, {"pendiente": "Esperando al empleado"})
NOMBRES_PRIORIDAD = {"baja": "Baja", "media": "Media", "alta": "Alta", "urgente": "Urgente"}
NOMBRES_ORIGEN = {"portal": "Portal", "correo": "Correo", "telefono": "Teléfono", "manual": "Manual", "api": "Móvil"}
NOMBRES_TIPO = {"incidencia": "Incidencia", "peticion": "Petición", "consulta": "Consulta", "notificacion": "Notificación"}
# Abiertos: los que cuentan en listas, contadores y estadísticas. «Aparcado» (p. ej. un proyecto largo) no cuenta para
# nada: ni plazos ni estadísticas; no se cierra ni se reabre solo.
ABIERTOS = ("nuevo", "abierto", "pendiente", "tercero")
# Con motivo obligatorio (lo ve el cliente).
ESPERAS = ("pendiente", "tercero")
# Plazo (SLA) parado.
PAUSADOS = ("pendiente", "tercero", "aparcado")


class ErrorEstado(ValueError):
    pass


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def url_base(db: Session, tenant: Tenant, para: str = "soporte") -> str:
    """Ver servicios/dominios.py: el de soporte o, para los clientes, el de usuarios si la empresa tiene uno."""
    from app.servicios import dominios
    return dominios.url_base(db, tenant, para)


def siguiente_numero(db: Session, tenant_id: uuid.UUID, modelo=ContadorTicket) -> int:
    fila = db.execute(select(modelo).where(modelo.tenant_id == tenant_id).with_for_update()).scalar_one_or_none()
    if fila is None:
        fila = modelo(tenant_id=tenant_id, ultimo=0)
        db.add(fila)
        db.flush()
        fila = db.execute(select(modelo).where(modelo.tenant_id == tenant_id).with_for_update()).scalar_one()
    fila.ultimo += 1
    db.flush()
    return fila.ultimo


def siguiente_asistencia(db: Session, tenant_id: uuid.UUID) -> int:
    return siguiente_numero(db, tenant_id, ContadorAsistencia)


def _max_prioridad(a: str, b: str) -> str:
    if b not in PRIORIDADES:
        return a
    return a if PRIORIDADES.index(a) >= PRIORIDADES.index(b) else b


def prioridad_inicial(tenant: Tenant, origen: str, empresa: Empresa | None, impacto: str | None = None) -> str:
    if origen == "portal":
        p = ajuste(tenant, "prioridad_portal")
        if impacto:
            p = _max_prioridad(p, ajuste(tenant, "impacto_portal").get(impacto, p))
    elif origen == "correo":
        p = ajuste(tenant, "prioridad_correo")
    else:
        p = ajuste(tenant, "prioridad_telefono")
    if p not in PRIORIDADES:
        p = "media"
    if empresa is not None and empresa.prioridad_minima:
        p = _max_prioridad(p, empresa.prioridad_minima)
    return p


def politica_de(db: Session, tenant_id, empresa: Empresa | None) -> PoliticaSla | None:
    if empresa is not None and empresa.sla_id:
        p = db.get(PoliticaSla, empresa.sla_id)
        if p is not None:
            return p
    return db.execute(select(PoliticaSla).where(PoliticaSla.tenant_id == tenant_id, PoliticaSla.por_defecto.is_(True))).scalars().first()


def calendario(db: Session, tenant: Tenant, ticket: Ticket) -> Calendario:
    politica = db.get(PoliticaSla, ticket.sla_id) if ticket.sla_id else None
    return Calendario.de_politica(politica, tenant.zona_horaria)


def aplicar_sla(db: Session, tenant: Tenant, ticket: Ticket, desde: datetime | None = None) -> None:
    empresa = db.get(Empresa, ticket.empresa_id) if ticket.empresa_id else None
    politica = politica_de(db, tenant.id, empresa)
    ticket.sla_id = politica.id if politica else None
    cal = Calendario.de_politica(politica, tenant.zona_horaria)
    desde = desde or ticket.creado or ahora()
    if ticket.primera_respuesta_en is None:
        ticket.vence_respuesta = cal.sumar(desde, objetivo(politica, ticket.prioridad, "respuesta"))
    ticket.vence_resolucion = cal.sumar(desde, objetivo(politica, ticket.prioridad, "resolucion"))
    ticket.aviso_sla_enviado = ""


def tecnicos_de_grupo(db: Session, tenant_id, grupo_id) -> list[Usuario]:
    return list(db.execute(select(Usuario).join(GrupoMiembro, GrupoMiembro.usuario_id == Usuario.id).where(
        GrupoMiembro.grupo_id == grupo_id, Usuario.tenant_id == tenant_id, Usuario.activo.is_(True),
        Usuario.disponible.is_(True), Usuario.rol.in_(("tecnico", "supervisor", "coordinador", "admin")))
        .order_by(Usuario.nombre)).scalars())


def reparto_automatico(db: Session, tenant: Tenant, ticket: Ticket) -> Usuario | None:
    """Turnos (uno tras otro) o carga (el que menos tickets abiertos tiene) entre los disponibles del grupo."""
    if not ticket.grupo_id or ticket.asignado_id:
        return None
    grupo = db.get(Grupo, ticket.grupo_id)
    if grupo is None or grupo.reparto == "manual":
        return None
    candidatos = tecnicos_de_grupo(db, tenant.id, grupo.id)
    if ticket.sede_id is not None:
        # IT interno con sedes (0.23.0): entre los del grupo que atienden la sede del ticket (si no hay ninguno, nadie:
        # que lo reparta coordinación antes que mandárselo a alguien que no puede verlo).
        from app.servicios import sedes
        atienden = sedes.atienden(db, tenant.id, ticket.sede_id)
        candidatos = [c for c in candidatos if c.rol == "admin" or c.id in atienden]
    if not candidatos:
        return None
    if grupo.reparto == "turnos":
        ids = [c.id for c in candidatos]
        i = (ids.index(grupo.ultimo_asignado_id) + 1) % len(ids) if grupo.ultimo_asignado_id in ids else 0
        elegido = candidatos[i]
    else:
        cargas = dict(db.execute(select(Ticket.asignado_id, func.count()).where(
            Ticket.tenant_id == tenant.id, Ticket.estado.in_(ABIERTOS), Ticket.asignado_id.in_([c.id for c in candidatos]))
            .group_by(Ticket.asignado_id)).all())
        elegido = min(candidatos, key=lambda c: (cargas.get(c.id, 0), c.nombre))
    grupo.ultimo_asignado_id = elegido.id
    return elegido


def mensaje_sistema(db: Session, ticket: Ticket, texto: str) -> None:
    db.add(Mensaje(tenant_id=ticket.tenant_id, ticket_id=ticket.id, tipo="sistema", cuerpo=texto, autor_nombre="MASupport"))


def crear_ticket(db: Session, tenant: Tenant, *, asunto: str, cuerpo: str, origen: str,
                 contacto: Contacto | None = None, empresa: Empresa | None = None, prioridad: str | None = None,
                 tipo: str = "incidencia", grupo_id=None, asignado: Usuario | None = None, creado_por: Usuario | None = None,
                 impacto: str | None = None, cuerpo_html: str = "", message_id: str = "", buzon_id=None,
                 avisar_cliente: bool = True, categoria_id=None, sede_id=None) -> Ticket:
    if empresa is None and contacto is not None and contacto.empresa_id:
        empresa = db.get(Empresa, contacto.empresa_id)
    p = prioridad if prioridad in PRIORIDADES else prioridad_inicial(tenant, origen, empresa, impacto)
    if empresa is not None and empresa.prioridad_minima:
        p = _max_prioridad(p, empresa.prioridad_minima)
    numero = siguiente_numero(db, tenant.id)
    t = Ticket(tenant_id=tenant.id, numero=numero, codigo=numeracion.codigo(tenant, numero), asunto=(asunto.strip() or "(sin asunto)")[:250],
               estado="nuevo", prioridad=p, origen=origen, tipo=tipo if tipo in NOMBRES_TIPO else "incidencia",
               empresa_id=empresa.id if empresa else None, contacto_id=contacto.id if contacto else None,
               grupo_id=grupo_id, creado_por_id=creado_por.id if creado_por else None, buzon_id=buzon_id, categoria_id=categoria_id,
               correo_hilo=message_id[:300], creado=ahora(), actualizado=ahora(), sede_id=sede_id)
    db.add(t)
    db.flush()  # sin sede elegida, toma la de su departamento (evento en modelos.py)
    aplicar_sla(db, tenant, t)
    autor = contacto.nombre if contacto else (creado_por.nombre if creado_por else "")
    db.add(Mensaje(tenant_id=tenant.id, ticket_id=t.id, tipo="publico", cuerpo=cuerpo, cuerpo_html=cuerpo_html,
                   autor_contacto_id=contacto.id if contacto and origen in ("portal", "correo") else None,
                   autor_usuario_id=creado_por.id if creado_por and origen not in ("portal", "correo") else None,
                   autor_nombre=autor, origen="correo" if origen == "correo" else ("api" if origen == "api" else "web"),
                   correo_message_id=message_id[:300]))
    elegido = asignado or reparto_automatico(db, tenant, t)
    base = url_base(db, tenant, "usuarios")
    if elegido is not None:
        asignar(db, tenant, t, elegido, actor=creado_por, avisar=True)
    else:
        avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id, t.sede_id), f"Ticket nuevo {t.codigo} sin asignar",
                                t.asunto, f"/tickets/{t.numero}", urgente=p == "urgente",
                                excepto=creado_por.id if creado_por else None)
    if avisar_cliente and contacto is not None and contacto.email and not contacto.bloqueado_en:
        mid = correo_saliente.encolar(
            db, tenant.id, contacto.email, f"[{t.codigo}] {t.asunto}",
            f"Hola {contacto.nombre}:\n\nHemos recibido su solicitud y le hemos asignado el número {t.codigo}.\n"
            f"Puede seguirla en {base}/portal/tickets/{t.numero}\n\nPara añadir información, responda a este correo "
            f"sin cambiar el asunto.\n\n{tenant.nombre}", en_respuesta_a=message_id)
        if not t.correo_hilo:
            t.correo_hilo = mid
    return t


def asignar(db: Session, tenant: Tenant, ticket: Ticket, usuario: Usuario | None, actor: Usuario | None = None,
            avisar: bool = True) -> None:
    anterior = ticket.asignado_id
    ticket.asignado_id = usuario.id if usuario else None
    ticket.actualizado = ahora()
    if ticket.estado == "nuevo" and usuario is not None:
        ticket.estado = "abierto"
    if anterior == ticket.asignado_id:
        return
    mensaje_sistema(db, ticket, f"Asignado a {usuario.nombre}" if usuario else "Sin asignar")
    if anterior is not None:
        _relevo(db, tenant, ticket, db.get(Usuario, anterior), usuario, actor)
    if avisar and usuario is not None and (actor is None or actor.id != usuario.id):
        avisos.notificar(db, tenant, usuario, f"Te han asignado el ticket {ticket.codigo}", ticket.asunto,
                         f"/tickets/{ticket.numero}", urgente=ticket.prioridad == "urgente")


def _relevo(db: Session, tenant: Tenant, ticket: Ticket, anterior: Usuario | None, nuevo: Usuario | None,
            actor: Usuario | None) -> None:
    """Reasignación (desde la ficha, la lista, Coordinación, tras un escalado…): cada técnico conserva SU tiempo (orden del
    usuario, 18/10/2026). El cronómetro del anterior en este ticket se para en este momento y el tramo en marcha se guarda a
    SU nombre (los tramos en pausa ya estaban guardados); así no sigue sumándole tiempo de un ticket que ya no lleva ni pasa
    al nuevo. Su tiempo pendiente sigue en su «Mi tiempo» para confirmarlo. El nuevo empieza con su propio cronómetro."""
    if anterior is None:
        return
    from app.servicios import tiempo
    c = tiempo.cronometro_en(db, tenant.id, anterior.id, ticket.id)
    guardado = 0
    if c is not None:
        r = tiempo.detener(db, tenant, c, nota="Cronómetro parado al reasignar el ticket")
        guardado = r.minutos if r is not None else 0
        mensaje_sistema(db, ticket, f"Cronómetro de {anterior.nombre} parado al reasignar" +
                        (f": {guardado} min guardados a su nombre" if guardado else ""))
    if actor is None or actor.id != anterior.id:
        texto = f"Ahora lo lleva {nuevo.nombre}." if nuevo else "Ha quedado sin asignar."
        if c is not None:
            texto += " Tu cronómetro se ha parado" + (f" y tus {guardado} min quedan a tu nombre" if guardado else "") + " (Mi tiempo)."
        avisos.notificar(db, tenant, anterior, f"Te han quitado el ticket {ticket.codigo}", texto, "/tiempo")


def cambiar_prioridad(db: Session, tenant: Tenant, ticket: Ticket, prioridad: str, actor: Usuario) -> None:
    if prioridad not in PRIORIDADES or prioridad == ticket.prioridad:
        return
    ticket.prioridad = prioridad
    aplicar_sla(db, tenant, ticket, desde=ticket.creado)
    mensaje_sistema(db, ticket, f"Prioridad: {NOMBRES_PRIORIDAD[prioridad]} ({actor.nombre})")
    ticket.actualizado = ahora()


def _reanudar_sla(db: Session, tenant: Tenant, ticket: Ticket) -> None:
    """Al salir de una espera o de «Aparcado», los plazos se alargan lo que estuvieron parados (tiempo laborable): el de
    resolución y, si aún no se había respondido, el de primera respuesta."""
    if ticket.sla_pausado_desde is None:
        return
    cal = calendario(db, tenant, ticket)
    if ticket.vence_resolucion is not None:
        quedaban = cal.entre(ticket.sla_pausado_desde, ticket.vence_resolucion)
        ticket.vence_resolucion = cal.sumar(ahora(), quedaban)
    if ticket.primera_respuesta_en is None and ticket.vence_respuesta is not None:
        quedaban = cal.entre(ticket.sla_pausado_desde, ticket.vence_respuesta)
        ticket.vence_respuesta = cal.sumar(ahora(), quedaban)
    ticket.sla_pausado_desde = None


def cambiar_estado(db: Session, tenant: Tenant, ticket: Ticket, nuevo: str, actor: Usuario | None = None,
                   avisar_cliente: bool = True, motivo: str = "") -> None:
    """Las esperas («al cliente», «a un tercero») piden motivo; si solo cambia el motivo, se guarda y se anota."""
    motivo = " ".join((motivo or "").split())[:300]
    if nuevo not in NOMBRES_ESTADO:
        return
    if nuevo in ESPERAS and not motivo:
        raise ErrorEstado(f"Indica el motivo para «{NOMBRES_ESTADO[nuevo]}»")
    if nuevo == ticket.estado:
        if nuevo in ESPERAS and motivo != ticket.motivo_espera:
            ticket.motivo_espera = motivo
            mensaje_sistema(db, ticket, f"Motivo de la espera: {motivo}" + (f" ({actor.nombre})" if actor else ""))
        return
    if nuevo in ("resuelto", "cerrado"):
        ticket.atencion = ""
    anterior = ticket.estado
    if anterior in PAUSADOS and nuevo not in PAUSADOS:
        _reanudar_sla(db, tenant, ticket)
    if nuevo in PAUSADOS and anterior not in PAUSADOS:
        ticket.sla_pausado_desde = ahora()
    ticket.motivo_espera = motivo if nuevo in ESPERAS else ""
    if nuevo == "resuelto":
        ticket.resuelto_en = ahora()
    if nuevo == "cerrado":
        ticket.cerrado_en = ahora()
        if ticket.resuelto_en is None:
            ticket.resuelto_en = ticket.cerrado_en
    if nuevo in ("abierto", "nuevo") and anterior in ("resuelto", "cerrado"):
        ticket.resuelto_en = None
        ticket.cerrado_en = None
        ticket.satisfaccion = None
    ticket.estado = nuevo
    ticket.actualizado = ahora()
    quien = f" ({actor.nombre})" if actor else ""
    with como(tenant):  # «Esperando al empleado» en IT interno: el historial guarda el texto
        nombre_estado = NOMBRES_ESTADO[nuevo]
    mensaje_sistema(db, ticket, f"Estado: {nombre_estado}" + (f": {motivo}" if nuevo in ESPERAS else "") + quien)
    contacto = db.get(Contacto, ticket.contacto_id) if ticket.contacto_id else None
    if nuevo == "resuelto" and avisar_cliente and contacto and contacto.email and not contacto.bloqueado_en:
        base = url_base(db, tenant, "usuarios")
        texto = (f"Hola {contacto.nombre}:\n\nHemos dado por resuelta su solicitud {ticket.codigo} «{ticket.asunto}».\n"
                 f"Si no está resuelta, responda a este correo y la reabriremos.\n")
        if ajuste(tenant, "encuesta_satisfaccion"):
            texto += f"\n¿Qué tal le hemos atendido? Valórelo en un clic: {base}/encuesta/{token_encuesta(ticket)}\n"
        texto += f"\n{tenant.nombre}"
        correo_saliente.encolar(db, tenant.id, contacto.email, f"[{ticket.codigo}] Resuelto: {ticket.asunto}", texto,
                                en_respuesta_a=ticket.correo_hilo)
    if nuevo == "resuelto" and avisar_cliente:
        for c in copias_de(db, ticket):
            correo_saliente.encolar(db, tenant.id, c.email, f"[{ticket.codigo}] Resuelto: {ticket.asunto}",
                                    f"Hemos dado por resuelta la solicitud {ticket.codigo} «{ticket.asunto}», en la que "
                                    f"está en copia.\nSi no está resuelta, responda a este correo y la reabriremos.\n\n{tenant.nombre}",
                                    en_respuesta_a=ticket.correo_hilo)


def responder(db: Session, tenant: Tenant, ticket: Ticket, cuerpo: str, *, usuario: Usuario | None = None,
              contacto: Contacto | None = None, interno: bool = False, origen: str = "web", cuerpo_html: str = "",
              message_id: str = "", avisar: bool = True, copia: TicketCopia | None = None) -> Mensaje:
    """copia: responde por correo una persona en copia sin contacto (externa)."""
    tipo = "interno" if interno and usuario is not None else "publico"
    autor = usuario.nombre if usuario else (contacto.nombre if contacto else (copia.nombre or copia.email if copia else ""))
    m = Mensaje(tenant_id=tenant.id, ticket_id=ticket.id, autor_usuario_id=usuario.id if usuario else None,
                autor_contacto_id=contacto.id if contacto else None, autor_nombre=autor[:160], tipo=tipo,
                cuerpo=cuerpo, cuerpo_html=cuerpo_html, origen=origen, correo_message_id=message_id[:300])
    db.add(m)
    ticket.actualizado = ahora()
    base = url_base(db, tenant, "usuarios")
    if usuario is not None and usuario.rol not in ("cliente",) and tipo == "publico":
        if ticket.primera_respuesta_en is None:
            ticket.primera_respuesta_en = ahora()
        if ticket.estado == "nuevo":
            ticket.estado = "abierto"
        ticket.atencion = ""
        destinatario = db.get(Contacto, ticket.contacto_id) if ticket.contacto_id else None
        if avisar and destinatario and destinatario.email and not destinatario.bloqueado_en:
            correo_saliente.encolar(
                db, tenant.id, destinatario.email, f"[{ticket.codigo}] {ticket.asunto}",
                f"{cuerpo}\n\n—\n{usuario.nombre} · {tenant.nombre}\nVer la solicitud: {base}/portal/tickets/{ticket.numero}\n"
                "Para responder, conteste a este correo sin cambiar el asunto.", automatico=False,
                en_respuesta_a=ticket.correo_hilo)
        if avisar:
            _avisar_copias(db, tenant, ticket, cuerpo, f"{usuario.nombre} · {tenant.nombre}",
                           excepto={destinatario.email.lower()} if destinatario and destinatario.email else set())
    elif contacto is not None or copia is not None or (usuario is not None and usuario.rol == "cliente"):
        # Responde el cliente (o alguien en copia): si se le esperaba a él o estaba resuelto, vuelve a «abierto». Si se
        # espera a un tercero o está aparcado, sigue igual (solo se avisa).
        reabre = ticket.estado in ("resuelto", "cerrado")
        if ticket.estado in ("pendiente", "resuelto", "cerrado"):
            cambiar_estado(db, tenant, ticket, "abierto", avisar_cliente=False)
        ticket.atencion = "reabierto" if reabre or ticket.atencion == "reabierto" else "respuesta"
        if avisar:
            asignado = db.get(Usuario, ticket.asignado_id) if ticket.asignado_id else None
            destino = [asignado] if asignado else avisos.coordinadores(db, tenant.id, ticket.sede_id)
            avisos.notificar_varios(db, tenant, destino, f"El cliente ha respondido en {ticket.codigo}", ticket.asunto,
                                    f"/tickets/{ticket.numero}")
            # El resto de la conversación (contacto principal y copias) se entera; el autor no se recibe a sí mismo.
            de = (contacto.email if contacto else (copia.email if copia else "")).lower()
            principal = db.get(Contacto, ticket.contacto_id) if ticket.contacto_id else None
            if principal and principal.email and principal.email.lower() != de and not principal.bloqueado_en:
                correo_saliente.encolar(
                    db, tenant.id, principal.email, f"[{ticket.codigo}] {ticket.asunto}",
                    f"{cuerpo}\n\n—\n{autor}\nVer la solicitud: {base}/portal/tickets/{ticket.numero}\n"
                    "Para responder, conteste a este correo sin cambiar el asunto.", automatico=False,
                    en_respuesta_a=ticket.correo_hilo)
            _avisar_copias(db, tenant, ticket, cuerpo, autor,
                           excepto={de} | ({principal.email.lower()} if principal and principal.email else set()))
    return m


# ---- Resolver: encuesta de valoración o resumen del trabajo ------------------------------------------------------

MODOS_CIERRE = {"encuesta": "Encuesta de valoración", "resumen": "Resumen del trabajo", "aviso": "Aviso de resuelto",
                "sin_cliente": "Sin cliente al que avisar", "sin_aviso": "Sin notificar al cliente"}


# Registra el aviso de novedades para quien sigue un ticket (escucha before_flush de la sesión).
from app.servicios import marcas as _marcas  # noqa: E402,F401


def autores_de_coordinacion(db: Session, ticket: Ticket, mensajes) -> set:
    """Quién de admin o coordinación ha dejado notas internas en un ticket asignado a otra persona (salen en rojo)."""
    internos = {m.autor_usuario_id for m in mensajes if m.tipo == "interno" and m.autor_usuario_id and m.autor_usuario_id != ticket.asignado_id}
    if not internos or not ticket.asignado_id:
        return set()
    return set(db.execute(select(Usuario.id).where(Usuario.id.in_(internos), Usuario.rol.in_(("admin", "coordinador")))).scalars())


def hm(minutos: int) -> str:
    h, m = divmod(int(minutos or 0), 60)
    return f"{h} h {m:02d} min" if h else f"{m} min"


def tiempo_del_ticket(db: Session, ticket: Ticket) -> tuple[int, list[str]]:
    """Total de minutos registrados y una línea por registro (fecha, persona, minutos y nota) para el resumen."""
    from app.modelos import RegistroTiempo
    from app.servicios.tiempo import zona
    z = zona(db.get(Tenant, ticket.tenant_id))
    regs = db.execute(select(RegistroTiempo).where(RegistroTiempo.ticket_id == ticket.id).order_by(RegistroTiempo.inicio)).scalars().all()
    nombres = {u.id: u.nombre for u in db.execute(select(Usuario).where(Usuario.id.in_({r.usuario_id for r in regs}))).scalars()}
    lineas = [f"- {r.inicio.astimezone(z):%d/%m/%Y}: {hm(r.minutos)} ({nombres.get(r.usuario_id, '')})" + (f" · {r.nota}" if r.nota else "")
              for r in regs]
    return sum(r.minutos for r in regs), lineas


def resolver(db: Session, tenant: Tenant, ticket: Ticket, actor: Usuario, modo: str, texto: str = "", *,
             detalle: bool = True, ia_usada: bool = False, desde: str = "web") -> str:
    """Marca resuelto y avisa al cliente (y a quien esté en copia) de una de dos formas: la encuesta de valoración (si la
    empresa la tiene activa) o un resumen del trabajo con el tiempo dedicado; o, con «sin_aviso», no se avisa a nadie.
    Queda registrado en ticket.cierre. Devuelve el modo aplicado."""
    texto = (texto or "").strip()[:6000]
    contacto = db.get(Contacto, ticket.contacto_id) if ticket.contacto_id else None
    principal = contacto.email if contacto and contacto.email and not contacto.bloqueado_en else ""
    copias = [c.email for c in copias_de(db, ticket)]
    if modo == "resumen" and not texto:
        raise ErrorEstado("Escribe el resumen para el cliente (o prepáralo con la IA)")
    if modo not in ("encuesta", "resumen", "sin_aviso"):
        modo = "encuesta"
    if modo == "encuesta" and not ajuste(tenant, "encuesta_satisfaccion"):
        modo = "aviso"
    if not principal and not copias:
        modo = "sin_cliente"
    if modo == "sin_aviso":
        principal, copias = "", []
    minutos, lineas = tiempo_del_ticket(db, ticket)
    cambiar_estado(db, tenant, ticket, "resuelto", actor, avisar_cliente=False)
    # Quien resuelve deja confirmado su tiempo de este ticket (petición del usuario, 21/10/2026: lo confirma el propio técnico,
    # no otra persona). Lo marcado «Revisar» (cronómetro parado solo) y el tiempo de los demás siguen pendientes de cada uno.
    from app.modelos import RegistroTiempo
    from app.servicios import tiempo as tsvc
    tsvc.confirmar(db, list(db.execute(select(RegistroTiempo).where(
        RegistroTiempo.ticket_id == ticket.id, RegistroTiempo.usuario_id == actor.id, RegistroTiempo.estado == "pendiente",
        RegistroTiempo.revisar.is_(False))).scalars()))
    base = url_base(db, tenant, "usuarios")
    asunto = f"[{ticket.codigo}] Resuelto: {ticket.asunto}"
    inicio = f"Hemos dado por resuelta la solicitud {ticket.codigo} «{ticket.asunto}».\n"
    pie = f"\nSi no está resuelta, responda a este correo y la reabriremos.\n\n{actor.nombre} · {tenant.nombre}"
    cuerpo_msg = ""
    if modo == "resumen":
        cuerpo_msg = texto
        if minutos:
            cuerpo_msg += f"\n\nTiempo dedicado: {hm(minutos)}" + ("\n" + "\n".join(lineas) if detalle and lineas else "")
        db.add(Mensaje(tenant_id=tenant.id, ticket_id=ticket.id, autor_usuario_id=actor.id, autor_nombre=actor.nombre, tipo="publico",
                       cuerpo=cuerpo_msg, origen="api" if desde == "movil" else "web"))
        if ticket.primera_respuesta_en is None:
            ticket.primera_respuesta_en = ahora()
    for para in ([principal] if principal else []) + copias:
        es_principal = para == principal
        cuerpo = (f"Hola {contacto.nombre}:\n\n" if es_principal else "") + inicio
        if modo == "resumen":
            cuerpo += f"\n{cuerpo_msg}\n\nPuede verla en {base}/portal/tickets/{ticket.numero}\n"
        elif modo == "encuesta" and es_principal:  # la valoración, solo de quien abrió la solicitud
            cuerpo += f"\n¿Qué tal le hemos atendido? Valórelo en un clic: {base}/encuesta/{token_encuesta(ticket)}\n"
        correo_saliente.encolar(db, tenant.id, para, asunto, cuerpo + pie, automatico=False, en_respuesta_a=ticket.correo_hilo)
    ticket.cierre = {"modo": modo, "por": actor.nombre, "por_id": str(actor.id), "en": ahora().isoformat(), "minutos": minutos,
                     "texto": texto[:4000] if modo == "resumen" else "", "ia": bool(ia_usada and modo == "resumen"), "desde": desde,
                     "avisados": len(copias) + (1 if principal else 0)}
    mensaje_sistema(db, ticket, f"Cierre: {MODOS_CIERRE[modo].lower()}" + (f" ({hm(minutos)})" if minutos else "") + f" · {actor.nombre}")
    return modo


# ---- Personas en copia (contactos de la empresa del ticket o correos externos) -----------------------------------

MAX_COPIAS = 10
_EMAIL = re.compile(r"^[^@\s<>,;\"']{1,64}@[A-Za-z0-9.-]{1,185}\.[A-Za-z]{2,24}$")


class ErrorCopia(ValueError):
    pass


def copias_de(db: Session, ticket: Ticket) -> list[TicketCopia]:
    return list(db.execute(select(TicketCopia).where(TicketCopia.ticket_id == ticket.id).order_by(TicketCopia.creado)).scalars())


def copia_por_email(db: Session, ticket: Ticket, email: str) -> TicketCopia | None:
    return db.execute(select(TicketCopia).where(TicketCopia.ticket_id == ticket.id,
                                                TicketCopia.email == (email or "").strip().lower())).scalar_one_or_none()


def _avisar_copias(db: Session, tenant: Tenant, ticket: Ticket, cuerpo: str, firma: str, excepto: set[str]) -> None:
    """Solo mensajes públicos: las notas internas nunca salen hacia las copias."""
    base = url_base(db, tenant, "usuarios")
    for c in copias_de(db, ticket):
        if c.email in excepto:
            continue
        ver = f"Ver la solicitud: {base}/portal/tickets/{ticket.numero}\n" if c.contacto_id else ""
        correo_saliente.encolar(
            db, tenant.id, c.email, f"[{ticket.codigo}] {ticket.asunto}",
            f"{cuerpo}\n\n—\n{firma}\n{ver}Le llega porque está en copia de esta solicitud. "
            "Para responder, conteste a este correo sin cambiar el asunto.", automatico=False,
            en_respuesta_a=ticket.correo_hilo)


def poner_en_copia(db: Session, tenant: Tenant, ticket: Ticket, email: str, nombre: str = "", *,
                   puesto_por: str, avisar: bool = True) -> TicketCopia:
    """Añade a alguien en copia. Si el correo es de un contacto activo de la misma empresa del ticket, queda enlazado
    (lo ve en su portal); si no, es externo: solo recibe los correos y puede contestarlos."""
    email = (email or "").strip().lower()
    if not _EMAIL.match(email) or len(email) > 254:
        raise ErrorCopia(f"Correo no válido: {email[:80] or '(vacío)'}")
    principal = db.get(Contacto, ticket.contacto_id) if ticket.contacto_id else None
    if principal is not None and (principal.email or "").lower() == email:
        raise ErrorCopia(f"{email} ya es quien abrió la solicitud")
    if copia_por_email(db, ticket, email) is not None:
        raise ErrorCopia(f"{email} ya está en copia")
    if len(copias_de(db, ticket)) >= MAX_COPIAS:
        raise ErrorCopia(f"Como máximo {MAX_COPIAS} personas en copia")
    contacto = None
    if ticket.empresa_id:
        contacto = db.execute(select(Contacto).where(
            Contacto.tenant_id == tenant.id, Contacto.empresa_id == ticket.empresa_id, func.lower(Contacto.email) == email,
            Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None))).scalars().first()
    c = TicketCopia(tenant_id=tenant.id, ticket_id=ticket.id, contacto_id=contacto.id if contacto else None, email=email,
                    nombre=(contacto.nombre if contacto else nombre.strip())[:160], puesto_por=puesto_por[:160])
    db.add(c)
    db.flush()
    mensaje_sistema(db, ticket, f"En copia: {c.nombre + ' ' if c.nombre else ''}<{email}> ({puesto_por})")
    if avisar:
        base = url_base(db, tenant, "usuarios")
        primero = db.execute(select(Mensaje).where(Mensaje.ticket_id == ticket.id, Mensaje.tipo == "publico")
                             .order_by(Mensaje.creado)).scalars().first()
        ver = (f"Puede seguirla en {base}/portal/tickets/{ticket.numero}\n" if contacto
               else "Recibirá por correo las respuestas.\n")
        correo_saliente.encolar(
            db, tenant.id, email, f"[{ticket.codigo}] {ticket.asunto}",
            f"Hola{' ' + c.nombre if c.nombre else ''}:\n\n{puesto_por} le ha puesto en copia de la solicitud "
            f"{ticket.codigo} «{ticket.asunto}».\n\n{(primero.cuerpo[:4000] if primero else '')}\n\n—\n{ver}"
            f"Para añadir algo, responda a este correo sin cambiar el asunto.\n\n{tenant.nombre}",
            automatico=False, en_respuesta_a=ticket.correo_hilo)
    return c


def poner_varias(db: Session, tenant: Tenant, ticket: Ticket, texto: str, *, puesto_por: str, avisar: bool = True) -> list[str]:
    """Correos separados por comas, punto y coma o saltos de línea. Devuelve los errores (no detiene el resto)."""
    errores = []
    for email in [x.strip() for x in (texto or "")[:3000].replace(";", ",").replace("\n", ",").split(",") if x.strip()][:MAX_COPIAS]:
        try:
            poner_en_copia(db, tenant, ticket, email, puesto_por=puesto_por, avisar=avisar)
        except ErrorCopia as e:
            errores.append(str(e))
    return errores


def quitar_copia(db: Session, ticket: Ticket, copia_id: uuid.UUID, quien: str) -> None:
    c = db.execute(select(TicketCopia).where(TicketCopia.ticket_id == ticket.id, TicketCopia.id == copia_id)).scalar_one_or_none()
    if c is None:
        raise ErrorCopia("Esa persona ya no está en copia")
    db.delete(c)
    mensaje_sistema(db, ticket, f"Fuera de copia: <{c.email}> ({quien})")


# ---- Encuesta de satisfacción (enlace firmado, sin iniciar sesión) -----------------------------------------------

def _serializador() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(ajustes().app_secret_key, salt="masupport-encuesta")


def token_encuesta(ticket: Ticket) -> str:
    return _serializador().dumps({"t": str(ticket.tenant_id), "k": str(ticket.id)})


def leer_token_encuesta(token: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    try:
        datos = _serializador().loads(token, max_age=30 * 24 * 3600)
        return uuid.UUID(datos["t"]), uuid.UUID(datos["k"])
    except (BadSignature, SignatureExpired, KeyError, ValueError):
        return None


def cierre_automatico(db: Session, tenant: Tenant) -> int:
    dias = int(ajuste(tenant, "cierre_auto_dias") or 0)
    if dias <= 0:
        return 0
    limite = ahora() - timedelta(days=dias)
    tickets = db.execute(select(Ticket).where(Ticket.tenant_id == tenant.id, Ticket.estado == "resuelto",
                                              Ticket.resuelto_en < limite)).scalars().all()
    for t in tickets:
        cambiar_estado(db, tenant, t, "cerrado", avisar_cliente=False)
    return len(tickets)


# ---- Fusionar tickets ---------------------------------------------------------------------------------------------

def fusionar(db: Session, tenant: Tenant, principal: Ticket, otros: list[Ticket], actor: Usuario, nota: str = "") -> None:
    """Une varios tickets en el principal: los otros quedan cerrados y enlazados («Fusionado en #N»); el principal sigue
    como un ticket normal con un mensaje por cada uno («TICKET FUSIONADO CON EL NÚMERO #N») y, si se escribe, una nota
    interna con lo relevante. Las personas de los fusionados pasan a copia del principal. Sin avisos al cliente."""
    nota = (nota or "").strip()[:8000]
    if not otros:
        raise ErrorEstado("Elige al menos un ticket para fusionar")
    if principal.fusionado_en_id:
        raise ErrorEstado(f"El ticket {principal.codigo} ya está fusionado en otro")
    for o in otros:
        if o.id == principal.id:
            raise ErrorEstado("El principal no puede fusionarse consigo mismo")
        if o.fusionado_en_id:
            raise ErrorEstado(f"El ticket {o.codigo} ya está fusionado en otro")
        if principal.empresa_id and o.empresa_id and o.empresa_id != principal.empresa_id:
            raise ErrorEstado(f"El ticket {o.codigo} es de otro cliente: solo se fusionan tickets del mismo cliente")
    for o in otros:
        o.fusionado_en_id = principal.id
        mensaje_sistema(db, o, f"Fusionado en el ticket {principal.codigo} por {actor.nombre}")
        if o.estado != "cerrado":
            cambiar_estado(db, tenant, o, "cerrado", actor, avisar_cliente=False)
        mensaje_sistema(db, principal, f"TICKET FUSIONADO CON EL NÚMERO {o.codigo}: {o.asunto} ({actor.nombre})")
        contacto = db.get(Contacto, o.contacto_id) if o.contacto_id else None
        if contacto and contacto.email and contacto.id != principal.contacto_id and not contacto.bloqueado_en:
            try:
                poner_en_copia(db, tenant, principal, contacto.email, contacto.nombre, puesto_por=actor.nombre, avisar=False)
            except ErrorCopia:
                pass  # ya en copia, o el máximo de copias: no impide fusionar
    if nota:
        db.add(Mensaje(tenant_id=tenant.id, ticket_id=principal.id, autor_usuario_id=actor.id, autor_nombre=actor.nombre, tipo="interno",
                       cuerpo=f"Nota de la fusión ({', '.join('#' + str(o.numero) for o in otros)}):\n{nota}", origen="web"))
    principal.actualizado = ahora()
