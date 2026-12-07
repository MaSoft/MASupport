"""Cargar (o recargar) la demostración: python -m scripts.cargar_demo   (en el VPS: CARGAR_DEMO.bat → despliegue/cargar_demo.sh)

Pregunta, por orden (petición del usuario, 19/10/2026):
1. En qué empresa: una de las que ya hay (su tipo, multiempresa o IT interno, no se cambia nunca) o una NUEVA (nombre,
   dirección de acceso «palabra.masupport.es» como en /plataforma desde la 0.22.0, y tipo). Así pueden convivir Masoft Pruebas (multiempresa) y otra de IT interno, cada una con su demo.
2. Si se BORRAN también las cuentas de acceso. Por defecto NO: cada cuenta sigue con su contraseña, su doble factor y
   su móvil vinculado, y solo se crean (con contraseña nueva) las de la demo que falten.
3. Confirmación escribiendo el nombre de la empresa (salvo en una nueva, que no tiene nada que borrar).

Después borra los datos de la empresa (conserva su configuración: ajustes, logotipo, numeración, dominios, buzones y
Microsoft) y la llena con la demo completa y diez días de actividad (scripts/demo_actividad.py). Necesita la conexión del
propietario de las tablas, como reiniciar_demo: se ejecuta en el servicio «migrar».
"""

from __future__ import annotations

import re
import sys

from sqlalchemy import select

from app.bd import nueva_sesion
from app.config import ajustes
from app.modelos import Dominio, Tenant
from app.seguridad.claves import token_seguro
from app.vocabulario import TIPOS_EMPRESA
from scripts.reiniciar_demo import ejecutar

TIPOS = {"1": "soporte", "2": "it_interno"}


def preguntar(texto: str, defecto: str = "") -> str:
    try:
        r = input(texto).strip()
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelado: no se ha tocado nada")
    return r or defecto


def empresas() -> list[tuple[Tenant, list[str]]]:
    with nueva_sesion() as db:
        ts = db.execute(select(Tenant).order_by(Tenant.nombre)).scalars().all()
        doms = db.execute(select(Dominio).order_by(Dominio.principal.desc(), Dominio.host)).scalars().all()
        lista = [(t, [d.host + ("" if d.verificado else " (sin verificar)") for d in doms if d.tenant_id == t.id]) for t in ts]
        for t, _ in lista:
            db.expunge(t)
    return lista


def crear_empresa(nombre: str, host: str, tipo: str):
    """Empresa nueva como la crea /plataforma desde la 0.22.0 (sin administrador: la demo pone el suyo): nace con su
    dirección automática «nombre.<base>», verificada y funcionando sin tocar ningún DNS."""
    from app.servicios import dominios
    with nueva_sesion() as db:
        if db.execute(select(Dominio.id).where(Dominio.host == host)).first():
            sys.exit(f"{host} ya es de otra empresa: no se crea nada")
        slug = re.sub(r"[^a-z0-9]+", "-", nombre.lower()).strip("-")[:40] + "-" + token_seguro(3).lower()[:4]
        t = Tenant(nombre=nombre, slug=slug, plan={}, ajustes={}, datos_legales={}, tipo=tipo, zona_horaria="Atlantic/Canary")
        db.add(t)
        db.flush()
        d = Dominio(tenant_id=t.id, host=host, verificado=False, principal=True, token_verificacion=token_seguro(18))
        db.add(d)
        dominios.quedarse(db, d)
        db.commit()
        return t.id


def main() -> None:
    print("\n=== MASupport · cargar la demostración ===\n")
    lista = empresas()
    for i, (t, hosts) in enumerate(lista, start=1):
        print(f"  {i}) {t.nombre} · {TIPOS_EMPRESA.get(t.tipo, t.tipo)} · {', '.join(hosts) or 'sin dominio'}")
    print("  0) Crear una empresa NUEVA para la demo")
    eleccion = preguntar("\n¿En qué empresa? (número): ")
    if eleccion == "0":
        nombre = preguntar("Nombre de la empresa nueva: ")[:160]
        from app.servicios.dominios import direccion_automatica
        base = ajustes().plataforma_host
        host, motivo = direccion_automatica(preguntar(f"Dirección de acceso (una palabra; entrará por palabra.{base}): "))
        if host is None:
            sys.exit(f"{motivo}: no se ha creado nada")
        tipo = TIPOS.get(preguntar("Tipo de gestión: 1) Multiempresa (soporte a varios clientes)  2) IT interno (una sola organización) [1]: ", "1"))
        if not nombre or tipo is None:
            sys.exit("Datos no válidos: no se ha creado nada")
        tid = crear_empresa(nombre, host, tipo)
        print(f"Empresa «{nombre}» creada ({TIPOS_EMPRESA[tipo]}): entra por https://{host}")
        ejecutar(tid, host, conservar_usuarios=True, confirmar=False)
        return
    if not eleccion.isdigit() or not 1 <= int(eleccion) <= len(lista):
        sys.exit("Opción no válida: no se ha tocado nada")
    t, hosts = lista[int(eleccion) - 1]
    host = next((h for h in hosts if "(" not in h), hosts[0].split(" ")[0] if hosts else "")
    print(f"\nTipo de gestión de «{t.nombre}»: {TIPOS_EMPRESA.get(t.tipo, t.tipo)} (se carga la demo de ese tipo; el tipo no cambia).")
    borrar = preguntar("¿Borrar también las cuentas de acceso existentes? Si dices que no, siguen con su contraseña y su doble factor [s/N]: ", "n")
    ejecutar(t.id, host, conservar_usuarios=borrar.lower() != "s")


if __name__ == "__main__":
    main()
