"""Conexión directa con Freshdesk y Zendesk para importar empresas, contactos, base de conocimiento y tickets con toda
su conversación (las exportaciones en CSV de esos programas no traen las conversaciones).

Comprobado en la documentación oficial (17/10/2026):
- Freshdesk API v2 (developers.freshdesk.com/api): clave de API por autenticación básica «clave:X»; solo dominios
  *.freshdesk.com; listado de tickets con updated_since (sin él, solo los últimos 30 días), per_page máx. 100 y como
  mucho 300 páginas por consulta (por eso se avanza la fecha); /tickets/[id]/conversations; códigos de estado 2-5,
  prioridad 1-4 y origen; 429 con Retry-After.
- Zendesk (developer.zendesk.com): token de API «correo/token:token» por autenticación básica; exportación
  incremental por cursor de tickets y usuarios (/api/v2/incremental/.../cursor, end_of_stream, after_cursor), 10
  peticiones por minuto en la de tickets; 429 con Retry-After.
- Las rutas de base de conocimiento (Freshdesk «solutions», Zendesk «help_center») no las he podido leer en la
  documentación oficial completa: si fallan, se anota y se sigue con lo demás.

Solo se conecta a dominios del propio servicio (nada de direcciones escritas a mano: evita usar el servidor para
llegar a la red interna) y la clave va cifrada y se borra al terminar.
"""

from __future__ import annotations

import re
import time

import httpx
from sqlalchemy.orm import Session

from app.modelos import Contacto, Empresa, Importacion, Tenant, Ticket
from app.seguridad.cifrado import cifrar_json, descifrar_json
from app.servicios import importacion as imp_svc

# Las pruebas sustituyen el transporte (nunca se llama a un servicio real desde las pruebas).
TRANSPORTE: httpx.BaseTransport | None = None
ESPERA_MAXIMA = 90  # segundos; si el servicio pide esperar más, se sigue en el próximo tramo


class ErrorConexion(ValueError):
    pass


class _Pausa(Exception):
    """El servicio pide esperar (límite de peticiones): se deja para el siguiente tramo."""


def dominio(via: str, valor: str) -> str:
    v = re.sub(r"^https?://", "", (valor or "").strip().lower()).split("/")[0].split(":")[0]
    sufijo = {"freshdesk": ".freshdesk.com", "zendesk": ".zendesk.com"}[via]
    if "." not in v:
        v += sufijo
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}" + re.escape(sufijo), v):
        raise ErrorConexion(f"Escribe tu dirección de {via.capitalize()}: «tuempresa{sufijo}»")
    return v


class Cliente:
    def __init__(self, via: str, cred: dict):
        self.via = via
        self.base = f"https://{cred['dominio']}"
        auth = (cred["clave"], "X") if via == "freshdesk" else (f"{cred['email']}/token", cred["clave"])
        self.http = httpx.Client(base_url=self.base, auth=auth, timeout=30, transport=TRANSPORTE, follow_redirects=False,
                                 headers={"Accept": "application/json", "User-Agent": "MASupport-importacion"})

    def get(self, ruta: str, params: dict | None = None, *, opcional: bool = False):
        if ruta.startswith("http"):
            if not ruta.startswith(self.base + "/"):
                raise ErrorConexion("El servicio ha devuelto un enlace a otro dominio: se detiene por seguridad")
            ruta = ruta[len(self.base):]
        for _ in range(3):
            try:
                r = self.http.get(ruta, params=params)
            except httpx.HTTPError as e:
                raise ErrorConexion(f"No se puede conectar con {self.base}: {type(e).__name__}") from e
            if r.status_code == 429:
                espera = int(r.headers.get("Retry-After", "60") or 60)
                if espera > ESPERA_MAXIMA:
                    raise _Pausa()
                time.sleep(espera)
                continue
            if r.status_code in (401, 403):
                if opcional:
                    return None
                raise ErrorConexion("La clave no es válida o no tiene permiso para leer estos datos")
            if r.status_code == 404 and opcional:
                return None
            if r.status_code >= 400:
                if opcional:
                    return None
                raise ErrorConexion(f"{self.via.capitalize()} ha respondido con un error {r.status_code} en {ruta.split('?')[0]}")
            return r.json()
        raise _Pausa()


def credenciales(via: str, dominio_txt: str, clave: str, email: str = "") -> dict:
    clave = (clave or "").strip()
    if not clave or len(clave) > 200:
        raise ErrorConexion("Falta la clave de la API")
    cred = {"dominio": dominio(via, dominio_txt), "clave": clave}
    if via == "zendesk":
        email = (email or "").strip().lower()
        if "@" not in email:
            raise ErrorConexion("Zendesk pide el correo del agente dueño del token")
        cred["email"] = email
    return cred


def probar(via: str, cred: dict) -> None:
    c = Cliente(via, cred)
    c.get("/api/v2/tickets", {"per_page": 1}) if via == "freshdesk" else c.get("/api/v2/users/me.json")


def preparar(db: Session, tenant: Tenant, usuario, via: str, cred: dict, que: list[str]) -> Importacion:
    que = [q for q in ("empresas", "contactos", "conocimiento", "tickets") if q in que]
    if not que:
        raise ErrorConexion("Elige qué traer")
    imp = Importacion(tenant_id=tenant.id, creado_por_id=usuario.id, via=via, programa=via, nombre=cred["dominio"], estado="pendiente",
                      que=que, conjuntos=[], progreso={}, credenciales=cifrar_json(cred, "importacion"))
    db.add(imp)
    db.flush()
    return imp


def _pasos(imp: Importacion) -> list[str]:
    if imp.via == "freshdesk":
        pasos = ["agentes"] + [p for p in ("empresas", "contactos", "conocimiento", "tickets") if p in imp.que]
    else:
        pasos = ["agentes"] + (["empresas"] if "empresas" in imp.que else []) + \
                (["contactos"] if {"contactos", "tickets"} & set(imp.que) else []) + \
                [p for p in ("conocimiento", "tickets") if p in imp.que]
    return pasos


def procesar(db: Session, tenant: Tenant, imp: Importacion, presupuesto: float) -> bool:
    cred = descifrar_json(imp.credenciales, "importacion")
    if not cred:
        raise ErrorConexion("Faltan los datos de conexión: empieza la importación de nuevo")
    cliente = Cliente(imp.via, cred)
    ctx = imp_svc.Ctx.de(db, tenant, imp)
    estado = dict(imp.progreso.get("cursor") or {"paso": 0})
    inicio = time.monotonic()
    pasos = _pasos(imp)
    funciones = FRESHDESK if imp.via == "freshdesk" else ZENDESK
    try:
        while estado["paso"] < len(pasos):
            nombre = pasos[estado["paso"]]
            terminado = funciones[nombre](cliente, ctx, estado, lambda: time.monotonic() - inicio > presupuesto)
            _guardar(db, imp, ctx, estado)
            if not terminado:
                return False
            estado = {k: v for k, v in estado.items() if k in ("agentes", "grupos")} | {"paso": estado["paso"] + 1}
    except _Pausa:
        db.rollback()
        _guardar(db, imp, ctx, estado)
        return False
    _guardar(db, imp, ctx, estado)
    return True


def _guardar(db: Session, imp: Importacion, ctx, estado: dict) -> None:
    imp.progreso = {**imp.progreso, "cuentas": ctx.cuentas, "cursor": estado}
    if ctx.errores:
        imp.registro = (imp.registro + "\n" + "\n".join(ctx.errores)).strip()[-20000:]
        ctx.errores = []
    db.commit()


def _uno(ctx, tipo: str, funcion, *args):
    """Guarda un elemento sin que un fallo suelto pare el resto."""
    try:
        with ctx.db.begin_nested():
            return funcion(ctx, *args)
    except Exception as e:  # noqa: BLE001
        ctx.contar(tipo, "errores")
        if len(ctx.errores) < 50:
            ctx.errores.append(f"{tipo}: {str(e)[:160]}")
        return None


def _por_ref(ctx, modelo, ref: str):
    return imp_svc._por_ref(ctx, modelo, ref)


# ---- Freshdesk -------------------------------------------------------------------------------------------------

def fd_agentes(cliente, ctx, estado, agotado) -> bool:
    agentes = {}
    pagina = 1
    while True:
        datos = cliente.get("/api/v2/agents", {"per_page": 100, "page": pagina}) or []
        for a in datos:
            c = a.get("contact") or {}
            agentes[str(a.get("id"))] = [(c.get("email") or "").lower(), c.get("name") or ""]
        if len(datos) < 100:
            break
        pagina += 1
    grupos = {str(g.get("id")): g.get("name", "") for g in (cliente.get("/api/v2/groups", {"per_page": 100}, opcional=True) or [])}
    estado["agentes"], estado["grupos"] = agentes, grupos
    return True


def fd_empresas(cliente, ctx, estado, agotado) -> bool:
    terminado = True
    for datos in _iter(cliente, "/api/v2/companies", estado, agotado):
        if datos is False:
            terminado = False
            break
        for e in datos:
            _uno(ctx, "empresas", imp_svc.guardar_empresa, {"ref": e.get("id"), "nombre": e.get("name"), "dominios": ", ".join(e.get("domains") or []),
                                                           "notas": "\n".join(x for x in (e.get("description"), e.get("note")) if x)})
    return terminado


def _iter(cliente: Cliente, ruta: str, estado: dict, agotado, params: dict | None = None, opcional: bool = False):
    """Páginas de Freshdesk (100 por página). Da False si se acaba el tiempo antes del final (la página queda guardada)."""
    while True:
        datos = cliente.get(ruta, {**(params or {}), "per_page": 100, "page": estado.get("pagina", 1)}, opcional=opcional) or []
        yield datos
        if len(datos) < 100:
            estado["pagina"] = 1
            return
        estado["pagina"] = estado.get("pagina", 1) + 1
        if agotado():
            yield False
            return


def fd_contactos(cliente, ctx, estado, agotado) -> bool:
    for datos in _iter(cliente, "/api/v2/contacts", estado, agotado):
        if datos is False:
            return False
        for c in datos:
            _uno(ctx, "contactos", _fd_contacto, c)
    return True


def _fd_contacto(ctx, c: dict):
    empresa = _por_ref(ctx, Empresa, f"freshdesk:{c['company_id']}") if c.get("company_id") else None
    return imp_svc.guardar_contacto(ctx, {"ref": c.get("id"), "nombre": c.get("name"), "email": c.get("email"),
                                          "telefono": c.get("phone") or c.get("mobile"), "cargo": c.get("job_title"),
                                          "empresa": empresa.nombre if empresa else ""})


def fd_conocimiento(cliente, ctx, estado, agotado) -> bool:
    if "carpetas" not in estado:
        carpetas = []
        for cat in cliente.get("/api/v2/solutions/categories", opcional=True) or []:
            for carpeta in cliente.get(f"/api/v2/solutions/categories/{cat.get('id')}/folders", opcional=True) or []:
                carpetas.append([carpeta.get("id"), carpeta.get("name") or cat.get("name") or ""])
        if not carpetas:
            ctx.errores.append("Base de conocimiento: Freshdesk no ha devuelto categorías (puede que no haya o que la clave no tenga permiso)")
        estado["carpetas"], estado["pagina"] = carpetas, 1
    while estado["carpetas"]:
        fid, nombre = estado["carpetas"][0]
        for datos in _iter(cliente, f"/api/v2/solutions/folders/{fid}/articles", estado, agotado, opcional=True):
            if datos is False:
                return False
            for a in datos:
                _uno(ctx, "conocimiento", imp_svc.guardar_articulo,
                     {"ref": a.get("id"), "titulo": a.get("title"), "solucion": a.get("description_text") or a.get("description"),
                      "categoria": nombre, "etiquetas": ", ".join(a.get("tags") or []), "estado": "draft" if a.get("status") == 1 else "published"})
        estado["carpetas"] = estado["carpetas"][1:]
        if agotado():
            return not estado["carpetas"]
    return True


_FD_INCLUDES = ("description,requester,stats", "description")


def fd_tickets(cliente, ctx, estado, agotado) -> bool:
    estado.setdefault("desde", "2000-01-01T00:00:00Z")
    estado.setdefault("pagina", 1)
    while True:
        params = {"updated_since": estado["desde"], "order_by": "updated_at", "order_type": "asc", "per_page": 100,
                  "page": estado["pagina"], "include": _FD_INCLUDES[estado.get("inc", 0)]}
        try:
            datos = cliente.get("/api/v2/tickets", params)
        except ErrorConexion:
            if estado.get("inc", 0) + 1 < len(_FD_INCLUDES):  # si no admite varios «include» juntos, se pide lo justo
                estado["inc"] = estado.get("inc", 0) + 1
                continue
            raise
        datos = datos or []
        for t in datos:
            _uno(ctx, "tickets", _fd_ticket, cliente, estado, t)
            ctx.db.commit()
        if len(datos) < 100:
            return True
        if estado["pagina"] >= 300:  # Freshdesk no da más de 300 páginas: se sigue desde la última fecha vista
            estado["desde"], estado["pagina"] = datos[-1].get("updated_at") or estado["desde"], 1
        else:
            estado["pagina"] += 1
        if agotado():
            return False


def _fd_ticket(ctx, cliente: Cliente, estado: dict, t: dict):
    if _por_ref(ctx, Ticket, f"freshdesk:{t.get('id')}") is not None:
        ctx.contar("tickets", "ya")
        return None
    contacto = _por_ref(ctx, Contacto, f"freshdesk:{t['requester_id']}") if t.get("requester_id") else None
    if contacto is None and t.get("requester"):
        r = t["requester"]
        contacto = imp_svc.guardar_contacto(ctx, {"ref": r.get("id"), "nombre": r.get("name"), "email": r.get("email"),
                                                  "telefono": r.get("phone") or r.get("mobile")})
    empresa = _por_ref(ctx, Empresa, f"freshdesk:{t['company_id']}") if t.get("company_id") else None
    agente = estado.get("agentes", {}).get(str(t.get("responder_id")), ["", ""])
    stats = t.get("stats") or {}
    ticket = imp_svc.guardar_ticket(ctx, {
        "ref": t.get("id"), "asunto": t.get("subject"), "descripcion": t.get("description_text") or t.get("description"),
        "estado": str(t.get("status") or ""), "prioridad": str(t.get("priority") or ""), "tipo": t.get("type"),
        "origen": str(t.get("source") or ""), "etiquetas": ", ".join(t.get("tags") or []), "creado": t.get("created_at"),
        "actualizado": t.get("updated_at"), "resuelto": stats.get("resolved_at"), "cerrado": stats.get("closed_at"),
        "tecnico": agente[0] or agente[1], "grupo": estado.get("grupos", {}).get(str(t.get("group_id")), ""),
        "_contacto": contacto, "_empresa": empresa})
    if ticket is None:
        return None
    pagina = 1
    while True:
        conv = cliente.get(f"/api/v2/tickets/{t['id']}/conversations", {"per_page": 100, "page": pagina}) or []
        for c in conv:
            uid = str(c.get("user_id"))
            ag = estado.get("agentes", {}).get(uid)
            autor_c = None if ag else _por_ref(ctx, Contacto, f"freshdesk:{uid}")
            imp_svc.guardar_mensaje(ctx, {"texto": c.get("body_text") or c.get("body"), "fecha": c.get("created_at"),
                                          "tipo": "interno" if c.get("private") else "publico",
                                          "autor_email": ag[0] if ag else (c.get("from_email") or ""),
                                          "autor": ag[1] if ag else "", "_contacto": autor_c}, ticket)
        if len(conv) < 100:
            break
        pagina += 1
    return ticket


FRESHDESK = {"agentes": fd_agentes, "empresas": fd_empresas, "contactos": fd_contactos, "conocimiento": fd_conocimiento,
             "tickets": fd_tickets}


# ---- Zendesk ---------------------------------------------------------------------------------------------------

def _zd_lista(cliente: Cliente, ruta: str, clave: str, estado: dict, agotado, opcional: bool = False):
    """Paginación por cursor de Zendesk (page[size]=100, links.next). Da False si se acaba el tiempo."""
    siguiente = estado.get("siguiente") or ruta
    while siguiente:
        datos = cliente.get(siguiente, None if "?" in siguiente else {"page[size]": 100}, opcional=opcional)
        if datos is None:
            return
        yield datos.get(clave) or []
        siguiente = (datos.get("links") or {}).get("next") if (datos.get("meta") or {}).get("has_more") else None
        estado["siguiente"] = siguiente
        if siguiente and agotado():
            yield False
            return


def zd_agentes(cliente, ctx, estado, agotado) -> bool:
    grupos = {}
    for lote in _zd_lista(cliente, "/api/v2/groups.json", "groups", {}, lambda: False, opcional=True):
        grupos |= {str(g.get("id")): g.get("name", "") for g in lote or []}
    estado["grupos"] = grupos
    estado.setdefault("agentes", {})
    return True


def zd_empresas(cliente, ctx, estado, agotado) -> bool:
    for lote in _zd_lista(cliente, "/api/v2/organizations.json", "organizations", estado, agotado):
        if lote is False:
            return False
        for o in lote:
            _uno(ctx, "empresas", imp_svc.guardar_empresa, {"ref": o.get("id"), "nombre": o.get("name"),
                                                           "dominios": ", ".join(o.get("domain_names") or []),
                                                           "notas": "\n".join(x for x in (o.get("details"), o.get("notes")) if x)})
    return True


def zd_contactos(cliente, ctx, estado, agotado) -> bool:
    """Usuarios por exportación incremental: los clientes (end-user) son contactos; agentes y administradores sirven
    para saber quién es el técnico y el autor de cada comentario."""
    while True:
        params = {"cursor": estado["cursor_u"]} if estado.get("cursor_u") else {"start_time": 0}
        datos = cliente.get("/api/v2/incremental/users/cursor.json", params) or {}
        for u in datos.get("users") or []:
            if u.get("role") in ("agent", "admin"):
                estado.setdefault("agentes", {})[str(u.get("id"))] = [(u.get("email") or "").lower(), u.get("name") or ""]
                continue
            empresa = _por_ref(ctx, Empresa, f"zendesk:{u['organization_id']}") if u.get("organization_id") else None
            _uno(ctx, "contactos", imp_svc.guardar_contacto, {"ref": u.get("id"), "nombre": u.get("name"), "email": u.get("email"),
                                                             "telefono": u.get("phone"), "empresa": empresa.nombre if empresa else "",
                                                             "activo": "no" if u.get("suspended") else "sí"})
        estado["cursor_u"] = datos.get("after_cursor") or estado.get("cursor_u")
        if datos.get("end_of_stream", True):
            return True
        if agotado():
            return False


def zd_conocimiento(cliente, ctx, estado, agotado) -> bool:
    secciones = None
    for lote in _zd_lista(cliente, "/api/v2/help_center/articles.json", "articles", estado, agotado, opcional=True):
        if lote is False:
            return False
        if secciones is None:
            secciones = {}
            for s in _zd_lista(cliente, "/api/v2/help_center/sections.json", "sections", {}, lambda: False, opcional=True):
                secciones |= {str(x.get("id")): x.get("name", "") for x in s or []}
        for a in lote:
            _uno(ctx, "conocimiento", imp_svc.guardar_articulo,
                 {"ref": a.get("id"), "titulo": a.get("title"), "solucion": a.get("body"), "categoria": secciones.get(str(a.get("section_id")), ""),
                  "etiquetas": ", ".join(a.get("label_names") or []), "estado": "draft" if a.get("draft") else "published"})
    return True


def zd_tickets(cliente, ctx, estado, agotado) -> bool:
    while True:
        params = {"cursor": estado["cursor_t"]} if estado.get("cursor_t") else {"start_time": 0}
        datos = cliente.get("/api/v2/incremental/tickets/cursor.json", {**params, "per_page": 100}) or {}
        for t in datos.get("tickets") or []:
            if t.get("status") == "deleted":
                continue
            _uno(ctx, "tickets", _zd_ticket, cliente, estado, t)
            ctx.db.commit()
        estado["cursor_t"] = datos.get("after_cursor") or estado.get("cursor_t")
        if datos.get("end_of_stream", True):
            return True
        if agotado():
            return False


def _zd_ticket(ctx, cliente: Cliente, estado: dict, t: dict):
    if _por_ref(ctx, Ticket, f"zendesk:{t.get('id')}") is not None:
        ctx.contar("tickets", "ya")
        return None
    agentes = estado.get("agentes", {})
    contacto = _por_ref(ctx, Contacto, f"zendesk:{t['requester_id']}") if t.get("requester_id") else None
    empresa = _por_ref(ctx, Empresa, f"zendesk:{t['organization_id']}") if t.get("organization_id") else None
    agente = agentes.get(str(t.get("assignee_id")), ["", ""])
    ticket = imp_svc.guardar_ticket(ctx, {
        "ref": t.get("id"), "asunto": t.get("subject") or t.get("raw_subject"), "descripcion": t.get("description"),
        "estado": t.get("status"), "prioridad": t.get("priority"), "tipo": t.get("type"),
        "origen": (t.get("via") or {}).get("channel"), "etiquetas": ", ".join(t.get("tags") or []),
        "creado": t.get("created_at"), "actualizado": t.get("updated_at"), "tecnico": agente[0] or agente[1],
        "grupo": estado.get("grupos", {}).get(str(t.get("group_id")), ""), "_contacto": contacto, "_empresa": empresa})
    if ticket is None:
        return None
    for lote in _zd_lista(cliente, f"/api/v2/tickets/{t['id']}/comments.json", "comments", {}, lambda: False):
        for c in lote or []:
            uid = str(c.get("author_id"))
            ag = agentes.get(uid)
            imp_svc.guardar_mensaje(ctx, {"texto": c.get("plain_body") or c.get("body"), "fecha": c.get("created_at"),
                                          "tipo": "publico" if c.get("public", True) else "interno",
                                          "autor_email": ag[0] if ag else "", "autor": ag[1] if ag else "",
                                          "_contacto": None if ag else _por_ref(ctx, Contacto, f"zendesk:{uid}")}, ticket)
    return ticket


ZENDESK = {"agentes": zd_agentes, "empresas": zd_empresas, "contactos": zd_contactos, "conocimiento": zd_conocimiento,
           "tickets": zd_tickets}
