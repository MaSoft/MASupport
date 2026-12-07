"""Base de conocimiento inicial en una empresa YA EN MARCHA (también en producción): python -m scripts.cargar_conocimiento DOMINIO

Carga los artículos de errores habituales de IT (los que no tenga ya, por título) y enlaza los tickets de los últimos
30 días con su artículo más parecido. Si la empresa es la demostración de pruebas (CARGAR_DEMO.bat), añade además los
tickets de impresoras repetidos y el uso previo de la base, como en una demostración nueva. Se puede repetir.
"""

from __future__ import annotations

import random
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import fijar_tenant, nueva_sesion
from app.servicios.dominios import por_host
from app.modelos import Contacto, Dominio, Grupo, Tenant, Ticket, Usuario
from app.servicios import conocimiento as kb


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("Uso: python -m scripts.cargar_conocimiento DOMINIO   (p. ej. soporte.masoft.es)")
    host = sys.argv[1].strip().lower()
    db = nueva_sesion()
    dominio = por_host(db, host)
    if dominio is None:
        sys.exit(f"No hay ninguna empresa con el dominio {host}")
    t = db.get(Tenant, dominio.tenant_id)
    fijar_tenant(db, t.id)
    admin = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "admin").order_by(Usuario.creado)).scalars().first()
    nuevos = kb.cargar_semilla(db, t, admin)
    ahora = datetime.now(timezone.utc)
    es_demo = db.execute(select(Grupo).where(Grupo.tenant_id == t.id, Grupo.nombre == "Sistemas")).first() is not None and \
        db.execute(select(Contacto).where(Contacto.tenant_id == t.id, Contacto.nombre == "María López")).first() is not None
    ya_demo = db.execute(select(Ticket).where(Ticket.tenant_id == t.id, Ticket.asunto == "Impresora bloqueada: cola de impresión atascada")).first()
    try:  # La instalación del paquete (INSTALL) no lleva la demostración: va aparte, en INSTALL_DEMO.
        from scripts.demo import conocimiento_demo
    except ImportError:
        es_demo = False
    if es_demo and not ya_demo:
        random.seed(11)
        contactos = db.execute(select(Contacto).where(Contacto.tenant_id == t.id).order_by(Contacto.creado)).scalars().all()
        tickets = db.execute(select(Ticket).where(Ticket.tenant_id == t.id).order_by(Ticket.numero)).scalars().all()
        tecnicos = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "tecnico")).scalars().all() or [admin]
        conocimiento_demo(db, t, contactos, list(tickets), tecnicos, ahora)
    else:
        for tk in db.execute(select(Ticket).where(Ticket.tenant_id == t.id, Ticket.creado >= ahora - timedelta(days=30))).scalars():
            kb.vincular_automatico(db, tk)
    db.commit()
    total = db.execute(select(kb.ArticuloConocimiento.id).where(kb.ArticuloConocimiento.tenant_id == t.id)).all()
    print(f"Base de conocimiento de «{t.nombre}»: {nuevos} artículos nuevos, {len(total)} en total"
          + (" · demostración completada (tickets de impresoras repetidos y uso previo)" if es_demo and not ya_demo else ""))


if __name__ == "__main__":
    main()
