"""Reiniciar el entorno de pruebas de una empresa: python -m scripts.reiniciar_demo DOMINIO

En el VPS se lanza con despliegue/reiniciar_demo.sh (antes hace la copia cifrada) y, desde Windows, con REINICIAR_DEMO.bat.

1. BORRA todos los datos de la empresa del dominio: tickets, personas, clientes, inventario, pedidos, proyectos,
   conocimiento, jornada, documentación, avisos, auditoría y sus archivos.
2. CONSERVA la empresa con su configuración: ajustes, datos legales, logotipo, numeración (y sus contadores, para que un
   correo antiguo «[#N]» nunca caiga en un ticket nuevo), dominios, buzones de correo (con su contraseña), Microsoft
   (Entra) y los administradores que no son buzones de prueba (p. ej. admin@masoft.es).
3. La vuelve a llenar con TODO lo que tiene MASupport (en una empresa de IT interno, como el IT de una cadena hotelera con
   tres sedes y sus departamentos; ver convertir_a_it): escalados (también un conflicto), destacados y seguimiento,
   fusionados, reasignación con el tiempo de cada técnico, cronómetros, estados con motivo y aparcado, tipos y categorías,
   copias, colores de reabierto/respuesta/nota de coordinación, resolver con resumen y con encuesta, valoraciones,
   proyectos con técnicos, configuraciones asignadas, kilómetros, informes (pendiente de aprobar y enviado),
   documentación, conocimiento «Internas» y «A mostrar», dos IT interinos de clientes distintos, subcontratas, pedidos,
   inventario, agenda y jornada.

Cada persona usa un buzón de pruebas (prueba1@masoft.es…); prueba0 sigue siendo el buzón de la empresa y no se toca.
Las contraseñas se inventan aquí y se muestran UNA vez al terminar (copia en /app/almacen/demo_pruebas_claves_<dominio>.txt, solo
legible por la aplicación). Se puede repetir cuando se quiera; pide escribir el nombre de la empresa para confirmar.

Necesita la conexión del propietario de las tablas (DATABASE_URL_MIGRACIONES): el rol de la aplicación no puede borrar
fichajes ni avisos de conflicto (a propósito). Por eso se ejecuta en el servicio «migrar».
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, select, text, update

from app.bd import Base, fijar_tenant, nueva_sesion
from app.config import ajustes
from app.servicios.dominios import por_host
from app.modelos import (
    ArticuloConocimiento, Asistencia, Buzon, Cita, ConfiguracionEquipo, Contacto, CorreoSaliente, Cronometro, Dominio,
    Empresa, EmpresaExterna, Equipo, Grupo, Mensaje, PlantillaConfig, Proyecto, ProyectoTecnico, RegistroTiempo, Tenant,
    Ticket, Usuario,
)
from app.seguridad.claves import hash_contrasena, nueva_semilla_totp
from app.servicios import asistencias as asvc
from app.servicios import documentacion as docsvc
from app.servicios import informes as infsvc
from app.servicios import it
from app.servicios import marcas
from app.servicios import proyectos as psvc
from app.servicios import tickets as svc
from app.servicios.auditoria import auditar_sin_sesion
from scripts.demo import poblar
from scripts.demo_pruebas import clave_nueva

DOMINIO_CORREO = os.environ.get("DEMO_DOMINIO_CORREO", "masoft.es")
BUZON_PRUEBA = re.compile(r"^prueba\d+@")

# Clave lógica de demo.py → (nº de buzón pruebaN, qué es). prueba0 es el buzón de la empresa (no se toca).
PERSONAS = {
    "admin": (1, "Administrador (Luis Grillo)"),
    "coordinador": (2, "Coordinadora (Laura Martín)"),
    "supervisor": (3, "Supervisor (Carlos Pérez)"),
    "tecnico1": (4, "Técnica (Ana Rodríguez)"),
    "tecnico2": (5, "Técnico (Javier Díaz)"),
    "administracion": (6, "Administración, solo pedidos (Rosa Delgado)"),
    "ext_responsable": (7, "Responsable de subcontrata TecnoCanarias (Marta Ruiz)"),
    "ext_tecnico": (8, "Técnico de subcontrata (Sergio Gil)"),
    "autonomo": (9, "Autónomo subcontratado (Pedro Alonso)"),
    "contacto0": (10, "Cliente con portal, directiva de Ferretería La Laguna (María López)"),
    "contacto1": (11, "Cliente con portal, autorizado de Clínica Dental Atlántico (José García)"),
    "it1": (12, "IT interino de Hotel Puerto Azul (Carlos Mendoza)"),
    "it2": (13, "IT interina de Asesoría Teide (Nuria Herrera)"),
    "contacto2": (14, "Cliente con portal, autorizada de Asesoría Teide (Carmen Sánchez)"),
    "contacto3": (15, "Cliente con portal, usuario de Hotel Puerto Azul (Antonio Romero)"),
    "contacto4": (16, "Cliente con portal, usuaria de Ferretería La Laguna (Lucía Navarro)"),
    "contacto5": (17, "Contacto sin portal de Clínica Dental Atlántico (Francisco Torres): recibe por correo"),
    "contacto6": (18, "Contacto sin portal de Asesoría Teide (Elena Ramos): recibe por correo"),
    "contacto7": (19, "Contacto sin portal de Hotel Puerto Azul (David Castro): recibe por correo"),
}
# En una empresa de IT interno (Tenant.tipo «it_interno») la misma demo es el IT de una cadena hotelera: los clientes son
# departamentos de tres sedes y los contactos, empleados; prueba12 y prueba13 son empleados (no hay «IT interino»).
PERSONAS_IT = {
    # 0.23.0: técnicos con sede (solo ven lo suyo); coordinadora y supervisor, todas.
    "tecnico1": "Técnica de Hotel Puerto Azul: solo ve esa sede (Ana Rodríguez)",
    "tecnico2": "Técnico de Hotel Teide Garden y Oficinas centrales: solo ve esas sedes (Javier Díaz)",
    "contacto0": "Empleada con portal, Dirección (María López)",
    "contacto1": "Empleado con portal, responsable de Administración (José García)",
    "it1": "Empleado con portal, Mantenimiento · Hotel Teide Garden (Carlos Mendoza)",
    "it2": "Empleada con portal, Comercial (Nuria Herrera)",
    "contacto2": "Empleada con portal, responsable de Dirección (Carmen Sánchez)",
    "contacto3": "Empleado con portal, Recepción · Hotel Teide Garden (Antonio Romero)",
    "contacto4": "Empleada con portal, Cocina · Hotel Puerto Azul (Lucía Navarro)",
    "contacto5": "Empleado sin portal de Administración (Francisco Torres): recibe por correo",
    "contacto6": "Empleada sin portal de Dirección (Elena Ramos): recibe por correo",
    "contacto7": "Empleado sin portal, Recepción · Hotel Teide Garden (David Castro): recibe por correo",
}
# Empresa cliente de la demo → (departamento, sede) en IT interno.
DEPARTAMENTOS_IT = {"Ferretería La Laguna S.L.": ("Recepción · Hotel Puerto Azul", "Hotel Puerto Azul"),
                    "Clínica Dental Atlántico": ("Administración", "Oficinas centrales"),
                    "Asesoría Teide": ("Dirección", "Oficinas centrales"),
                    "Hotel Puerto Azul": ("Recepción · Hotel Teide Garden", "Hotel Teide Garden")}
SEDES_IT = {"Hotel Puerto Azul": "Avenida Marítima 12, Santa Cruz de Tenerife", "Hotel Teide Garden": "Calle Aguilar 7, Puerto de la Cruz",
            "Oficinas centrales": "Calle Castillo 40, Santa Cruz de Tenerife"}

CLIENTES_PORTAL = 5  # contacto0 a contacto4
# Frase de la bóveda de la demo de IT interno (0.24.0): se genera al cargar y solo se enseña en la salida.
FRASE_BOVEDA: list[str] = []
IT_INTERINOS = {"it1": ("Carlos Mendoza", "Hotel Puerto Azul"), "it2": ("Nuria Herrera", "Asesoría Teide")}

# Se conservan enteras (configuración de la empresa y numeración).
CONSERVAR = {"dominios", "buzones", "config_sso", "correos_procesados", "contadores_ticket", "contadores_asistencia",
             "contadores_pedido"}
# Se conservan solo las filas de los administradores que se quedan (su doble factor, accesos y móvil).
DE_PERSONA = {"codigos_recuperacion", "tokens_acceso", "tokens_dispositivo"}


# ---- 1. Borrado ---------------------------------------------------------------------------------------------------

def borrar(tenant_id, conservar_ids: list, conservar_usuarios: bool = False) -> dict[str, int]:
    """Borra los datos de la empresa con el rol propietario, en orden inverso de dependencias. Devuelve filas por tabla.
    Con «conservar_usuarios» no se toca ninguna cuenta (ni su doble factor, códigos de recuperación o móviles vinculados):
    al quitar los contactos, subcontratas y empresas, sus vínculos quedan vacíos y la carga los vuelve a poner."""
    url = ajustes().database_url_migraciones
    if not url:
        sys.exit("Falta DATABASE_URL_MIGRACIONES: ejecútalo en el servicio «migrar» (despliegue/reiniciar_demo.sh)")
    motor = create_engine(url, future=True)
    tablas = [tb for tb in reversed(Base.metadata.sorted_tables) if "tenant_id" in tb.c and tb.name not in CONSERVAR
              and not (conservar_usuarios and (tb.name == "usuarios" or tb.name in DE_PERSONA))]
    borradas: dict[str, int] = {}
    try:
        with motor.begin() as con:
            # FORCE ROW LEVEL SECURITY también se aplica al propietario: sin la empresa fijada no vería ninguna fila.
            con.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
            con.execute(update(Base.metadata.tables["buzones"]).where(Base.metadata.tables["buzones"].c.tenant_id == tenant_id)
                        .values(grupo_id=None))
            for tb in tablas:
                cond = tb.c.tenant_id == tenant_id
                if tb.name == "usuarios":
                    cond = cond & tb.c.id.not_in(conservar_ids)
                elif tb.name in DE_PERSONA and "usuario_id" in tb.c:
                    cond = cond & tb.c.usuario_id.not_in(conservar_ids)
                n = con.execute(tb.delete().where(cond)).rowcount
                if n:
                    borradas[tb.name] = n
    finally:
        motor.dispose()
    return borradas


def borrar_archivos(tenant_id, conservar: list[str]) -> int:
    """Archivos de la empresa (adjuntos, firmas, documentos, informes, fotos): se queda el logotipo y las fotos de los
    administradores que se conservan."""
    base = Path(ajustes().almacen_ruta) / str(tenant_id)
    if not base.is_dir():
        return 0
    guardar = {(Path(ajustes().almacen_ruta) / r).resolve() for r in conservar if r}
    n = 0
    for hijo in base.iterdir():
        if hijo.name == "marca":
            continue
        if hijo.is_dir():
            for f in [p for p in hijo.rglob("*") if p.is_file()]:
                if f.resolve() not in guardar:
                    f.unlink(missing_ok=True)
                    n += 1
            if not any(hijo.rglob("*")):
                shutil.rmtree(hijo, ignore_errors=True)
        elif hijo.resolve() not in guardar:
            hijo.unlink(missing_ok=True)
            n += 1
    return n


# ---- 2. Carga -----------------------------------------------------------------------------------------------------

def cuenta(db, t: Tenant, nombre: str, email: str, rol: str, hash_de, **kw) -> Usuario:
    """La cuenta de la demo: si ya existe (se conservan las cuentas), sigue con su contraseña y doble factor y se ajustan
    nombre, rol y vínculos; si no, se crea con una contraseña nueva."""
    u = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.email == email)).scalar_one_or_none()
    if u is None:
        u = Usuario(tenant_id=t.id, email=email, password_hash=hash_de(email))
        db.add(u)
    u.nombre, u.rol, u.activo = nombre, rol, True
    for clave, valor in kw.items():
        setattr(u, clave, valor)
    db.flush()
    return u


def cargar(db, t: Tenant, correos: dict[str, str], hash_de, actividad: bool = True) -> None:
    ahora = datetime.now(timezone.utc)
    hoy = date.today()
    fijar_tenant(db, t.id)
    luis = cuenta(db, t, "Luis Grillo", correos["admin"], "admin", hash_de)
    poblar(db, t, correos.get, hash_de, nueva_semilla_totp(), admin=luis, clientes_portal=CLIENTES_PORTAL, doble_factor_listo=False)
    db.flush()

    def u(clave: str) -> Usuario:
        return db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.email == correos[clave])).scalar_one()

    def tk(asunto: str) -> Ticket:
        return db.execute(select(Ticket).where(Ticket.tenant_id == t.id, Ticket.asunto == asunto)).scalars().first()

    def empresa(nombre: str) -> Empresa:
        return db.execute(select(Empresa).where(Empresa.tenant_id == t.id, Empresa.nombre == nombre)).scalar_one()

    def contacto(nombre: str) -> Contacto:
        return db.execute(select(Contacto).where(Contacto.tenant_id == t.id, Contacto.nombre == nombre)).scalar_one()

    coord, sup, ana, javier, rosa = u("coordinador"), u("supervisor"), u("tecnico1"), u("tecnico2"), u("administracion")
    ferreteria, clinica, asesoria, hotel = (empresa("Ferretería La Laguna S.L."), empresa("Clínica Dental Atlántico"),
                                            empresa("Asesoría Teide"), empresa("Hotel Puerto Azul"))
    maria, jose, carmen, antonio, lucia = (contacto("María López"), contacto("José García"), contacto("Carmen Sánchez"),
                                           contacto("Antonio Romero"), contacto("Lucía Navarro"))
    david = contacto("David Castro")
    for c in (maria, jose, carmen, antonio):
        c.recibe_informes = True
    impresora, movil, alta, lentitud = (tk("No imprime la impresora de recepción"), tk("Correo no sincroniza en el móvil"),
                                        tk("Alta de usuario nuevo"), tk("Lentitud en el servidor de archivos"))
    wifi, certificado, copia, pantalla = (tk("Wifi de clientes caída"), tk("Certificado digital caducado"),
                                          tk("Copia de seguridad fallida"), tk("Pantalla azul en el portátil"))
    facturacion, tpv, clave_wifi, telefono = (tk("Instalar programa de facturación"), tk("No funciona el TPV"),
                                              tk("Cambiar contraseña de la wifi"), tk("Teléfono IP sin línea"))

    # Ajustes que enseñan pantallas nuevas, solo si la empresa no los ha decidido ya (su configuración se respeta).
    a = dict(t.ajustes or {})
    for clave, valor in {"encuesta_satisfaccion": True, "documentacion_activa": True}.items():
        a.setdefault(clave, valor)
    t.ajustes = a

    # Tipos de ticket (además de incidencia).
    for x, tipo in ((alta, "peticion"), (facturacion, "peticion"), (clave_wifi, "consulta"), (copia, "notificacion")):
        x.tipo = tipo

    if t.tipo == "it_interno":
        # IT interno: no hay IT del cliente; prueba12 y prueba13 son empleados con portal (sus departamentos se crean al final).
        for clave, (nombre, _) in IT_INTERINOS.items():
            c = Contacto(tenant_id=t.id, nombre=nombre, email=correos[clave], nivel="usuario", empresa_id=hotel.id if clave == "it1" else asesoria.id)
            db.add(c)
            db.flush()
            cuenta(db, t, nombre, correos[clave], "cliente", hash_de, contacto_id=c.id, empresa_id=None)
            if clave == "it1":
                svc.responder(db, t, pantalla, "Puedo dejaros el portátil viejo en recepción esta tarde si os viene bien.", contacto=c,
                              origen="portal", avisar=False)
    else:
        # IT interinos: uno por empresa cliente, cada uno con su nota morada.
        its = {}
        for clave, (nombre, emp) in IT_INTERINOS.items():
            its[clave] = cuenta(db, t, nombre, correos[clave], "it_interino", hash_de, empresa_id=empresa(emp).id, contacto_id=None)
        for quien, ticket, texto in ((its["it1"], pantalla, "El portátil de dirección ya tiene copia completa en OneDrive: se puede formatear sin problema."),
                                     (its["it2"], alta, "La cuenta del ERP la damos de alta nosotros; desde soporte solo falta el correo y el portátil.")):
            db.add(Mensaje(tenant_id=t.id, ticket_id=ticket.id, autor_usuario_id=quien.id, autor_nombre=quien.nombre, tipo="it",
                           cuerpo=texto, origen="web", creado=ahora - timedelta(hours=3)))

    # Fusionar: dos avisos repetidos de la impresora de la ferretería en el principal.
    duplicados = []
    for c, asunto, cuerpo, origen in ((lucia, "La impresora de recepción sigue sin imprimir", "Seguimos sin poder imprimir en recepción.", "correo"),
                                      (maria, "Impresora de recepción: error de cola otra vez", "Otra vez el error de la cola en la HP de recepción.", "portal")):
        d = svc.crear_ticket(db, t, asunto=asunto, cuerpo=cuerpo, origen=origen, contacto=c, avisar_cliente=False,
                             impacto="me_limita" if origen == "portal" else None)
        duplicados.append(d)
    db.flush()
    svc.fusionar(db, t, impresora, duplicados, coord, nota="Mismo problema de la HP de recepción: se sigue en este ticket.")
    # Azul: el cliente ha respondido (María es directiva: sus mensajes en violeta).
    svc.responder(db, t, impresora, "Ya imprime, pero las hojas salen con rayas grises.", contacto=maria, origen="portal", avisar=False)
    # Rojo: el cliente reabre un ticket resuelto.
    svc.responder(db, t, clave_wifi, "La clave nueva funciona en la oficina, pero en la sala de reuniones no conecta.",
                  contacto=carmen, origen="correo", avisar=False)
    # Nota interna de coordinación en un ticket de otra persona (en rojo).
    svc.responder(db, t, wifi, "Ana, si hoy no queda resuelto, que vaya TecnoCanarias mañana a primera hora.", usuario=coord,
                  interno=True, avisar=False)

    # Escalados: apoyo (abierto), soporte externo (atendido), administración y una situación de conflicto.
    marcas.escalar(db, t, wifi, ana, "apoyo", "Necesito a alguien de redes para revisar la controladora UniFi")
    e = marcas.escalar(db, t, lentitud, sup, "externo", "El proveedor de la cabina de discos tiene que revisar la controladora")
    db.flush()
    marcas.atender(db, t, lentitud, e, coord, "Abierto el caso con el proveedor; nos contestan en 48 h.")
    marcas.escalar(db, t, certificado, javier, "administracion", "Hay que pedir la renovación del certificado de la clínica")
    queja = svc.crear_ticket(db, t, asunto="Nadie vino a la cita de ayer", origen="portal", contacto=jose, asignado=javier,
                             cuerpo="Ayer esperamos toda la mañana al técnico y no vino nadie. Es la segunda vez.", avisar_cliente=False,
                             impacto="me_limita")
    db.flush()
    svc.responder(db, t, queja, "Disculpe las molestias. Según nuestra agenda, la cita se anuló por teléfono el lunes. Lo revisamos.",
                  usuario=javier, avisar=False)
    svc.responder(db, t, queja, "Nadie de aquí anuló nada. Quiero hablar con el responsable.", contacto=jose, origen="portal", avisar=False)
    marcas.escalar(db, t, queja, javier, "conflicto", ("El empleado" if t.tipo == "it_interno" else "El cliente")
                   + " dice que nadie anuló la cita y pide hablar con dirección")

    # Destacados (personales, con nota) y seguimiento (coordinación y administración).
    marcas.marcar(db, ana, impresora, "destacado", "Llevar tóner de repuesto en la próxima visita")
    marcas.marcar(db, ana, facturacion, "destacado", "Esperar a que nos manden la licencia")
    marcas.marcar(db, javier, movil, "destacado", "Revisar si es por la autenticación moderna")
    marcas.marcar(db, coord, lentitud, "seguimiento")
    marcas.marcar(db, coord, queja, "seguimiento")
    marcas.marcar(db, luis, pantalla, "seguimiento")
    db.flush()
    # Novedad para quien sigue el ticket.
    svc.responder(db, t, lentitud, "El proveedor confirma un disco degradado; lo cambian el jueves.", usuario=sup, avisar=False)

    # Cronómetros: Javier con uno en marcha, Ana con uno en pausa; el supervisor cede un ticket y conserva su tiempo.
    db.add(Cronometro(tenant_id=t.id, usuario_id=javier.id, ticket_id=movil.id, inicio=ahora - timedelta(minutes=25), estado="en_marcha"))
    db.add(Cronometro(tenant_id=t.id, usuario_id=ana.id, ticket_id=impresora.id, inicio=ahora, estado="pausado", acumulado_seg=30 * 60))
    db.add(Cronometro(tenant_id=t.id, usuario_id=sup.id, ticket_id=telefono.id, inicio=ahora - timedelta(minutes=40), estado="en_marcha"))
    db.flush()
    svc.asignar(db, t, telefono, javier, actor=coord, avisar=False)

    # Resolver con resumen del trabajo; valoraciones con comentario de los resueltos con encuesta.
    svc.asignar(db, t, copia, ana, actor=coord, avisar=False)
    ini = ahora - timedelta(hours=2)
    db.add(RegistroTiempo(tenant_id=t.id, ticket_id=copia.id, usuario_id=ana.id, inicio=ini, fin=ini + timedelta(minutes=50), minutos=50,
                          estado="confirmado", nota="Revisión del NAS y nueva tarea de copia"))
    db.flush()
    svc.resolver(db, t, copia, ana, "resumen", "Se ha cambiado el disco de destino de la copia nocturna y se ha comprobado una copia "
                 "completa. A partir de hoy recibirán el aviso diario de copia correcta.")
    for x, nota, comentario, quien in ((tpv, 5, "Muy rápidos, el TPV volvió a funcionar enseguida.", javier),
                                       (clave_wifi, 3, "Bien, aunque tardaron un poco en contestar.", ana)):
        if x.asignado_id is None:  # quien lo resolvió es quien lo tenía asignado
            x.asignado_id = quien.id
        x.satisfaccion, x.satisfaccion_comentario = nota, comentario
        x.cierre = {"modo": "encuesta", "por": quien.nombre, "por_id": str(quien.id), "en": ahora.isoformat(), "minutos": 0,
                    "texto": "", "ia": False, "desde": "web"}

    # Kilómetros: partes firmados de asistencias presenciales.
    parte = db.execute(select(Asistencia).where(Asistencia.tenant_id == t.id, Asistencia.ticket_id == pantalla.id,
                                                Asistencia.estado == "terminada")).scalars().first()
    if parte is not None:
        parte.km = 38
        parte.huella = asvc.huella_parte(parte, pantalla, "")
    a = asvc.crear(db, t, certificado, coord, externa=None, ejecutor=javier, modalidad="presencial", fecha=ahora - timedelta(days=1, hours=2),
                   duracion=45, direccion=clinica.direccion, persona=jose.nombre, telefono=jose.telefono,
                   instrucciones="Instalar el certificado renovado en el equipo de recepción.")
    a.estado, a.llegada_en, a.salida_en, a.minutos, a.km = "terminada", ahora - timedelta(days=1, hours=2), ahora - timedelta(days=1, hours=1), 60, 24
    a.trabajo_realizado, a.materiales = "Instalado el certificado y comprobado el acceso a la sede electrónica.", "Ninguno"
    a.firmante_nombre, a.firmado_en = jose.nombre, ahora - timedelta(days=1, hours=1)
    a.huella = asvc.huella_parte(a, certificado, "")
    asvc.sincronizar_cita(db, a, certificado)
    # El autónomo con una asistencia propuesta (la acepta o rechaza él).
    pedro_ext = db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == t.id, EmpresaExterna.tipo == "autonomo")).scalar_one()
    b = asvc.crear(db, t, alta, coord, externa=pedro_ext, ejecutor=None, modalidad="presencial", fecha=ahora + timedelta(days=3, hours=1),
                   duracion=120, direccion=asesoria.direccion, persona=carmen.nombre, telefono=carmen.telefono,
                   instrucciones="Preparar el puesto de la nueva asesora (portátil, monitor e impresoras).")
    asvc.sincronizar_cita(db, b, alta)

    # Proyecto con técnicos asignados, notas del equipo y tickets.
    p = Proyecto(tenant_id=t.id, numero=psvc.siguiente_numero(db, t.id), nombre="Renovación de equipos de recepción",
                 empresa_id=hotel.id, descripcion="Cambio de los equipos de recepción y del portátil de dirección.", responsable_id=coord.id,
                 estado="en_curso", minutos_presupuestados=30 * 60, fecha_inicio=hoy - timedelta(days=10), fecha_fin=hoy + timedelta(days=20),
                 referencia="P-2026-0130", creado_por_id=coord.id,
                 notas_equipo="La llave de la sala de servidores la tiene recepción. Contacto en el hotel: David Castro.")
    db.add(p)
    db.flush()
    for x in (ana, javier):
        db.add(ProyectoTecnico(tenant_id=t.id, proyecto_id=p.id, usuario_id=x.id))
    nuevo = svc.crear_ticket(db, t, asunto="Preparar los sobremesas nuevos de recepción", origen="telefono", contacto=david,
                             cuerpo="Llegan tres equipos nuevos para recepción: hay que prepararlos y cambiarlos.", creado_por=coord,
                             asignado=ana, avisar_cliente=False)
    nuevo.tipo = "peticion"
    for x in (pantalla, nuevo):
        x.proyecto_id = p.id

    # Configuraciones: la del portátil nuevo queda a cargo de Ana; Javier tiene otra asignada por coordinación.
    for conf in db.execute(select(ConfiguracionEquipo).where(ConfiguracionEquipo.tenant_id == t.id)).scalars():
        conf.tecnico_id = conf.tecnico_id or ana.id
    equipo = db.execute(select(Equipo).where(Equipo.tenant_id == t.id, Equipo.etiqueta == "AT-12")).scalar_one()
    plantilla = db.execute(select(PlantillaConfig).where(PlantillaConfig.tenant_id == t.id, PlantillaConfig.nombre == "Portátil de oficina")).scalar_one()
    it.iniciar_config(db, equipo, plantilla, coord, tecnico=javier)

    # Agenda de la semana y del mes (IT interno, parado; en multiempresa la hace demo_guiones con su ticket y sus notas).
    for quien, titulo, dias, hora, lugar in () if t.tipo != "it_interno" else ((ana, "Visita preventiva Ferretería La Laguna", 1, 9, ferreteria.nombre),
                                             (javier, "Revisión de la red de la clínica", 2, 10, clinica.nombre),
                                             (ana, "Entrega de los sobremesas de recepción", 6, 9, hotel.nombre),
                                             (javier, "Formación de Microsoft 365 en la asesoría", 9, 12, asesoria.nombre),
                                             (sup, "Reunión de seguimiento del proyecto del hotel", 14, 11, hotel.nombre)):
        inicio = datetime.combine(hoy + timedelta(days=dias), datetime.min.time(), timezone.utc) + timedelta(hours=hora - 1)
        db.add(Cita(tenant_id=t.id, usuario_id=quien.id, titulo=titulo, inicio=inicio, fin=inicio + timedelta(hours=1), lugar=lugar,
                    creado_por_id=coord.id))

    # Base de conocimiento: cada artículo con sus DOS soluciones (la base inicial ya trae la interna completa y, en los que
    # el usuario puede resolver él solo, la «a mostrar»). Para ver todos los casos en el portal:
    # - un artículo con las dos y la interna abierta también a autorizados y directivos (José, Carmen y María la ven entera);
    # - dos solo internos abiertos a directivos (María ve «Solución detallada»; Lucía o Antonio ni los ven);
    # - uno al que se le añade una solución a mostrar escrita a mano.
    articulos = db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.tenant_id == t.id, ArticuloConocimiento.estado == "publicado")
                           .order_by(ArticuloConocimiento.titulo)).scalars().all()
    con_las_dos = [x for x in articulos if x.solucion and x.solucion_mostrar]
    solo_internos = [x for x in articulos if not x.solucion_mostrar]
    if con_las_dos:
        con_las_dos[0].niveles_ver = ",autorizado,directivo,"
    for x in solo_internos[:2]:
        x.niveles_ver = ",directivo,"
    if len(solo_internos) > 2:
        x = solo_internos[2]
        x.solucion_mostrar = chr(10).join(("1. Anota el mensaje de error exacto o haz una captura de pantalla.",
                                           "2. Reinicia el equipo y vuelve a probar.",
                                           "3. Si sigue igual, abre una solicitud con la captura: nos encargamos nosotros."))
        x.publico = True
    db.flush()

    # Informes: uno pendiente de aprobar y otro aprobado y enviado (nunca salen sin aprobación).
    try:
        mensual = infsvc.crear(db, t, "mensual", coord, ferreteria, desde=hoy.replace(day=1), hasta=hoy)
        infsvc.solicitar(db, t, mensual, coord)
        de_ticket = infsvc.crear(db, t, "ticket", coord, clinica, ticket=tpv)
        infsvc.solicitar(db, t, de_ticket, coord)
        infsvc.aprobar(db, t, de_ticket, luis)
        infsvc.crear(db, t, "proyecto", coord, hotel, proyecto=p)
    except infsvc.InformeNoValido as ex:
        print(f"AVISO: informes sin cargar ({ex})")

    # Documentación al personal: uno con aceptación (Ana ya lo aceptó) y uno informativo de administración.
    todos = {x.id for x in docsvc.posibles_destinatarios(db, t)}
    d1 = docsvc.enviar(db, t, luis, tipo="aviso", titulo="Protocolo de atención telefónica", pide_aceptacion=True,
                       texto="Desde el lunes, toda llamada de un cliente se registra como ticket antes de colgar.",
                       destinatarios_ids={x.id for x in (coord, sup, ana, javier)}, archivo=None)
    docsvc.enviar(db, t, rosa, tipo="vacaciones", titulo="Vacaciones de 2027: plazo para pedirlas", pide_aceptacion=False,
                  texto="Podéis pedir las vacaciones de 2027 hasta el 30 de noviembre.", destinatarios_ids=todos, archivo=None)
    db.flush()
    dd = docsvc.destinatario(db, d1, ana.id)
    docsvc.marcar_leido(dd, None)
    docsvc.responder(d1, dd, "acepto", "", None)
    db.flush()
    if t.tipo == "it_interno":
        convertir_a_it(db, t, coord, hoy)
    if actividad:
        # Diez días de actividad con fecha y hora (petición del usuario, 19/10/2026). Multiempresa: guiones coherentes entre
        # los personajes (scripts/demo_guiones.py, 0.27.0); IT interno, parado, sigue con scripts/demo_actividad.py.
        if t.tipo == "it_interno":
            from scripts import demo_actividad
            demo_actividad.generar(db, t)
        else:
            from scripts import demo_guiones
            demo_guiones.generar(db, t)


def convertir_a_it(db, t: Tenant, coord: Usuario, hoy: date) -> None:
    """IT interno: las empresas cliente de la demo pasan a ser departamentos de una cadena hotelera con tres sedes
    (activadas en Ajustes); sin NIF, dominios ni bolsas. Añade Cocina y Mantenimiento y un informe mensual de sede."""
    from app.modelos import Sede
    t.ajustes = {**(t.ajustes or {}), "sedes_activas": True}
    sedes = {}
    for nombre, direccion in SEDES_IT.items():
        sedes[nombre] = Sede(tenant_id=t.id, nombre=nombre, direccion=direccion)
        db.add(sedes[nombre])
    db.flush()
    for e in db.execute(select(Empresa).where(Empresa.tenant_id == t.id)).scalars().all():
        dep, sede = DEPARTAMENTOS_IT.get(e.nombre, (e.nombre, None))
        e.nombre, e.sede_id = dep, sedes[sede].id if sede else None
        e.nif, e.dominios_correo, e.bolsa_minutos, e.minimo_facturable, e.redondeo_minutos = "", "", 0, 0, 0
    nuevos = {}
    for nombre, sede in (("Cocina · Hotel Puerto Azul", "Hotel Puerto Azul"), ("Mantenimiento · Hotel Teide Garden", "Hotel Teide Garden"),
                         ("Comercial", "Oficinas centrales")):
        nuevos[nombre] = Empresa(tenant_id=t.id, nombre=nombre, sede_id=sedes[sede].id, activo=True)
        db.add(nuevos[nombre])
    db.flush()
    for nombre_persona, dep in (("Lucía Navarro", "Cocina · Hotel Puerto Azul"), ("Carlos Mendoza", "Mantenimiento · Hotel Teide Garden"),
                                ("Nuria Herrera", "Comercial")):
        c = db.execute(select(Contacto).where(Contacto.tenant_id == t.id, Contacto.nombre == nombre_persona)).scalars().first()
        if c is not None:
            c.empresa_id = nuevos[dep].id
            # Sus equipos van con ella a su departamento (y a su sede).
            for eq in db.execute(select(Equipo).where(Equipo.tenant_id == t.id, Equipo.contacto_id == c.id)).scalars():
                eq.empresa_id, eq.sede_id = nuevos[dep].id, nuevos[dep].sede_id
    db.flush()
    # 0.23.0: lo que se creó antes de convertir (con los departamentos aún sin sede) toma la sede de su departamento,
    # y los técnicos se reparten por sedes para que se vea el aislamiento (la coordinadora y el supervisor, todas).
    from sqlalchemy import update
    from app.modelos import UsuarioSede
    for dep in db.execute(select(Empresa).where(Empresa.tenant_id == t.id, Empresa.sede_id.is_not(None))).scalars().all():
        db.execute(update(Ticket).where(Ticket.tenant_id == t.id, Ticket.empresa_id == dep.id).values(sede_id=dep.sede_id))
        db.execute(update(Equipo).where(Equipo.tenant_id == t.id, Equipo.empresa_id == dep.id, Equipo.sede_id.is_(None)).values(sede_id=dep.sede_id))
    for correo_local, nombres_sede in (("tecnico1", ("Hotel Puerto Azul",)), ("tecnico2", ("Hotel Teide Garden", "Oficinas centrales"))):
        u = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "tecnico",
                                            Usuario.nombre == {"tecnico1": "Ana Rodríguez", "tecnico2": "Javier Díaz"}[correo_local])).scalars().first()
        if u is not None:
            for nombre in nombres_sede:
                db.add(UsuarioSede(tenant_id=t.id, usuario_id=u.id, sede_id=sedes[nombre].id))
    # Textos de la demo que hablaban de clientes.
    from app.modelos import Documento
    for tk in db.execute(select(Ticket).where(Ticket.tenant_id == t.id, Ticket.asunto == "Wifi de clientes caída")).scalars():
        tk.asunto = "Wifi de huéspedes caída"
        for m in db.execute(select(Mensaje).where(Mensaje.ticket_id == tk.id)).scalars():
            m.cuerpo = m.cuerpo.replace("Los clientes de la tienda no pueden", "Los huéspedes no pueden")
    for doc in db.execute(select(Documento).where(Documento.tenant_id == t.id)).scalars():
        doc.texto = doc.texto.replace("toda llamada de un cliente", "toda llamada de un empleado")
    # 0.24.0: cuentas de los empleados y bóveda con algunas contraseñas (cifradas como en el navegador).
    from scripts import demo_cuentas
    admin = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "admin").order_by(Usuario.creado)).scalars().first()
    FRASE_BOVEDA[:] = [demo_cuentas.cargar(db, t, admin or coord)]
    try:
        informe = infsvc.crear(db, t, "mensual", coord, None, desde=hoy.replace(day=1), hasta=hoy, sede=sedes["Hotel Puerto Azul"])
        informe.nota = "Resumen interno del mes en curso para la dirección del hotel."
    except infsvc.InformeNoValido as ex:
        print(f"AVISO: informe de sede sin cargar ({ex})")
    db.flush()


def main() -> None:
    """Uso antiguo (sigue valiendo): borra también las cuentas de prueba. El de ahora es scripts/cargar_demo.py."""
    if len(sys.argv) < 2:
        sys.exit("Uso: python -m scripts.reiniciar_demo DOMINIO   (p. ej. soporte.masoft.es)")
    host = sys.argv[1].strip().lower()
    with nueva_sesion() as db:
        dominio = por_host(db, host)
        if dominio is None:
            sys.exit(f"No hay ninguna empresa con el dominio {host}")
        tid = dominio.tenant_id
    ejecutar(tid, host, conservar_usuarios=False)


def ejecutar(tid, host: str, conservar_usuarios: bool, confirmar: bool = True) -> None:
    """Borra los datos de la empresa (con o sin sus cuentas), la vuelve a llenar y muestra los accesos. «confirmar»: pide
    escribir el nombre de la empresa (una recién creada no tiene nada que borrar)."""
    with nueva_sesion() as db:
        fijar_tenant(db, tid)
        t = db.get(Tenant, tid)
        nombre = t.nombre
        todas = db.execute(select(Usuario).where(Usuario.tenant_id == tid)).scalars().all()
        quedan = todas if conservar_usuarios else [x for x in todas if x.rol == "admin" and not BUZON_PRUEBA.match(x.email or "")]
        conservar_ids = [x.id for x in quedan]
        conservados = {x.email for x in quedan}
        admins_fuera = [x.email for x in todas if x.rol == "admin" and not BUZON_PRUEBA.match(x.email or "")]
        fotos = [r for x in quedan for r in (x.foto_ruta, x.foto_pendiente_ruta)]
        n_tickets = db.execute(select(Ticket.id).where(Ticket.tenant_id == tid)).all()
    print(f"\nEmpresa: {nombre} ({host})")
    if conservar_usuarios:
        print(f"Se BORRAN sus datos ({len(n_tickets)} tickets, clientes, inventario, conocimiento, jornada, auditoría…) "
              f"pero se CONSERVAN las {len(quedan)} cuentas de acceso con sus contraseñas y su doble factor.")
    else:
        print(f"Se BORRAN todos sus datos ({len(n_tickets)} tickets, personas, clientes, inventario, conocimiento, jornada, auditoría…).")
    print("Se conservan: ajustes, datos legales, logotipo, numeración, dominios, buzones, Microsoft (Entra)"
          + ("" if conservar_usuarios else " y " + (", ".join(admins_fuera) or "ningún administrador (no hay ninguno fuera de los buzones de prueba)")))
    if confirmar:
        try:
            escrito = input(f"Escribe el nombre de la empresa («{nombre}») para seguir: ").strip()
        except (EOFError, KeyboardInterrupt):
            sys.exit("\nCancelado")
        if escrito != nombre:
            sys.exit("No coincide: cancelado, no se ha borrado nada")

    borradas = borrar(tid, conservar_ids, conservar_usuarios)
    print(f"Borrado: {sum(borradas.values())} filas en {len(borradas)} tablas; {borrar_archivos(tid, fotos)} archivos.")
    print("Cargando la demostración con diez días de actividad (tarda un poco)…")

    correos = {clave: f"prueba{n}@{DOMINIO_CORREO}" for clave, (n, _) in PERSONAS.items()}
    correos["avisos_subcontrata"] = correos["ext_responsable"]
    claves: dict[str, str] = {}

    def hash_de(email: str) -> str:
        claves[email] = clave_nueva()
        return hash_contrasena(claves[email])

    with nueva_sesion(tid) as db:
        fijar_tenant(db, tid)
        t = db.get(Tenant, tid)
        t.zona_horaria = t.zona_horaria or "Atlantic/Canary"
        if not (t.datos_legales or {}).get("nif"):
            t.datos_legales = {"razon_social": f"{t.nombre} (entorno de pruebas)", "nif": "B00000000", "domicilio": "Santa Cruz de Tenerife",
                               "email": f"prueba0@{DOMINIO_CORREO}"}
        cargar(db, t, correos, hash_de)
        sistemas = db.execute(select(Grupo).where(Grupo.tenant_id == tid, Grupo.nombre == "Sistemas")).scalar_one()
        db.execute(update(Buzon).where(Buzon.tenant_id == tid, Buzon.grupo_id.is_(None)).values(grupo_id=sistemas.id))
        # Lo generado al cargar no se envía: solo saldrán los correos de lo que se haga desde ahora.
        db.execute(update(CorreoSaliente).where(CorreoSaliente.tenant_id == tid, CorreoSaliente.enviado_en.is_(None))
                   .values(enviado_en=datetime.now(timezone.utc), ultimo_error="No enviado: carga de la demostración"))
        from app.modelos import Notificacion
        db.execute(update(Notificacion).where(Notificacion.tenant_id == tid, Notificacion.enviada.is_(False)).values(enviada=True))
        # La campana de cada persona con unos pocos avisos sin leer (los más recientes), no decenas.
        for (uid,) in db.execute(select(Notificacion.usuario_id).where(Notificacion.tenant_id == tid).distinct()).all():
            recientes = db.execute(select(Notificacion.id).where(Notificacion.tenant_id == tid, Notificacion.usuario_id == uid)
                                   .order_by(Notificacion.creado.desc()).limit(5)).scalars().all()
            db.execute(update(Notificacion).where(Notificacion.tenant_id == tid, Notificacion.usuario_id == uid,
                                                  Notificacion.id.not_in(recientes)).values(leida=True))
        auditar_sin_sesion(db, tid, "demo_reiniciada_por_consola", None, None, filas_borradas=sum(borradas.values()),
                           cuentas_conservadas=conservar_usuarios)
        buzones = sorted({b.direccion for b in db.execute(select(Buzon).where(Buzon.tenant_id == tid)).scalars()})
        es_it = t.tipo == "it_interno"
        db.commit()

    lineas = [f"Entorno de pruebas {'RECARGADO' if conservar_usuarios else 'REINICIADO'} en https://{host} ({nombre}"
              f"{', IT interno' if es_it else ', multiempresa'}) el {datetime.now():%d/%m/%Y %H:%M}", "",
              "Doble factor: " + ("cada cuenta conservada sigue como estaba." if conservar_usuarios else
                                  "nadie lo tiene activado (se activa en Administración › Doble factor)."),
              f"Buzón de la empresa (sin cambios): {', '.join(buzones) or f'ninguno: créalo en Administración › Correo y Microsoft 365 (prueba0@{DOMINIO_CORREO})'}",
              "", f"ACCESOS (entrar en https://{host}/login):"]
    for clave, (n, que) in PERSONAS.items():
        e = correos[clave]
        clave_txt = claves.get(e) or ("(sin cambios)" if e in conservados else "(sin acceso)")
        lineas.append(f"  {e:<20} {clave_txt:<18} {PERSONAS_IT.get(clave, que) if es_it else que}")
    otros = sorted(conservados - set(correos.values()))
    lineas += ["", ("Otras cuentas conservadas (con su contraseña de siempre): " if conservar_usuarios else
                    "Administradores conservados (con su contraseña de siempre): ") + (", ".join(otros) or "ninguna")]
    ultimo = max(n for n, _ in PERSONAS.values())
    if DOMINIO_CORREO == "masoft.es":  # el servidor de Masoft, con sus buzones de pruebas en Arsys
        lineas.append(f"En Arsys: prueba1 a prueba{ultimo} como alias hacia tu correo (prueba0 sigue siendo el buzón).")
    elif DOMINIO_CORREO == "example.com":
        lineas.append(f"Correos de la demo: prueba1 a prueba{ultimo}@example.com, un dominio de ejemplo que no existe: no le llega nada a nadie.")
    else:
        lineas.append(f"Correos de la demo: prueba1 a prueba{ultimo}@{DOMINIO_CORREO}; para verlos llegar, crea esos buzones o alias "
                      f"(prueba0 es el buzón de la empresa).")
    if es_it and FRASE_BOVEDA:
        lineas += ["", f"BÓVEDA de contraseñas (Organización › Bóveda): frase «{FRASE_BOVEDA[0]}». La abren el administrador y quien él diga."]
    texto = "\n".join(lineas)
    print("\n" + "=" * 110 + "\n" + texto + "\n" + "=" * 110)
    destino = Path(ajustes().almacen_ruta) / f"demo_pruebas_claves_{host}.txt"  # una por empresa de pruebas
    try:
        if conservar_usuarios and destino.exists():
            # Las contraseñas de antes siguen valiendo: se añade lo nuevo sin perder la copia anterior.
            texto = destino.read_text(encoding="utf-8") + "\n\n" + texto
        destino.write_text(texto + "\n", encoding="utf-8")
        os.chmod(destino, 0o600)
        print(f"(Copia guardada en {destino} dentro del contenedor)")
    except OSError as ex:
        print(f"No se pudo guardar la copia ({ex}): apunta los datos ahora.")


if __name__ == "__main__":
    main()
