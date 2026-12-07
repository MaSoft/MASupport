"""Categorías de ticket: lista propia de cada empresa de soporte (la edita el administrador). La primera vez se crea
una lista inicial; desactivar una categoría la quita de los desplegables sin tocar los tickets que ya la tienen."""

from __future__ import annotations

import unicodedata

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import Categoria, Tenant

POR_DEFECTO = ("Correo y Microsoft 365", "Servidores", "Hardware", "Software", "Redes y wifi", "Impresoras", "Telefonía",
               "Usuarios y accesos", "Seguridad", "Copias de seguridad", "Aplicaciones de gestión", "Otros")


class ErrorCategoria(ValueError):
    pass


def _clave(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower().strip()


def _crear_iniciales(tenant_id) -> None:
    """En una transacción aparte y confirmada al momento: si se hiciera en la de una página que solo consulta, se
    desharía al terminar y el identificador elegido en el desplegable ya no existiría al guardar."""
    from sqlalchemy.exc import IntegrityError

    from app.bd import nueva_sesion
    with nueva_sesion(tenant_id) as otra:
        if otra.execute(select(func.count()).select_from(Categoria).where(Categoria.tenant_id == tenant_id)).scalar():
            return
        for i, nombre in enumerate(POR_DEFECTO):
            otra.add(Categoria(tenant_id=tenant_id, nombre=nombre, orden=i, activa=True))
        try:
            otra.commit()
        except IntegrityError:  # otra petición las ha creado a la vez
            otra.rollback()


def lista(db: Session, tenant: Tenant, *, activas: bool = True) -> list[Categoria]:
    hay = db.execute(select(func.count()).select_from(Categoria).where(Categoria.tenant_id == tenant.id)).scalar()
    if not hay:
        _crear_iniciales(tenant.id)
    stmt = select(Categoria).where(Categoria.tenant_id == tenant.id)
    if activas:
        stmt = stmt.where(Categoria.activa.is_(True))
    return list(db.execute(stmt.order_by(Categoria.orden, Categoria.nombre)).scalars())


def por_nombre(db: Session, tenant: Tenant, nombre: str, *, crear: bool = False) -> Categoria | None:
    """Sin distinguir mayúsculas ni tildes. Con crear=True la añade si no existe (importaciones)."""
    nombre = " ".join((nombre or "").split())[:60]
    if not nombre:
        return None
    clave = _clave(nombre)
    for c in lista(db, tenant, activas=False):
        if _clave(c.nombre) == clave:
            return c
    if not crear:
        return None
    c = Categoria(tenant_id=tenant.id, nombre=nombre, orden=len(lista(db, tenant, activas=False)), activa=True)
    db.add(c)
    db.flush()
    return c


def nombres(db: Session, tenant_id) -> dict:
    return {c.id: c.nombre for c in db.execute(select(Categoria).where(Categoria.tenant_id == tenant_id)).scalars()}


def crear(db: Session, tenant: Tenant, nombre: str) -> Categoria:
    nombre = " ".join((nombre or "").split())[:60]
    if not nombre:
        raise ErrorCategoria("Escribe el nombre de la categoría")
    if por_nombre(db, tenant, nombre) is not None:
        raise ErrorCategoria(f"Ya existe la categoría «{nombre}»")
    return por_nombre(db, tenant, nombre, crear=True)


def renombrar(db: Session, tenant: Tenant, c: Categoria, nombre: str) -> None:
    nombre = " ".join((nombre or "").split())[:60]
    if not nombre:
        raise ErrorCategoria("Escribe el nombre de la categoría")
    otra = por_nombre(db, tenant, nombre)
    if otra is not None and otra.id != c.id:
        raise ErrorCategoria(f"Ya existe la categoría «{nombre}»")
    c.nombre = nombre
