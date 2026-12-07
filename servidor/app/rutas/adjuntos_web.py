"""Descarga de adjuntos: solo si la persona puede ver el ticket o la asistencia (y nunca un adjunto interno al cliente)."""

from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select

from app.contexto import Sesion, sesion
from app.modelos import Adjunto, Asistencia, Mensaje, Ticket
from app.permisos import es_gestion, puede_ver_asistencia, puede_ver_ticket
from app.servicios import adjuntos as adj
from app.servicios.auditoria import auditar

router = APIRouter()


def puede_ver_adjunto(s: Sesion, a: Adjunto) -> bool:
    if a.tenant_id != s.tid:
        return False
    if a.correo_pendiente_id is not None:
        return es_gestion(s.rol)
    if a.proyecto_id is not None:
        from app.modelos import Proyecto
        from app.servicios import proyectos as psvc
        p = s.db.get(Proyecto, a.proyecto_id)
        return p is not None and s.staff and psvc.puede_ver(s.db, s.rol, s.uid, p)
    if a.asistencia_id is not None:
        asis = s.db.get(Asistencia, a.asistencia_id)
        if asis is not None and puede_ver_asistencia(s, asis):
            return True
    if a.ticket_id is not None:
        t = s.db.get(Ticket, a.ticket_id)
        if t is None:
            return False
        if s.externo:
            return False
        if s.cliente or s.rol == "it_interino":
            if a.interno:
                return False
            if a.mensaje_id:
                m = s.db.get(Mensaje, a.mensaje_id)
                # El IT interino ve además las notas del IT (tipo «it»); nadie de fuera, las notas internas.
                if m is not None and m.tipo not in (("publico", "it") if s.rol == "it_interino" else ("publico",)):
                    return False
        return puede_ver_ticket(s, t)
    return False


@router.get("/adjuntos/{adjunto_id}")
def descargar(adjunto_id: str, ver: str = "", s: Sesion = Depends(sesion)):
    try:
        a = s.db.execute(select(Adjunto).where(Adjunto.tenant_id == s.tid, Adjunto.id == uuid.UUID(adjunto_id))).scalar_one_or_none()
    except ValueError:
        a = None
    if a is None or not puede_ver_adjunto(s, a):
        raise HTTPException(404, "Archivo no encontrado")
    try:
        datos = adj.leer(a)
    except (OSError, adj.AdjuntoNoValido):
        raise HTTPException(404, "El archivo ya no está disponible")
    en_linea = bool(ver) and a.tipo_mime in adj.EN_LINEA
    disposicion = "inline" if en_linea else "attachment"
    if not en_linea:
        auditar(s, "adjunto_descargado", "adjunto", a.id, nombre=a.nombre)
        s.db.commit()
    return Response(datos, media_type=a.tipo_mime if en_linea else "application/octet-stream", headers={
        "Content-Disposition": f"{disposicion}; filename*=UTF-8''{quote(a.nombre)}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'none'; sandbox"})
