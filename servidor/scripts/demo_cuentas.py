"""Demo de IT interno (0.24.0, rehecha en 0.26.0): cuentas de todos los tipos según el puesto, bóveda con los accesos de cada
equipo y de cada cuenta, y licencias. La organización (departamentos, empleados, equipos) la crea scripts/demo_it.py.

La bóveda se cifra AQUÍ con el mismo esquema que el navegador (estaticos/boveda.js): PBKDF2-SHA256 → clave que envuelve
(AES-GCM 256) la clave de datos; cada entrada, AES-GCM con iv de 12 bytes; base64(iv || cifrado). La frase es aleatoria y
solo se enseña al terminar la carga (no se guarda en ningún sitio del servidor).
"""

from __future__ import annotations

import base64
import json
import os
import secrets
from datetime import timedelta

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy import select

from app.modelos import Boveda, Contacto, Credencial, Cuenta, Empresa, Equipo, Sede, Tenant, Usuario, ahora

ITERACIONES = 600_000
PALABRAS = ("teide", "anaga", "roque", "laurel", "drago", "tajinaste", "malpais", "barranco", "volcan", "alisio", "garajonay", "taburiente")


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _sellar(clave: bytes, datos: bytes) -> str:
    iv = os.urandom(12)
    return _b64(iv + AESGCM(clave).encrypt(iv, datos, None))


def frase_nueva() -> str:
    return "-".join(secrets.choice(PALABRAS) for _ in range(4)) + "-" + str(secrets.randbelow(90) + 10)


def cargar(db, t: Tenant, admin: Usuario) -> str:
    """0.26.0: organización completa (scripts/demo_it.py), cuentas de todos los tipos según el puesto, bóveda con los
    accesos de cada equipo y de cada cuenta, y licencias. Devuelve la frase de la bóveda."""
    from scripts import demo_it
    org = demo_it.poblar(db, t)
    sedes, deps = org["sedes"], org["deps"]
    nuevas = {c.id for c, _, _ in org["gente"]}
    cuentas = list(org["cuentas"])

    def cuenta(**kw) -> Cuenta:
        c = Cuenta(tenant_id=t.id, origen="manual", notas=kw.pop("notas", ""), estado=kw.pop("estado", "activa"), **kw)
        db.add(c)
        cuentas.append(c)
        return c

    # Los empleados que ya traía la demo (María López, José García…): sus cuentas según su departamento.
    ya = db.execute(select(Contacto).where(Contacto.tenant_id == t.id, Contacto.email != "", Contacto.bloqueado_en.is_(None),
                                           Contacto.activo.is_(True)).order_by(Contacto.nombre)).scalars().all()
    for n, c in enumerate(x for x in ya if x.id not in nuevas):
        dep = db.get(Empresa, c.empresa_id) if c.empresa_id else None
        base = dep.nombre.split(" · ")[0] if dep else ""
        sede_id = dep.sede_id if dep else None
        usuario = demo_it.usuario_de(c.nombre)
        if base in ("Cocina", "Mantenimiento", "Pisos"):
            cuenta(contacto_id=c.id, empresa_id=c.empresa_id, sede_id=sede_id, tipo="correo", servicio="Correo básico (webmail del hosting)",
                   usuario=c.email, correo=c.email, mfa="no", ultimo_acceso=ahora() - timedelta(days=2 + n))
        else:
            cuenta(contacto_id=c.id, empresa_id=c.empresa_id, sede_id=sede_id, tipo="dominio", servicio="Dominio Windows (HOTELES)",
                   usuario=f"HOTELES\\{usuario}", mfa="", ultimo_acceso=ahora() - timedelta(hours=3 + n))
            cuenta(contacto_id=c.id, empresa_id=c.empresa_id, sede_id=sede_id, tipo="microsoft365", servicio="Microsoft 365", usuario=c.email,
                   correo=c.email, licencias="Microsoft 365 Business Standard", mfa="no" if n == 1 else "si",
                   ultimo_acceso=ahora() - timedelta(hours=5 + n))
        if base in demo_it.APLICACION:
            cuenta(contacto_id=c.id, empresa_id=c.empresa_id, sede_id=sede_id, tipo="aplicacion", servicio=demo_it.APLICACION[base],
                   usuario=usuario, mfa="")
    # Cuentas compartidas: wifi de cada hotel (personal y huéspedes), buzón de recepción y cuenta de servicio de copias.
    for nombre_sede, sede in sedes.items():
        sig = demo_it.SIGLA.get(nombre_sede)
        if sig is None:
            continue
        cuenta(sede_id=sede.id, tipo="wifi", servicio="Wifi del personal", usuario=f"PERSONAL-{sig}", mfa="",
               notas="Solo para el personal; se cambia cada seis meses.")
        if sig != "OC":
            cuenta(sede_id=sede.id, tipo="wifi", servicio="Wifi de huéspedes", usuario=f"HUESPEDES-{sig}", mfa="",
                   notas="Portal cautivo; la clave se da en recepción.")
            rec = deps.get("Recepción · " + nombre_sede)
            correo = f"recepcion.{sig.lower()}@{demo_it.DOMINIO}"
            cuenta(empresa_id=rec.id if rec else None, sede_id=sede.id, tipo="microsoft365", servicio="Buzón compartido de recepción",
                   usuario=correo, correo=correo, licencias="Buzón compartido (sin licencia)", mfa="")
    cuenta(empresa_id=deps["Administración"].id, sede_id=sedes["Oficinas centrales"].id, tipo="dominio",
           servicio="Cuenta de servicio de copias", usuario="HOTELES\\svc-copias", mfa="",
           notas="La usa el NAS para copiar las carpetas de las sedes. No caduca.")
    db.flush()

    # ---- Bóveda: cifrada aquí igual que en el navegador ----
    frase = frase_nueva()
    sal = os.urandom(16)
    kek = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=sal, iterations=ITERACIONES).derive(frase.encode())
    clave = AESGCM.generate_key(bit_length=256)
    db.add(Boveda(tenant_id=t.id, sal=_b64(sal), iteraciones=ITERACIONES, clave_envuelta=_sellar(kek, clave), creada_por_id=admin.id))

    def entrada(titulo: str, cuenta_=None, equipo=None, usuario: str = "", url: str = "", nota: str = "") -> None:
        contenido = {"u": usuario, "p": secrets.token_urlsafe(12), "url": url, "n": nota}
        sede_id = equipo.sede_id if equipo is not None else (cuenta_.sede_id if cuenta_ is not None else None)
        db.add(Credencial(tenant_id=t.id, titulo=titulo[:160], cuenta_id=cuenta_.id if cuenta_ is not None else None,
                          equipo_id=equipo.id if equipo is not None else None, contacto_id=None, sede_id=sede_id,
                          cifrado=_sellar(clave, json.dumps(contenido).encode()), creado_por_id=admin.id, actualizado_por_id=admin.id))

    # Cada ordenador: su administrador local (y la BIOS de algunos portátiles).
    for e in org["personales"]:
        entrada(f"Administrador local · {e.nombre}", equipo=e, usuario=".\\adminlocal", nota="Distinta en cada equipo. Cambiarla al reasignarlo.")
        if e.tipo == "portatil" and e.etiqueta.endswith(("1", "5")):
            entrada(f"Contraseña de la BIOS · {e.nombre}", equipo=e, nota="Solo la conoce IT.")
    # Infraestructura: el panel de administración de cada aparato.
    hechos = {e.id for e in org["personales"]}
    for n, (e, que) in enumerate(org["infra"]):
        hechos.add(e.id)
        if not que:
            continue
        url = {"red": f"https://10.{n % 3 + 10}.0.1", "impresora": f"http://10.{n % 3 + 10}.0.40"}.get(e.tipo, "")
        entrada(f"{que} · {e.nombre}", equipo=e, usuario="HOTELES\\administrador" if e.tipo == "servidor" else "admin", url=url)
    # Los equipos que ya traía la demo: lo mismo (ningún ordenador ni aparato de red sin su acceso).
    for e in db.execute(select(Equipo).where(Equipo.tenant_id == t.id, Equipo.estado != "retirado")).scalars():
        if e.id in hechos:
            continue
        nombre = e.nombre or e.etiqueta or f"{e.marca} {e.modelo}".strip()
        if e.tipo in ("portatil", "sobremesa"):
            entrada(f"Administrador local · {nombre}", equipo=e, usuario=".\\adminlocal", nota="Distinta en cada equipo. Cambiarla al reasignarlo.")
        elif e.tipo in ("servidor", "red", "impresora"):
            entrada(f"Panel de administración · {nombre}", equipo=e, usuario="admin")
    # Cuentas: la contraseña de cada una (las de las personas y las compartidas).
    nombres = {c.id: c.nombre for c in db.execute(select(Contacto).where(Contacto.tenant_id == t.id)).scalars()}
    for x in cuentas:
        quien = nombres.get(x.contacto_id, "")
        titulo = f"{x.servicio} · {quien}" if quien else (f"{x.servicio} · {x.usuario}" if x.tipo == "wifi" else x.servicio)
        entrada(titulo, cuenta_=x, usuario=x.usuario or x.correo)
    db.flush()
    _ciclo_de_vida(db, t, org)
    return frase


def _ciclo_de_vida(db, t: Tenant, org: dict) -> None:
    """0.25.0/0.26.0: licencias de la cadena con sus puestos, garantías que acaban pronto y renovaciones previstas."""
    from app.modelos import Licencia, LicenciaAsignacion
    from app.servicios import tiempo
    hoy = tiempo.hoy_local(t)
    equipos = db.execute(select(Equipo).where(Equipo.tenant_id == t.id, Equipo.estado != "retirado").order_by(Equipo.etiqueta)).scalars().all()
    for n, e in enumerate(equipos):
        if n % 9 == 4:
            e.garantia_hasta = hoy + timedelta(days=10 + n % 20)
        if e.fecha_compra and (hoy - e.fecha_compra).days > 4 * 365:
            e.renovacion_prevista = hoy + timedelta(days=30 + 7 * (n % 12))
    oc = org["sedes"]["Oficinas centrales"]
    m365 = db.execute(select(Cuenta).where(Cuenta.tenant_id == t.id, Cuenta.tipo == "microsoft365", Cuenta.contacto_id.is_not(None),
                                           Cuenta.estado == "activa")).scalars().all()
    estandar = [c for c in m365 if "Premium" not in c.licencias]
    premium = [c for c in m365 if "Premium" in c.licencias]
    pcs = [e for e in equipos if e.tipo in ("portatil", "sobremesa")]

    def lic(**kw) -> Licencia:
        x = Licencia(tenant_id=t.id, **kw)
        db.add(x)
        return x
    l_std = lic(producto="Microsoft 365 Business Standard", proveedor="Microsoft (CSP)", tipo="suscripcion", puestos=len(estandar) + 3,
                caduca=hoy + timedelta(days=210), aviso_dias=30, notas="Renovación anual con el distribuidor.")
    l_pre = lic(producto="Microsoft 365 Business Premium", proveedor="Microsoft (CSP)", tipo="suscripcion", puestos=len(premium) + 1,
                caduca=hoy + timedelta(days=210), aviso_dias=30, notas="Dirección y comercial.")
    l_edr = lic(producto="Antivirus EDR para puestos", proveedor="Distribuidor habitual", tipo="suscripcion", puestos=len(pcs) + 5,
                caduca=hoy + timedelta(days=18), aviso_dias=30, notas="Clave de activación en la bóveda.")
    l_srv = lic(producto="Windows Server 2022 Standard + 25 CAL de usuario", proveedor="Microsoft (OEM)", tipo="oem", puestos=1, sede_id=oc.id)
    l_acr = lic(producto="Adobe Acrobat Pro", proveedor="Adobe", tipo="suscripcion", puestos=4, caduca=hoy + timedelta(days=95), aviso_dias=30)
    l_fw = [lic(producto=f"Protección del cortafuegos (FortiGuard) · {s.nombre}", proveedor="Fortinet", tipo="suscripcion", puestos=1,
                sede_id=s.id, caduca=hoy + timedelta(days=25 if n == 0 else 160 + 40 * n), aviso_dias=45)
            for n, s in enumerate(org["sedes"].values())]
    l_pms = [lic(producto=f"PMS de reservas · {s.nombre}", proveedor="Proveedor del PMS", tipo="suscripcion", puestos=4, sede_id=s.id,
                 caduca=hoy + timedelta(days=300), aviso_dias=60)
             for s in org["sedes"].values() if s.nombre != "Oficinas centrales"]
    db.flush()
    for c in estandar[: l_std.puestos]:
        db.add(LicenciaAsignacion(tenant_id=t.id, licencia_id=l_std.id, contacto_id=c.contacto_id))
    for c in premium[: l_pre.puestos]:
        db.add(LicenciaAsignacion(tenant_id=t.id, licencia_id=l_pre.id, contacto_id=c.contacto_id))
    for e in pcs[: l_edr.puestos]:
        db.add(LicenciaAsignacion(tenant_id=t.id, licencia_id=l_edr.id, equipo_id=e.id))
    for e, _ in org["infra"]:
        if e.modelo.startswith("PowerEdge"):
            db.add(LicenciaAsignacion(tenant_id=t.id, licencia_id=l_srv.id, equipo_id=e.id))
        if e.modelo.startswith("FortiGate"):
            fw = next((x for x in l_fw if x.sede_id == e.sede_id), None)
            if fw is not None:
                db.add(LicenciaAsignacion(tenant_id=t.id, licencia_id=fw.id, equipo_id=e.id))
    for x in l_pms:
        for e in [p for p in pcs if p.sede_id == x.sede_id and p.tipo == "sobremesa"][: x.puestos]:
            db.add(LicenciaAsignacion(tenant_id=t.id, licencia_id=x.id, equipo_id=e.id))
    for c in (premium + estandar)[:3]:
        db.add(LicenciaAsignacion(tenant_id=t.id, licencia_id=l_acr.id, contacto_id=c.contacto_id))
    db.flush()
