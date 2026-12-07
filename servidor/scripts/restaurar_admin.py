"""Recuperar un administrador de una empresa de soporte: python -m scripts.restaurar_admin

Para cuando una empresa se ha quedado sin nadie que la administre (por ejemplo, alguien se quitó el rol a sí mismo) y
no se puede o no se quiere entrar en /plataforma. Pide el correo por teclado, busca a esa persona en el equipo de cada
empresa, pide confirmación y la deja como administradora activa (cierra sus sesiones abiertas). Queda en la auditoría
de la empresa. Se ejecuta dentro del contenedor «app».
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from sqlalchemy import select

from app.bd import fijar_tenant, nueva_sesion
from app.modelos import Tenant, Usuario
from app.permisos import NOMBRES_ROL, ROLES_EQUIPO
from app.servicios.auditoria import auditar_sin_sesion


def main() -> None:
    try:
        email = input("Correo de la persona que debe volver a ser administradora: ").strip().lower()[:254]
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelado")
    if "@" not in email:
        sys.exit("Correo no válido")
    with nueva_sesion() as db:
        encontrados = []
        for t in db.execute(select(Tenant).order_by(Tenant.nombre)).scalars().all():
            fijar_tenant(db, t.id)
            u = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.email == email)).scalar_one_or_none()
            if u is not None:
                encontrados.append((t, u))
        fijar_tenant(db, None)
        if not encontrados:
            sys.exit(f"{email} no está en ninguna empresa")
        for i, (t, u) in enumerate(encontrados, 1):
            print(f"  {i}. {t.nombre}: {u.nombre} · {NOMBRES_ROL.get(u.rol, u.rol)}{'' if u.activo else ' · de baja'}"
                  f"{'' if u.password_hash or u.ms_oid else ' · sin contraseña todavía'}")
        eleccion = input(f"¿En qué empresa? (1-{len(encontrados)}, Intro = cancelar): ").strip()
        if not eleccion.isdigit() or not 1 <= int(eleccion) <= len(encontrados):
            sys.exit("Cancelado")
        t, u = encontrados[int(eleccion) - 1]
        if u.rol not in ROLES_EQUIPO:
            sys.exit("Esa persona no es del equipo (es cliente o de una subcontrata): no se convierte en administradora")
        fijar_tenant(db, t.id)
        u = db.get(Usuario, u.id)
        antes = u.rol
        u.rol, u.activo, u.externa_id = "admin", True, None
        u.sesiones_validas_desde = datetime.now(timezone.utc)
        auditar_sin_sesion(db, t.id, "administrador_restaurado_por_consola", None, u, antes=antes)
        db.commit()
        print(f"\nHecho: {email} vuelve a ser administrador de {t.nombre}.")
        if not (u.password_hash or u.ms_oid):
            print("Aún no tiene contraseña: saca su enlace de invitación desde /plataforma («Enlace de invitación»).")
        else:
            print("Ya puede entrar con su contraseña (y su doble factor).")


if __name__ == "__main__":
    main()
