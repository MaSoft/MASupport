"""Equipo (0.27.0, petición del usuario, 21/10/2026): estadísticas y valoraciones de cada persona del equipo técnico
(técnicos y supervisores; sin subcontratas), comparadas con la media del equipo y con el periodo anterior, su evolución
por semanas, las valoraciones y la carga de ahora. Solo lo ven coordinación y el administrador; cada técnico ve las suyas
en Estadísticas. Sin cantidades económicas: recuentos, tiempos, porcentajes y kilómetros. «Aparcado» no cuenta.

Las cifras salen de lo que ya registra MASupport (tickets, tiempo, asistencias, escalados, fichajes y valoraciones del
cliente). No se toma ninguna decisión automática con ellas: sirven para que coordinación revise el trabajo, y así se
informa al personal (docs/legal/informacion_personal_tecnico.html).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import Asistencia, Escalado, Grupo, GrupoMiembro, RegistroTiempo, Tenant, Ticket, Usuario
from app.servicios import tiempo
from app.servicios.tickets import ABIERTOS

ROLES = ("tecnico", "supervisor")
MAX_SEMANAS = 14


def _pct(parte: int, total: int) -> int | None:
    return round(100 * parte / total) if total else None


def _media(valores) -> int | None:
    valores = [v for v in valores if v is not None and v >= 0]
    return round(sum(valores) / len(valores)) if valores else None


def _fin(t: Ticket) -> datetime | None:
    return t.resuelto_en or t.cerrado_en


def personas(db: Session, tenant: Tenant, grupo_id=None) -> list[Usuario]:
    cond = [Usuario.tenant_id == tenant.id, Usuario.rol.in_(ROLES), Usuario.activo.is_(True)]
    if grupo_id:
        cond.append(Usuario.id.in_(select(GrupoMiembro.usuario_id).where(GrupoMiembro.grupo_id == grupo_id)))
    return list(db.execute(select(Usuario).where(*cond).order_by(Usuario.nombre)).scalars())


def grupos(db: Session, tenant: Tenant) -> list[Grupo]:
    return list(db.execute(select(Grupo).where(Grupo.tenant_id == tenant.id, Grupo.activo.is_(True)).order_by(Grupo.nombre)).scalars())


def _cifras(db: Session, tenant: Tenant, gente: list[Usuario], d: date, h: date, completo: bool = True) -> dict:
    """Cifras de cada persona en el periodo [d, h] (días locales)."""
    a, _ = tiempo.limites_dia(tenant, d)
    _, b = tiempo.limites_dia(tenant, h)
    tid, ids = tenant.id, [u.id for u in gente]
    if not ids:
        return {}
    vivos = Ticket.estado != "aparcado"
    fin_de = func.coalesce(Ticket.resuelto_en, Ticket.cerrado_en)
    asignados = db.execute(select(Ticket).where(Ticket.tenant_id == tid, Ticket.asignado_id.in_(ids), Ticket.creado >= a,
                                                Ticket.creado < b, vivos)).scalars().all()
    resueltos = db.execute(select(Ticket).where(Ticket.tenant_id == tid, Ticket.asignado_id.in_(ids), fin_de >= a, fin_de < b,
                                                vivos)).scalars().all()
    por: dict = {u.id: {"asignados": [], "resueltos": []} for u in gente}
    for t in asignados:
        por[t.asignado_id]["asignados"].append(t)
    for t in resueltos:
        por[t.asignado_id]["resueltos"].append(t)
    out: dict = {}
    if completo:
        regs = db.execute(select(RegistroTiempo).where(RegistroTiempo.tenant_id == tid, RegistroTiempo.usuario_id.in_(ids),
                                                       RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b)).scalars().all()
        fin_asis = func.coalesce(Asistencia.salida_en, Asistencia.firmado_en, Asistencia.llegada_en)
        asis = db.execute(select(Asistencia).where(Asistencia.tenant_id == tid, Asistencia.ejecutor_id.in_(ids),
                                                   Asistencia.estado.in_(("terminada", "validada")), fin_asis >= a, fin_asis < b)).scalars().all()
        escal = db.execute(select(Escalado).where(Escalado.tenant_id == tid, Escalado.por_id.in_(ids), Escalado.creado >= a,
                                                  Escalado.creado < b)).scalars().all()
        ahora = datetime.now(timezone.utc)
        abiertos = db.execute(select(Ticket).where(Ticket.tenant_id == tid, Ticket.asignado_id.in_(ids), Ticket.estado.in_(ABIERTOS))).scalars().all()
        from app.servicios import fichajes
    for u in gente:
        x = por[u.id]
        res, asig = x["resueltos"], x["asignados"]
        con_resp = [t for t in asig if t.primera_respuesta_en and t.vence_respuesta]
        con_res = [t for t in res if t.vence_resolucion and _fin(t)]
        val = [t.satisfaccion for t in res if t.satisfaccion]
        c = {"asignados": len(asig), "resueltos": len(res),
             "pct_respuesta": _pct(sum(1 for t in con_resp if t.primera_respuesta_en <= t.vence_respuesta), len(con_resp)),
             "pct_resolucion": _pct(sum(1 for t in con_res if _fin(t) <= t.vence_resolucion), len(con_res)),
             "media_respuesta": _media([(t.primera_respuesta_en - t.creado).total_seconds() / 60 for t in asig if t.primera_respuesta_en]),
             "media_resolucion": _media([(_fin(t) - t.creado).total_seconds() / 60 for t in res if _fin(t)]),
             "valoracion": round(sum(val) / len(val), 1) if val else None, "n_valoraciones": len(val),
             "malas": sum(1 for v in val if v <= 2),
             # Reabiertos: de los que resolvió en el periodo, los que el cliente ha vuelto a abrir después.
             "reabiertos": sum(1 for t in res if t.atencion == "reabierto")}
        if completo:
            mis = [r for r in regs if r.usuario_id == u.id]
            mins = sum(r.minutos for r in mis)
            jornada = None
            if fichajes.aplica(tenant, u):
                jornada = sum(j["trabajado_seg"] for j in fichajes.jornadas(db, tenant, u.id, d, h) if d <= j["dia"] <= h) // 60
            sus_asis = [s for s in asis if s.ejecutor_id == u.id]
            sus_ab = [t for t in abiertos if t.asignado_id == u.id]
            c |= {"minutos": mins, "confirmado": sum(r.minutos for r in mis if r.estado == "confirmado"),
                  "pct_confirmado": _pct(sum(r.minutos for r in mis if r.estado == "confirmado"), mins),
                  "tickets_trabajados": len({r.ticket_id for r in mis}), "jornada": jornada, "pct_jornada": _pct(mins, jornada) if jornada else None,
                  "asistencias": len(sus_asis), "km": sum(s.km or 0 for s in sus_asis),
                  "escalados": sum(1 for e in escal if e.por_id == u.id),
                  "abiertos": len(sus_ab),
                  "fuera_plazo": sum(1 for t in sus_ab if t.estado in ("nuevo", "abierto") and (
                      (t.primera_respuesta_en is None and t.vence_respuesta and t.vence_respuesta < ahora)
                      or (t.vence_resolucion and t.vence_resolucion < ahora))),
                  "urgentes": sum(1 for t in sus_ab if t.prioridad in ("urgente", "alta"))}
        out[u.id] = c
    return out


# Para comparar con la media: True = más alto es mejor; False = más bajo es mejor.
SENTIDO = {"resueltos": True, "pct_respuesta": True, "pct_resolucion": True, "valoracion": True, "media_respuesta": False,
           "media_resolucion": False, "reabiertos": False, "pct_confirmado": True, "pct_jornada": True}


def calcular(db: Session, tenant: Tenant, d: date, h: date, grupo_id=None) -> dict:
    gente = personas(db, tenant, grupo_id)
    cifras = _cifras(db, tenant, gente, d, h)
    dias = (h - d).days + 1
    pd_, ph = d - timedelta(days=dias), d - timedelta(days=1)
    antes = _cifras(db, tenant, gente, pd_, ph, completo=False)
    filas = []
    for u in gente:
        c = cifras[u.id]
        p = antes.get(u.id, {})
        c["delta_resueltos"] = c["resueltos"] - p.get("resueltos", 0)
        c["antes_valoracion"] = p.get("valoracion")
        c["antes_pct_resolucion"] = p.get("pct_resolucion")
        filas.append({"u": u, "c": c})
    claves = ("resueltos", "asignados", "pct_respuesta", "pct_resolucion", "media_respuesta", "media_resolucion", "valoracion",
              "reabiertos", "minutos", "pct_confirmado", "pct_jornada", "asistencias", "km", "escalados", "abiertos", "fuera_plazo")
    media = {}
    for k in claves:
        vals = [f["c"][k] for f in filas if f["c"].get(k) is not None]
        media[k] = round(sum(vals) / len(vals), 1) if vals else None

    def nivel(k, v):
        """«mejor» / «peor» que la media del equipo (con un margen del 10 % para no marcar diferencias mínimas)."""
        m = media.get(k)
        if v is None or m in (None, 0) or k not in SENTIDO or len(filas) < 2:
            return ""
        if abs(v - m) <= abs(m) * 0.10:
            return ""
        return "mejor" if (v > m) == SENTIDO[k] else "peor"

    for f in filas:
        f["nivel"] = {k: nivel(k, f["c"].get(k)) for k in SENTIDO}
    # Totales del equipo (y los del periodo anterior para la variación).
    total = {k: sum(f["c"].get(k) or 0 for f in filas) for k in ("asignados", "resueltos", "minutos", "confirmado", "asistencias", "km",
                                                                 "escalados", "abiertos", "fuera_plazo", "reabiertos", "n_valoraciones", "malas")}
    valores = [(f["c"]["valoracion"], f["c"]["n_valoraciones"]) for f in filas if f["c"]["valoracion"]]
    total["valoracion"] = round(sum(v * n for v, n in valores) / sum(n for _, n in valores), 1) if valores else None
    total_antes = {"resueltos": sum(x.get("resueltos", 0) for x in antes.values())}
    return {"filas": filas, "media": media, "total": total, "total_antes": total_antes, "antes": (pd_, ph),
            "semanas": _semanas(db, tenant, gente, d, h), "valoraciones": _valoraciones(db, tenant, gente, d, h)}


def _semanas(db: Session, tenant: Tenant, gente: list[Usuario], d: date, h: date) -> dict:
    """Resueltos de cada persona por semana (lunes a domingo) del periodo; como mucho las últimas 14 semanas."""
    inicio = d - timedelta(days=d.weekday())
    lunes = [inicio + timedelta(weeks=i) for i in range(((h - inicio).days // 7) + 1)][-MAX_SEMANAS:]
    if not lunes or not gente:
        return {"lunes": [], "por": {}, "maximo": 1}
    a, _ = tiempo.limites_dia(tenant, max(d, lunes[0]))
    _, b = tiempo.limites_dia(tenant, h)
    z = tiempo.zona(tenant)
    fin_de = func.coalesce(Ticket.resuelto_en, Ticket.cerrado_en)
    por: dict = defaultdict(lambda: defaultdict(int))
    for uid, fin in db.execute(select(Ticket.asignado_id, fin_de).where(Ticket.tenant_id == tenant.id, Ticket.asignado_id.in_([u.id for u in gente]),
                                                                        fin_de >= a, fin_de < b, Ticket.estado != "aparcado")).all():
        dia = fin.astimezone(z).date()
        por[uid][dia - timedelta(days=dia.weekday())] += 1
    maximo = max([n for x in por.values() for n in x.values()] or [1])
    return {"lunes": lunes, "por": por, "maximo": maximo}


def _valoraciones(db: Session, tenant: Tenant, gente: list[Usuario], d: date, h: date) -> dict:
    a, _ = tiempo.limites_dia(tenant, d)
    _, b = tiempo.limites_dia(tenant, h)
    fin_de = func.coalesce(Ticket.resuelto_en, Ticket.cerrado_en)
    lista = db.execute(select(Ticket).where(Ticket.tenant_id == tenant.id, Ticket.asignado_id.in_([u.id for u in gente]), fin_de >= a, fin_de < b,
                                            Ticket.satisfaccion.is_not(None)).order_by(fin_de.desc())).scalars().all() if gente else []
    return {"n": len(lista), "reparto": {i: sum(1 for t in lista if t.satisfaccion == i) for i in range(5, 0, -1)},
            "bajas": [t for t in lista if t.satisfaccion <= 3][:12], "comentarios": [t for t in lista if t.satisfaccion_comentario][:12]}


def _txt(v, sufijo: str = "") -> str:
    return "—" if v is None else f"{v}{sufijo}"


def pdf(tenant: Tenant, datos: dict, d: date, h: date, grupo: str = "") -> bytes:
    """Comparativa del equipo en PDF (horizontal no hace falta: dos tablas), con la maqueta de los informes."""
    from app.servicios import informes_pdf as p
    est = p.estilos(tenant)
    t, m = datos["total"], datos["media"]
    variacion = t["resueltos"] - datos["total_antes"]["resueltos"]
    hist: list = [p.ficha([("Periodo", f"del {d:%d/%m/%Y} al {h:%d/%m/%Y}"), ("Grupo", grupo or "Todo el equipo"),
                           ("Personas", str(len(datos["filas"]))), ("Comparado con", f"del {datos['antes'][0]:%d/%m/%Y} al {datos['antes'][1]:%d/%m/%Y}")], est),
                  p.Spacer(1, 4 * p.mm),
                  p.cifras([(str(t["resueltos"]), f"Resueltos ({'+' if variacion >= 0 else ''}{variacion})"), (_txt(m["pct_resolucion"], " %"), "Resolución en plazo (media)"),
                            (_txt(t["valoracion"]), f"Valoración ({t['n_valoraciones']})"), (p.hm(t["minutos"]), "Tiempo registrado")], tenant, est)]
    hist += p.seccion("Plazos y valoración por persona", est)
    filas = [[f["u"].nombre, str(f["c"]["asignados"]), f"{f['c']['resueltos']} ({'+' if f['c']['delta_resueltos'] >= 0 else ''}{f['c']['delta_resueltos']})",
              _txt(f["c"]["pct_respuesta"], " %"), _txt(f["c"]["pct_resolucion"], " %"),
              p.hm(f["c"]["media_resolucion"]) if f["c"]["media_resolucion"] is not None else "—",
              f"{_txt(f['c']['valoracion'])} ({f['c']['n_valoraciones']})", str(f["c"]["reabiertos"])] for f in datos["filas"]]
    filas.append(["Media del equipo", _txt(m["asignados"]), _txt(m["resueltos"]), _txt(m["pct_respuesta"], " %"), _txt(m["pct_resolucion"], " %"),
                  p.hm(int(m["media_resolucion"])) if m["media_resolucion"] is not None else "—", _txt(m["valoracion"]), _txt(m["reabiertos"])])
    hist.append(p.tabla(["Persona", "Asignados", "Resueltos", "Respuesta", "Resolución", "Resol. media", "Valoración", "Reabiertos"], filas,
                        [40 * p.mm, 18 * p.mm, 22 * p.mm, 19 * p.mm, 20 * p.mm, 20 * p.mm, 19 * p.mm, p.UTIL - 158 * p.mm], tenant, est,
                        derecha=(1, 2, 3, 4, 5, 6, 7)))
    hist += p.seccion("Tiempo, asistencias y carga", est)
    filas = [[f["u"].nombre, p.hm(f["c"]["minutos"]), _txt(f["c"]["pct_confirmado"], " %"), _txt(f["c"]["pct_jornada"], " %"),
              str(f["c"]["asistencias"]), str(f["c"]["km"]), str(f["c"]["escalados"]), f"{f['c']['abiertos']} ({f['c']['fuera_plazo']})"] for f in datos["filas"]]
    hist.append(p.tabla(["Persona", "Tiempo", "Confirmado", "Jornada en tickets", "Asistencias", "Km", "Escalados", "Abiertos (fuera de plazo)"], filas,
                        [40 * p.mm, 18 * p.mm, 20 * p.mm, 24 * p.mm, 20 * p.mm, 14 * p.mm, 18 * p.mm, p.UTIL - 154 * p.mm], tenant, est,
                        derecha=(1, 2, 3, 4, 5, 6, 7)))
    hist += p.nota_legal("Cifras obtenidas de los registros de MASupport (tickets, tiempo, asistencias, escalados, fichajes y valoraciones de los "
                         "clientes) para revisar la organización del trabajo. No se toma ninguna decisión automática con ellas. Documento interno "
                         "de coordinación: no se entrega a terceros.", est)
    return p.documento(tenant, "Estadísticas del equipo", f"Del {d:%d/%m/%Y} al {h:%d/%m/%Y}", f"{d:%d%m%Y}-{h:%d%m%Y}", hist)


def excel(datos: dict, d: date, h: date) -> bytes:
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    from app.rutas.estadisticas import celda
    wb = Workbook()
    ws = wb.active
    ws.title = "Equipo"
    cab = ["Persona", "Rol", "Asignados", "Resueltos", "Variación de resueltos", "Respuesta en plazo (%)", "Resolución en plazo (%)",
           "1.ª respuesta media (min)", "Resolución media (min)", "Valoración", "Valoraciones", "Valoraciones de 1-2", "Reabiertos",
           "Tiempo registrado (min)", "Tiempo confirmado (%)", "Jornada fichada (min)", "Jornada en tickets (%)", "Asistencias", "Km",
           "Escalados pedidos", "Abiertos ahora", "Fuera de plazo ahora"]
    ws.append(cab)
    nombres = {"tecnico": "Técnico", "supervisor": "Supervisor"}
    for f in datos["filas"]:
        c = f["c"]
        ws.append([celda(f["u"].nombre), nombres.get(f["u"].rol, f["u"].rol), c["asignados"], c["resueltos"], c["delta_resueltos"],
                   c["pct_respuesta"], c["pct_resolucion"], c["media_respuesta"], c["media_resolucion"], c["valoracion"], c["n_valoraciones"],
                   c["malas"], c["reabiertos"], c["minutos"], c["pct_confirmado"], c["jornada"], c["pct_jornada"], c["asistencias"], c["km"],
                   c["escalados"], c["abiertos"], c["fuera_plazo"]])
    m = datos["media"]
    ws.append(["Media del equipo", "", m["asignados"], m["resueltos"], "", m["pct_respuesta"], m["pct_resolucion"], m["media_respuesta"],
               m["media_resolucion"], m["valoracion"], "", "", m["reabiertos"], m["minutos"], m["pct_confirmado"], "", m["pct_jornada"],
               m["asistencias"], m["km"], m["escalados"], m["abiertos"], m["fuera_plazo"]])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1A3A5C")
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = max(10, min(32, max(len(str(x.value or "")) for x in col) + 2))
    ws.freeze_panes = "B2"
    ws2 = wb.create_sheet("Por semana")
    sem = datos["semanas"]
    ws2.append(["Persona"] + [x.strftime("%d/%m/%Y") for x in sem["lunes"]])
    for f in datos["filas"]:
        ws2.append([celda(f["u"].nombre)] + [sem["por"].get(f["u"].id, {}).get(x, 0) for x in sem["lunes"]])
    for c in ws2[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1A3A5C")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
