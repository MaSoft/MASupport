"""Borrar una empresa entera (petición del usuario, 19/10/2026).

- **Vacía** (sin tickets, clientes, contactos, inventario, pedidos, proyectos, documentación, informes, asistencias, jornada
  ni avisos de conflicto): se borra desde /plataforma, escribiendo su nombre. Solo tiene su configuración y las cuentas
  del equipo: borrarla no choca con ninguna obligación de conservar (al contrario, RGPD art. 17 y art. 28.3.g: al terminar
  el encargo se suprimen los datos).
- **Con datos**: solo desde la consola del servidor (BORRAR_EMPRESA.bat → scripts/borrar_empresa.py), con copia cifrada
  previa. Si tiene registro de jornada, se exporta antes a un archivo para la empresa: tiene que conservarlo 4 años
  (Estatuto de los Trabajadores, art. 34.9). La aplicación no puede borrar fichajes ni avisos de conflicto (a propósito):
  por eso hace falta la conexión del propietario de las tablas.
"""

from __future__ import annotations

import shutil

from sqlalchemy import func, select, text

from app.bd import Base
from app.config import ajustes
from app.modelos import (
    Asistencia, AvisoConflicto, CorreccionFichaje, Contacto, Documento, Empresa, Equipo, Fichaje, Informe, Pedido, Proyecto,
    Tenant, Ticket,
)

# Lo que hace que una empresa «tenga datos». Lo demás (cuentas, grupos, categorías, plazos, buzones, dominios, base de
# conocimiento inicial, auditoría…) es configuración y se va con ella.
CONTENIDO = ((Ticket, "ticket", "tickets"), (Empresa, "empresa o departamento", "empresas o departamentos"),
             (Contacto, "contacto o empleado", "contactos o empleados"), (Equipo, "equipo", "equipos"), (Pedido, "pedido", "pedidos"),
             (Proyecto, "proyecto", "proyectos"), (Asistencia, "asistencia", "asistencias"), (Documento, "documento", "documentos"),
             (Informe, "informe", "informes"), (Fichaje, "fichaje de jornada", "fichajes de jornada"),
             (CorreccionFichaje, "corrección de jornada", "correcciones de jornada"), (AvisoConflicto, "aviso de conflicto", "avisos de conflicto"))


def contenido(db, tenant_id) -> dict[str, int]:
    """Qué datos tiene la empresa (solo lo que no es cero). La sesión tiene que tener fijada esa empresa (RLS)."""
    cuenta = {}
    for modelo, uno, varios in CONTENIDO:
        n = db.execute(select(func.count()).select_from(modelo).where(modelo.tenant_id == tenant_id)).scalar() or 0
        if n:
            cuenta[uno if n == 1 else varios] = n
    return cuenta


# La aplicación no tiene permiso para borrar en estas tablas (ni vacías): en una empresa vacía no se tocan.
SIN_PERMISO_APP = {"fichajes", "correcciones_fichaje", "avisos_conflicto"}


def borrar_filas(conexion, tenant_id, vacia: bool = False) -> int:
    """Borra todas las filas de la empresa y la empresa misma, en orden inverso de dependencias. ``conexion`` es una
    Connection o Session ya en transacción; se fija la empresa para la seguridad por filas (también se aplica al
    propietario). Con «vacia» (desde /plataforma, comprobado antes con contenido()) se saltan las tablas en las que la
    aplicación no puede borrar. Devuelve el número de filas borradas."""
    conexion.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
    total = 0
    for tabla in reversed(Base.metadata.sorted_tables):
        if "tenant_id" in tabla.c and not (vacia and tabla.name in SIN_PERMISO_APP):
            total += conexion.execute(tabla.delete().where(tabla.c.tenant_id == tenant_id)).rowcount or 0
    total += conexion.execute(Tenant.__table__.delete().where(Tenant.__table__.c.id == tenant_id)).rowcount or 0
    return total


def borrar_archivos(tenant_id) -> None:
    """Carpeta de la empresa en el almacén (logotipo, adjuntos, firmas, documentos, informes)."""
    carpeta = ajustes().almacen_ruta / str(tenant_id)
    if carpeta.is_dir():
        shutil.rmtree(carpeta, ignore_errors=True)
