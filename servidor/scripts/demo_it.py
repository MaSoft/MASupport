"""Demo de IT interno (0.26.0): la organización completa de una cadena hotelera con tres sedes.

Lo que pidió el usuario para IT interno: inventario completo por SEDES › DEPARTAMENTOS › EMPLEADOS y control de usuarios,
correos y contraseñas. La demo de soporte convertida (scripts/reiniciar_demo.convertir_a_it) solo deja unos pocos empleados
en departamentos que antes eran clientes; aquí se añade una plantilla realista:

- Departamentos por sede (dirección, recepción, pisos, cocina, restaurante, mantenimiento; administración, RR. HH.,
  compras y comercial en Oficinas centrales), unos 45 empleados con cargo, teléfono y nivel.
- Equipos de cada persona según su puesto (portátil o sobremesa con monitor, móvil de empresa, tableta de planta) y la
  infraestructura de cada sede (cortafuegos, switch, puntos de acceso, impresoras, TPV, servidores), con etiqueta de
  inventario, nombre en la red, número de serie, compra y garantía.
- Cuentas de TODOS los tipos según el puesto: dominio de Windows para quien usa ordenador, Microsoft 365 solo para el
  personal de oficina y dirección, correo básico para los jefes de planta, aplicaciones (PMS, TPV, ERP, nóminas, CRM) y VPN.

Todo con datos inventados: dominio «hotelesatlantico.demo» (no existe), números de serie aleatorios.
"""

from __future__ import annotations

import random
import unicodedata
from datetime import date, timedelta

from sqlalchemy import select

from app.modelos import Contacto, Cuenta, Empresa, Equipo, Sede, Tenant, ahora

DOMINIO = "hotelesatlantico.demo"
SIGLA = {"Hotel Puerto Azul": "PA", "Hotel Teide Garden": "TG", "Oficinas centrales": "OC"}

# (departamento, sede, perfil) → personas (nombre, cargo, nivel). Perfil: decide equipos y cuentas.
#   oficina: portátil + monitor, Microsoft 365, dominio, VPN · recepcion: sobremesa del puesto, Microsoft 365, dominio, PMS
#   planta: tableta compartida del departamento; el jefe, móvil y correo básico · direccion: como oficina + móvil
PLANTILLA = [
    ("Dirección · Hotel Puerto Azul", "Hotel Puerto Azul", "direccion", [("Raquel Domínguez", "Directora del hotel", "directivo"),
                                                                         ("Óscar Pérez", "Subdirector", "autorizado")]),
    ("Recepción · Hotel Puerto Azul", "Hotel Puerto Azul", "recepcion", [("Patricia Morales", "Jefa de recepción", "autorizado"),
                                                                         ("Iván Delgado", "Recepcionista", "usuario"),
                                                                         ("Sara Cabrera", "Recepcionista", "usuario"),
                                                                         ("Adrián Morales", "Recepcionista de noche", "usuario")]),
    ("Pisos · Hotel Puerto Azul", "Hotel Puerto Azul", "planta", [("Marisol Rodríguez", "Gobernanta", "autorizado"),
                                                                  ("Yolanda Afonso", "Camarera de pisos", "usuario"),
                                                                  ("Noelia Ramos", "Camarera de pisos", "usuario")]),
    ("Restaurante · Hotel Puerto Azul", "Hotel Puerto Azul", "planta", [("Alberto Medina", "Maître", "autorizado"),
                                                                        ("Cristina Padrón", "Camarera", "usuario")]),
    ("Mantenimiento · Hotel Puerto Azul", "Hotel Puerto Azul", "planta", [("Juan Carlos Rivero", "Jefe de mantenimiento", "autorizado"),
                                                                          ("Pablo Expósito", "Técnico de mantenimiento", "usuario")]),
    ("Dirección · Hotel Teide Garden", "Hotel Teide Garden", "direccion", [("Fernando Castro", "Director del hotel", "directivo")]),
    ("Recepción · Hotel Teide Garden", "Hotel Teide Garden", "recepcion", [("Laura Gil", "Jefa de recepción", "autorizado"),
                                                                           ("Miguel Ángel Suárez", "Recepcionista", "usuario"),
                                                                           ("Noelia Báez", "Recepcionista", "usuario")]),
    ("Pisos · Hotel Teide Garden", "Hotel Teide Garden", "planta", [("Rosa María León", "Gobernanta", "autorizado"),
                                                                    ("Tania González", "Camarera de pisos", "usuario")]),
    ("Cocina · Hotel Teide Garden", "Hotel Teide Garden", "planta", [("Sergio Marrero", "Jefe de cocina", "autorizado"),
                                                                     ("Eduardo Plasencia", "Cocinero", "usuario")]),
    ("Mantenimiento · Hotel Teide Garden", "Hotel Teide Garden", "planta", [("Rubén Trujillo", "Técnico de mantenimiento", "usuario")]),
    ("Administración", "Oficinas centrales", "oficina", [("Beatriz Cabrera", "Jefa de administración", "autorizado"),
                                                         ("Jorge Mesa", "Contable", "usuario"),
                                                         ("Silvia Alonso", "Administrativa", "usuario")]),
    ("Recursos Humanos", "Oficinas centrales", "oficina", [("Montserrat Díaz", "Responsable de RR. HH.", "autorizado"),
                                                           ("Héctor Luis", "Técnico de nóminas", "usuario")]),
    ("Compras", "Oficinas centrales", "oficina", [("Ana Belén García", "Jefa de compras", "autorizado"),
                                                  ("Marcos Rodríguez", "Comprador", "usuario")]),
    ("Comercial", "Oficinas centrales", "direccion", [("Elena Martín", "Directora comercial", "directivo"),
                                                      ("Víctor Santana", "Comercial", "usuario"),
                                                      ("Lorena Acosta", "Revenue manager", "usuario")]),
    ("Dirección", "Oficinas centrales", "direccion", [("Ignacio Fuentes", "Director general", "directivo"),
                                                      ("Carolina Pestano", "Asistente de dirección", "usuario")]),
]
# Aplicación de cada departamento (cuenta tipo «aplicación»).
APLICACION = {"Recepción": "PMS de reservas", "Restaurante": "TPV del restaurante", "Administración": "ERP de contabilidad",
              "Recursos Humanos": "Programa de nóminas", "Compras": "Portal de compras", "Comercial": "CRM comercial",
              "Dirección": "Cuadro de mando del hotel", "Pisos": "App de estado de habitaciones", "Mantenimiento": "App de mantenimiento"}
PORTATILES = [("Dell", "Latitude 5440"), ("HP", "EliteBook 840 G10"), ("Lenovo", "ThinkPad T14 Gen 4"), ("Dell", "Latitude 7440")]


def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def usuario_de(nombre: str) -> str:
    """«Miguel Ángel Suárez» → «miguelangel.suarez» (usuario de dominio y parte local del correo)."""
    partes = _sin_tildes(nombre).lower().replace(".", "").split()
    return ("".join(partes[:-1]) + "." + partes[-1]) if len(partes) > 1 else partes[0]


def _serie(r: random.Random, n: int = 10) -> str:
    return "".join(r.choice("ABCDEFGHJKLMNPQRSTUVWXYZ0123456789") for _ in range(n))


class _Inventario:
    """Numera etiquetas por sede (PA-0001…) y crea los equipos con fechas coherentes."""

    def __init__(self, db, t: Tenant, r: random.Random, hoy: date):
        self.db, self.t, self.r, self.hoy, self.cuenta = db, t, r, hoy, {}

    def alta(self, dep: Empresa, sede: Sede, tipo: str, marca: str, modelo: str, nombre_red: str = "", contacto=None,
             ubicacion: str = "", proveedor: str = "Distribuidor habitual", anos: float | None = None, notas: str = "") -> Equipo:
        sig = SIGLA[sede.nombre]
        self.cuenta[sig] = self.cuenta.get(sig, 0) + 1
        compra = self.hoy - timedelta(days=int(365 * (anos if anos is not None else self.r.uniform(0.3, 5.5))))
        e = Equipo(tenant_id=self.t.id, empresa_id=dep.id, sede_id=sede.id, tipo=tipo, marca=marca, modelo=modelo,
                   numero_serie=_serie(self.r), etiqueta=f"{sig}-{self.cuenta[sig]:04d}", nombre=nombre_red,
                   contacto_id=contacto.id if contacto else None, ubicacion=ubicacion, estado="en_uso", proveedor=proveedor,
                   fecha_compra=compra, garantia_hasta=compra + timedelta(days=365 * 3), notas=notas)
        self.db.add(e)
        return e


def poblar(db, t: Tenant) -> dict:
    """Crea departamentos, empleados, equipos y cuentas. Devuelve lo necesario para la bóveda y las licencias."""
    from app.servicios import tiempo
    r = random.Random(20261020)
    hoy = tiempo.hoy_local(t)
    sedes = {s.nombre: s for s in db.execute(select(Sede).where(Sede.tenant_id == t.id)).scalars()}
    deps = {e.nombre: e for e in db.execute(select(Empresa).where(Empresa.tenant_id == t.id)).scalars()}
    inv = _Inventario(db, t, r, hoy)
    gente: list[tuple[Contacto, str, str]] = []  # (empleado, perfil, departamento base)
    cuentas: list[Cuenta] = []
    personales: list[Equipo] = []

    def cuenta(**kw) -> Cuenta:
        c = Cuenta(tenant_id=t.id, origen="manual", notas=kw.pop("notas", ""), estado=kw.pop("estado", "activa"), **kw)
        db.add(c)
        cuentas.append(c)
        return c

    for n_dep, (nombre_dep, nombre_sede, perfil, personas) in enumerate(PLANTILLA):
        sede = sedes[nombre_sede]
        dep = deps.get(nombre_dep)
        if dep is None:
            dep = deps[nombre_dep] = Empresa(tenant_id=t.id, nombre=nombre_dep, sede_id=sede.id, activo=True)
            db.add(dep)
            db.flush()
        base = nombre_dep.split(" · ")[0]
        sig = SIGLA[nombre_sede]
        for n, (nombre, cargo, nivel) in enumerate(personas):
            usuario = usuario_de(nombre)
            c = Contacto(tenant_id=t.id, empresa_id=dep.id, nombre=nombre, email=f"{usuario}@{DOMINIO}", cargo=cargo, nivel=nivel,
                         telefono=f"6{r.randint(10, 99)} {r.randint(100, 999)} {r.randint(100, 999)}",
                         recibe_informes=nivel == "directivo")
            db.add(c)
            db.flush()
            gente.append((c, perfil, base))
            jefe = n == 0
            # ---- Equipos de la persona ----
            if perfil in ("oficina", "direccion"):
                marca, modelo = r.choice(PORTATILES)
                pt = inv.alta(dep, sede, "portatil", marca, modelo, f"{sig}-PT{len(personales) + 1:03d}", c, f"{base}, {nombre_sede}")
                personales.append(pt)
                inv.alta(dep, sede, "monitor", "Dell", "P2423D 24\"", contacto=c, ubicacion=f"{base}, {nombre_sede}")
                if perfil == "direccion" or jefe:
                    inv.alta(dep, sede, "movil", "Samsung", "Galaxy A55", contacto=c, anos=r.uniform(0.2, 2.5), notas="Móvil de empresa con línea corporativa.")
            elif perfil == "recepcion":
                pc = inv.alta(dep, sede, "sobremesa", "HP", "Elite Mini 800 G9", f"{sig}-REC{n + 1:02d}", c, f"Recepción, puesto {n + 1}")
                personales.append(pc)
                inv.alta(dep, sede, "monitor", "HP", "E24 G5", contacto=c, ubicacion=f"Recepción, puesto {n + 1}")
            elif perfil == "planta" and jefe:
                inv.alta(dep, sede, "movil", "Samsung", "Galaxy A35", contacto=c, anos=r.uniform(0.2, 2.5))
            # ---- Cuentas según el puesto (no todo es Microsoft) ----
            usa_pc = perfil in ("oficina", "direccion", "recepcion")
            if usa_pc:
                cuenta(contacto_id=c.id, empresa_id=dep.id, sede_id=sede.id, tipo="dominio", servicio="Dominio Windows (HOTELES)",
                       usuario=f"HOTELES\\{usuario}", mfa="", ultimo_acceso=ahora() - timedelta(hours=r.randint(1, 60)))
                cuenta(contacto_id=c.id, empresa_id=dep.id, sede_id=sede.id, tipo="microsoft365", servicio="Microsoft 365", usuario=c.email,
                       correo=c.email, licencias="Microsoft 365 Business Premium" if perfil == "direccion" else "Microsoft 365 Business Standard",
                       mfa="no" if (n_dep + n) % 7 == 3 else "si", ultimo_acceso=ahora() - timedelta(hours=r.randint(1, 72)))
            elif jefe:
                cuenta(contacto_id=c.id, empresa_id=dep.id, sede_id=sede.id, tipo="correo", servicio="Correo básico (webmail del hosting)",
                       usuario=c.email, correo=c.email, mfa="no", ultimo_acceso=ahora() - timedelta(days=r.randint(1, 20)))
            app = APLICACION.get(base)
            if app and (usa_pc or jefe or base in ("Pisos", "Restaurante")):
                cuenta(contacto_id=c.id, empresa_id=dep.id, sede_id=sede.id, tipo="aplicacion", servicio=app,
                       usuario=usuario if base != "Restaurante" else f"camarero{n + 1:02d}", mfa="")
            if perfil in ("direccion", "oficina") and (perfil == "direccion" or jefe):
                cuenta(contacto_id=c.id, empresa_id=dep.id, sede_id=sede.id, tipo="vpn", servicio="VPN de la cadena", usuario=usuario,
                       mfa="si", ultimo_acceso=ahora() - timedelta(days=r.randint(0, 30)))
    db.flush()
    # Una cuenta sin uso en 90 días y otra de alguien que se fue (para los avisos de la lista de Cuentas).
    m365 = [x for x in cuentas if x.tipo == "microsoft365"]
    m365[5].ultimo_acceso = ahora() - timedelta(days=130)
    salida = Contacto(tenant_id=t.id, empresa_id=deps["Comercial"].id, nombre="Tomás Herrera", email=f"tomas.herrera@{DOMINIO}",
                      cargo="Comercial (baja el 30/09/2026)", nivel="usuario", activo=False)
    db.add(salida)
    db.flush()
    cuenta(contacto_id=salida.id, empresa_id=deps["Comercial"].id, sede_id=sedes["Oficinas centrales"].id, tipo="microsoft365",
           servicio="Microsoft 365", usuario=salida.email, correo=salida.email, licencias="Microsoft 365 Business Standard", mfa="si",
           estado="bloqueada", ultimo_acceso=ahora() - timedelta(days=21), notas="Bloqueada al causar baja; borrar tras 30 días.")

    # ---- Infraestructura de cada sede (sin persona: del departamento de dirección o administración) ----
    infra: list[tuple[Equipo, str]] = []  # (equipo, qué acceso tiene)
    for nombre_sede, sede in sedes.items():
        sig = SIGLA.get(nombre_sede)
        if sig is None:
            continue
        dir_dep = deps["Dirección · " + nombre_sede] if ("Dirección · " + nombre_sede) in deps else deps["Dirección"]
        rec_dep = deps.get("Recepción · " + nombre_sede) or deps["Administración"]
        infra.append((inv.alta(dir_dep, sede, "red", "Fortinet", "FortiGate 60F", f"{sig}-FW01", ubicacion="Cuarto de comunicaciones",
                               notas="Cortafuegos y VPN de la sede."), "Administrador del cortafuegos"))
        infra.append((inv.alta(dir_dep, sede, "red", "HPE Aruba", "2930F 24G PoE+", f"{sig}-SW01", ubicacion="Cuarto de comunicaciones"),
                      "Administrador del switch"))
        for k in range(1, 4 if sig != "OC" else 3):
            infra.append((inv.alta(dir_dep, sede, "red", "Ubiquiti", "UniFi U6 Pro", f"{sig}-AP{k:02d}",
                                   ubicacion=["Recepción", "Planta 2", "Terraza"][k - 1]), ""))
        infra.append((inv.alta(rec_dep, sede, "impresora", "Ricoh", "IM C3000", f"{sig}-IMP01", ubicacion="Recepción" if sig != "OC" else "Pasillo de oficinas",
                               proveedor="Renting de impresoras"), "Panel web de la impresora"))
        if sig != "OC":
            infra.append((inv.alta(rec_dep, sede, "otro", "Epson", "TM-m30III (TPV)", f"{sig}-TPV01", ubicacion="Recepción"), "Administrador del TPV"))
            dep_rest = deps.get("Restaurante · " + nombre_sede) or deps.get("Cocina · " + nombre_sede)
            if dep_rest is not None:
                infra.append((inv.alta(dep_rest, sede, "tablet", "Samsung", "Galaxy Tab A9+", f"{sig}-TAB01", ubicacion=dep_rest.nombre.split(" · ")[0],
                                       notas="Tableta compartida del departamento."), ""))
            pisos = deps.get("Pisos · " + nombre_sede)
            if pisos is not None:
                infra.append((inv.alta(pisos, sede, "tablet", "Samsung", "Galaxy Tab A9+", f"{sig}-TAB02", ubicacion="Office de pisos",
                                       notas="Estado de las habitaciones."), ""))
    oc, adm = sedes["Oficinas centrales"], deps["Administración"]
    infra.append((inv.alta(adm, oc, "servidor", "Dell", "PowerEdge T350", "OC-SRV01", ubicacion="CPD de Oficinas centrales", anos=2.1,
                           notas="Controlador de dominio y archivos."), "Administrador del dominio (HOTELES)"))
    infra.append((inv.alta(adm, oc, "servidor", "Synology", "DS923+", "OC-NAS01", ubicacion="CPD de Oficinas centrales", anos=1.4,
                           notas="Copias de seguridad de las tres sedes."), "Administrador del NAS"))
    db.flush()
    return {"gente": gente, "cuentas": cuentas, "personales": personales, "infra": infra, "sedes": sedes, "deps": deps}
