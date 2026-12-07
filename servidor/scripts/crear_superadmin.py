"""Alta del superadministrador de la plataforma (quien administra la instalación): python -m scripts.crear_superadmin

Pide correo, nombre y contraseña por teclado (nada en la línea de órdenes ni en el historial) y muestra la clave del
doble factor para añadirla a la aplicación de autenticación. Se ejecuta dentro del contenedor «app».

Si la contraseña no vale o no coincide, la vuelve a pedir (antes salía sin crear nada y sin clave). Si el correo ya
existe, ofrece poner contraseña nueva y una clave de doble factor nueva (recuperación si se perdió la clave).
"""

from __future__ import annotations

import getpass
import re
import sys

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import SuperAdmin
from app.seguridad.cifrado import cifrar
from app.seguridad.claves import hash_contrasena, nueva_semilla_totp, problema_contrasena, uri_totp

_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _pedir(texto: str, valido, error: str) -> str:
    while True:
        valor = input(texto).strip()
        if valido(valor):
            return valor
        print(f"  {error}")


def _pedir_contrasena(email: str, nombre: str) -> str:
    while True:
        clave = getpass.getpass("Contraseña (mín. 12): ")
        if problema := problema_contrasena(clave, email, nombre):
            print(f"  {problema}. Prueba otra.")
            continue
        if clave != getpass.getpass("Repítela: "):
            print("  No coinciden. Otra vez.")
            continue
        return clave


def _mostrar_clave(semilla: str, email: str) -> None:
    print("\n" + "=" * 70)
    print("  CLAVE DEL DOBLE FACTOR: añádela ahora a tu aplicación de autenticación")
    print(f"  Clave:  {semilla}")
    print(f"  Enlace: {uri_totp(semilla, email, 'MASupport Plataforma')}")
    print("=" * 70 + "\n")


def main() -> None:
    try:
        email = _pedir("Correo: ", lambda v: bool(_CORREO.match(v)), "Correo no válido.").lower()
        with nueva_sesion() as db:
            existente = db.execute(select(SuperAdmin).where(SuperAdmin.email == email)).scalar_one_or_none()
            if existente:
                r = input("Ese superadministrador ya existe. ¿Poner contraseña y doble factor nuevos? (s/N) ").strip()
                if r.lower() != "s":
                    sys.exit("Sin cambios.")
                clave = _pedir_contrasena(email, existente.nombre)
                semilla = nueva_semilla_totp()
                existente.password_hash = hash_contrasena(clave)
                existente.totp_secreto = cifrar(semilla, "totp")
                existente.totp_activo = True
                db.commit()
                print("\nContraseña y doble factor renovados.")
                _mostrar_clave(semilla, email)
                return
            nombre = _pedir("Nombre: ", bool, "Escribe un nombre.")
            clave = _pedir_contrasena(email, nombre)
            semilla = nueva_semilla_totp()
            db.add(SuperAdmin(email=email, nombre=nombre, password_hash=hash_contrasena(clave), totp_secreto=cifrar(semilla, "totp"), totp_activo=True))
            db.commit()
        print("\nSuperadministrador creado.")
        _mostrar_clave(semilla, email)
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelado. No se ha creado nada.")


if __name__ == "__main__":
    main()
