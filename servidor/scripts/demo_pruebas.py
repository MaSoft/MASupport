"""Entorno de pruebas en una empresa YA CREADA (también en producción): python -m scripts.demo_pruebas DOMINIO

Rellena la empresa del dominio indicado (por ejemplo «Masoft Pruebas» en soporte.masoft.es) con equipo, subcontratas,
clientes, tickets, tiempo, citas, asistencias e inventario, para buscar fallos y mejoras sin crear los datos a mano.
Cada persona usa un buzón real de pruebas (prueba1@masoft.es, prueba2@…) para ver llegar los correos, y el buzón de la
empresa (prueba0@masoft.es) lee y envía. No toca al administrador que ya existe.

Las contraseñas de entrada de cada persona y la del buzón se inventan aquí y se muestran UNA vez al terminar (y se
guardan en /app/almacen/demo_pruebas_claves.txt, solo legible por la aplicación, para poder consultarlas después).
Se niega a ejecutarse dos veces sobre la misma empresa.
"""

from __future__ import annotations

import os
import secrets
import string
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select, update

from app.bd import fijar_tenant, nueva_sesion
from app.config import ajustes
from app.servicios.dominios import por_host
from app.modelos import Buzon, CorreoSaliente, Dominio, Grupo, Tenant, Usuario
from app.seguridad.cifrado import cifrar_json
from app.seguridad.claves import hash_contrasena, nueva_semilla_totp, problema_contrasena
from scripts.demo import poblar

DOMINIO_CORREO = os.environ.get("DEMO_DOMINIO_CORREO", "masoft.es")
# Servidores del buzón de pruebas (IMAP 993 y SMTP 465 con SSL); se cambian con DEMO_IMAP_HOST y DEMO_SMTP_HOST.
IMAP_HOST, IMAP_PUERTO = os.environ.get("DEMO_IMAP_HOST", "imap.example.com"), 993
SMTP_HOST, SMTP_PUERTO, SMTP_SEGURIDAD = os.environ.get("DEMO_SMTP_HOST", "smtp.example.com"), 465, "ssl"

# Persona de la demostración → número de buzón de pruebas (pruebaN@masoft.es). prueba0 es el buzón de la empresa.
PERSONAS = ["coordinador", "supervisor", "tecnico1", "tecnico2", "administracion", "ext_responsable", "ext_tecnico", "autonomo"]
CONTACTOS = 8
CLIENTES_PORTAL = 2
DESCRIPCION = {"coordinador": "Coordinador (Laura Martín)", "supervisor": "Supervisor (Carlos Pérez)", "tecnico1": "Técnico (Ana Rodríguez)",
               "tecnico2": "Técnico (Javier Díaz)", "administracion": "Administración, solo pedidos (Rosa Delgado)",
               "ext_responsable": "Responsable de subcontrata TecnoCanarias (Marta Ruiz)", "ext_tecnico": "Técnico de subcontrata (Sergio Gil)",
               "autonomo": "Autónomo subcontratado (Pedro Alonso)"}
NOMBRES_CONTACTO = ["María López", "José García", "Carmen Sánchez", "Antonio Romero", "Lucía Navarro", "Francisco Torres", "Elena Ramos", "David Castro"]


def clave_nueva() -> str:
    """Contraseña aleatoria de 16 caracteres que cumple la política (y sin caracteres que se confundan al copiarla)."""
    alfabeto = "".join(c for c in string.ascii_letters + string.digits if c not in "0OolI1") + "-_.!"
    while True:
        c = "".join(secrets.choice(alfabeto) for _ in range(16))
        if any(x.isdigit() for x in c) and any(x.isupper() for x in c) and any(x.islower() for x in c) and not problema_contrasena(c):
            return c


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("Uso: python -m scripts.demo_pruebas DOMINIO   (p. ej. soporte.masoft.es)")
    host = sys.argv[1].strip().lower()
    db = nueva_sesion()
    dominio = por_host(db, host)
    if dominio is None:
        sys.exit(f"No hay ninguna empresa con el dominio {host}: créala antes desde la plataforma")
    t = db.get(Tenant, dominio.tenant_id)
    fijar_tenant(db, t.id)
    if db.execute(select(Grupo).where(Grupo.tenant_id == t.id)).first():
        sys.exit(f"«{t.nombre}» ya tiene datos (grupos creados): no se vuelve a cargar la demostración")
    admin = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "admin", Usuario.activo.is_(True))
                       .order_by(Usuario.creado)).scalars().first()
    if admin is None:
        sys.exit("La empresa no tiene administrador: activa antes su invitación")

    correos: dict[str, str] = {}
    n = 1
    for p in PERSONAS:
        correos[p] = f"prueba{n}@{DOMINIO_CORREO}"
        n += 1
    correos["avisos_subcontrata"] = correos["ext_responsable"]
    for i in range(CONTACTOS):
        correos[f"contacto{i}"] = f"prueba{n}@{DOMINIO_CORREO}"
        n += 1
    ya = {e for (e,) in db.execute(select(Usuario.email).where(Usuario.tenant_id == t.id))}
    if ya & set(correos.values()):
        sys.exit("Algún buzón de pruebas ya tiene usuario en esta empresa: no se vuelve a cargar")

    claves: dict[str, str] = {}

    def hash_de(email: str) -> str:
        claves[email] = clave_nueva()
        return hash_contrasena(claves[email])

    semilla = nueva_semilla_totp()
    t.ajustes = {**(t.ajustes or {}), "tecnicos_ven_cola": True, "registro_portal": True}
    t.zona_horaria = "Atlantic/Canary"
    if not (t.datos_legales or {}).get("nif"):
        t.datos_legales = {"razon_social": f"{t.nombre} (entorno de pruebas)", "nif": "B00000000", "domicilio": "Santa Cruz de Tenerife",
                           "email": f"prueba0@{DOMINIO_CORREO}"}
    # Sin doble factor precargado: el coordinador lo configura con su móvil la primera vez que entra (es obligatorio).
    poblar(db, t, correos.get, hash_de, semilla, admin=admin, clientes_portal=CLIENTES_PORTAL, doble_factor_listo=False)

    clave_buzon = clave_nueva()
    sistemas = db.execute(select(Grupo).where(Grupo.tenant_id == t.id, Grupo.nombre == "Sistemas")).scalar_one()
    db.add(Buzon(tenant_id=t.id, nombre="Soporte (pruebas)", direccion=f"prueba0@{DOMINIO_CORREO}", tipo="imap", grupo_id=sistemas.id,
                 activo=True, para_envio=True, config_cifrada=cifrar_json({
                     "imap_host": IMAP_HOST, "imap_puerto": IMAP_PUERTO, "usuario": f"prueba0@{DOMINIO_CORREO}", "clave": clave_buzon,
                     "carpeta": "INBOX", "smtp_host": SMTP_HOST, "smtp_puerto": SMTP_PUERTO, "smtp_seguridad": SMTP_SEGURIDAD}, "buzon")))
    # Lo generado al cargar (avisos de pedidos, etc.) no se envía: solo saldrán los correos de lo que se haga desde ahora.
    db.execute(update(CorreoSaliente).where(CorreoSaliente.tenant_id == t.id, CorreoSaliente.enviado_en.is_(None))
               .values(enviado_en=datetime.now(timezone.utc), ultimo_error="No enviado: carga de la demostración"))
    db.commit()

    lineas = [f"Entorno de pruebas cargado en https://{host} ({t.nombre}) el {datetime.now():%d/%m/%Y %H:%M}", "",
              f"BUZÓN DE LA EMPRESA (lee y envía): prueba0@{DOMINIO_CORREO}   contraseña: {clave_buzon}",
              f"  Correo: IMAP {IMAP_HOST}:{IMAP_PUERTO} SSL · SMTP {SMTP_HOST}:{SMTP_PUERTO} SSL", "",
              "DOBLE FACTOR: el coordinador lo configurará la primera vez que entre (es obligatorio para coordinación y administración).", "",
              "ACCESOS (entrar en https://" + host + "/login):"]
    for p in PERSONAS:
        lineas.append(f"  {correos[p]:<24} {claves[correos[p]]}   {DESCRIPCION[p]}")
    for i in range(CONTACTOS):
        e = correos[f"contacto{i}"]
        if e in claves:
            lineas.append(f"  {e:<24} {claves[e]}   Cliente con acceso al portal ({NOMBRES_CONTACTO[i]})")
        else:
            lineas.append(f"  {e:<24} {'(sin acceso)':<16}   Contacto cliente sin portal ({NOMBRES_CONTACTO[i]}): recibe las respuestas por correo")
    lineas += ["", f"Administrador existente (sin cambios): {admin.email}",
               f"Buzones a crear en su proveedor de correo: prueba0 como BUZÓN con la contraseña de arriba; prueba1 a prueba{n - 1} pueden ser alias hacia tu correo."]
    texto = "\n".join(lineas)
    print("\n" + "=" * 100 + "\n" + texto + "\n" + "=" * 100)
    destino = Path(ajustes().almacen_ruta) / "demo_pruebas_claves.txt"
    try:
        destino.write_text(texto + "\n", encoding="utf-8")
        os.chmod(destino, 0o600)
        print(f"(Copia guardada en {destino} dentro del contenedor)")
    except OSError as e:
        print(f"No se pudo guardar la copia ({e}): apunta los datos ahora.")


if __name__ == "__main__":
    main()
