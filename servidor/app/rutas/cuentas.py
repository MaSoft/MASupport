"""IT interno (0.24.0): cuentas de los empleados y bóveda de contraseñas.

- /cuentas: cuentas de acceso (Microsoft 365, correo, dominio, aplicaciones, VPN, wifi…) por sede, departamento y empleado,
  sin contraseñas. Las ve el equipo de IT (con su ámbito de sedes); las cambian administrador y coordinación.
- /boveda: contraseñas cifradas EN EL NAVEGADOR (estaticos/boveda.js, WebCrypto). El servidor guarda solo lo cifrado y no
  puede leerlo; cada vez que alguien abre una entrada queda en la auditoría. La abren el administrador y las personas del
  equipo a las que él dé «acceso a la bóveda» (Administración › Equipo).
"""

from __future__ import annotations

import base64
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import delete, func, or_, select

from app import vocabulario
from app.contexto import Sesion, requiere
from app.modelos import ESTADOS_CUENTA, TIPOS_CUENTA, TIPOS_EQUIPO, Boveda, Contacto, Credencial, Cuenta, Empresa, Equipo, Sede
from app.permisos import ROLES_GESTION, ROLES_STAFF
from app.seguridad.sesiones import verificar_csrf
from app.servicios import cuentas as svc
from app.servicios import sedes
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(dependencies=[Depends(verificar_csrf)])
personal = requiere(*ROLES_STAFF)
gestion = requiere(*ROLES_GESTION)
POR_PAGINA = 50
# PBKDF2: el navegador usa estas vueltas; se aceptan más (si un día se suben) pero nunca menos.
ITERACIONES_MIN = 600_000
_B64 = re.compile(r"^[A-Za-z0-9+/=]{16,200000}$")


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _solo_it(s: Sesion) -> None:
    if not vocabulario.es_it(s.tenant):
        raise HTTPException(404)


# ---- Cuentas ---------------------------------------------------------------------------------------------------------

def _cuenta(s: Sesion, cid) -> Cuenta:
    c = s.db.execute(select(Cuenta).where(Cuenta.tenant_id == s.tid, Cuenta.id == _uuid(cid),
                                          sedes.ambito_columna(s, Cuenta.sede_id))).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Cuenta no encontrada")
    return c


@router.get("/cuentas", response_class=HTMLResponse)
def lista(request: Request, q: str = "", tipo: str = "", estado: str = "", nodo: str = "", alerta: str = "", pagina: int = 1,
          s: Sesion = Depends(personal)):
    _solo_it(s)
    con_sedes = vocabulario.sedes_activas(s.tenant)
    cond = [Cuenta.tenant_id == s.tid, sedes.ambito_columna(s, Cuenta.sede_id), sedes.vista_columna(s, Cuenta.sede_id)]
    if tipo in TIPOS_CUENTA:
        cond.append(Cuenta.tipo == tipo)
    if estado in ESTADOS_CUENTA:
        cond.append(Cuenta.estado == estado)
    elif not estado:
        cond.append(Cuenta.estado != "baja")
    if alerta == "sin_mfa":
        cond += [Cuenta.mfa == "no", Cuenta.estado == "activa"]
    elif alerta == "sin_empleado":
        cond.append(Cuenta.contacto_id.is_(None))
    elif alerta == "inactivas":
        from datetime import timedelta
        cond += [Cuenta.estado == "activa", Cuenta.ultimo_acceso < datetime.now(timezone.utc) - timedelta(days=90)]
    # Árbol Sede → Departamento → Empleado (el mismo del inventario), con las cuentas de cada rama.
    arbol = _arbol(s, cond, con_sedes)
    nodo_f = sedes.nodo_inventario(nodo)
    if nodo_f:
        if con_sedes:
            cond.append(Cuenta.sede_id == nodo_f["sede"] if nodo_f["sede"] else Cuenta.sede_id.is_(None))
        if nodo_f.get("dep"):
            cond.append(Cuenta.empresa_id == nodo_f["dep"])
        if "persona" in nodo_f:
            cond.append(Cuenta.contacto_id == nodo_f["persona"] if nodo_f["persona"] else Cuenta.contacto_id.is_(None))
    texto = q.strip()[:80]
    if texto:
        patron = f"%{texto}%"
        personas = select(Contacto.id).where(Contacto.tenant_id == s.tid, Contacto.nombre.ilike(patron))
        cond.append(or_(Cuenta.usuario.ilike(patron), Cuenta.correo.ilike(patron), Cuenta.servicio.ilike(patron),
                        Cuenta.licencias.ilike(patron), Cuenta.contacto_id.in_(personas)))
    total = s.db.execute(select(func.count()).select_from(Cuenta).where(*cond)).scalar()
    pagina = max(1, pagina)
    filas = s.db.execute(select(Cuenta).where(*cond).order_by(Cuenta.servicio, Cuenta.usuario)
                         .offset((pagina - 1) * POR_PAGINA).limit(POR_PAGINA)).scalars().all()
    personas = {c.id: c for c in s.db.execute(select(Contacto).where(Contacto.id.in_({x.contacto_id for x in filas if x.contacto_id}))).scalars()}
    deps = {e.id: e.nombre for e in s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid)).scalars()}
    con_clave = set(s.db.execute(select(Credencial.cuenta_id).where(Credencial.tenant_id == s.tid,
                                                                    Credencial.cuenta_id.in_([x.id for x in filas]))).scalars()) if filas else set()
    from urllib.parse import urlencode
    url = "/cuentas?" + urlencode({"q": texto, "tipo": tipo, "estado": estado, "nodo": nodo_f.get("valor", ""), "alerta": alerta}) + "&"
    org = dict((s.tenant.ajustes or {}).get("m365_org") or {})
    return plantillas.respuesta(request, "cuentas/lista.html", {
        "filas": filas, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA, "url": url, "personas": personas, "deps": deps,
        "nombres_sede": sedes.nombres(s.db, s.tid) if con_sedes else {}, "con_sedes": con_sedes, "arbol": arbol,
        "titulo_nodo": sedes.titulo_nodo(arbol, nodo_f), "TIPOS": TIPOS_CUENTA, "ESTADOS": ESTADOS_CUENTA,
        "resumen": svc.resumen(s.db, s.tid), "gestiona": s.rol in ROLES_GESTION, "con_clave": con_clave,
        "boveda": _puede_boveda(s), "importado": org.get("cuentas"),
        "f": {"q": texto, "tipo": tipo, "estado": estado, "nodo": nodo_f.get("valor", ""), "alerta": alerta}} | _formulario(s))


def _arbol(s: Sesion, cond: list, con_sedes: bool) -> list:
    """El árbol del inventario, contando cuentas en lugar de equipos."""
    filas = s.db.execute(select(Cuenta.sede_id, Cuenta.empresa_id, Cuenta.contacto_id, func.count())
                         .where(*cond).group_by(Cuenta.sede_id, Cuenta.empresa_id, Cuenta.contacto_id)).all()
    if not filas:
        return []
    deps = {e.id: e.nombre for e in s.db.execute(select(Empresa).where(Empresa.id.in_({f[1] for f in filas if f[1]}))).scalars()}
    gente = {c.id: c.nombre for c in s.db.execute(select(Contacto).where(Contacto.id.in_({f[2] for f in filas if f[2]}))).scalars()}
    nombres_sede = sedes.nombres(s.db, s.tid) if con_sedes else {}
    arbol: dict = {}
    for sede_id, dep_id, persona_id, n in filas:
        clave = sede_id if con_sedes else None
        rama = arbol.setdefault(clave, {"id": str(clave) if clave else "sin", "nombre": nombres_sede.get(clave, "Sin sede"), "total": 0, "deps": {}})
        rama["total"] += n
        d = rama["deps"].setdefault(dep_id, {"id": str(dep_id) if dep_id else "sin", "nombre": deps.get(dep_id, "Compartidas"), "total": 0, "personas": {}})
        d["total"] += n
        p = d["personas"].setdefault(persona_id, {"id": str(persona_id) if persona_id else "sin",
                                                  "nombre": gente.get(persona_id, "Sin empleado") if persona_id else "Sin empleado", "total": 0})
        p["total"] += n
    salida = []
    for rama in sorted(arbol.values(), key=lambda r: (r["id"] == "sin", r["nombre"].lower())):
        rama["deps"] = sorted(rama["deps"].values(), key=lambda d: (d["id"] == "sin", d["nombre"].lower()))
        for d in rama["deps"]:
            d["personas"] = sorted(d["personas"].values(), key=lambda p: (p["id"] == "sin", p["nombre"].lower()))
        salida.append(rama)
    return salida


def _formulario(s: Sesion) -> dict:
    """Opciones del diálogo de alta/edición: empleados por departamento, departamentos y sedes de su ámbito."""
    deps = s.db.execute(select(Empresa).where(Empresa.tenant_id == s.tid, Empresa.activo.is_(True), sedes.ambito_empresa(s))
                        .order_by(Empresa.nombre)).scalars().all()
    gente = s.db.execute(select(Contacto).where(Contacto.tenant_id == s.tid, Contacto.bloqueado_en.is_(None), Contacto.activo.is_(True),
                                                Contacto.empresa_id.in_([d.id for d in deps])).order_by(Contacto.nombre)).scalars().all()
    por_dep: dict = {}
    for c in gente:
        por_dep.setdefault(c.empresa_id, []).append(c)
    return {"form_deps": deps, "form_empleados": [(d, por_dep[d.id]) for d in deps if d.id in por_dep], "form_sedes": sedes.disponibles(s)}


@router.post("/cuentas")
async def guardar(request: Request, s: Sesion = Depends(gestion)):
    _solo_it(s)
    f = await request.form()
    c = _cuenta(s, f.get("id")) if f.get("id") else Cuenta(tenant_id=s.tid, origen="manual", notas="")
    nueva = c.id is None
    try:
        svc.rellenar(s.db, s.tenant, c, f)
    except svc.ErrorCuenta as e:
        s.db.rollback()
        return redirigir(str(f.get("volver") or "/cuentas"), request, ("peligro", str(e)))
    amb = sedes.ambito(s)
    if amb is not None and c.sede_id is not None and c.sede_id not in amb:
        s.db.rollback()
        return redirigir("/cuentas", request, ("aviso", "Esa cuenta sería de una sede que no es de las tuyas"))
    if nueva:
        s.db.add(c)
    s.db.flush()
    auditar(s, "cuenta_creada" if nueva else "cuenta_modificada", "cuenta", c.id, servicio=c.servicio, usuario=c.usuario)
    s.db.commit()
    volver = str(f.get("volver") or "")
    return redirigir(volver if volver.startswith("/contactos/") else "/cuentas", request, ("ok", "Cuenta guardada"))


@router.post("/cuentas/{cid}/quitar")
def quitar(cid: str, request: Request, s: Sesion = Depends(gestion)):
    _solo_it(s)
    c = _cuenta(s, cid)
    auditar(s, "cuenta_borrada", "cuenta", c.id, servicio=c.servicio, usuario=c.usuario)
    s.db.delete(c)  # sus contraseñas de la bóveda se quedan, sin cuenta (cuenta_id a NULL)
    s.db.commit()
    return redirigir("/cuentas", request, ("ok", "Cuenta borrada (si tenía contraseña en la bóveda, sigue allí)"))


@router.post("/cuentas/importar")
def importar(request: Request, s: Sesion = Depends(requiere("admin"))):
    _solo_it(s)
    try:
        r = svc.importar_entra(s.db, s.tenant)
    except svc.ErrorCuenta as e:
        s.db.rollback()
        return redirigir("/cuentas", request, ("peligro", str(e)))
    auditar(s, "m365_importadas_cuentas", "empresa", s.tid, **{k: v for k, v in r.items() if k != "avisos"})
    s.db.commit()
    texto = f"Microsoft 365: {r['nuevas']} cuentas nuevas y {r['actualizadas']} actualizadas; {r['sin_empleado']} sin empleado"
    if r["avisos"]:
        return redirigir("/cuentas", request, ("aviso", texto + ". No se ha podido leer: " + "; ".join(r["avisos"])))
    return redirigir("/cuentas", request, ("ok", texto))


# ---- Bóveda ----------------------------------------------------------------------------------------------------------

def _puede_boveda(s: Sesion) -> bool:
    return vocabulario.es_it(s.tenant) and (s.rol == "admin" or (s.staff and bool(s.usuario.acceso_boveda)))


def boveda_sesion(s: Sesion = Depends(personal)) -> Sesion:
    if not _puede_boveda(s):
        raise HTTPException(403, "No tienes acceso a la bóveda: te lo da el administrador")
    return s


def _b64(v, largo_min: int = 16) -> str:
    v = str(v or "")
    if not _B64.match(v) or len(v) < largo_min:
        raise HTTPException(400, "Datos cifrados no válidos")
    try:
        base64.b64decode(v, validate=True)
    except ValueError:
        raise HTTPException(400, "Datos cifrados no válidos") from None
    return v


def _credencial(s: Sesion, cid) -> Credencial:
    c = s.db.execute(select(Credencial).where(Credencial.tenant_id == s.tid, Credencial.id == _uuid(cid),
                                              sedes.ambito_columna(s, Credencial.sede_id))).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Entrada no encontrada")
    return c


def _vinculos(s: Sesion, datos: dict, c: Credencial) -> None:
    """A qué va unida (cuenta, equipo, empleado, sede): solo cosas de la empresa y de su ámbito de sedes."""
    cuenta = s.db.execute(select(Cuenta).where(Cuenta.tenant_id == s.tid, Cuenta.id == _uuid(datos.get("cuenta_id")))).scalar_one_or_none() \
        if datos.get("cuenta_id") else None
    equipo = s.db.execute(select(Equipo).where(Equipo.tenant_id == s.tid, Equipo.id == _uuid(datos.get("equipo_id")))).scalar_one_or_none() \
        if datos.get("equipo_id") else None
    c.cuenta_id = cuenta.id if cuenta else None
    c.equipo_id = equipo.id if equipo else None
    c.contacto_id = cuenta.contacto_id if cuenta else (equipo.contacto_id if equipo else None)
    sede = _uuid(datos.get("sede_id"))
    c.sede_id = (cuenta.sede_id if cuenta else None) or (equipo.sede_id if equipo else None) or \
        (sede if sede in {x.id for x in sedes.disponibles(s)} else None)
    amb = sedes.ambito(s)
    if amb is not None and c.sede_id is not None and c.sede_id not in amb:
        raise HTTPException(403, "Esa entrada sería de una sede que no es de las tuyas")


@router.get("/boveda", response_class=HTMLResponse)
def pagina_boveda(request: Request, cuenta: str = "", equipo: str = "", entrada: str = "", nueva: str = "", s: Sesion = Depends(boveda_sesion)):
    b = s.db.execute(select(Boveda).where(Boveda.tenant_id == s.tid)).scalar_one_or_none()
    cuentas = s.db.execute(select(Cuenta).where(Cuenta.tenant_id == s.tid, Cuenta.estado != "baja", sedes.ambito_columna(s, Cuenta.sede_id))
                           .order_by(Cuenta.servicio, Cuenta.usuario).limit(2000)).scalars().all()
    equipos = s.db.execute(select(Equipo).where(Equipo.tenant_id == s.tid, Equipo.estado != "retirado", sedes.ambito_columna(s, Equipo.sede_id))
                           .order_by(Equipo.tipo, Equipo.modelo).limit(2000)).scalars().all()
    return plantillas.respuesta(request, "cuentas/boveda.html", {
        "creada": b is not None, "puede_crear": s.rol == "admin", "cuentas": cuentas, "equipos": equipos,
        "sedes_form": sedes.disponibles(s) if vocabulario.sedes_activas(s.tenant) else [], "TIPOS_EQ": TIPOS_EQUIPO, "abrir_cuenta": _uuid(cuenta), "abrir_equipo": _uuid(equipo),
        "abrir_entrada": _uuid(entrada), "abrir_nueva": nueva == "1", "ITERACIONES": ITERACIONES_MIN})


@router.get("/boveda/datos")
def datos_boveda(s: Sesion = Depends(boveda_sesion)):
    """Lo que el navegador necesita para abrirla (sal, vueltas, clave envuelta) y la lista de entradas SIN su contenido."""
    b = s.db.execute(select(Boveda).where(Boveda.tenant_id == s.tid)).scalar_one_or_none()
    if b is None:
        return JSONResponse({"creada": False})
    filas = s.db.execute(select(Credencial).where(Credencial.tenant_id == s.tid, sedes.ambito_columna(s, Credencial.sede_id),
                                                  sedes.vista_columna(s, Credencial.sede_id))
                         .order_by(Credencial.titulo)).scalars().all()
    cuentas = {c.id: c for c in s.db.execute(select(Cuenta).where(Cuenta.id.in_({x.cuenta_id for x in filas if x.cuenta_id}))).scalars()}
    equipos = {e.id: e for e in s.db.execute(select(Equipo).where(Equipo.id.in_({x.equipo_id for x in filas if x.equipo_id}))).scalars()}
    gente = {c.id: c.nombre for c in s.db.execute(select(Contacto).where(Contacto.id.in_({x.contacto_id for x in filas if x.contacto_id}))).scalars()}
    nombres_sede = sedes.nombres(s.db, s.tid)
    from app.servicios import it as it_svc

    def vinculo(x: Credencial) -> str:
        partes = []
        if x.cuenta_id in cuentas:
            c = cuentas[x.cuenta_id]
            partes.append(f"{c.servicio} · {c.usuario or c.correo}")
        if x.equipo_id in equipos:
            partes.append(it_svc.nombre_equipo(equipos[x.equipo_id]))
        if x.contacto_id in gente:
            partes.append(gente[x.contacto_id])
        if x.sede_id in nombres_sede and vocabulario.sedes_activas(s.tenant):
            partes.append(nombres_sede[x.sede_id])
        return " · ".join(partes)
    return JSONResponse({"creada": True, "sal": b.sal, "iteraciones": b.iteraciones, "clave_envuelta": b.clave_envuelta,
                         "entradas": [{"id": str(x.id), "titulo": x.titulo, "vinculo": vinculo(x), "cuenta_id": str(x.cuenta_id or ""),
                                       "equipo_id": str(x.equipo_id or ""), "sede_id": str(x.sede_id or ""),
                                       "actualizado": x.actualizado.isoformat()} for x in filas]})


@router.post("/boveda/crear")
async def crear_boveda(request: Request, s: Sesion = Depends(boveda_sesion)):
    if s.rol != "admin":
        raise HTTPException(403, "La bóveda la crea el administrador")
    d = await request.json()
    if s.db.execute(select(Boveda.id).where(Boveda.tenant_id == s.tid)).first():
        raise HTTPException(409, "La bóveda ya existe")
    iteraciones = int(d.get("iteraciones") or 0)
    if iteraciones < ITERACIONES_MIN or iteraciones > 10_000_000:
        raise HTTPException(400, "Vueltas de PBKDF2 no válidas")
    s.db.add(Boveda(tenant_id=s.tid, sal=_b64(d.get("sal")), iteraciones=iteraciones, clave_envuelta=_b64(d.get("clave_envuelta")),
                    creada_por_id=s.uid))
    auditar(s, "boveda_creada", "boveda", s.tid)
    s.db.commit()
    return JSONResponse({"ok": True})


@router.post("/boveda/frase")
async def cambiar_frase(request: Request, s: Sesion = Depends(boveda_sesion)):
    """La frase se cambia en el navegador: vuelve a envolver la MISMA clave de datos (las entradas no cambian)."""
    if s.rol != "admin":
        raise HTTPException(403, "La frase la cambia el administrador")
    d = await request.json()
    b = s.db.execute(select(Boveda).where(Boveda.tenant_id == s.tid)).scalar_one_or_none()
    if b is None:
        raise HTTPException(404)
    iteraciones = int(d.get("iteraciones") or 0)
    if iteraciones < ITERACIONES_MIN or iteraciones > 10_000_000:
        raise HTTPException(400, "Vueltas de PBKDF2 no válidas")
    b.sal, b.iteraciones, b.clave_envuelta = _b64(d.get("sal")), iteraciones, _b64(d.get("clave_envuelta"))
    b.frase_cambiada = datetime.now(timezone.utc)
    auditar(s, "boveda_frase_cambiada", "boveda", s.tid)
    s.db.commit()
    return JSONResponse({"ok": True})


@router.post("/boveda/entradas")
async def nueva_entrada(request: Request, s: Sesion = Depends(boveda_sesion)):
    d = await request.json()
    if s.db.execute(select(Boveda.id).where(Boveda.tenant_id == s.tid)).first() is None:
        raise HTTPException(409, "Crea antes la bóveda")
    titulo = str(d.get("titulo", "")).strip()[:160]
    if not titulo:
        raise HTTPException(400, "Escribe un título")
    c = Credencial(tenant_id=s.tid, titulo=titulo, cifrado=_b64(d.get("cifrado"), 24), creado_por_id=s.uid, actualizado_por_id=s.uid)
    _vinculos(s, d, c)
    s.db.add(c)
    s.db.flush()
    auditar(s, "boveda_entrada_creada", "credencial", c.id, titulo=titulo)
    s.db.commit()
    return JSONResponse({"ok": True, "id": str(c.id)})


@router.post("/boveda/entradas/{cid}")
async def cambiar_entrada(cid: str, request: Request, s: Sesion = Depends(boveda_sesion)):
    c = _credencial(s, cid)
    d = await request.json()
    titulo = str(d.get("titulo", "")).strip()[:160]
    if not titulo:
        raise HTTPException(400, "Escribe un título")
    c.titulo, c.cifrado = titulo, _b64(d.get("cifrado"), 24)
    _vinculos(s, d, c)
    c.actualizado, c.actualizado_por_id = datetime.now(timezone.utc), s.uid
    auditar(s, "boveda_entrada_modificada", "credencial", c.id, titulo=titulo)
    s.db.commit()
    return JSONResponse({"ok": True})


@router.post("/boveda/entradas/{cid}/abrir")
def abrir_entrada(cid: str, s: Sesion = Depends(boveda_sesion)):
    """El contenido cifrado de UNA entrada. Queda en la auditoría quién la abrió y cuándo (aunque no se pueda leer sin la frase)."""
    c = _credencial(s, cid)
    auditar(s, "boveda_entrada_abierta", "credencial", c.id, titulo=c.titulo)
    s.db.commit()
    return JSONResponse({"cifrado": c.cifrado})


@router.post("/boveda/entradas/{cid}/borrar")
def borrar_entrada(cid: str, s: Sesion = Depends(boveda_sesion)):
    c = _credencial(s, cid)
    auditar(s, "boveda_entrada_borrada", "credencial", c.id, titulo=c.titulo)
    s.db.delete(c)
    s.db.commit()
    return JSONResponse({"ok": True})


@router.post("/boveda/vaciar")
async def vaciar(request: Request, s: Sesion = Depends(boveda_sesion)):
    """Frase perdida: no hay forma de recuperar nada. El administrador puede borrarla entera y crear otra."""
    if s.rol != "admin":
        raise HTTPException(403)
    f = await request.form()
    if str(f.get("confirmar", "")).strip().upper() != "VACIAR":
        return redirigir("/boveda", request, ("aviso", "Escribe VACIAR para confirmarlo"))
    n = s.db.execute(delete(Credencial).where(Credencial.tenant_id == s.tid)).rowcount
    s.db.execute(delete(Boveda).where(Boveda.tenant_id == s.tid))
    auditar(s, "boveda_vaciada", "boveda", s.tid, entradas=n)
    s.db.commit()
    return redirigir("/boveda", request, ("ok", f"Bóveda vaciada ({n} entradas borradas). Ya puedes crear una nueva."))
