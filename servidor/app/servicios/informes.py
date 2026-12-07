"""Informes para los clientes en PDF: mensual de una empresa, de un proyecto y de un ticket concreto. En IT interno son
informes internos: mensual de un departamento o, con sedes, de una sede entera (todos sus departamentos).

Los prepara administración (o coordinación / el administrador) y NUNCA salen sin la aprobación de un coordinador o un
administrador. Al pedir la aprobación el PDF queda congelado (archivo + SHA-256): lo que se aprueba es exactamente lo
que se envía. Sin notas internas ni nombres de técnicos (salvo, en el de un ticket, quien firmó cada respuesta
que el cliente ya recibió).
"""

from __future__ import annotations

import calendar
import hashlib
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import ajustes
from app.modelos import (
    ESTADOS_PEDIDO, ESTADOS_PROYECTO, Asistencia, Categoria, Contacto, Empresa, Informe, Mensaje, Pedido, Proyecto,
    RegistroTiempo, Sede, Tenant, Ticket, Usuario,
)
from app.seguridad.claves import token_seguro
from app.servicios import adjuntos as adj
from app.servicios import avisos, correo_saliente
from app.servicios import informes_pdf as pdf
from app.servicios.tickets import NOMBRES_ESTADO, NOMBRES_PRIORIDAD, NOMBRES_TIPO
from app.servicios.tiempo import limites_dia, minutos_facturables, zona

TIPOS = {"mensual": "Informe mensual", "proyecto": "Informe de proyecto", "ticket": "Informe de incidencia"}
ESTADOS = {"borrador": "Borrador", "pendiente": "Pendiente de aprobación", "enviado": "Enviado"}
ROLES_PREPARAN = ("admin", "coordinador", "administracion")
ROLES_APRUEBAN = ("admin", "coordinador")
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
MAX_DESTINATARIOS = 20


class InformeNoValido(ValueError):
    pass


def _f(d, tenant: Tenant, hora: bool = False) -> str:
    if d is None:
        return "—"
    if isinstance(d, datetime):
        d = d.astimezone(zona(tenant))
        return d.strftime("%d/%m/%Y %H:%M" if hora else "%d/%m/%Y")
    return d.strftime("%d/%m/%Y")


def nombre_mes(desde: date) -> str:
    return f"{MESES[desde.month - 1]} de {desde.year}"


def mes_de(anio: int, mes: int) -> tuple[date, date]:
    return date(anio, mes, 1), date(anio, mes, calendar.monthrange(anio, mes)[1])


def mes_anterior(hoy: date) -> tuple[date, date]:
    ultimo = hoy.replace(day=1) - timedelta(days=1)
    return mes_de(ultimo.year, ultimo.month)


def titulo_de(db: Session, inf: Informe) -> str:
    if inf.tipo == "mensual":
        return f"Informe de {nombre_mes(inf.desde)}"
    if inf.tipo == "proyecto":
        p = db.get(Proyecto, inf.proyecto_id) if inf.proyecto_id else None
        return f"Proyecto {p.numero}: {p.nombre}" if p else "Proyecto"
    t = db.get(Ticket, inf.ticket_id) if inf.ticket_id else None
    return f"Incidencia {t.codigo}: {t.asunto}" if t else "Incidencia"


def ambito(db: Session, inf: Informe) -> tuple[str, list, Empresa | None]:
    """A quién se refiere el informe: (nombre, ids de las empresas/departamentos que abarca, la empresa si es una sola)."""
    if inf.empresa_id:
        e = db.get(Empresa, inf.empresa_id)
        return (e.nombre if e else ""), [inf.empresa_id], e
    sede = db.get(Sede, inf.sede_id) if inf.sede_id else None
    ids = list(db.execute(select(Empresa.id).where(Empresa.tenant_id == inf.tenant_id, Empresa.sede_id == inf.sede_id)).scalars()) if sede else []
    return (sede.nombre if sede else ""), ids, None


# ---------------------------------------------------------------------------------------------- datos de cada tipo

def datos_mensual(db: Session, tenant: Tenant, empresa: Empresa | None, desde: date, hasta: date, ids: list | None = None) -> dict:
    """De una empresa (o departamento) o, con «ids», de varios a la vez (una sede entera)."""
    a, _ = limites_dia(tenant, desde)
    _, b = limites_dia(tenant, hasta)
    ids = list(ids) if ids is not None else [empresa.id]
    de_ids = Ticket.empresa_id.in_(ids)
    empresas = {e.id: e for e in db.execute(select(Empresa).where(Empresa.id.in_(ids))).scalars()} if ids else {}
    base = select(Ticket).where(Ticket.tenant_id == tenant.id, de_ids)
    fin_de = func.coalesce(Ticket.resuelto_en, Ticket.cerrado_en)
    recibidos = db.execute(base.where(Ticket.creado >= a, Ticket.creado < b).order_by(Ticket.numero)).scalars().all()
    resueltos = db.execute(base.where(fin_de >= a, fin_de < b)).scalars().all()
    abiertos_cierre = db.execute(select(func.count()).select_from(Ticket).where(
        Ticket.tenant_id == tenant.id, de_ids, Ticket.creado < b,
        or_(fin_de.is_(None), fin_de >= b))).scalar()
    regs = db.execute(select(RegistroTiempo, Ticket).join(Ticket, Ticket.id == RegistroTiempo.ticket_id).where(
        RegistroTiempo.tenant_id == tenant.id, de_ids, RegistroTiempo.estado == "confirmado",
        RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b)).all()
    por_ticket: dict = defaultdict(int)
    facturable = bolsa = 0
    for r, t in regs:
        por_ticket[t.id] += r.minutos
        m = minutos_facturables(r, empresas.get(t.empresa_id), tenant)
        facturable += m
        if t.proyecto_id is None:
            bolsa += m
    total = sum(por_ticket.values())
    # Detalle: lo recibido, lo resuelto y aquello en lo que se trabajó en el periodo.
    ids = {t.id for t in recibidos} | {t.id for t in resueltos} | set(por_ticket)
    detalle = db.execute(select(Ticket).where(Ticket.id.in_(ids)).order_by(Ticket.numero)).scalars().all() if ids else []
    contactos = {c.id: c for c in db.execute(select(Contacto).where(Contacto.id.in_({t.contacto_id for t in detalle if t.contacto_id}))).scalars()} if detalle else {}
    con_plazo = [t for t in resueltos if t.vence_resolucion and (t.resuelto_en or t.cerrado_en)]
    en_plazo = sum(1 for t in con_plazo if (t.resuelto_en or t.cerrado_en) <= t.vence_resolucion)
    respuestas = [(t.primera_respuesta_en - t.creado).total_seconds() / 60 for t in recibidos if t.primera_respuesta_en]
    valoraciones = [t.satisfaccion for t in resueltos if t.satisfaccion]
    cats = {c.id: c.nombre for c in db.execute(select(Categoria).where(Categoria.tenant_id == tenant.id)).scalars()}
    asist = db.execute(select(Asistencia, Ticket).join(Ticket, Ticket.id == Asistencia.ticket_id).where(
        Asistencia.tenant_id == tenant.id, de_ids, Asistencia.estado.in_(("terminada", "validada")),
        func.coalesce(Asistencia.salida_en, Asistencia.firmado_en, Asistencia.llegada_en) >= a,
        func.coalesce(Asistencia.salida_en, Asistencia.firmado_en, Asistencia.llegada_en) < b).order_by(Asistencia.numero)).all()
    proyectos = db.execute(select(Proyecto).where(Proyecto.tenant_id == tenant.id, Proyecto.empresa_id.in_(ids), Proyecto.creado < b,
                                                  or_(Proyecto.cerrado_en.is_(None), Proyecto.cerrado_en >= a)).order_by(Proyecto.numero)).scalars().all()
    from app.servicios import proyectos as psvc
    return {
        "recibidos": recibidos, "resueltos": resueltos, "abiertos_cierre": abiertos_cierre, "minutos": total, "facturable": facturable,
        "bolsa_usada": bolsa, "por_ticket": por_ticket, "detalle": detalle, "contactos": contactos,
        "sla": (round(100 * en_plazo / len(con_plazo)) if con_plazo else None, len(con_plazo)),
        "respuesta_media": round(sum(respuestas) / len(respuestas)) if respuestas else None,
        "valoracion": (round(sum(valoraciones) / len(valoraciones), 1) if valoraciones else None, len(valoraciones)),
        "por_tipo": Counter(NOMBRES_TIPO.get(t.tipo, t.tipo) for t in recibidos),
        "por_categoria": Counter(cats.get(t.categoria_id, "Sin categoría") for t in recibidos),
        "por_prioridad": Counter(NOMBRES_PRIORIDAD.get(t.prioridad, t.prioridad) for t in recibidos),
        "asistencias": asist, "proyectos": [(pr, psvc.consumo(db, pr)) for pr in proyectos],
        # Por departamento (en el de una sede): recibidas y resueltas de cada uno.
        "por_empresa": sorted(((empresas[k].nombre if k in empresas else "—", n, sum(1 for t in resueltos if t.empresa_id == k))
                               for k, n in Counter(t.empresa_id for t in recibidos).items()), key=lambda x: -x[1]),
    }


def hay_actividad(db: Session, tenant: Tenant, empresa: Empresa, desde: date, hasta: date) -> bool:
    d = datos_mensual(db, tenant, empresa, desde, hasta)
    return bool(d["detalle"] or d["asistencias"])


def _historia_mensual(db: Session, tenant: Tenant, inf: Informe, est: dict) -> list:
    _, ids, empresa = ambito(db, inf)
    d = datos_mensual(db, tenant, empresa, inf.desde, inf.hasta, ids=ids)
    h: list = []
    if inf.nota.strip():
        h += [pdf.p(inf.nota.strip(), est["normal"]), pdf.Spacer(1, 4 * pdf.mm)]
    h += pdf.seccion("Resumen del periodo", est)
    h.append(pdf.cifras([(str(len(d["recibidos"])), "Solicitudes recibidas"), (str(len(d["resueltos"])), "Resueltas"),
                         (str(d["abiertos_cierre"]), "Abiertas al cierre"), (pdf.hm(d["minutos"]), "Tiempo dedicado")], tenant, est))
    h.append(pdf.Spacer(1, 2.5 * pdf.mm))
    sla, n_sla = d["sla"]
    val, n_val = d["valoracion"]
    h.append(pdf.cifras([(f"{sla} %" if sla is not None else "—", f"Resueltas en plazo ({n_sla})" if n_sla else "Resueltas en plazo"),
                         (pdf.hm(d["respuesta_media"]) if d["respuesta_media"] is not None else "—", "Primera respuesta (media)"),
                         (f"{val} / 5" if val is not None else "—", f"Valoración ({n_val})" if n_val else "Valoración"),
                         (str(len(d["asistencias"])), "Asistencias")], tenant, est))
    if empresa is not None and empresa.bolsa_minutos and tenant.tipo != "it_interno":
        h += pdf.seccion("Bolsa de horas", est)
        periodo = {"mensual": "al mes", "anual": "al año", "total": "en total"}.get(empresa.bolsa_periodo, "")
        filas = [["Contratadas", f"{pdf.hm(empresa.bolsa_minutos)} {periodo}".strip()],
                 ["Consumidas en el periodo", pdf.hm(d["bolsa_usada"])]]
        if empresa.bolsa_periodo == "mensual":
            filas.append(["Restantes del mes", pdf.hm(max(0, empresa.bolsa_minutos - d["bolsa_usada"])) +
                          f" ({round(100 * d['bolsa_usada'] / empresa.bolsa_minutos)} % consumido)"])
        h.append(pdf.tabla(["Concepto", "Horas"], filas, [pdf.UTIL * 0.45, pdf.UTIL * 0.55], tenant, est))
        h.append(pdf.p("Tiempo facturable con el mínimo y el redondeo del contrato; no incluye el de los proyectos.", est["peq"]))
    if empresa is None and d["por_empresa"]:
        h += pdf.seccion("Por departamento", est)
        u = pdf.UTIL
        h.append(pdf.tabla(["Departamento", "Recibidas", "Resueltas"], [[pdf.p(n, est["celda"]), str(r), str(z)] for n, r, z in d["por_empresa"]],
                           [u * 0.6, u * 0.2, u * 0.2], tenant, est, derecha=(1, 2)))
    if d["recibidos"]:
        h += pdf.seccion("Solicitudes recibidas por tipo, categoría y prioridad", est)
        def reparto(c: Counter) -> str:
            return " · ".join(f"{k}: {v}" for k, v in c.most_common())
        h.append(pdf.ficha([("Tipo", reparto(d["por_tipo"])), ("Prioridad", reparto(d["por_prioridad"])),
                            ("Categoría", reparto(d["por_categoria"]))], est, columnas=1))
    h += pdf.seccion("Detalle de las solicitudes", est)
    if d["detalle"]:
        filas = []
        for t in d["detalle"]:
            c = d["contactos"].get(t.contacto_id)
            filas.append([f"{t.codigo}", _f(t.creado, tenant), pdf.p(t.asunto, est["celda"]), c.nombre if c else "—",
                          NOMBRES_ESTADO.get(t.estado, t.estado), pdf.hm(d["por_ticket"].get(t.id, 0)) if d["por_ticket"].get(t.id) else "—"])
        u = pdf.UTIL
        h.append(pdf.tabla(["Nº", "Fecha", "Asunto", "Solicitante", "Estado", "Tiempo"], filas,
                           [u * 0.08, u * 0.13, u * 0.37, u * 0.17, u * 0.13, u * 0.12], tenant, est, derecha=(5,)))
    else:
        h.append(pdf.vacio("Sin solicitudes en el periodo.", est))
    if d["asistencias"]:
        h += pdf.seccion("Asistencias", est)
        u = pdf.UTIL
        filas = [[str(a.numero), _f(a.salida_en or a.firmado_en or a.llegada_en, tenant), a.modalidad.capitalize(), f"{t.codigo}",
                  pdf.p((a.trabajo_realizado or "").strip()[:300] or "—", est["celda"]), pdf.hm(a.minutos)] for a, t in d["asistencias"]]
        h.append(pdf.tabla(["Nº", "Fecha", "Modalidad", "Ticket", "Trabajo realizado", "Duración"], filas,
                           [u * 0.08, u * 0.13, u * 0.12, u * 0.09, u * 0.45, u * 0.13], tenant, est, derecha=(5,)))
    if d["proyectos"]:
        h += pdf.seccion("Proyectos", est)
        u = pdf.UTIL
        filas = [[str(pr.numero), pdf.p(pr.nombre, est["celda"]), ESTADOS_PROYECTO.get(pr.estado, pr.estado), pdf.hm(c["total"]),
                  pdf.hm(c["presupuesto"]) + f" ({c['porcentaje']} %)" if c["presupuesto"] else "—"] for pr, c in d["proyectos"]]
        h.append(pdf.tabla(["Nº", "Proyecto", "Estado", "Dedicado", "Presupuesto"], filas,
                           [u * 0.08, u * 0.42, u * 0.14, u * 0.16, u * 0.20], tenant, est, derecha=(3, 4)))
    h.append(pdf.Spacer(1, 5 * pdf.mm))
    h.append(pdf.p("El tiempo es el confirmado por el equipo en el periodo. Las fechas y horas están en la zona horaria de "
                   f"{tenant.nombre}.", est["peq"]))
    return h


def _historia_proyecto(db: Session, tenant: Tenant, inf: Informe, est: dict) -> list:
    from app.servicios import proyectos as psvc
    pr = db.get(Proyecto, inf.proyecto_id)
    if pr is None:
        raise InformeNoValido("El proyecto ya no existe")
    c = psvc.consumo(db, pr)
    tickets = psvc.tickets_de(db, pr)
    h: list = []
    if inf.nota.strip():
        h += [pdf.p(inf.nota.strip(), est["normal"]), pdf.Spacer(1, 4 * pdf.mm)]
    fechas = " – ".join(_f(x, tenant) for x in (pr.fecha_inicio, pr.fecha_fin) if x) or "—"
    h.append(pdf.ficha([("Estado", ESTADOS_PROYECTO.get(pr.estado, pr.estado)), ("Referencia", pr.referencia or "—"),
                        ("Fechas", fechas), ("Tareas", str(len(tickets)))], est))
    h += pdf.seccion("Horas", est)
    if c["presupuesto"]:
        h.append(pdf.cifras([(pdf.hm(c["presupuesto"]), "Presupuestadas"), (pdf.hm(c["total"]), "Dedicadas"),
                             (pdf.hm(max(0, c["restante"])), "Restantes"), (f"{c['porcentaje']} %", "Consumo")], tenant, est))
    else:
        h.append(pdf.cifras([(pdf.hm(c["total"]), "Dedicadas"), (str(len(tickets)), "Tareas")], tenant, est))
    if pr.descripcion:
        h += pdf.seccion("Descripción", est) + [pdf.p(pr.descripcion, est["normal"])]
    h += pdf.seccion("Tareas", est)
    if tickets:
        u = pdf.UTIL
        filas = [[f"{t.codigo}", pdf.p(t.asunto, est["celda"]), NOMBRES_ESTADO.get(t.estado, t.estado), pdf.hm(c["por_ticket"].get(t.id, 0))] for t in tickets]
        h.append(pdf.tabla(["Nº", "Tarea", "Estado", "Tiempo"], filas, [u * 0.1, u * 0.56, u * 0.18, u * 0.16], tenant, est, derecha=(3,)))
    else:
        h.append(pdf.vacio("Ninguna todavía.", est))
    asist = psvc.asistencias_de(db, pr)
    if asist:
        h += pdf.seccion("Asistencias", est)
        u = pdf.UTIL
        filas = [[str(a.numero), _f(a.salida_en or a.fecha_prevista, tenant), a.modalidad.capitalize(),
                  a.estado.replace("_", " ").capitalize(), pdf.hm(a.minutos) if a.minutos else "—"] for a in asist]
        h.append(pdf.tabla(["Nº", "Fecha", "Modalidad", "Estado", "Duración"], filas, [u * 0.12, u * 0.2, u * 0.2, u * 0.28, u * 0.2], tenant, est, derecha=(4,)))
    pedidos = psvc.pedidos_de(db, pr)
    if pedidos:
        h += pdf.seccion("Material", est)
        u = pdf.UTIL
        filas = [[str(pe.numero), pdf.p((pe.descripcion or "").splitlines()[0][:160] if pe.descripcion else "—", est["celda"]),
                  ESTADOS_PEDIDO.get(pe.estado, pe.estado)] for pe in pedidos]
        h.append(pdf.tabla(["Pedido", "Descripción", "Estado"], filas, [u * 0.12, u * 0.6, u * 0.28], tenant, est))
    return h


def _historia_ticket(db: Session, tenant: Tenant, inf: Informe, est: dict) -> list:
    t = db.get(Ticket, inf.ticket_id)
    if t is None:
        raise InformeNoValido("El ticket ya no existe")
    contacto = db.get(Contacto, t.contacto_id) if t.contacto_id else None
    cat = db.get(Categoria, t.categoria_id) if t.categoria_id else None
    minutos = int(db.execute(select(func.coalesce(func.sum(RegistroTiempo.minutos), 0)).where(
        RegistroTiempo.ticket_id == t.id, RegistroTiempo.estado == "confirmado")).scalar())
    mensajes = db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id, Mensaje.tipo == "publico").order_by(Mensaje.creado)).scalars().all()
    asist = db.execute(select(Asistencia).where(Asistencia.ticket_id == t.id, Asistencia.estado.in_(("terminada", "validada")))
                       .order_by(Asistencia.numero)).scalars().all()
    pedidos = db.execute(select(Pedido).where(Pedido.ticket_id == t.id).order_by(Pedido.numero)).scalars().all()
    fin = t.resuelto_en or t.cerrado_en
    h: list = []
    if inf.nota.strip():
        h += [pdf.p(inf.nota.strip(), est["normal"]), pdf.Spacer(1, 4 * pdf.mm)]
    h.append(pdf.ficha([("Solicitante", contacto.nombre if contacto else "—"), ("Estado", NOMBRES_ESTADO.get(t.estado, t.estado)),
                        ("Abierta", _f(t.creado, tenant, True)), ("Resuelta", _f(fin, tenant, True)),
                        ("Tipo", NOMBRES_TIPO.get(t.tipo, t.tipo)), ("Prioridad", NOMBRES_PRIORIDAD.get(t.prioridad, t.prioridad)),
                        ("Categoría", cat.nombre if cat else "—"), ("Origen", t.origen.capitalize())], est))
    h.append(pdf.Spacer(1, 3 * pdf.mm))
    plazo = "—"
    if t.vence_resolucion and fin:
        plazo = "Sí" if fin <= t.vence_resolucion else "No"
    duracion = pdf.hm(int((fin - t.creado).total_seconds() // 60)) if fin else "En curso"
    h.append(pdf.cifras([(pdf.hm(minutos), "Tiempo dedicado"), (duracion, "Desde la apertura"), (plazo, "Resuelta en plazo"),
                         (str(len(asist)), "Asistencias")], tenant, est))
    resumen = (t.cierre or {}).get("texto") if (t.cierre or {}).get("modo") == "resumen" else ""
    if resumen:
        h += pdf.seccion("Resolución", est) + [pdf.p(resumen, est["normal"])]
    h += pdf.seccion("Conversación", est)
    if mensajes:
        for m in mensajes:
            h.append(pdf.juntos(pdf.p(f"{m.autor_nombre or tenant.nombre} · {_f(m.creado, tenant, True)}", est["sub"]),
                                pdf.p((m.cuerpo or "").strip()[:4000] or "(sin texto)", est["normal"])))
    else:
        h.append(pdf.vacio("Sin mensajes.", est))
    if asist:
        h += pdf.seccion("Asistencias", est)
        for a in asist:
            h.append(pdf.juntos(
                pdf.p(f"Asistencia {a.numero} · {a.modalidad} · {_f(a.salida_en or a.llegada_en, tenant, True)} · {pdf.hm(a.minutos)}", est["sub"]),
                pdf.p(a.trabajo_realizado or "—", est["normal"]),
                pdf.p(f"Firmado por {a.firmante_nombre} el {_f(a.firmado_en, tenant, True)}" if a.firmado_en else "", est["peq"])))
    if pedidos:
        h += pdf.seccion("Material", est)
        u = pdf.UTIL
        filas = [[str(pe.numero), pdf.p((pe.descripcion or "").splitlines()[0][:160] if pe.descripcion else "—", est["celda"]),
                  ESTADOS_PEDIDO.get(pe.estado, pe.estado)] for pe in pedidos]
        h.append(pdf.tabla(["Pedido", "Descripción", "Estado"], filas, [u * 0.12, u * 0.6, u * 0.28], tenant, est))
    return h


def generar_pdf(db: Session, tenant: Tenant, inf: Informe) -> bytes:
    nombre, _, _ = ambito(db, inf)
    est = pdf.estilos(tenant)
    historia = {"mensual": _historia_mensual, "proyecto": _historia_proyecto, "ticket": _historia_ticket}[inf.tipo](db, tenant, inf, est)
    if inf.tipo == "mensual":
        sub = f"{nombre} · del {_f(inf.desde, tenant)} al {_f(inf.hasta, tenant)}"
    else:
        sub = nombre
    referencia = f"Informe nº {inf.numero}" if inf.numero else "Vista previa"
    return pdf.documento(tenant, titulo_de(db, inf), sub, referencia, historia, nombre)


# ---------------------------------------------------------------------------------------------- ciclo de vida

def sugeridos(db: Session, inf: Informe) -> list[Contacto]:
    """Contactos de la empresa con correo; marcados de partida: los «responsables» (reciben informes) y, en el de un
    ticket, quien lo abrió."""
    _, ids, _ = ambito(db, inf)
    return list(db.execute(select(Contacto).where(Contacto.tenant_id == inf.tenant_id, Contacto.empresa_id.in_(ids),
                                                  Contacto.activo.is_(True), Contacto.bloqueado_en.is_(None), Contacto.email != "")
                           .order_by(Contacto.recibe_informes.desc(), Contacto.nombre)).scalars())


def _iniciales(db: Session, inf: Informe) -> list[str]:
    correos = [c.email.lower() for c in sugeridos(db, inf) if c.recibe_informes]
    if inf.tipo == "ticket":
        t = db.get(Ticket, inf.ticket_id)
        c = db.get(Contacto, t.contacto_id) if t and t.contacto_id else None
        if c and c.email and c.email.lower() not in correos:
            correos.insert(0, c.email.lower())
    return correos[:MAX_DESTINATARIOS]


def _siguiente_numero(db: Session, tenant_id) -> int:
    return int(db.execute(select(func.coalesce(func.max(Informe.numero), 0)).where(Informe.tenant_id == tenant_id)).scalar()) + 1


def crear(db: Session, tenant: Tenant, tipo: str, autor: Usuario | None, empresa: Empresa | None, desde: date | None = None,
          hasta: date | None = None, proyecto: Proyecto | None = None, ticket: Ticket | None = None, sede: Sede | None = None) -> Informe:
    if tipo not in TIPOS:
        raise InformeNoValido("Tipo de informe no válido")
    if sede is not None:  # mensual de una sede entera (IT interno con sedes)
        if tipo != "mensual" or sede.tenant_id != tenant.id:
            raise InformeNoValido("Solo hay informe mensual de una sede")
        empresa = None
    elif empresa is None:
        raise InformeNoValido("Elige a quién va el informe")
    if tipo == "mensual" and (not desde or not hasta or hasta < desde):
        raise InformeNoValido("Elige el periodo")
    if tipo == "proyecto" and (proyecto is None or empresa is None or proyecto.empresa_id != empresa.id):
        raise InformeNoValido("Elige el proyecto")
    if tipo == "ticket" and (ticket is None or empresa is None or ticket.empresa_id != empresa.id):
        raise InformeNoValido("El ticket no tiene cliente")
    inf = Informe(tenant_id=tenant.id, numero=_siguiente_numero(db, tenant.id), tipo=tipo, empresa_id=empresa.id if empresa else None,
                  sede_id=sede.id if sede is not None else None,
                  proyecto_id=proyecto.id if proyecto else None, ticket_id=ticket.id if ticket else None,
                  desde=desde, hasta=hasta, creado_por_id=autor.id if autor else None, destinatarios=[])
    db.add(inf)
    db.flush()
    inf.destinatarios = _iniciales(db, inf)
    return inf


def aprobadores(db: Session, inf: Informe) -> list[Usuario]:
    """Administradores y coordinadores activos, salvo quien lo preparó; si no hay nadie más, él mismo (si puede)."""
    gente = db.execute(select(Usuario).where(Usuario.tenant_id == inf.tenant_id, Usuario.activo.is_(True),
                                             Usuario.rol.in_(ROLES_APRUEBAN))).scalars().all()
    otros = [u for u in gente if u.id != inf.creado_por_id]
    return otros or list(gente)


def puede_aprobar(db: Session, u: Usuario, inf: Informe) -> bool:
    return inf.estado == "pendiente" and any(x.id == u.id for x in aprobadores(db, inf))


def _borrar_pdf(inf: Informe) -> None:
    if inf.pdf_ruta:
        adj.borrar_archivo(inf.pdf_ruta)
    inf.pdf_ruta, inf.pdf_sha256 = None, ""


def solicitar(db: Session, tenant: Tenant, inf: Informe, autor: Usuario) -> None:
    if inf.estado != "borrador":
        raise InformeNoValido("Este informe ya no se puede cambiar")
    if not inf.destinatarios:
        raise InformeNoValido("Añade al menos un destinatario")
    datos = generar_pdf(db, tenant, inf)
    _borrar_pdf(inf)
    rel = f"{tenant.id}/informes/{inf.numero}_{token_seguro(6)}.pdf"
    ruta = ajustes().almacen_ruta / rel
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(datos)
    inf.pdf_ruta, inf.pdf_sha256 = rel, hashlib.sha256(datos).hexdigest()
    inf.estado, inf.solicitado_en, inf.motivo_rechazo = "pendiente", datetime.now(timezone.utc), ""
    avisos.notificar_varios(db, tenant, aprobadores(db, inf), f"Informe nº {inf.numero} para aprobar",
                            f"{TIPOS[inf.tipo]} · {titulo_de(db, inf)}"[:500], f"/informes/{inf.numero}", excepto=autor.id)


def pdf_congelado(inf: Informe) -> bytes:
    datos = adj.ruta_absoluta(inf.pdf_ruta).read_bytes()
    if hashlib.sha256(datos).hexdigest() != inf.pdf_sha256:
        raise InformeNoValido("El PDF guardado no coincide con el aprobado: vuelve a prepararlo")
    return datos


def nombre_archivo(db: Session, inf: Informe) -> str:
    base = {"mensual": f"informe-{inf.desde:%Y-%m}" if inf.desde else "informe", "proyecto": "informe-proyecto",
            "ticket": "informe-incidencia"}[inf.tipo]
    return f"{base}-{inf.numero}.pdf"


def aprobar(db: Session, tenant: Tenant, inf: Informe, quien: Usuario) -> int:
    if not puede_aprobar(db, quien, inf):
        raise InformeNoValido("No puedes aprobar este informe")
    pdf_congelado(inf)  # comprueba la huella antes de enviar
    nombre, _, _ = ambito(db, inf)
    titulo = titulo_de(db, inf)
    cuerpo = (f"Hola:\n\nAdjuntamos el {TIPOS[inf.tipo].lower()} «{titulo}» de {nombre}.\n\n"
              + (inf.nota.strip() + "\n\n" if inf.nota.strip() else "")
              + f"Un saludo,\n{tenant.nombre}")
    for para in inf.destinatarios:
        correo_saliente.encolar(db, tenant.id, para, f"{titulo} · {nombre}", cuerpo, automatico=False,
                                adjunto_ruta=inf.pdf_ruta, adjunto_nombre=nombre_archivo(db, inf))
    ahora = datetime.now(timezone.utc)
    inf.estado, inf.revisado_por_id, inf.revisado_en, inf.enviado_en = "enviado", quien.id, ahora, ahora
    if inf.creado_por_id and inf.creado_por_id != quien.id:
        avisos.notificar(db, tenant, db.get(Usuario, inf.creado_por_id), f"Informe nº {inf.numero} aprobado y enviado",
                         f"Lo ha aprobado {quien.nombre}.", f"/informes/{inf.numero}")
    return len(inf.destinatarios)


def rechazar(db: Session, tenant: Tenant, inf: Informe, quien: Usuario, motivo: str) -> None:
    if not puede_aprobar(db, quien, inf):
        raise InformeNoValido("No puedes revisar este informe")
    _borrar_pdf(inf)
    inf.estado, inf.motivo_rechazo, inf.revisado_por_id, inf.revisado_en = "borrador", motivo[:1000], quien.id, datetime.now(timezone.utc)
    if inf.creado_por_id:
        avisos.notificar(db, tenant, db.get(Usuario, inf.creado_por_id), f"Informe nº {inf.numero} devuelto",
                         (motivo or f"Lo ha devuelto {quien.nombre}.")[:500], f"/informes/{inf.numero}")


def preparar_mes(db: Session, tenant: Tenant, desde: date, hasta: date, autor: Usuario | None = None) -> int:
    """Un borrador por empresa con actividad en el periodo (sin repetir los que ya existen)."""
    hechos = set(db.execute(select(Informe.empresa_id).where(Informe.tenant_id == tenant.id, Informe.tipo == "mensual",
                                                             Informe.desde == desde, Informe.hasta == hasta)).scalars())
    n = 0
    for e in db.execute(select(Empresa).where(Empresa.tenant_id == tenant.id, Empresa.activo.is_(True)).order_by(Empresa.nombre)).scalars():
        if e.id in hechos or not hay_actividad(db, tenant, e, desde, hasta):
            continue
        crear(db, tenant, "mensual", autor, e, desde, hasta)
        n += 1
    return n


def preparar_automatico(db: Session, tenant: Tenant) -> int:
    """Trabajo diario: el día 1 (o el primero en que se ejecute del mes) deja los borradores del mes anterior y avisa a
    administración. Solo si la empresa lo tiene activado en Ajustes."""
    from app.ajustes_empresa import ajuste
    from app.servicios.tiempo import hoy_local
    if not ajuste(tenant, "informes_mensuales_auto"):
        return 0
    desde, hasta = mes_anterior(hoy_local(tenant))
    n = preparar_mes(db, tenant, desde, hasta)
    if n:
        gente = db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.activo.is_(True),
                                                 Usuario.rol.in_(("admin", "administracion")))).scalars().all()
        avisos.notificar_varios(db, tenant, gente, f"{n} informe{'s' if n != 1 else ''} de {nombre_mes(desde)} preparado{'s' if n != 1 else ''}",
                                "Revísalos y pide la aprobación.", "/informes?estado=borrador")
    return n
