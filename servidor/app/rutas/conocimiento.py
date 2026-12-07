"""Base de conocimiento y asistente de IA del ticket.

- /conocimiento: artículos de la empresa (buscar, crear, editar, publicar, archivar). Lo ve todo el personal; publicar
  o archivar: administrador, coordinador o supervisor. Los técnicos escriben borradores.
- Ficha del ticket: artículos parecidos y si sirvieron, «Proponer artículo» al resolver, y el asistente de IA
  (analizar, borrador de respuesta, resumen y clasificación sugerida). Lo de la IA es siempre una sugerencia.
- Portal del cliente: artículos marcados como públicos («Quizá te sirva esto») al escribir una solicitud.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select

from app.contexto import Sesion, requiere
from app.modelos import ESTADOS_ARTICULO, ORIGENES_ARTICULO, PRIORIDADES, ArticuloConocimiento, Grupo, TicketArticulo, Usuario
from app.permisos import ROLES_STAFF
from app.rutas.tickets_web import ticket_visible
from app.seguridad.sesiones import verificar_csrf
from app.servicios import conocimiento as kb
from app.servicios import ia
from app.servicios import tickets as svc
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
staff = requiere(*ROLES_STAFF)
cliente = requiere("cliente")
PUBLICAN = ("admin", "coordinador", "supervisor")


def _uuid(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _articulo(s: Sesion, aid: str) -> ArticuloConocimiento:
    a = s.db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.tenant_id == s.tid,
                                                        ArticuloConocimiento.id == _uuid(aid))).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Este artículo no existe")
    return a


def _niveles() -> dict:
    from app.modelos import NIVELES_CONTACTO
    return NIVELES_CONTACTO


def puede_editar(s: Sesion, a: ArticuloConocimiento) -> bool:
    return s.rol in PUBLICAN or (a.estado == "borrador" and a.creado_por_id == s.uid)


# ---- Base de conocimiento ---------------------------------------------------------------------------------------

@router.get("/conocimiento", response_class=HTMLResponse)
def lista(request: Request, s: Sesion = Depends(staff)):
    q = request.query_params
    texto = q.get("q", "").strip()[:120]
    estado = q.get("estado", "publicado")
    categoria = q.get("categoria", "").strip()
    estados = tuple(ESTADOS_ARTICULO) if estado == "todos" else ((estado,) if estado in ESTADOS_ARTICULO else ("publicado",))
    if texto:
        filas = kb.buscar(s.db, s.tid, texto, estados=estados, limite=60)
        articulos = [a for a, _r in filas if not categoria or a.categoria == categoria]
    else:
        stmt = select(ArticuloConocimiento).where(ArticuloConocimiento.tenant_id == s.tid, ArticuloConocimiento.estado.in_(estados))
        if categoria:
            stmt = stmt.where(ArticuloConocimiento.categoria == categoria)
        articulos = s.db.execute(stmt.order_by(ArticuloConocimiento.categoria, ArticuloConocimiento.titulo).limit(300)).scalars().all()
    categorias = [c for c in s.db.execute(select(ArticuloConocimiento.categoria).where(ArticuloConocimiento.tenant_id == s.tid,
                                                                                     ArticuloConocimiento.categoria != "")
                                          .distinct().order_by(ArticuloConocimiento.categoria)).scalars()]
    cuenta = dict(s.db.execute(select(ArticuloConocimiento.estado, func.count()).where(
        ArticuloConocimiento.tenant_id == s.tid).group_by(ArticuloConocimiento.estado)).all())
    return plantillas.respuesta(request, "conocimiento/lista.html", {
        "articulos": articulos, "q": texto, "estado": estado if estado in ESTADOS_ARTICULO or estado == "todos" else "publicado",
        "categoria": categoria, "categorias": categorias, "cuenta": cuenta, "NIVELES": _niveles(), "ESTADOS": ESTADOS_ARTICULO, "ORIGENES": ORIGENES_ARTICULO,
        "pct": kb.porcentaje_acierto})


@router.get("/conocimiento/nuevo", response_class=HTMLResponse)
def nuevo(request: Request, s: Sesion = Depends(staff)):
    a = ArticuloConocimiento(titulo="", sintomas="", causa="", solucion="", solucion_mostrar="", categoria="", etiquetas="", ambito="",
                             estado="borrador", publico=False, origen="manual", niveles_ver="")
    return plantillas.respuesta(request, "conocimiento/ficha.html", {"a": a, "nuevo": True, "editar": True, "publica": s.rol in PUBLICAN,
                                                                    "ESTADOS": ESTADOS_ARTICULO, "ORIGENES": ORIGENES_ARTICULO, "tickets": [],
                                                                    "pct": kb.porcentaje_acierto, "autor": None,
                                                                    "NIVELES": _niveles(), "niveles": []})


def _rellenar(a: ArticuloConocimiento, f) -> str:
    titulo = str(f.get("titulo", "")).strip()[:200]
    if not titulo:
        return "Escribe el título"
    a.titulo = titulo
    for campo, maximo in (("sintomas", 4000), ("causa", 4000), ("solucion", 6000), ("solucion_mostrar", 6000)):
        setattr(a, campo, str(f.get(campo, "")).strip()[:maximo])
    if not a.solucion and not a.solucion_mostrar:
        return "Escribe al menos una de las dos soluciones (interna o a mostrar)"
    a.categoria = str(f.get("categoria", "")).strip()[:60]
    a.etiquetas = str(f.get("etiquetas", "")).strip()[:300]
    a.ambito = str(f.get("ambito", "")).strip()[:200]
    # Dos soluciones en el mismo artículo: la «a mostrar» la ven siempre los contactos; la «interna», el equipo y solo los
    # niveles de contacto marcados (orden del usuario, 18/10/2026).
    from app.modelos import NIVELES_CONTACTO
    a.publico = bool(a.solucion_mostrar)
    niveles = [n for n in f.getlist("niveles_ver") if n in NIVELES_CONTACTO] if a.solucion else []
    a.niveles_ver = ("," + ",".join(niveles) + ",") if niveles else ""
    a.actualizado = kb.ahora()
    return ""


@router.post("/conocimiento")
async def crear(request: Request, s: Sesion = Depends(staff)):
    f = await request.form()
    a = ArticuloConocimiento(tenant_id=s.tid, estado="borrador", origen="manual", creado_por_id=s.uid)
    error = _rellenar(a, f)
    if error:
        return redirigir("/conocimiento/nuevo", request, ("peligro", error))
    s.db.add(a)
    s.db.flush()
    auditar(s, "articulo_creado", "articulo", a.id)
    s.db.commit()
    return redirigir(f"/conocimiento/{a.id}", request, ("ok", "Borrador guardado. Lo publica coordinación." if s.rol not in PUBLICAN else "Borrador guardado"))


@router.get("/conocimiento/{aid}", response_class=HTMLResponse)
def ficha(aid: str, request: Request, s: Sesion = Depends(staff)):
    from app.modelos import Ticket
    a = _articulo(s, aid)
    tickets = s.db.execute(select(Ticket.numero, Ticket.asunto, TicketArticulo.resultado, TicketArticulo.automatico, Ticket.creado)
                           .join(TicketArticulo, TicketArticulo.ticket_id == Ticket.id)
                           .where(TicketArticulo.articulo_id == a.id).order_by(Ticket.creado.desc()).limit(30)).all()
    autor = s.db.get(Usuario, a.creado_por_id) if a.creado_por_id else None
    return plantillas.respuesta(request, "conocimiento/ficha.html", {
        "a": a, "nuevo": False, "editar": request.query_params.get("editar") == "1" and puede_editar(s, a), "puede_editar": puede_editar(s, a),
        "publica": s.rol in PUBLICAN, "ESTADOS": ESTADOS_ARTICULO, "ORIGENES": ORIGENES_ARTICULO, "tickets": tickets,
        "pct": kb.porcentaje_acierto, "autor": autor, "NIVELES": _niveles(), "niveles": kb.niveles_de(a)})


@router.post("/conocimiento/{aid}")
async def guardar(aid: str, request: Request, s: Sesion = Depends(staff)):
    a = _articulo(s, aid)
    if not puede_editar(s, a):
        raise HTTPException(403, "Solo coordinación cambia un artículo publicado")
    f = await request.form()
    error = _rellenar(a, f)
    if error:
        return redirigir(f"/conocimiento/{a.id}?editar=1", request, ("peligro", error))
    auditar(s, "articulo_modificado", "articulo", a.id)
    s.db.commit()
    return redirigir(f"/conocimiento/{a.id}", request, ("ok", "Guardado"))


@router.post("/conocimiento/{aid}/estado")
async def cambiar_estado(aid: str, request: Request, s: Sesion = Depends(requiere(*PUBLICAN))):
    a = _articulo(s, aid)
    f = await request.form()
    nuevo = str(f.get("estado", ""))
    if nuevo not in ESTADOS_ARTICULO:
        return redirigir(f"/conocimiento/{a.id}", request, ("peligro", "Estado no válido"))
    a.estado = nuevo
    a.revisado_por_id = s.uid
    a.actualizado = kb.ahora()
    auditar(s, "articulo_" + nuevo, "articulo", a.id)
    s.db.commit()
    return redirigir(f"/conocimiento/{a.id}", request, ("ok", {"publicado": "Publicado: ya sale en los tickets parecidos",
                                                               "archivado": "Archivado", "borrador": "Vuelve a borrador"}[nuevo]))


# ---- Desde el ticket --------------------------------------------------------------------------------------------

@router.post("/tickets/{numero}/conocimiento/{aid}")
async def resultado_en_ticket(numero: int, aid: str, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    a = _articulo(s, aid)
    f = await request.form()
    resultado = str(f.get("resultado", ""))
    if resultado not in ("", "sirvio", "no_sirvio"):
        resultado = ""
    kb.marcar_resultado(s.db, t, a, resultado, s.usuario)
    s.db.commit()
    texto = {"sirvio": "Anotado: este artículo ha servido", "no_sirvio": "Anotado: este artículo no ha servido", "": "Artículo enlazado al ticket"}
    return redirigir(f"/tickets/{numero}#conocimiento", request, ("ok", texto[resultado]))


@router.post("/tickets/{numero}/articulo")
def proponer_articulo(numero: int, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    con_ia = ia.disponible(s.tenant, s.usuario)
    try:
        a = ia.proponer_articulo(s.db, s.tenant, t, s.usuario) if con_ia else kb.borrador_desde_ticket(s.db, t, s.usuario)
    except ia.ErrorIA as e:
        s.db.commit()  # el intento queda en el registro de usos
        a = kb.borrador_desde_ticket(s.db, t, s.usuario)
        auditar(s, "articulo_propuesto", "articulo", a.id, ticket=t.numero, ia=False)
        s.db.commit()
        return redirigir(f"/conocimiento/{a.id}?editar=1", request, ("aviso", f"{e} Se ha preparado el borrador con el texto del ticket."))
    auditar(s, "articulo_propuesto", "articulo", a.id, ticket=t.numero, ia=con_ia)
    s.db.commit()
    return redirigir(f"/conocimiento/{a.id}?editar=1", request,
                     ("ok", "Borrador propuesto por la IA: revísalo antes de publicarlo" if con_ia else "Borrador preparado con el texto del ticket: complétalo"))


def _panel_ia(request: Request, s: Sesion, t, **datos) -> HTMLResponse:
    return plantillas.respuesta(request, "tickets/_ia.html", {"t": t, **datos})


@router.post("/tickets/{numero}/ia/{accion}", response_class=HTMLResponse)
async def asistente(numero: int, accion: str, request: Request, s: Sesion = Depends(staff)):
    t = ticket_visible(s, numero)
    f = await request.form()
    try:
        if accion == "analizar":
            datos = {"analisis": ia.analizar(s.db, s.tenant, t, s.usuario)}
        elif accion == "borrador":
            datos = {"borrador": ia.borrador(s.db, s.tenant, t, s.usuario, str(f.get("indicaciones", "")))}
        elif accion == "resumen":
            datos = {"resumen": ia.resumen(s.db, s.tenant, t, s.usuario)}
        elif accion == "clasificar":
            ia.clasificar(s.db, s.tenant, t, s.usuario)
            s.db.commit()
            return redirigir(f"/tickets/{numero}", request, ("ok", "Clasificación sugerida por la IA: revísala en «Asistente»"))
        else:
            raise HTTPException(404)
    except ia.ErrorIA as e:
        s.db.commit()
        return _panel_ia(request, s, t, error=str(e))
    auditar(s, "ia_" + accion, "ticket", t.numero)
    s.db.commit()
    return _panel_ia(request, s, t, **datos)


@router.post("/tickets/{numero}/ia-sugerencia")
async def sugerencia(numero: int, request: Request, s: Sesion = Depends(staff)):
    """Aplicar o descartar la clasificación que sugirió la IA."""
    t = ticket_visible(s, numero)
    f = await request.form()
    marcas = dict(t.ia or {})
    sug = dict(marcas.get("clasificacion") or {})
    if not sug or sug.get("estado") != "pendiente":
        return redirigir(f"/tickets/{numero}", request)
    if f.get("accion") == "aplicar":
        from app.permisos import puede_asignar
        if sug.get("prioridad") in PRIORIDADES and sug["prioridad"] != t.prioridad:
            svc.cambiar_prioridad(s.db, s.tenant, t, sug["prioridad"], s.usuario)
        if sug.get("tipo") in svc.NOMBRES_TIPO:
            t.tipo = sug["tipo"]
        gid = _uuid(sug.get("grupo_id"))
        if gid and puede_asignar(s, t) and s.db.get(Grupo, gid) is not None:
            t.grupo_id = gid
        if sug.get("categoria"):
            from app.servicios import categorias as cats
            c = cats.por_nombre(s.db, s.tenant, sug["categoria"])
            if c is not None:
                t.categoria_id = c.id
            else:  # no es de la lista: queda como etiqueta
                etiquetas = [e.strip() for e in (t.etiquetas or "").split(",") if e.strip()]
                if sug["categoria"] not in etiquetas:
                    t.etiquetas = ", ".join(etiquetas + [sug["categoria"]])[:300]
        sug["estado"] = "aceptada"
        texto = "Clasificación de la IA aplicada"
    else:
        sug["estado"] = "descartada"
        texto = "Sugerencia descartada"
    sug["por"] = s.usuario.nombre
    marcas["clasificacion"] = sug
    t.ia = marcas
    auditar(s, "ia_clasificacion_" + sug["estado"], "ticket", t.numero)
    s.db.commit()
    return redirigir(f"/tickets/{numero}", request, ("ok", texto))


# ---- Portal del cliente -----------------------------------------------------------------------------------------

def _nivel(s: Sesion) -> str | None:
    """Nivel del contacto (las internas abiertas a su nivel también las ve)."""
    return s.contacto.nivel if s.contacto is not None else None


@router.get("/portal/sugerencias", response_class=HTMLResponse)
def sugerencias_portal(request: Request, q: str = "", asunto: str = "", s: Sesion = Depends(cliente)):
    texto = (q or asunto)[:300]
    filas = kb.buscar(s.db, s.tid, texto, solo_publicos=True, nivel=_nivel(s), limite=4) if len(texto.strip()) >= 4 else []
    return plantillas.respuesta(request, "portal/_sugerencias.html", {"articulos": [a for a, _r in filas]})


@router.get("/portal/ayuda/{aid}", response_class=HTMLResponse)
def articulo_portal(aid: str, request: Request, en: str = "", s: Sesion = Depends(cliente)):
    a = s.db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.tenant_id == s.tid, ArticuloConocimiento.id == _uuid(aid),
                                                        ArticuloConocimiento.estado == "publicado",
                                                        kb.visible_para_contacto(_nivel(s)))).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Este artículo no existe")
    # Desde una sugerencia de «Nueva solicitud»: solo el contenido, para la ventana que se abre encima del formulario.
    return plantillas.respuesta(request, "portal/_articulo_formulario.html" if en == "formulario" else "portal/articulo.html",
                                {"a": a, "ve_interna": kb.ve_interna(a, _nivel(s))})


@router.get("/portal/ayuda", response_class=HTMLResponse)
def ayuda_portal(request: Request, q: str = "", s: Sesion = Depends(cliente)):
    if q.strip():
        articulos = [a for a, _r in kb.buscar(s.db, s.tid, q[:300], solo_publicos=True, nivel=_nivel(s), limite=30)]
    else:
        articulos = s.db.execute(select(ArticuloConocimiento).where(
            ArticuloConocimiento.tenant_id == s.tid, ArticuloConocimiento.estado == "publicado", kb.visible_para_contacto(_nivel(s)))
            .order_by(ArticuloConocimiento.categoria, ArticuloConocimiento.titulo).limit(200)).scalars().all()
    return plantillas.respuesta(request, "portal/ayuda.html", {"articulos": articulos, "q": q.strip()[:120]})

