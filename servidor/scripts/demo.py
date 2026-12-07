"""Datos de demostración (SOLO desarrollo): python -m scripts.demo [dominio]

Crea la empresa de soporte «Masoft Soporte» en el dominio indicado (por defecto «localhost») con equipo, subcontratas,
clientes, tickets en varios estados, tiempo, citas, asistencias e inventario con pedidos (Gestión IT). Contraseña de todos: la de DEMO_CLAVE o la que se
muestra al terminar. Se niega a ejecutarse fuera de APP_ENV=development.
"""

from __future__ import annotations

import os
import random
import sys
import unicodedata
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import fijar_tenant, nueva_sesion
from app.config import ajustes
from app.modelos import (
    Cita, Contacto, Dominio, Empresa, EmpresaExterna, Grupo, GrupoMiembro, PoliticaSla, RegistroTiempo,
    RespuestaPredefinida, Tenant, Usuario,
)
from app.seguridad.cifrado import cifrar
from app.seguridad.claves import hash_contrasena, nueva_semilla_totp
from app.servicios import asistencias as asvc
from app.servicios import it
from app.servicios import tickets as svc
from app.servicios.sla import OBJETIVOS_POR_DEFECTO


def main() -> None:
    if ajustes().produccion:
        sys.exit("demo.py solo se ejecuta en desarrollo")
    host = sys.argv[1] if len(sys.argv) > 1 else "localhost"
    clave = os.environ.get("DEMO_CLAVE", "Demo-MASupport-2026")
    db = nueva_sesion()
    if db.execute(select(Dominio).where(Dominio.host == host)).scalar_one_or_none():
        sys.exit(f"Ya hay datos en {host}")
    t = Tenant(nombre="Masoft Soporte", slug="masoft-demo", color="#1a3a5c", zona_horaria="Atlantic/Canary",
               datos_legales={"razon_social": "Masoft Soporte (demostración)", "nif": "B00000000", "domicilio": "Santa Cruz de Tenerife",
                              "email": "info@masoft.es"}, ajustes={"tecnicos_ven_cola": True, "registro_portal": True}, plan={"nombre": "Desarrollo"})
    db.add(t)
    db.flush()
    db.add(Dominio(tenant_id=t.id, host=host, verificado=True, principal=True, token_verificacion="demo"))
    semilla = nueva_semilla_totp()
    h = hash_contrasena(clave)
    cliente = poblar(db, t, CORREOS_DEMO.get, lambda _email: h, semilla)
    db.commit()
    print(f"Datos de demostración creados en http://{host}:8000")
    print(f"Contraseña de todos: {clave}")
    print(f"Semilla del doble factor de admin@demo.es y coordinacion@demo.es: {semilla}")
    print("Usuarios: admin@demo.es, coordinacion@demo.es, supervisor@demo.es, ana@demo.es, javier@demo.es,")
    print("          marta@tecnocanarias.demo (responsable externo), sergio@tecnocanarias.demo, pedro@autonomo.demo,")
    print("          administracion@demo.es (solo pedidos),")
    print(f"          {cliente.email} (cliente del portal)")


# Dirección de cada cliente y cargo de cada contacto (antes «Calle Principal N» y cargos al azar: una ferretería con
# «Responsable de IT» y una recepcionista «Gerente»).
DIRECCIONES = {"Ferretería La Laguna S.L.": "Calle Herradores 54, San Cristóbal de La Laguna",
               "Clínica Dental Atlántico": "Avenida Tres de Mayo 21, Santa Cruz de Tenerife",
               "Asesoría Teide": "Calle Méndez Núñez 18, 2.º, Santa Cruz de Tenerife",
               "Hotel Puerto Azul": "Avenida de Colón 9, Puerto de la Cruz"}
CARGOS = {"María López": "Gerente", "José García": "Responsable de administración", "Carmen Sánchez": "Socia directora",
          "Antonio Romero": "Recepcionista", "Lucía Navarro": "Dependienta de mostrador", "Francisco Torres": "Higienista dental",
          "Elena Ramos": "Asesora fiscal", "David Castro": "Jefe de mantenimiento"}

# Correo de cada persona de la demostración (clave lógica → dirección). demo_pruebas.py los cambia por buzones reales.
CORREOS_DEMO = {"admin": "admin@demo.es", "coordinador": "coordinacion@demo.es", "supervisor": "supervisor@demo.es", "tecnico1": "ana@demo.es",
                "tecnico2": "javier@demo.es", "administracion": "administracion@demo.es", "ext_responsable": "marta@tecnocanarias.demo",
                "ext_tecnico": "sergio@tecnocanarias.demo", "autonomo": "pedro@autonomo.demo", "avisos_subcontrata": "avisos@tecnocanarias.demo"}


def poblar(db, t: Tenant, correo, hash_de, semilla: str, admin: Usuario | None = None, clientes_portal: int = 1,
           doble_factor_listo: bool = True) -> Usuario:
    """Equipo, subcontratas, clientes, tickets, tiempo, citas, asistencias e inventario en la empresa «t».
    correo(clave) da la dirección de cada persona (None = la de la demostración); hash_de(email) su contraseña cifrada.
    Si se pasa «admin», no se crea otro administrador. Con «doble_factor_listo» (demo local) administrador y
    coordinador traen el doble factor activado con «semilla»; sin él, lo configuran ellos la primera vez que entran.
    Devuelve el primer cliente con acceso al portal."""
    random.seed(7)
    ahora = datetime.now(timezone.utc)
    fijar_tenant(db, t.id)

    def persona(nombre, email, rol, **kw):
        # Al recargar la demo conservando las cuentas (scripts/cargar_demo.py), la que ya existe sigue con su contraseña,
        # doble factor y preferencias: solo se ajustan su nombre, su rol y sus vínculos a lo de la demo.
        u = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.email == email)).scalar_one_or_none()
        if u is not None:
            u.nombre, u.rol, u.activo = nombre, rol, True
            for clave, valor in kw.items():
                setattr(u, clave, valor)
            db.flush()
            return u
        u = Usuario(tenant_id=t.id, nombre=nombre, email=email, rol=rol, password_hash=hash_de(email), **kw)
        if doble_factor_listo and rol in ("admin", "coordinador"):
            u.totp_secreto, u.totp_activo = cifrar(semilla, "totp"), True
        db.add(u)
        db.flush()
        return u

    def c_(clave, defecto=None):
        return correo(clave) or CORREOS_DEMO.get(clave) or defecto

    admin = admin or persona("Luis Grillo", c_("admin"), "admin")
    coord = persona("Laura Martín", c_("coordinador"), "coordinador")
    sup = persona("Carlos Pérez", c_("supervisor"), "supervisor")
    tec1 = persona("Ana Rodríguez", c_("tecnico1"), "tecnico")
    tec2 = persona("Javier Díaz", c_("tecnico2"), "tecnico")
    sistemas = Grupo(tenant_id=t.id, nombre="Sistemas", reparto="carga")
    redes = Grupo(tenant_id=t.id, nombre="Redes", reparto="turnos")
    db.add_all([sistemas, redes])
    db.flush()
    for u, g, supervisa in [(sup, sistemas, True), (tec1, sistemas, False), (tec2, redes, False), (sup, redes, True)]:
        db.add(GrupoMiembro(tenant_id=t.id, grupo_id=g.id, usuario_id=u.id, supervisa=supervisa))
    sla = PoliticaSla(tenant_id=t.id, nombre="Estándar", por_defecto=True, objetivos=OBJETIVOS_POR_DEFECTO,
                      horario={"dias": [0, 1, 2, 3, 4], "inicio": "08:00", "fin": "18:00"}, festivos="12/10/2026\n01/11/2026\n08/12/2026\n25/12/2026")
    premium = PoliticaSla(tenant_id=t.id, nombre="Premium 24×7", veinticuatro_siete=True,
                          objetivos={"urgente": {"respuesta": 15, "resolucion": 120}, "alta": {"respuesta": 30, "resolucion": 240},
                                     "media": {"respuesta": 120, "resolucion": 720}, "baja": {"respuesta": 240, "resolucion": 1440}})
    db.add_all([sla, premium])
    db.flush()
    ext1 = EmpresaExterna(tenant_id=t.id, nombre="TecnoCanarias Servicios", tipo="empresa", email=c_("avisos_subcontrata"), zona="Tenerife norte")
    ext2 = EmpresaExterna(tenant_id=t.id, nombre="Pedro Alonso (autónomo)", tipo="autonomo", zona="Tenerife (área metropolitana)")
    db.add_all([ext1, ext2])
    db.flush()
    persona("Marta Ruiz", c_("ext_responsable"), "externo_responsable", externa_id=ext1.id)
    tec_ext = persona("Sergio Gil", c_("ext_tecnico"), "externo_tecnico", externa_id=ext1.id)
    persona("Pedro Alonso", c_("autonomo"), "externo_responsable", externa_id=ext2.id)
    empresas = []
    for nombre, dom, bolsa, s_id in [("Ferretería La Laguna S.L.", "ferreterialalaguna.demo", 20 * 60, sla.id), ("Clínica Dental Atlántico", "dentalatlantico.demo", 0, premium.id),
                                      ("Asesoría Teide", "asesoriateide.demo", 10 * 60, sla.id), ("Hotel Puerto Azul", "hotelpuertoazul.demo", 40 * 60, premium.id)]:
        e = Empresa(tenant_id=t.id, nombre=nombre, dominios_correo=dom, sla_id=s_id, bolsa_minutos=bolsa,
                    direccion=DIRECCIONES[nombre], telefono=f"922 {random.randint(100, 999)} {random.randint(100, 999)}",
                    prioridad_minima="alta" if "Clínica" in nombre else "")
        db.add(e)
        empresas.append(e)
    db.flush()
    contactos = []
    nombres = ["María López", "José García", "Carmen Sánchez", "Antonio Romero", "Lucía Navarro", "Francisco Torres", "Elena Ramos", "David Castro"]
    for i, n in enumerate(nombres):
        e = empresas[i % len(empresas)]
        usuario_correo = unicodedata.normalize("NFKD", n.split()[0].lower()).encode("ascii", "ignore").decode()
        c = Contacto(tenant_id=t.id, empresa_id=e.id, nombre=n, email=c_(f"contacto{i}", usuario_correo + "@" + e.dominios_correo),
                     telefono=f"6{random.randint(10, 99)} {random.randint(100, 999)} {random.randint(100, 999)}", cargo=CARGOS[n],
                     ve_tickets_empresa=i == 0, nivel="directivo" if i == 0 else ("autorizado" if i in (1, 2) else "usuario"))
        db.add(c)
        contactos.append(c)
    db.flush()
    clientes = [persona(contactos[i].nombre, contactos[i].email, "cliente", contacto_id=contactos[i].id) for i in range(clientes_portal)]
    asuntos = [("No imprime la impresora de recepción", "Desde esta mañana la impresora HP de recepción no imprime. Sale un error de cola."),
               ("Correo no sincroniza en el móvil", "El Outlook del móvil dejó de recibir correos ayer por la tarde."),
               ("Alta de usuario nuevo", "Se incorpora una persona el lunes: necesita cuenta de correo y acceso al ERP."),
               ("Lentitud en el servidor de archivos", "Abrir carpetas compartidas tarda mucho desde todos los equipos."),
               ("Wifi de clientes caída", "Los clientes de la tienda no pueden conectarse a la red de invitados."),
               ("Certificado digital caducado", "Al presentar un modelo nos dice que el certificado ha caducado."),
               ("Copia de seguridad fallida", "El aviso de la copia nocturna indica error en el NAS."),
               ("Pantalla azul en el portátil", "El portátil de dirección se reinicia con pantalla azul."),
               ("Instalar programa de facturación", "Necesitamos instalar el programa nuevo en dos equipos."),
               ("No funciona el TPV", "El terminal de cobro no conecta con el banco."),
               ("Cambiar contraseña de la wifi", "Queremos cambiar la clave de la red de oficina."),
               ("Teléfono IP sin línea", "Un teléfono de la planta 2 no da tono.")]
    tickets = []
    for i, (asunto, cuerpo) in enumerate(asuntos):
        c = contactos[i % len(contactos)]
        origen = ["portal", "correo", "telefono"][i % 3]
        tk = svc.crear_ticket(db, t, asunto=asunto, cuerpo=cuerpo, origen=origen, contacto=c, grupo_id=[sistemas.id, redes.id][i % 2],
                              asignado=[tec1, tec2, None, sup][i % 4], creado_por=coord if origen == "telefono" else None, avisar_cliente=False,
                              impacto=["puedo_trabajar", "me_limita", "no_puedo_trabajar"][i % 3] if origen == "portal" else None)
        tk.creado = ahora - timedelta(hours=random.randint(2, 120))
        tk.actualizado = tk.creado + timedelta(minutes=random.randint(10, 600))
        svc.aplicar_sla(db, t, tk, desde=tk.creado)
        tickets.append(tk)
    db.flush()
    # Categorías (en esta misma transacción: la empresa aún no está confirmada) y la de cada ticket de la demo.
    from app.modelos import Categoria
    from app.servicios.categorias import POR_DEFECTO
    cats = {n: Categoria(tenant_id=t.id, nombre=n, orden=i, activa=True) for i, n in enumerate(POR_DEFECTO)}
    db.add_all(cats.values())
    db.flush()
    de_cada = ["Impresoras", "Correo y Microsoft 365", "Usuarios y accesos", "Servidores", "Redes y wifi", "Seguridad",
               "Copias de seguridad", "Hardware", "Software", "Aplicaciones de gestión", "Redes y wifi", "Telefonía"]
    for tk, nombre in zip(tickets, de_cada):
        tk.categoria_id = cats[nombre].id
    # Una compañera de la misma empresa en copia del primer ticket (lo ve en su portal y recibe los mensajes).
    svc.poner_en_copia(db, t, tickets[0], contactos[4].email, puesto_por=contactos[0].nombre, avisar=False)
    for tk in tickets[:8]:
        if tk.asignado_id:
            u = db.get(Usuario, tk.asignado_id)
            svc.responder(db, t, tk, "Hola, ya lo estamos revisando. Le escribimos en cuanto tengamos novedades.", usuario=u, avisar=False)
            tk.primera_respuesta_en = tk.creado + timedelta(minutes=random.randint(5, 200))
    svc.responder(db, t, tickets[0], "Hemos reiniciado la cola de impresión en remoto. ¿Puede probar ahora?", usuario=tec1, avisar=False)
    svc.responder(db, t, tickets[0], "Revisar el controlador: puede que haga falta reinstalarlo.", usuario=tec1, interno=True, avisar=False)
    svc.cambiar_estado(db, t, tickets[1], "pendiente", tec2, avisar_cliente=False, motivo="Que nos confirme si el problema sigue tras reiniciar el móvil")
    svc.cambiar_estado(db, t, tickets[3], "tercero", sup, avisar_cliente=False, motivo="Respuesta del proveedor de la cabina de discos")
    svc.cambiar_estado(db, t, tickets[8], "aparcado", coord, avisar_cliente=False)
    for tk in tickets[9:11]:
        svc.cambiar_estado(db, t, tk, "resuelto", tec1, avisar_cliente=False)
        tk.satisfaccion = random.choice([4, 5])
    for i, tk in enumerate(tickets[:9]):
        if tk.asignado_id:
            for d in range(3):
                ini = ahora - timedelta(days=d, hours=random.randint(1, 6))
                m = random.choice([15, 25, 40, 55, 75])
                db.add(RegistroTiempo(tenant_id=t.id, ticket_id=tk.id, usuario_id=tk.asignado_id, inicio=ini, fin=ini + timedelta(minutes=m), minutos=m,
                                      estado="confirmado" if d > 0 else "pendiente", nota=random.choice(["Diagnóstico", "Revisión remota", "Llamada de seguimiento", ""])))
    db.flush()
    a1 = asvc.crear(db, t, tickets[4], coord, externa=ext1, ejecutor=None, modalidad="presencial", fecha=ahora + timedelta(days=1, hours=2), duracion=90,
                    direccion=empresas[0].direccion, persona=contactos[4].nombre, telefono=contactos[4].telefono, instrucciones="Revisar el punto de acceso de la planta baja.")
    a2 = asvc.crear(db, t, tickets[3], coord, externa=ext1, ejecutor=tec_ext, modalidad="presencial", fecha=ahora + timedelta(hours=3), duracion=60,
                    direccion=empresas[3].direccion, persona=contactos[3].nombre, telefono=contactos[3].telefono, instrucciones="Comprobar discos del servidor.")
    a2.estado, a2.aceptada_en = "aceptada", ahora - timedelta(hours=5)
    a3 = asvc.crear(db, t, tickets[7], coord, externa=None, ejecutor=tec1, modalidad="presencial", fecha=ahora - timedelta(hours=4), duracion=60,
                    direccion=empresas[3].direccion, persona=contactos[7].nombre, telefono=contactos[7].telefono, instrucciones="Revisar el portátil de dirección.")
    a3.estado, a3.llegada_en, a3.salida_en, a3.minutos = "terminada", ahora - timedelta(hours=4), ahora - timedelta(hours=3), 60
    a3.trabajo_realizado, a3.materiales = "Actualización de controladores y BIOS. Prueba de memoria sin errores.", "Ninguno"
    a3.firmante_nombre, a3.firmado_en = contactos[7].nombre, ahora - timedelta(hours=3)
    a3.huella = asvc.huella_parte(a3, tickets[7], "")
    for a in (a1, a2, a3):
        asvc.sincronizar_cita(db, a, db.get(svc.Ticket, a.ticket_id))
    db.add(Cita(tenant_id=t.id, usuario_id=tec1.id, titulo="Revisión mensual Asesoría Teide", inicio=ahora + timedelta(days=2), fin=ahora + timedelta(days=2, hours=1),
                lugar="Asesoría Teide", creado_por_id=coord.id))
    db.add(RespuestaPredefinida(tenant_id=t.id, titulo="Pedir acceso remoto", cuerpo="Para revisarlo en remoto, descargue la herramienta de asistencia y facilítenos el código que aparece.", creado_por_id=admin.id))
    db.add(RespuestaPredefinida(tenant_id=t.id, titulo="Cierre por falta de respuesta", cuerpo="Al no tener respuesta, damos la solicitud por resuelta. Si persiste, responda a este correo.", creado_por_id=admin.id))
    _gestion_it(db, t, persona, c_, admin, coord, tec1, empresas, contactos, tickets, a1, a2, ahora)
    conocimiento_demo(db, t, contactos, tickets, [tec1, tec2], ahora)
    fichajes_demo(db, t, [coord, sup, tec1, tec2])
    return clientes[0]


def fichajes_demo(db, t, gente) -> None:
    """Dos semanas de registro de jornada (laborables, sin los festivos de la política de plazos, pausa para comer), una
    salida olvidada con su corrección pendiente y, hoy, coordinación, el supervisor y Javier trabajando; Ana todavía sin
    fichar (para ver el aviso del primer acceso)."""
    import random
    from datetime import datetime, time, timedelta, timezone

    from app.servicios import fichajes as fsvc
    from app.servicios.sla import festivos
    rnd = random.Random(34)
    z = fsvc._zona(t)
    hoy = fsvc.date_local(t)
    pol = db.execute(select(PoliticaSla).where(PoliticaSla.tenant_id == t.id, PoliticaSla.por_defecto.is_(True))).scalars().first()
    no_laborables = festivos(pol.festivos if pol else "")  # p. ej. el 12/10: nadie ficha un festivo
    olvido = None
    for u in gente:
        for atras in range(14, 0, -1):
            dia = hoy - timedelta(days=atras)
            if dia.weekday() >= 5 or dia in no_laborables:
                continue
            ent = datetime.combine(dia, time(8, rnd.randint(0, 20)), z).astimezone(timezone.utc)
            com = datetime.combine(dia, time(13, rnd.randint(30, 59)), z).astimezone(timezone.utc)
            vuelta = com + timedelta(minutes=rnd.randint(45, 65))
            sal = datetime.combine(dia, time(17, rnd.randint(0, 40)), z).astimezone(timezone.utc)
            fsvc._insertar(db, t, u, "entrada", ent, rnd.choice(("web", "web", "app")))
            fsvc._insertar(db, t, u, "pausa", com, "web", motivo="Comida")
            fsvc._insertar(db, t, u, "reanudar", vuelta, "web")
            if u is gente[-1] and atras == 3:
                olvido = sal
                continue  # olvidó fichar la salida
            fsvc._insertar(db, t, u, "salida", sal, rnd.choice(("web", "app")))
    javier = gente[-1]
    if olvido is not None:
        fsvc.solicitar(db, t, javier, javier, "anadir", "Salí a la hora de siempre y olvidé fichar la salida", tipo="salida", momento=olvido)
    # Hoy, solo lo que ya ha pasado: cargada de madrugada salía una entrada en el futuro (horas negativas en el registro) y,
    # cargada por la noche, una jornada de 15 h sin salida. A partir de las 18:00 la jornada de hoy ya está terminada.
    ya = datetime.now(timezone.utc)
    hoy_h = [(tipo, datetime.combine(hoy, hora, z).astimezone(timezone.utc)) for tipo, hora in
             (("entrada", time(8, 5)), ("pausa", time(13, 50)), ("reanudar", time(14, 45)), ("salida", time(17, 15)))]
    if hoy.weekday() < 5 and hoy not in no_laborables and hoy_h[0][1] <= ya:
        hechos = [x for x in hoy_h if x[1] <= ya] if ya >= datetime.combine(hoy, time(18, 0), z) else hoy_h[:1]
        # Hoy trabajan coordinación, el supervisor y Javier (los que hacen cosas hoy en la demo); Ana, no: aviso de «sin fichar».
        for i, u in enumerate([x for x in gente if x is not gente[-2]]):
            for tipo, momento in hechos:
                if momento + timedelta(minutes=4 * i) > ya:
                    continue  # nunca un fichaje en el futuro
                fsvc._insertar(db, t, u, tipo, momento + timedelta(minutes=4 * i), "app" if u is javier else "web",
                               motivo="Comida" if tipo == "pausa" else "")


def conocimiento_demo(db, t, contactos, tickets, tecnicos, ahora) -> None:
    """Base de conocimiento inicial, tickets de la demo enlazados a sus artículos (algunos marcados como «sirvió») y
    varios tickets de impresoras en empresas distintas en los últimos días: así se ve el aviso de error repetido."""
    from app.modelos import TicketArticulo
    from app.servicios import conocimiento as kb
    kb.cargar_semilla(db, t)
    repetidos = [(1, "No imprime nada, los documentos se quedan en la cola", "Desde ayer por la tarde mando imprimir y no sale nada; en la cola pone «Error»."),
                 (2, "La impresora no saca los documentos", "La impresora está encendida pero los trabajos se quedan esperando en la cola."),
                 (3, "Impresora bloqueada: cola de impresión atascada", "Hay un documento atascado en la cola y no deja imprimir nada más.")]
    for i, (ic, asunto, cuerpo) in enumerate(repetidos):
        tk = svc.crear_ticket(db, t, asunto=asunto, cuerpo=cuerpo, origen="portal", contacto=contactos[ic], impacto="me_limita",
                              avisar_cliente=False)
        tk.creado = ahora - timedelta(hours=6 + 14 * i)
        tk.actualizado = tk.creado
        svc.aplicar_sla(db, t, tk, desde=tk.creado)
        tickets.append(tk)
    db.flush()
    for tk in tickets:
        kb.vincular_automatico(db, tk)
    db.flush()
    # Lo que ya se resolvió con un artículo, marcado por el técnico.
    for tk in tickets:
        if tk.estado in ("resuelto", "cerrado") or tk.asunto.startswith("No imprime la impresora"):
            for ta in db.execute(select(TicketArticulo).where(TicketArticulo.ticket_id == tk.id)).scalars().all():
                a = db.get(kb.ArticuloConocimiento, ta.articulo_id)
                kb.marcar_resultado(db, tk, a, "sirvio", db.get(Usuario, tk.asignado_id) if tk.asignado_id else tecnicos[0])
    # Uso previo de la base (como si llevara un tiempo funcionando), para que se vean los porcentajes de acierto.
    for a in db.execute(select(kb.ArticuloConocimiento).where(kb.ArticuloConocimiento.tenant_id == t.id)).scalars():
        extra = random.choice([0, 0, 1, 2, 3, 5, 8])
        if extra:
            fallos = random.choice([0, 0, 1]) if extra > 2 else 0
            a.usos = (a.usos or 0) + extra
            a.aciertos = (a.aciertos or 0) + extra - fallos
            a.fallos = (a.fallos or 0) + fallos
            a.ultima_vez = ahora - timedelta(days=random.randint(1, 60))
    db.flush()


def _gestion_it(db, t, persona, c_, admin, coord, tec1, empresas, contactos, tickets, a1, a2, ahora) -> None:
    """Inventario, plantillas, pedidos en todos los estados y un cambio de equipo abierto."""
    from datetime import date

    from app.modelos import PlantillaConfig
    persona("Rosa Delgado", c_("administracion"), "administracion")
    ferreteria, clinica, asesoria, hotel = empresas
    pl = PlantillaConfig(tenant_id=t.id, nombre="Portátil de oficina", tipo_equipo="portatil", pasos=[
        "Actualizar el sistema y los controladores", "Unir a Entra ID con la cuenta del usuario", "Activar el cifrado del disco (BitLocker)",
        "Instalar Microsoft 365 y el antivirus", "Configurar OneDrive y la copia de seguridad", "Instalar las impresoras de la oficina",
        "Pegar la etiqueta de inventario"])
    db.add_all([pl, PlantillaConfig(tenant_id=t.id, nombre="Equipo de sobremesa", tipo_equipo="sobremesa", pasos=[
        "Actualizar el sistema", "Unir al dominio", "Instalar el ERP y el antivirus", "Comprobar la impresión"]),
        PlantillaConfig(tenant_id=t.id, nombre="Impresora de red", tipo_equipo="impresora", pasos=[
            "Fijar la dirección IP", "Actualizar el firmware", "Cambiar la clave de administración (guardarla en el gestor del cliente)",
            "Instalar en los equipos", "Página de prueba"])])
    db.flush()
    inventario = [
        (ferreteria, [("sobremesa", "HP", "ProDesk 400 G9", "CZC4128QHJ", "FLL-001", "MOSTRADOR-1", 0), ("sobremesa", "HP", "ProDesk 400 G9", "CZC4128QJ2", "FLL-002", "MOSTRADOR-2", 4),
                      ("impresora", "HP", "LaserJet Pro M404dn", "PHBQK21044", "FLL-010", "IMP-RECEPCION", 0), ("portatil", "Lenovo", "ThinkPad E14 Gen 5", "PF4R8K2Z", "FLL-020", "GERENCIA", 0)]),
        (clinica, [("sobremesa", "Dell", "OptiPlex 7010", "7GX4KZ3", "CDA-01", "RECEPCION", 1), ("tablet", "Samsung", "Galaxy Tab A9+", "R54W30AB1CD", "CDA-07", "", 5),
                   ("red", "Ubiquiti", "UniFi U6 Lite", "F4E2C6A1B9D0", "CDA-AP1", "AP-SALA", -1)]),
        (asesoria, [("portatil", "Dell", "Latitude 5440", "9HTK2Y3", "AT-11", "ASESOR-1", 2), ("portatil", "Dell", "Latitude 5440", "4JTK2Y3", "AT-12", "ASESOR-2", 6),
                    ("servidor", "Synology", "DS923+", "2380QMR8E1234", "AT-NAS", "NAS-ASESORIA", -1)]),
        (hotel, [("portatil", "HP", "ProBook 440 G8", "5CD1234XYZ", "HPA-DIR", "DIRECCION", 7), ("sobremesa", "Lenovo", "ThinkCentre M70q", "MJ0GH12K", "HPA-REC1", "RECEPCION-1", 3),
                 ("movil", "Samsung", "Galaxy A55", "R58X12ABCDE", "HPA-M03", "", 3)]),
    ]
    creados = {}
    for empresa, lista in inventario:
        for tipo, marca, modelo, serie, etq, nombre, ic in lista:
            c = contactos[ic] if ic >= 0 else None
            e = it.crear_equipo(db, empresa, {"tipo": tipo, "marca": marca, "modelo": modelo, "numero_serie": serie, "etiqueta": etq, "nombre": nombre,
                                              "ubicacion": empresa.nombre.split()[0], "proveedor": "Distribuciones Informáticas del Atlántico",
                                              "fecha_compra": "2024-03-15", "garantia_hasta": "2027-03-15"}, c, admin)
            creados[etq] = e
    portatil_dir = creados["HPA-DIR"]
    it.vincular_ticket(db, tickets[7], portatil_dir, tec1)
    it.vincular_asistencia(db, a2, creados["HPA-REC1"], "afectado", tec1)
    it.vincular_ticket(db, tickets[0], creados["FLL-010"], tec1)
    # Pedido recibido: el portátil nuevo de dirección (por preparar, configuración a medias) y cambio de equipo abierto.
    p1 = it.crear_pedido(db, t, tec1, hotel, contacto=contactos[7], ticket=tickets[7], motivo="sustitucion",
                         descripcion="El portátil de dirección tiene la placa dañada (pantallazos azules). Se cambia por uno nuevo.",
                         lineas=[(1, "Portátil HP ProBook 450 G10, i5, 16 GB, SSD 512 GB", "portatil"), (1, "Funda acolchada 15,6\"", "")])
    it.presupuestar(db, t, p1, "P-2026-0118", admin)
    it.aceptar(db, t, p1, "David Castro", ahora - timedelta(days=3), admin)
    it.pedir(db, t, p1, "Distribuciones Informáticas del Atlántico", "PC-55821", date.today() - timedelta(days=1), admin)
    lineas = it.lineas_de(db, p1)
    nuevos = it.recibir(db, t, p1, {str(lineas[0].id): (1, ["5CG4091ABC"]), str(lineas[1].id): (1, [])}, tec1)
    nuevo = nuevos[0]
    nuevo.marca, nuevo.modelo, nuevo.etiqueta = "HP", "ProBook 450 G10", "HPA-DIR2"
    conf = it.iniciar_config(db, nuevo, pl, tec1)
    for i in range(3):
        it.marcar_paso(db, conf, i, True, "", tec1)
    cambio = it.crear_cambio(db, t, portatil_dir, nuevo, coord)
    it.marcar_datos(db, cambio, "Escritorio, documentos y firmas de correo", tec1)
    # Pedido pedido al proveedor que espera una asistencia (punto de acceso de la ferretería).
    p2 = it.crear_pedido(db, t, coord, ferreteria, contacto=contactos[4], ticket=tickets[4], motivo="material",
                         descripcion="Sustituir el punto de acceso de la planta baja, que se reinicia solo.",
                         lineas=[(1, "Punto de acceso Ubiquiti UniFi U6 Pro", "red"), (1, "Inyector PoE", "")], asistencia=a1)
    it.presupuestar(db, t, p2, "P-2026-0121", admin)
    it.aceptar(db, t, p2, "María López", ahora - timedelta(days=1), admin)
    it.pedir(db, t, p2, "Distribuciones Informáticas del Atlántico", "PC-55870", date.today() + timedelta(days=2), admin)
    # Pendiente del cliente, en administración y rechazado.
    p3 = it.crear_pedido(db, t, tec1, asesoria, contacto=contactos[2], ticket=None, motivo="equipo_nuevo",
                         descripcion="Incorporación de una asesora en noviembre.",
                         lineas=[(1, "Portátil Dell Latitude 5450, 16 GB, SSD 512 GB", "portatil"), (1, "Monitor 24\" con USB-C", "monitor"), (1, "Teclado y ratón inalámbricos", "")])
    it.presupuestar(db, t, p3, "P-2026-0124", admin)
    it.crear_pedido(db, t, tec1, ferreteria, contacto=contactos[0], ticket=tickets[0], motivo="material",
                    descripcion="Tóner para la impresora de recepción.", lineas=[(2, "Tóner HP 59A (CF259A)", "")])
    p5 = it.crear_pedido(db, t, coord, clinica, contacto=contactos[1], ticket=None, motivo="ampliacion",
                         descripcion="Ampliar la memoria del equipo de recepción.", lineas=[(1, "Memoria DDR4 16 GB 3200", "")])
    it.rechazar(db, t, p5, "Prefieren esperar al cambio de equipos de 2027", admin)
    db.flush()


if __name__ == "__main__":
    main()
