"""Panel del administrador: estadísticas del periodo y exportación a Excel para la facturación (externa)."""

from __future__ import annotations

import io
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select

from app.contexto import Sesion, requiere
from app.modelos import Asistencia, Empresa, EmpresaExterna, RegistroTiempo, Sede, Ticket, Usuario
from app.seguridad.sesiones import verificar_csrf
from app.servicios import tiempo
from app.servicios.auditoria import auditar
from app.web import plantillas

from app.servicios.tickets import ABIERTOS  # noqa: E402

router = APIRouter(prefix="/estadisticas", dependencies=[Depends(verificar_csrf)])
gestion = requiere("admin", "coordinador")
# Técnicos y supervisores ven en Estadísticas solo sus propias cifras (petición del usuario, 21/10/2026); las del equipo,
# en «Equipo», solo coordinación y el administrador.
tecnicos = requiere("admin", "coordinador", "supervisor", "tecnico")


def _periodo(s: Sesion, desde: str, hasta: str) -> tuple[date, date]:
    hoy = tiempo.hoy_local(s.tenant)
    try:
        d = date.fromisoformat(desde) if desde else hoy.replace(day=1)
        h = date.fromisoformat(hasta) if hasta else hoy
    except ValueError:
        d, h = hoy.replace(day=1), hoy
    if h < d:
        d, h = h, d
    return d, h


def celda(v):
    """Un texto que empieza por = + - @ se tomaría como fórmula al abrir el archivo (inyección de fórmulas)."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", chr(9), chr(13)):
        return "'" + v
    return v


def _fila(ws, valores) -> None:
    ws.append([celda(v) for v in valores])


def _media_min(valores) -> int:
    valores = [v for v in valores if v is not None and v >= 0]
    return int(sum(valores) / len(valores)) if valores else 0


def calcular(s: Sesion, d: date, h: date) -> dict:
    a, _ = tiempo.limites_dia(s.tenant, d)
    _, b = tiempo.limites_dia(s.tenant, h)
    db, tid = s.db, s.tid
    # IT interno con sedes (0.23.0): solo las sedes de quien mira y, si eligió una en la cabecera, solo esa.
    from app.servicios import sedes
    en_sedes = [sedes.ambito_columna(s, Ticket.sede_id), sedes.vista_columna(s, Ticket.sede_id)]
    tickets_sedes = select(Ticket.id).where(Ticket.tenant_id == tid, *en_sedes)
    # «Aparcado» no cuenta en ninguna estadística.
    creados = db.execute(select(Ticket).where(Ticket.tenant_id == tid, *en_sedes, Ticket.creado >= a, Ticket.creado < b,
                                              Ticket.estado != "aparcado")).scalars().all()
    resueltos = db.execute(select(Ticket).where(Ticket.tenant_id == tid, *en_sedes, Ticket.resuelto_en >= a, Ticket.resuelto_en < b,
                                                Ticket.estado != "aparcado")).scalars().all()
    con_respuesta = [t for t in creados if t.primera_respuesta_en and t.vence_respuesta]
    resp_ok = sum(1 for t in con_respuesta if t.primera_respuesta_en <= t.vence_respuesta)
    con_plazo = [t for t in resueltos if t.vence_resolucion]
    resol_ok = sum(1 for t in con_plazo if t.resuelto_en <= t.vence_resolucion)
    valoraciones = [t.satisfaccion for t in resueltos if t.satisfaccion]
    regs = db.execute(select(RegistroTiempo).where(RegistroTiempo.tenant_id == tid, RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b,
                                                   RegistroTiempo.ticket_id.in_(tickets_sedes) if sedes.ambito(s) or sedes.vista(s)
                                                   else RegistroTiempo.id.is_not(None))).scalars().all()
    confirmados = [r for r in regs if r.estado == "confirmado"]
    tickets_regs = {t.id: t for t in db.execute(select(Ticket).where(Ticket.id.in_({r.ticket_id for r in regs}))).scalars()}
    empresas = {e.id: e for e in db.execute(select(Empresa).where(Empresa.tenant_id == tid)).scalars()}
    facturable = 0
    por_empresa: dict = {}
    for r in confirmados:
        t = tickets_regs.get(r.ticket_id)
        e = empresas.get(t.empresa_id) if t else None
        m = tiempo.minutos_facturables(r, e, s.tenant)
        facturable += m
        clave = e.id if e else None
        fila = por_empresa.setdefault(clave, {"id": clave, "nombre": e.nombre if e else "Sin empresa", "minutos": 0, "facturable": 0, "tickets": set()})
        fila["minutos"] += r.minutos
        fila["facturable"] += m
        fila["tickets"].add(r.ticket_id)
    for t in creados:
        if t.empresa_id not in por_empresa:
            e = empresas.get(t.empresa_id)
            por_empresa[t.empresa_id] = {"id": t.empresa_id if e else None, "nombre": e.nombre if e else "Sin empresa", "minutos": 0, "facturable": 0, "tickets": set()}
        por_empresa[t.empresa_id].setdefault("creados", 0)
        por_empresa[t.empresa_id]["creados"] = por_empresa[t.empresa_id].get("creados", 0) + 1
    # IT interno con sedes: lo mismo sumado por la sede de cada ticket (0.23.0; antes, la de su departamento).
    por_sede: dict = {}
    from app import vocabulario
    if vocabulario.sedes_activas(s.tenant):
        nombres_sede = {x.id: x.nombre for x in db.execute(select(Sede).where(Sede.tenant_id == tid)).scalars()}

        def fila_sede(sid):
            clave = sid if sid in nombres_sede else None
            return por_sede.setdefault(clave, {"nombre": nombres_sede.get(clave, "Sin sede"), "creados": 0, "minutos": 0, "deps": set()})
        for t in creados:
            x = fila_sede(t.sede_id)
            x["creados"] += 1
            if t.empresa_id:
                x["deps"].add(t.empresa_id)
        for r in regs:
            t = tickets_regs.get(r.ticket_id)
            fila_sede(t.sede_id if t else None)["minutos"] += r.minutos
        for x in por_sede.values():
            x["departamentos"] = len(x.pop("deps"))
    personal = db.execute(select(Usuario).where(Usuario.tenant_id == tid, Usuario.rol.in_(("admin", "coordinador", "supervisor", "tecnico")))).scalars().all()
    if sedes.vista(s):  # sede elegida: los que la atienden
        atienden = sedes.atienden(db, tid, sedes.vista(s))
        personal = [u for u in personal if u.id in atienden]
    por_tecnico = []
    for u in personal:
        mis_res = [t for t in resueltos if t.asignado_id == u.id]
        val = [t.satisfaccion for t in mis_res if t.satisfaccion]
        mins = sum(r.minutos for r in regs if r.usuario_id == u.id)
        if not mis_res and not mins and not any(t.asignado_id == u.id for t in creados):
            continue
        por_tecnico.append({"id": u.id, "nombre": u.nombre, "resueltos": len(mis_res), "minutos": mins,
                            "abiertos": db.execute(select(func.count()).select_from(Ticket).where(Ticket.tenant_id == tid, *en_sedes, Ticket.asignado_id == u.id,
                                                                                                 Ticket.estado.in_(ABIERTOS))).scalar(),
                            "satisfaccion": round(sum(val) / len(val), 1) if val else None,
                            "en_plazo": round(100 * sum(1 for t in mis_res if t.vence_resolucion and t.resuelto_en <= t.vence_resolucion) / len(mis_res)) if mis_res else None})
    por_tecnico.sort(key=lambda x: (-x["resueltos"], x["nombre"]))
    asis = db.execute(select(Asistencia).where(Asistencia.tenant_id == tid, Asistencia.validada_en >= a, Asistencia.validada_en < b,
                                               Asistencia.ticket_id.in_(tickets_sedes))).scalars().all()
    origen = {}
    for t in creados:
        origen[t.origen] = origen.get(t.origen, 0) + 1
    prioridad = {}
    for t in creados:
        prioridad[t.prioridad] = prioridad.get(t.prioridad, 0) + 1
    from app.servicios import categorias as cats
    nombres_cat = cats.nombres(db, tid)
    categoria: dict = {}
    for t in creados:
        clave = nombres_cat.get(t.categoria_id, "Sin categoría")
        categoria[clave] = categoria.get(clave, 0) + 1
    return {
        "creados": len(creados), "resueltos": len(resueltos),
        "abiertos": db.execute(select(func.count()).select_from(Ticket).where(Ticket.tenant_id == tid, *en_sedes, Ticket.estado.in_(ABIERTOS))).scalar(),
        "pct_respuesta": round(100 * resp_ok / len(con_respuesta)) if con_respuesta else None,
        "pct_resolucion": round(100 * resol_ok / len(con_plazo)) if con_plazo else None,
        "media_respuesta": _media_min([(t.primera_respuesta_en - t.creado).total_seconds() / 60 for t in creados if t.primera_respuesta_en]),
        "media_resolucion": _media_min([(t.resuelto_en - t.creado).total_seconds() / 60 for t in resueltos]),
        "satisfaccion": round(sum(valoraciones) / len(valoraciones), 1) if valoraciones else None, "valoraciones": len(valoraciones),
        "minutos": sum(r.minutos for r in regs), "minutos_confirmados": sum(r.minutos for r in confirmados), "facturable": facturable,
        "por_empresa": sorted(por_empresa.values(), key=lambda x: (-x["facturable"], -x.get("creados", 0))),
        "por_sede": sorted(por_sede.values(), key=lambda x: (-x["creados"], -x["minutos"])),
        "por_tecnico": por_tecnico, "asistencias": len(asis), "minutos_asis": sum(x.minutos for x in asis), "origen": origen, "prioridad": prioridad,
        "categoria": dict(sorted(categoria.items(), key=lambda x: -x[1])),
    }


def atajos(s: Sesion) -> list[tuple[str, date, date]]:
    """Periodos de un clic. Ayer, Hoy y Esta semana van delante de Este mes (orden del usuario, 18/10/2026)."""
    hoy = tiempo.hoy_local(s.tenant)
    ayer = hoy - timedelta(days=1)
    inicio_mes = hoy.replace(day=1)
    return [("Ayer", ayer, ayer), ("Hoy", hoy, hoy), ("Esta semana", hoy - timedelta(days=hoy.weekday()), hoy),
            ("Este mes", inicio_mes, hoy), ("Mes pasado", (inicio_mes - timedelta(days=1)).replace(day=1), inicio_mes - timedelta(days=1)),
            ("Últimos 30 días", hoy - timedelta(days=29), hoy), ("Este año", hoy.replace(month=1, day=1), hoy)]


@router.get("", response_class=HTMLResponse)
def panel(request: Request, desde: str = "", hasta: str = "", s: Sesion = Depends(tecnicos)):
    if s.rol not in ("admin", "coordinador"):  # técnicos y supervisores: sus propias estadísticas
        from fastapi.responses import RedirectResponse
        consulta = f"?desde={desde}&hasta={hasta}" if desde or hasta else ""
        return RedirectResponse(f"/estadisticas/tecnico/{s.uid}{consulta}", status_code=303)
    d, h = _periodo(s, desde, hasta)
    datos = calcular(s, d, h)
    return plantillas.respuesta(request, "estadisticas/panel.html", {"d": d, "h": h, "e": datos, "atajos": atajos(s),
                                                                     "max_origen": max(datos["origen"].values() or [1])})


def _uuid(v):
    import uuid
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError):
        return None


@router.get("/valoraciones", response_class=HTMLResponse)
def lista_valoraciones(request: Request, desde: str = "", hasta: str = "", tecnico: str = "", empresa: str = "", s: Sesion = Depends(gestion)):
    """Todas las valoraciones del periodo (desde el número del cuadro de Satisfacción), de todos o de un técnico o una empresa."""
    from app.servicios import estadisticas_detalle as det
    d, h = _periodo(s, desde, hasta)
    a, _ = tiempo.limites_dia(s.tenant, d)
    _, b = tiempo.limites_dia(s.tenant, h)
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id == _uuid(tecnico))).scalar_one_or_none() if tecnico else None
    from app.servicios import sedes
    emp = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.id == _uuid(empresa), sedes.ambito_empresa(s))).scalar_one_or_none() if empresa else None
    lista = det.valoraciones(s.db, s.tenant, a, b, tecnico_id=u.id if u else None, empresa_id=emp.id if emp else None)
    personas = {x.id: x.nombre for x in s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid)).scalars()}
    empresas = {x.id: x.nombre for x in s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid)).scalars()}
    extra = (f"&tecnico={u.id}" if u else "") + (f"&empresa={emp.id}" if emp else "")
    return plantillas.respuesta(request, "estadisticas/valoraciones.html", {
        "d": d, "h": h, "atajos": atajos(s), "lista": lista, "u": u, "emp": emp, "personas": personas, "empresas": empresas, "extra": extra,
        "por_tecnico": det.valoraciones_por_tecnico(lista, personas) if u is None else [],
        "media": round(sum(t.satisfaccion for t in lista) / len(lista), 1) if lista else None})


@router.get("/tecnico/{uid}", response_class=HTMLResponse)
def detalle_tecnico(uid: str, request: Request, desde: str = "", hasta: str = "", s: Sesion = Depends(tecnicos)):
    """Todo lo que sirve para evaluar a una persona del equipo en el periodo. Coordinación y el administrador ven a
    cualquiera (desde Equipo); un técnico o un supervisor, solo a sí mismo."""
    from app.servicios import estadisticas_detalle as det
    gestiona = s.rol in ("admin", "coordinador")
    if not gestiona and _uuid(uid) != s.uid:
        raise HTTPException(403, "Solo puedes ver tus propias estadísticas")
    u = s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid, Usuario.id == _uuid(uid),
                                           Usuario.rol.in_(("admin", "coordinador", "supervisor", "tecnico")))).scalar_one_or_none()
    if u is None:
        raise HTTPException(404, "Esa persona no es del equipo técnico")
    d, h = _periodo(s, desde, hasta)
    return plantillas.respuesta(request, "estadisticas/tecnico.html", {"u": u, "d": d, "h": h, "atajos": atajos(s),
                                                                       "x": det.tecnico(s.db, s.tenant, u, d, h), "propias": not gestiona})


def _grupo(s: Sesion, valor: str):
    from app.modelos import Grupo
    g = s.db.get(Grupo, _uuid(valor)) if valor else None
    return g if g is not None and g.tenant_id == s.tid else None


@router.get("/equipo", response_class=HTMLResponse)
def equipo(request: Request, desde: str = "", hasta: str = "", grupo: str = "", s: Sesion = Depends(gestion)):
    """Equipo (0.27.0): comparativa de técnicos y supervisores con la media y con el periodo anterior, evolución por
    semanas, valoraciones y carga de ahora."""
    from app.servicios import estadisticas_equipo as eq
    d, h = _periodo(s, desde, hasta)
    g = _grupo(s, grupo)
    return plantillas.respuesta(request, "estadisticas/equipo.html", {
        "d": d, "h": h, "atajos": atajos(s), "x": eq.calcular(s.db, s.tenant, d, h, g.id if g else None), "grupos": eq.grupos(s.db, s.tenant),
        "g": g, "extra": f"&grupo={g.id}" if g else ""})


@router.get("/equipo/exportar")
def equipo_exportar(formato: str = "xlsx", desde: str = "", hasta: str = "", grupo: str = "", s: Sesion = Depends(gestion)):
    from app.servicios import estadisticas_equipo as eq
    d, h = _periodo(s, desde, hasta)
    g = _grupo(s, grupo)
    datos = eq.calcular(s.db, s.tenant, d, h, g.id if g else None)
    auditar(s, "exportacion_equipo", "estadisticas", "", formato=formato, desde=d.isoformat(), hasta=h.isoformat())
    s.db.commit()
    if formato == "pdf":
        return Response(eq.pdf(s.tenant, datos, d, h, g.nombre if g else ""), media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="equipo_{d:%Y%m%d}_{h:%Y%m%d}.pdf"', "Cache-Control": "no-store"})
    return Response(eq.excel(datos, d, h), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="equipo_{d:%Y%m%d}_{h:%Y%m%d}.xlsx"', "Cache-Control": "no-store"})


@router.get("/empresa/{eid}", response_class=HTMLResponse)
def detalle_empresa(eid: str, request: Request, desde: str = "", hasta: str = "", s: Sesion = Depends(gestion)):
    """Como el informe mensual, pero en pantalla y con mucho más detalle."""
    from app.modelos import ESTADOS_PEDIDO
    from app.servicios import estadisticas_detalle as det
    from app.servicios import sedes
    emp = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.id == _uuid(eid), sedes.ambito_empresa(s))).scalar_one_or_none()
    if emp is None:
        raise HTTPException(404, "Empresa no encontrada")
    d, h = _periodo(s, desde, hasta)
    return plantillas.respuesta(request, "estadisticas/empresa.html", {"emp": emp, "d": d, "h": h, "atajos": atajos(s),
                                                                       "x": det.empresa(s.db, s.tenant, emp, d, h), "ESTADOS_PED": ESTADOS_PEDIDO})


@router.get("/exportar")
def exportar(request: Request, que: str = "tiempo", desde: str = "", hasta: str = "", s: Sesion = Depends(gestion)):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    d, h = _periodo(s, desde, hasta)
    a, _ = tiempo.limites_dia(s.tenant, d)
    _, b = tiempo.limites_dia(s.tenant, h)
    z = tiempo.zona(s.tenant)
    wb = Workbook()
    ws = wb.active
    if que == "asistencias":
        ws.title = "Asistencias"
        cab = ["Nº", "Ticket", "Cliente", "Subcontrata", "Técnico", "Modalidad", "Fecha", "Hora", "Minutos", "Km", "Huella del parte"]
        ws.append(cab)
        filas = s.db.execute(select(Asistencia).where(Asistencia.tenant_id == s.tid, Asistencia.estado == "validada",
                                                      Asistencia.validada_en >= a, Asistencia.validada_en < b).order_by(Asistencia.numero)).scalars().all()
        tickets = {t.id: t for t in s.db.execute(select(Ticket).where(Ticket.id.in_({x.ticket_id for x in filas}))).scalars()}
        empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid)).scalars()}
        externas = {e.id: e for e in s.db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == s.tid)).scalars()}
        personas = {u.id: u for u in s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid)).scalars()}
        for x in filas:
            t = tickets.get(x.ticket_id)
            inicio = (x.llegada_en or x.validada_en).astimezone(z)
            _fila(ws, [x.numero, t.numero if t else "", empresas[t.empresa_id].nombre if t and t.empresa_id in empresas else "",
                       externas[x.externa_id].nombre if x.externa_id in externas else "Propio", personas[x.ejecutor_id].nombre if x.ejecutor_id in personas else "",
                       x.modalidad, inicio.strftime("%d/%m/%Y"), inicio.strftime("%H:%M"), x.minutos, x.km, x.huella])
        nombre = f"asistencias_{d:%Y%m%d}_{h:%Y%m%d}.xlsx"
    else:
        ws.title = "Tiempo"
        cab = ["Cliente", "NIF", "Ticket", "Asunto", "Técnico", "Fecha", "Hora", "Minutos", "Minutos facturables", "Nota"]
        ws.append(cab)
        regs = s.db.execute(select(RegistroTiempo).where(RegistroTiempo.tenant_id == s.tid, RegistroTiempo.estado == "confirmado",
                                                         RegistroTiempo.facturable.is_(True), RegistroTiempo.inicio >= a, RegistroTiempo.inicio < b)
                            .order_by(RegistroTiempo.inicio)).scalars().all()
        tickets = {t.id: t for t in s.db.execute(select(Ticket).where(Ticket.id.in_({r.ticket_id for r in regs}))).scalars()}
        empresas = {e.id: e for e in s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid)).scalars()}
        personas = {u.id: u for u in s.db.execute(select(Usuario).where(Usuario.tenant_id == s.tid)).scalars()}
        for r in regs:
            t = tickets.get(r.ticket_id)
            e = empresas.get(t.empresa_id) if t else None
            m = tiempo.minutos_facturables(r, e, s.tenant)
            local = r.inicio.astimezone(z)
            _fila(ws, [e.nombre if e else "Sin empresa", e.nif if e else "", t.numero if t else "", t.asunto if t else "",
                       personas[r.usuario_id].nombre if r.usuario_id in personas else "", local.strftime("%d/%m/%Y"), local.strftime("%H:%M"),
                       r.minutos, m, r.nota])
        nombre = f"tiempo_facturable_{d:%Y%m%d}_{h:%Y%m%d}.xlsx"
    for celda in ws[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="1A3A5C")
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = max(10, min(45, max(len(str(c.value or "")) for c in col) + 2))
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    auditar(s, "exportacion_" + que, "estadisticas", "", desde=d.isoformat(), hasta=h.isoformat())
    s.db.commit()
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})
