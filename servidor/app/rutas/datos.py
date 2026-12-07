"""Administración › Datos: exportar (todo o por partes) e importar desde otros programas (archivo o conexión directa).
Solo el administrador; todo queda en la auditoría."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select

from app.ajustes_empresa import ajuste
from app.contexto import Sesion, requiere
from app.limites import limitador
from app.modelos import Importacion
from app.seguridad.sesiones import verificar_csrf
from app.servicios import conectores, datos
from app.servicios import importacion as imp_svc
from app.servicios.auditoria import auditar
from app.web import plantillas, redirigir

router = APIRouter(prefix="/admin/datos", dependencies=[Depends(verificar_csrf)])
admin = requiere("admin")
ESTADOS = {"revision": "Por revisar", "pendiente": "En cola", "en_curso": "Importando", "terminada": "Terminada",
           "error": "Con error", "cancelada": "Cancelada"}


def _ctx_comun() -> dict:
    return {"TIPOS": datos.TIPOS, "FORMATOS": datos.FORMATOS, "PROGRAMAS": imp_svc.PROGRAMAS, "ESTADOS": ESTADOS,
            "CONJUNTOS": datos.NOMBRES_CONJUNTO, "CAMPOS": datos.CAMPOS}


@router.get("", response_class=HTMLResponse)
def portada(request: Request, s: Sesion = Depends(admin)):
    lista = s.db.execute(select(Importacion).where(Importacion.tenant_id == s.tid).order_by(Importacion.creado.desc()).limit(20)).scalars().all()
    return plantillas.respuesta(request, "admin/datos.html", _ctx_comun() | {
        "importaciones": lista, "retencion": int(ajuste(s.tenant, "retencion_tickets_anios") or 0)})


@router.post("/exportar")
@limitador.limit("20/hour")
async def exportar(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    tipos = list(datos.TIPOS) if f.get("todo") == "1" else [t for t in f.getlist("tipo") if t in datos.TIPOS]
    formato = str(f.get("formato", "xlsx"))
    try:
        contenido, nombre, mime = datos.exportar(s.db, s.tenant, tipos, formato, internas=f.get("internas") == "1")
    except ValueError as e:
        return redirigir("/admin/datos", request, ("aviso", str(e)))
    auditar(s, "datos_exportados", "empresa", s.tenant.slug, tipos=",".join(tipos), formato=formato, internas=f.get("internas") == "1")
    s.db.commit()
    return Response(contenido, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{nombre}"',
                                                          "Cache-Control": "no-store"})


@router.post("/importar")
@limitador.limit("30/hour")
async def importar_archivo(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    archivo = f.get("archivo")
    if not getattr(archivo, "filename", ""):
        return redirigir("/admin/datos", request, ("aviso", "Elige el archivo que quieres importar"))
    contenido = await archivo.read(imp_svc.MAX_ARCHIVO + 1)
    try:
        imp = imp_svc.preparar(s.db, s.tenant, s.usuario, archivo.filename, contenido, str(f.get("programa", "")))
    except imp_svc.ErrorImportacion as e:
        return redirigir("/admin/datos", request, ("peligro", str(e)))
    auditar(s, "importacion_subida", "importacion", str(imp.id), archivo=imp.nombre, programa=imp.programa)
    s.db.commit()
    return redirigir(f"/admin/datos/importaciones/{imp.id}", request)


@router.post("/conectar")
@limitador.limit("10/hour")
async def conectar(request: Request, s: Sesion = Depends(admin)):
    f = await request.form()
    via = str(f.get("via", ""))
    if via not in ("freshdesk", "zendesk"):
        raise HTTPException(404)
    try:
        cred = conectores.credenciales(via, str(f.get("dominio", "")), str(f.get("clave", "")), str(f.get("email", "")))
        conectores.probar(via, cred)
        imp = conectores.preparar(s.db, s.tenant, s.usuario, via, cred, f.getlist("que"))
    except conectores.ErrorConexion as e:
        return redirigir("/admin/datos#conectar", request, ("peligro", str(e)))
    auditar(s, "importacion_conexion", "importacion", str(imp.id), programa=via, dominio=cred["dominio"], que=",".join(imp.que))
    s.db.commit()
    return redirigir(f"/admin/datos/importaciones/{imp.id}", request,
                     ("ok", "Conexión correcta: la importación sigue en segundo plano. Puedes cerrar esta página."))


def _importacion(s: Sesion, iid: str) -> Importacion:
    try:
        imp = s.db.get(Importacion, uuid.UUID(iid))
    except ValueError:
        imp = None
    if imp is None or imp.tenant_id != s.tid:
        raise HTTPException(404, "Esa importación no existe")
    return imp


@router.get("/importaciones/{iid}", response_class=HTMLResponse)
def ver(iid: str, request: Request, parcial: int = 0, s: Sesion = Depends(admin)):
    imp = _importacion(s, iid)
    plantilla = "admin/_importacion_estado.html" if parcial else "admin/importacion.html"
    return plantillas.respuesta(request, plantilla, _ctx_comun() | {"imp": imp, "total": imp_svc.total_filas(imp),
                                                                     "inmediata": imp_svc.INMEDIATA})


@router.post("/importaciones/{iid}/confirmar")
async def confirmar(iid: str, request: Request, s: Sesion = Depends(admin)):
    imp = _importacion(s, iid)
    if imp.estado != "revision":
        return redirigir(f"/admin/datos/importaciones/{iid}", request, ("aviso", "Esta importación ya está en marcha o terminada"))
    f = await request.form()
    programa = str(f.get("programa", imp.programa))
    imp.programa = programa if programa in imp_svc.PROGRAMAS else imp.programa
    conjuntos = []
    for c in imp.conjuntos:
        c = dict(c)
        tipo = str(f.get(f"tipo_{c['n']}", c["tipo"]))
        c["tipo"] = tipo if tipo in datos.CAMPOS else ""
        validas = {clave for clave, _, _ in datos.CAMPOS.get(c["tipo"], [])}
        asignacion = {}
        for i in range(len(c["columnas"])):
            clave = str(f.get(f"col_{c['n']}_{i}", ""))
            if clave in validas and clave not in asignacion.values():
                asignacion[str(i)] = clave
        c["asignacion"] = asignacion
        conjuntos.append(c)
    if not any(c["tipo"] for c in conjuntos):
        return redirigir(f"/admin/datos/importaciones/{iid}", request, ("aviso", "Indica qué contiene al menos una de las tablas"))
    imp.conjuntos = conjuntos
    imp.estado = "pendiente"
    auditar(s, "importacion_confirmada", "importacion", str(imp.id), filas=imp_svc.total_filas(imp))
    s.db.commit()
    if imp_svc.total_filas(imp) <= imp_svc.INMEDIATA:
        imp_svc.procesar(s.db, s.tenant, imp, presupuesto=1e9)
        return redirigir(f"/admin/datos/importaciones/{iid}", request, ("ok", "Importación terminada") if imp.estado == "terminada"
                         else ("peligro", "La importación no ha podido terminar: mira el registro"))
    return redirigir(f"/admin/datos/importaciones/{iid}", request, ("ok", "Importación en marcha en segundo plano"))


@router.post("/importaciones/{iid}/cancelar")
def cancelar(iid: str, request: Request, s: Sesion = Depends(admin)):
    imp = _importacion(s, iid)
    if imp.estado in ("revision", "pendiente", "en_curso"):
        imp_svc.terminar(s.db, imp, "cancelada", "Cancelada por " + s.usuario.nombre)
        auditar(s, "importacion_cancelada", "importacion", str(imp.id))
        s.db.commit()
    return redirigir("/admin/datos", request, ("ok", "Importación cancelada; lo ya importado se queda"))
