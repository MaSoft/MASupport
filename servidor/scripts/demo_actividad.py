"""Diez días de actividad en la demo (petición del usuario, 19/10/2026: «más datos de varios días, que se vea más vida»).

Se llama al final de la carga de la demo (scripts/reiniciar_demo.cargar), con el equipo, los clientes (o departamentos en
IT interno) y la base de conocimiento ya creados. Usa los MISMOS servicios que la aplicación (crear, asignar, responder,
resolver, asistencias, pedidos…) con un reloj simulado: cada paso queda con su fecha y hora de esos días, así que las
estadísticas, la auditoría, los plazos y los historiales se ven como en una empresa que lleva tiempo trabajando.

- Tickets cada día laborable (menos el fin de semana) por portal, correo y teléfono, con su recorrido: asignación,
  respuestas, notas internas, tiempo registrado, esperas con motivo, resolución con resumen o encuesta, valoraciones,
  cierres y alguna reapertura. Los de hoy y ayer siguen abiertos en su mayoría.
- Asistencias: hechas (parte firmado, kilómetros; parte validada) y previstas para los próximos días.
- Agenda del equipo de los últimos diez días y de las dos próximas semanas.
- Pedidos de material en varios estados.
- Base de conocimiento: artículos nacidos de tickets resueltos, unos solo internos y otros con la solución a mostrar.
- Avisos del equipo y auditoría (accesos de cada día y acciones).

Nada se envía: los correos generados se marcan como no enviados al final de la carga y los avisos, como ya entregados.
"""

from __future__ import annotations

import io
import random
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import event, select

from app.modelos import (
    ArticuloConocimiento, Asistencia, Auditoria, Categoria, Cita, Contacto, Empresa, EmpresaExterna, Fichaje, Grupo, GrupoMiembro,
    Mensaje, Notificacion, RegistroTiempo, Tenant, Ticket, TicketArticulo, Usuario,
)
from app.servicios import asistencias as asvc
from app.servicios import conflictos, conocimiento, documentacion, it, marcas, tiempo
from app.servicios import tickets as svc

DIAS = 10

# (asunto, descripción, categoría, tipo, grupo, ¿necesita ir allí?)
CATALOGO_SOPORTE = [
    ("Outlook pide la contraseña continuamente", "Desde esta mañana Outlook no para de pedir la contraseña y no descarga el correo.", "Correo y Microsoft 365", "incidencia", "Sistemas", False),
    ("No llegan los correos de un proveedor", "Un proveedor dice que nos manda facturas y no nos llegan. ¿Puede estar en correo no deseado?", "Correo y Microsoft 365", "consulta", "Sistemas", False),
    ("Buzón lleno", "Me sale un aviso de que mi buzón está casi lleno y no puedo enviar.", "Correo y Microsoft 365", "incidencia", "Sistemas", False),
    ("Alta de correo para una persona nueva", "El lunes entra una persona en administración: necesita correo, Teams y acceso a la carpeta compartida.", "Usuarios y accesos", "peticion", "Sistemas", False),
    ("Baja de un trabajador", "Hoy es el último día de un compañero: hay que quitarle los accesos y guardar su correo.", "Usuarios y accesos", "peticion", "Sistemas", False),
    ("Contraseña caducada en el ERP", "No puedo entrar en el programa de gestión: dice que la contraseña ha caducado.", "Usuarios y accesos", "incidencia", "Sistemas", False),
    ("La impresora imprime en blanco", "La multifunción de la oficina saca las hojas en blanco aunque tiene tóner.", "Impresoras", "incidencia", "Sistemas", True),
    ("No escanea a la carpeta", "El escáner da error al enviar a la carpeta de red desde ayer.", "Impresoras", "incidencia", "Sistemas", True),
    ("Atasco de papel continuo", "La impresora de administración se atasca cada pocas hojas.", "Impresoras", "incidencia", "Sistemas", True),
    ("Internet va muy lento", "Desde primera hora la conexión va lentísima en toda la oficina.", "Redes y wifi", "incidencia", "Redes", False),
    ("La wifi se corta en la sala de reuniones", "En la sala de reuniones la wifi se cae cada pocos minutos.", "Redes y wifi", "incidencia", "Redes", True),
    ("Ampliar la wifi al almacén", "Queremos tener cobertura wifi en el almacén para la pistola de inventario.", "Redes y wifi", "peticion", "Redes", True),
    ("El ordenador tarda mucho en arrancar", "Mi equipo tarda más de diez minutos en arrancar y va muy lento.", "Hardware", "incidencia", "Sistemas", True),
    ("Pantalla del portátil con rayas", "Al portátil le han salido rayas verticales en la pantalla.", "Hardware", "incidencia", "Sistemas", True),
    ("El ratón y el teclado no responden", "El teclado inalámbrico y el ratón han dejado de funcionar.", "Hardware", "incidencia", "Sistemas", False),
    ("Instalar el certificado digital", "Necesito instalar el certificado digital nuevo de la empresa en mi equipo.", "Software", "peticion", "Sistemas", False),
    ("Excel se cierra solo", "Al abrir una hoja grande Excel se cierra sin avisar.", "Software", "incidencia", "Sistemas", False),
    ("Actualizar el programa de nóminas", "Ha salido la actualización del programa de nóminas y hay que instalarla antes del cierre de mes.", "Aplicaciones de gestión", "peticion", "Sistemas", False),
    ("El TPV no conecta con el banco", "El datáfono del mostrador da error de comunicación.", "Aplicaciones de gestión", "incidencia", "Redes", True),
    ("Error al facturar en el ERP", "Al emitir una factura sale un error de base de datos.", "Aplicaciones de gestión", "incidencia", "Sistemas", False),
    ("Aviso de copia de seguridad fallida", "Esta noche ha llegado un correo de copia fallida del NAS.", "Copias de seguridad", "notificacion", "Sistemas", False),
    ("Recuperar un archivo borrado", "He borrado sin querer una hoja de cálculo de la carpeta compartida. ¿Se puede recuperar?", "Copias de seguridad", "peticion", "Sistemas", False),
    ("Correo sospechoso con un enlace", "Me ha llegado un correo del «banco» pidiendo que confirme datos. No he pulsado nada.", "Seguridad", "consulta", "Sistemas", False),
    ("El antivirus avisa de una amenaza", "Ha saltado un aviso del antivirus en el equipo de recepción.", "Seguridad", "incidencia", "Sistemas", False),
    ("Teléfono sin línea", "El teléfono de mi puesto no da tono.", "Telefonía", "incidencia", "Redes", True),
    ("Desviar la centralita en vacaciones", "Del 1 al 15 queremos desviar las llamadas al móvil de guardia.", "Telefonía", "peticion", "Redes", False),
    ("El servidor de archivos no responde", "Nadie puede abrir la carpeta compartida desde hace un rato.", "Servidores", "incidencia", "Sistemas", True),
    ("Espacio en disco del servidor", "El servidor avisa de que queda poco espacio en el disco de datos.", "Servidores", "notificacion", "Sistemas", False),
]

# IT interno de la cadena hotelera: mismos tipos de problema con el lenguaje de un hotel (nunca «cliente»).
CATALOGO_IT = [
    ("El PMS no deja hacer el check-in", "En recepción el programa de reservas se queda cargando al hacer el check-in.", "Aplicaciones de gestión", "incidencia", "Sistemas", False),
    ("No se imprimen las facturas de salida", "Al hacer el check-out la factura no sale por la impresora de recepción.", "Impresoras", "incidencia", "Sistemas", True),
    ("Las comandas no salen en la cocina", "Las comandas del TPV del restaurante no llegan a la impresora de cocina.", "Impresoras", "incidencia", "Redes", True),
    ("Wifi de huéspedes lenta en la planta 3", "Varios huéspedes se quejan de que la wifi va muy lenta en la tercera planta.", "Redes y wifi", "incidencia", "Redes", True),
    ("Portal de acceso a la wifi no aparece", "Los huéspedes se conectan a la wifi pero no les sale la página para aceptar las condiciones.", "Redes y wifi", "incidencia", "Redes", False),
    ("Codificador de tarjetas no graba", "El codificador de tarjetas de habitación de recepción no graba las llaves.", "Hardware", "incidencia", "Sistemas", True),
    ("Cerradura de la habitación 214 no lee", "La cerradura de la 214 no abre con ninguna tarjeta nueva.", "Hardware", "incidencia", "Sistemas", True),
    ("Alta de personal de temporada", "Entran cuatro camareros de piso la semana que viene: necesitan usuario para fichar y para la app de limpieza.", "Usuarios y accesos", "peticion", "Sistemas", False),
    ("Baja de un recepcionista", "Termina el contrato de un recepcionista el viernes: hay que quitarle los accesos.", "Usuarios y accesos", "peticion", "Sistemas", False),
    ("No puedo entrar en el portal del empleado", "Al entrar en el portal del empleado me dice que la contraseña no es válida.", "Usuarios y accesos", "incidencia", "Sistemas", False),
    ("El correo no sincroniza en el móvil", "El correo del móvil de empresa no recibe nada desde ayer.", "Correo y Microsoft 365", "incidencia", "Sistemas", False),
    ("Compartir el calendario de eventos", "Necesitamos que comercial vea el calendario de salones y eventos.", "Correo y Microsoft 365", "peticion", "Sistemas", False),
    ("Pantalla del lobby apagada", "La pantalla de información del lobby no enciende esta mañana.", "Hardware", "incidencia", "Sistemas", True),
    ("Teléfono de la habitación 108 sin línea", "El teléfono de la 108 no da tono y el huésped no puede llamar a recepción.", "Telefonía", "incidencia", "Redes", True),
    ("Desvío de la centralita por la noche", "Queremos que a partir de las 23:00 las llamadas de recepción vayan al móvil del recepcionista de noche.", "Telefonía", "peticion", "Redes", False),
    ("Cámara del parking sin imagen", "La cámara de la entrada del parking se ve en negro en el grabador.", "Seguridad", "incidencia", "Redes", True),
    ("Correo sospechoso de una «reserva»", "Ha llegado un correo de una supuesta reserva con un archivo adjunto raro. No lo he abierto.", "Seguridad", "consulta", "Sistemas", False),
    ("TPV del bar no cobra con tarjeta", "El datáfono del bar de la piscina no conecta con el banco.", "Aplicaciones de gestión", "incidencia", "Redes", True),
    ("Actualizar el programa de economato", "Ha salido la versión nueva del programa de economato y hay que instalarla en cocina.", "Software", "peticion", "Sistemas", False),
    ("Excel de previsión de ocupación se cierra", "Al abrir la previsión de ocupación Excel se cierra sin avisar.", "Software", "incidencia", "Sistemas", False),
    ("Aviso de copia de seguridad fallida", "Esta noche ha llegado un correo de copia fallida del servidor de las oficinas.", "Copias de seguridad", "notificacion", "Sistemas", False),
    ("Recuperar el cuadrante de turnos", "Se ha borrado el cuadrante de turnos de pisos de la carpeta compartida.", "Copias de seguridad", "peticion", "Sistemas", False),
    ("El servidor de las oficinas va lento", "Abrir las carpetas compartidas tarda muchísimo desde todas las oficinas.", "Servidores", "incidencia", "Sistemas", False),
    ("Equipo de mantenimiento no arranca", "El ordenador de la oficina de mantenimiento se queda en la pantalla del logotipo.", "Hardware", "incidencia", "Sistemas", True),
]

RESPUESTAS_EQUIPO = [
    "Hola, ya lo estamos mirando. En cuanto tengamos novedades te escribimos.",
    "Buenos días. Lo revisamos en remoto en unos minutos; deja el equipo encendido, por favor.",
    "Gracias por avisar. ¿Te pasa en todos los equipos o solo en el tuyo?",
    "Lo tenemos localizado: es un problema de configuración. Lo corregimos ahora.",
    "Hemos aplicado un cambio. ¿Puedes probar de nuevo y decirnos si funciona?",
]
RESPUESTAS_CONTACTO = [
    "Gracias, quedo a la espera.", "Sí, me pasa también en el equipo de al lado.", "Ya lo he probado y sigue igual.",
    "Ahora funciona, gracias.", "¿Sabéis más o menos cuándo estará?", "Os adjunto lo que sale en pantalla: error 0x80070005.",
]
NOTAS_INTERNAS = [
    "Revisado el registro de eventos: errores de disco. Valorar cambio.", "El usuario tenía la contraseña antigua guardada en el móvil.",
    "Pendiente de que el proveedor nos confirme el plazo.", "Si vuelve a pasar, cambiar el cable de red del puesto.",
    "Mismo problema que la semana pasada en otro puesto: posible fallo general.",
]
RESUMENES = {
    "Correo y Microsoft 365": "Se ha vuelto a configurar la cuenta y se ha comprobado el envío y la recepción del correo.",
    "Usuarios y accesos": "Hechos los cambios de accesos pedidos y comprobado el inicio de sesión.",
    "Impresoras": "Se ha limpiado y reinstalado la impresora; hecha una página de prueba correcta.",
    "Redes y wifi": "Reiniciado y reconfigurado el equipo de red; la conexión vuelve a ser estable.",
    "Hardware": "Revisado el equipo y sustituida la pieza dañada. Funciona correctamente.",
    "Software": "Instalada la versión correcta del programa y comprobado su funcionamiento.",
    "Aplicaciones de gestión": "Corregida la configuración del programa; las operaciones ya se completan sin error.",
    "Copias de seguridad": "Comprobada la copia y recuperado lo necesario. La copia nocturna vuelve a terminar bien.",
    "Seguridad": "Analizado el aviso: no hay riesgo. Bloqueado el remitente y revisado el equipo.",
    "Telefonía": "Reconfigurada la extensión en la centralita; hay tono y entran las llamadas.",
    "Servidores": "Liberado espacio y reiniciado el servicio afectado. El servidor responde con normalidad.",
}
VALORACIONES = [(5, "Rapidísimos, muchas gracias."), (5, ""), (4, "Bien, aunque tardó un poco en volver a funcionar."), (5, "Muy amables."),
                (4, ""), (3, "Se solucionó, pero tuvimos que insistir."), (5, "Perfecto."), (2, "Tardaron demasiado en contestar.")]

# Artículos de la base de conocimiento nacidos de tickets resueltos: (categoría, título, síntomas, causa, interna, a mostrar).
ARTICULOS = [
    ("Correo y Microsoft 365", "Outlook pide la contraseña una y otra vez", "Outlook pide la contraseña en bucle y no descarga el correo.",
     "Credenciales antiguas guardadas en el Administrador de credenciales tras un cambio de contraseña.",
     "1. Cerrar Outlook.\n2. Panel de control > Administrador de credenciales > Credenciales de Windows: borrar las de MicrosoftOffice.\n"
     "3. Abrir Outlook e iniciar sesión con la cuenta.\n4. Si persiste, crear un perfil nuevo de Outlook.",
     "1. Cierra Outlook.\n2. Vuelve a abrirlo y escribe tu contraseña actual cuando la pida.\n3. Si sigue pidiéndola, avísanos y lo arreglamos en remoto."),
    ("Impresoras", "La impresora saca las hojas en blanco", "Las hojas salen en blanco aunque el tóner tiene carga.",
     "Precinto del tóner sin quitar o tambor desgastado.",
     "1. Revisar que el tóner no conserve el precinto.\n2. Imprimir la página de estado desde el panel.\n3. Si sale en blanco, cambiar la unidad de imagen (tambor).",
     ""),
    ("Redes y wifi", "La wifi se corta en una zona concreta", "La conexión se cae cada pocos minutos solo en una sala o planta.",
     "Interferencias de canal o punto de acceso saturado.",
     "1. Comprobar en la controladora el canal y la carga del punto de acceso.\n2. Fijar canal 1, 6 u 11 en 2,4 GHz y ancho de 40 MHz en 5 GHz.\n3. Si la carga es alta, añadir un punto de acceso.",
     "1. Apaga y enciende la wifi del dispositivo.\n2. Acércate a otra zona y comprueba si mejora.\n3. Si sigue cortándose, avísanos indicando la sala o planta."),
    ("Usuarios y accesos", "Contraseña caducada en el programa de gestión", "Al entrar en el programa avisa de contraseña caducada.",
     "Directiva de caducidad de contraseñas del programa (90 días).",
     "1. Entrar en la consola de usuarios del programa.\n2. Restablecer la contraseña y marcar «cambiar al iniciar sesión».\n3. Comprobar que la cuenta no está bloqueada.",
     "Cuando el programa te avise de que la contraseña ha caducado, pulsa «Cambiar contraseña» y escribe una nueva de al menos 12 caracteres."),
    ("Copias de seguridad", "Recuperar un archivo borrado de la carpeta compartida", "Se ha borrado un archivo o una carpeta del servidor.",
     "Borrado accidental.",
     "1. Abrir las versiones anteriores de la carpeta (instantáneas del servidor).\n2. Si no está, restaurar desde la copia nocturna del NAS.\n3. Restaurar en una carpeta aparte y avisar al usuario.",
     "1. Clic derecho sobre la carpeta > «Restaurar versiones anteriores».\n2. Elige la fecha anterior al borrado y pulsa «Abrir».\n3. Si no aparece, pídenos que lo recuperemos de la copia."),
    ("Seguridad", "Correo sospechoso con enlace o adjunto", "Llega un correo que pide datos o trae un adjunto extraño.",
     "Intento de suplantación (phishing).",
     "1. Revisar las cabeceras y bloquear el remitente en el filtro.\n2. Buscar el mismo correo en otros buzones y borrarlo.\n3. Si alguien pulsó el enlace, cambiar su contraseña y revisar inicios de sesión.",
     "No pulses enlaces ni abras adjuntos. Reenvíanos el correo como adjunto y bórralo. Si ya has pulsado, avísanos enseguida."),
    ("Hardware", "El equipo tarda mucho en arrancar", "El ordenador tarda varios minutos en arrancar y va lento.",
     "Disco mecánico degradado o demasiados programas al inicio.",
     "1. Revisar el estado SMART del disco.\n2. Quitar programas del inicio.\n3. Si el disco está degradado, clonar a un SSD.",
     ""),
    ("Telefonía", "Teléfono IP sin tono", "El teléfono del puesto no da tono.",
     "Cable de red suelto o extensión sin registrar en la centralita.",
     "1. Comprobar el cable y la alimentación PoE del puerto.\n2. Ver en la centralita si la extensión está registrada.\n3. Reiniciar el teléfono y volver a registrarlo.",
     "Comprueba que el cable de red del teléfono está bien conectado y desenchúfalo y enchúfalo. Si sigue sin tono, avísanos."),
]


class Reloj:
    """Hora simulada: dentro de ``en(momento)`` los servicios toman ese momento como «ahora» y todo lo que se crea queda con
    esa fecha (columna ``creado``). Así se generan días pasados con el código de siempre."""

    MODULOS = (svc, asvc, it, marcas, conocimiento, documentacion, tiempo, conflictos)

    def __init__(self, db):
        self.db = db
        self.momento: datetime | None = None
        event.listen(db, "before_flush", self._fechar)

    def cerrar(self) -> None:
        event.remove(self.db, "before_flush", self._fechar)

    def _fechar(self, sesion, _contexto, _instancias) -> None:
        if self.momento is None:
            return
        for obj in sesion.new:
            if isinstance(obj, Fichaje):
                continue  # la jornada lleva su propia cadena de huellas
            if hasattr(obj, "creado"):
                obj.creado = self.momento
            if isinstance(obj, Notificacion):
                obj.enviar_desde, obj.enviada, obj.leida = self.momento, True, True

    @contextmanager
    def en(self, momento: datetime):
        anteriores = {m: m.ahora for m in self.MODULOS}
        self.momento = momento
        for m in self.MODULOS:
            m.ahora = lambda momento=momento: momento
        try:
            yield
            self.db.flush()
        finally:
            for m, f in anteriores.items():
                m.ahora = f
            self.momento = None


def firma_png(rnd: random.Random, nombre: str) -> bytes:
    """Una firma dibujada (trazo continuo con rúbrica), como la que se hace con el dedo en la pantalla del móvil."""
    import math

    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (840, 300), (255, 255, 255, 0))
    d = ImageDraw.Draw(im)
    tinta = (22, 38, 92, 255)
    letras = max(5, min(12, len(nombre.replace(" ", ""))))
    fase, alto = rnd.uniform(0, math.pi), rnd.uniform(38, 58)
    puntos = []
    for i in range(letras * 14):
        x = 60 + i * (560 / (letras * 14))
        y = 165 - abs(math.sin(i / 14 * math.pi + fase)) * alto * (0.6 + 0.4 * math.sin(i / 9)) + math.sin(i / 3.1) * 9
        puntos.append((x, y))
    d.line(puntos, fill=tinta, width=7, joint="curve")
    # Rúbrica: lazo final y subrayado.
    cx, cy = puntos[-1]
    lazo = [(cx + 40 * math.cos(a / 10) - 20, cy + 26 * math.sin(a / 10) + 18) for a in range(0, 63)]
    d.line([puntos[-1]] + lazo, fill=tinta, width=6, joint="curve")
    d.line([(70, 222), (420, 214), (700, 226)], fill=tinta, width=5, joint="curve")
    im = im.resize((420, 150), Image.LANCZOS)
    salida = io.BytesIO()
    im.save(salida, format="PNG")
    return salida.getvalue()


def generar(db, t: Tenant, semilla: int = 19, dias: int = DIAS) -> dict:
    """Crea la actividad de los últimos ``dias`` días (y la agenda de las dos semanas siguientes). Devuelve un resumen."""
    rnd = random.Random(semilla)
    zona = ZoneInfo(t.zona_horaria or "Europe/Madrid")
    ahora = datetime.now(timezone.utc)
    hoy = ahora.astimezone(zona).date()
    es_it = t.tipo == "it_interno"
    reloj = Reloj(db)
    try:
        return _generar(db, t, rnd, zona, ahora, hoy, es_it, reloj, dias)
    finally:
        reloj.cerrar()


def _momento(dia: date, hora: float, zona) -> datetime:
    h = int(hora)
    return datetime.combine(dia, time(h, int((hora - h) * 60)), zona).astimezone(timezone.utc)


def _en_horario(momento: datetime, zona, rnd: random.Random) -> datetime:
    """El trabajo del equipo cae en horario laboral (lunes a viernes de 8:00 a 18:30): lo que saldría de noche o en fin de
    semana pasa al siguiente día laborable por la mañana."""
    local = momento.astimezone(zona)
    if local.weekday() < 5 and 8 <= local.hour + local.minute / 60 < 18.5:
        return momento
    dia = local.date() + timedelta(days=0 if local.hour < 8 else 1)
    while dia.weekday() >= 5:
        dia += timedelta(days=1)
    return _momento(dia, rnd.uniform(8.1, 10.5), zona)


def _generar(db, t, rnd, zona, ahora, hoy, es_it, reloj, dias) -> dict:
    def usuarios(*roles):
        return list(db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.activo.is_(True), Usuario.rol.in_(roles))
                               .order_by(Usuario.nombre)).scalars())

    gestion = usuarios("admin", "coordinador")
    coord = next((u for u in gestion if u.rol == "coordinador"), gestion[0])
    tecnicos = usuarios("tecnico", "supervisor")
    if not tecnicos:
        return {}
    grupos = {g.nombre: g for g in db.execute(select(Grupo).where(Grupo.tenant_id == t.id)).scalars()}
    miembros: dict = {}
    for m in db.execute(select(GrupoMiembro).where(GrupoMiembro.tenant_id == t.id)).scalars():
        miembros.setdefault(m.grupo_id, []).append(m.usuario_id)
    por_id = {u.id: u for u in tecnicos}
    contactos = [c for c in db.execute(select(Contacto).where(Contacto.tenant_id == t.id, Contacto.activo.is_(True),
                                                              Contacto.empresa_id.is_not(None))).scalars()]
    empresas = {e.id: e for e in db.execute(select(Empresa).where(Empresa.tenant_id == t.id)).scalars()}
    categorias = {c.nombre: c for c in db.execute(select(Categoria).where(Categoria.tenant_id == t.id)).scalars()}
    externa = db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == t.id, EmpresaExterna.tipo == "empresa")).scalars().first()
    tec_externo = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol == "externo_tecnico")).scalars().first()
    catalogo = CATALOGO_IT if es_it else CATALOGO_SOPORTE
    limite = ahora - timedelta(minutes=10)  # nada en el futuro
    hechos: list[tuple[Ticket, str, bool, datetime | None]] = []  # (ticket, categoría, ¿presencial?, resuelto en)

    def tecnico_para(grupo: str) -> Usuario:
        ids = [i for i in miembros.get(grupos[grupo].id, []) if i in por_id] if grupo in grupos else []
        return por_id[rnd.choice(ids)] if ids else rnd.choice(tecnicos)

    for atras in range(dias, -1, -1):
        dia = hoy - timedelta(days=atras)
        laborable = dia.weekday() < 5
        n = rnd.randint(6, 10) if laborable else rnd.randint(0, 2)
        for _ in range(n):
            hora = rnd.uniform(8.0, 18.5) if laborable else rnd.uniform(10.0, 13.0)
            t0 = _momento(dia, hora, zona)
            if t0 > limite - timedelta(minutes=40):
                continue
            asunto, cuerpo, cat, tipo, grupo, presencial = rnd.choice(catalogo)
            c = rnd.choice(contactos)
            origen = rnd.choices(("portal", "correo", "telefono"), (45, 35, 20))[0]
            with reloj.en(t0):
                tk = svc.crear_ticket(db, t, asunto=asunto, cuerpo=cuerpo, origen=origen, contacto=c, tipo=tipo,
                                      grupo_id=grupos[grupo].id if grupo in grupos else None, creado_por=coord if origen == "telefono" else None,
                                      avisar_cliente=False, categoria_id=categorias[cat].id if cat in categorias else None,
                                      impacto=rnd.choice(("puedo_trabajar", "me_limita", "me_limita", "no_puedo_trabajar")) if origen == "portal" else None)
            resuelto = _recorrido(db, t, tk, c, cat, atras, t0, limite, rnd, reloj, tecnico_para(grupo), coord)
            hechos.append((tk, cat, presencial, resuelto))

    asistencias = _asistencias(db, t, rnd, zona, hoy, limite, reloj, hechos, tecnicos, coord, externa, tec_externo, empresas)
    citas = _agenda(db, t, rnd, zona, hoy, tecnicos + [u for u in gestion if u.rol == "coordinador"], coord, empresas, es_it)
    pedidos = _pedidos(db, t, rnd, zona, hoy, limite, reloj, hechos, coord, empresas)
    articulos = _conocimiento(db, t, rnd, reloj, hechos, tecnicos)
    _avisos(db, t, rnd, hechos, ahora)
    _auditoria(db, t, rnd, zona, hoy, limite, dias)
    _fijos_en_horario(db, t, zona, rnd, ahora)
    _agenda_en_horario(db, t, zona, rnd)
    db.flush()
    return {"tickets": len(hechos), "asistencias": asistencias, "citas": citas, "pedidos": pedidos, "articulos": articulos}


def _recorrido(db, t, tk, c, cat, atras, t0, limite, rnd, reloj, tec, coord) -> datetime | None:
    """Vida del ticket según su antigüedad. Devuelve cuándo se resolvió (o None si sigue abierto)."""
    paso = t0
    zona = ZoneInfo(t.zona_horaria or "Europe/Madrid")
    # La mayoría se atienden con agilidad (así caben en el plazo de las prioridades altas, de 2 a 4 horas); el resto, a su ritmo.
    agil = rnd.random() < 0.85

    def siguiente(minimo: int, maximo: int) -> datetime | None:
        nonlocal paso
        if agil:
            maximo = max(minimo, maximo // 4)
        nuevo = _en_horario(paso + timedelta(minutes=rnd.randint(minimo, maximo)), zona, rnd)
        if nuevo >= limite:
            return None
        paso = nuevo
        return paso

    # El reparto automático del grupo (por carga o por turnos) puede haberlo asignado ya al crearlo.
    auto = db.get(Usuario, tk.asignado_id) if tk.asignado_id else None
    if auto is not None:
        tec = auto
    elif atras <= 1 and rnd.random() < 0.3:
        return None  # hoy y ayer quedan algunos sin asignar en la cola
    if siguiente(4, 45) is None:
        return None
    if auto is None:
        with reloj.en(paso):
            svc.asignar(db, t, tk, tec, actor=coord, avisar=False)
    if siguiente(5, 80) is None:
        return None
    with reloj.en(paso):
        svc.responder(db, t, tk, rnd.choice(RESPUESTAS_EQUIPO), usuario=tec, avisar=False)
    trabajado = rnd.choice((15, 20, 30, 45, 60, 90))
    inicio = paso
    if siguiente(trabajado, trabajado + 20) is not None:
        db.add(RegistroTiempo(tenant_id=t.id, ticket_id=tk.id, usuario_id=tec.id, inicio=inicio, fin=inicio + timedelta(minutes=trabajado),
                              minutos=trabajado, estado="confirmado" if atras >= 1 else "pendiente", origen=rnd.choice(("cronometro", "manual")),
                              nota=rnd.choice(("Diagnóstico", "Revisión remota", "Configuración", "Prueba con la persona", "")),
                              confirmado_en=inicio + timedelta(hours=8) if atras >= 1 else None))
    if rnd.random() < 0.5 and siguiente(20, 300) is not None:
        with reloj.en(paso):
            svc.responder(db, t, tk, rnd.choice(RESPUESTAS_CONTACTO), contacto=c, origen=tk.origen if tk.origen != "telefono" else "portal",
                          avisar=False)
    if rnd.random() < 0.25 and siguiente(10, 120) is not None:
        with reloj.en(paso):
            svc.responder(db, t, tk, rnd.choice(NOTAS_INTERNAS), usuario=tec, interno=True, avisar=False)
    destino = rnd.random()
    if atras >= 2 and destino < 0.82 or atras < 2 and destino < 0.35:
        # La mayoría se resuelven dentro del plazo (SLA) de su prioridad; el resto, más tarde (el informe enseña los dos casos).
        # Ventana: hasta el vencimiento, sin pasar de las 18:25 de ese día (los 24×7 vencen de noche y el equipo no trabaja de noche).
        hueco = None
        if tk.vence_resolucion:
            hueco = min(tk.vence_resolucion - timedelta(minutes=10),
                        datetime.combine(paso.astimezone(zona).date(), time(18, 25), zona)) - paso
        en_plazo = None
        if hueco is not None and hueco > timedelta(minutes=25) and rnd.random() < 0.85:
            en_plazo = _en_horario(paso + timedelta(minutes=rnd.randint(20, int(hueco.total_seconds() // 60))), zona, rnd)
        if en_plazo is not None and en_plazo <= tk.vence_resolucion and en_plazo < limite:
            paso = en_plazo
        elif siguiente(60, 60 * 30 if atras >= 2 else 240) is None:
            return None
        with reloj.en(paso):
            if rnd.random() < 0.5:
                svc.resolver(db, t, tk, tec, "resumen", RESUMENES.get(cat, "Solucionado y comprobado."))
            else:
                svc.resolver(db, t, tk, tec, "encuesta")
                if rnd.random() < 0.65:
                    tk.satisfaccion, tk.satisfaccion_comentario = rnd.choice(VALORACIONES)
        resuelto = paso
        # Alguna reapertura: la persona contesta que sigue igual (asunto en rojo en la lista).
        if rnd.random() < 0.06 and siguiente(60, 600) is not None:
            with reloj.en(paso):
                svc.responder(db, t, tk, "Ha vuelto a pasar esta mañana.", contacto=c, origen="portal", avisar=False)
            return None
        # Cerrados solos a los días (cierre automático).
        if atras >= 5 and rnd.random() < 0.8:
            cierre = resuelto + timedelta(days=3)
            if cierre < limite:
                with reloj.en(cierre):
                    svc.cambiar_estado(db, t, tk, "cerrado", None, avisar_cliente=False)
        return resuelto
    if destino < 0.92 and siguiente(30, 200) is not None:
        with reloj.en(paso):
            if rnd.random() < 0.6:
                svc.cambiar_estado(db, t, tk, "pendiente", tec, avisar_cliente=False,
                                   motivo=rnd.choice(("Que nos confirme si sigue pasando tras reiniciar", "Que nos diga a qué hora le viene bien la conexión remota",
                                                      "Que nos envíe una captura del error")))
            else:
                svc.cambiar_estado(db, t, tk, "tercero", tec, avisar_cliente=False,
                                   motivo=rnd.choice(("Respuesta del proveedor de la línea", "Pieza pedida al fabricante", "Revisión del fabricante del programa")))
    return None


def _asistencias(db, t, rnd, zona, hoy, limite, reloj, hechos, tecnicos, coord, externa, tec_externo, empresas) -> int:
    """Hechas (parte firmado; la mitad validadas) para los presenciales resueltos y previstas para los próximos días."""
    n = 0
    candidatos = [(tk, r) for tk, _cat, presencial, r in hechos if presencial and r is not None and tk.empresa_id]
    for tk, resuelto in candidatos[:9]:
        empresa = empresas.get(tk.empresa_id)
        contacto = db.get(Contacto, tk.contacto_id) if tk.contacto_id else None
        propio = rnd.random() < 0.7 or externa is None or tec_externo is None
        ejecutor = db.get(Usuario, tk.asignado_id) if propio and tk.asignado_id else (tec_externo if not propio else rnd.choice(tecnicos))
        llegada = resuelto - timedelta(minutes=rnd.randint(70, 150))
        local = llegada.astimezone(zona)
        if local.weekday() >= 5 or not 8.5 <= local.hour + local.minute / 60 <= 16.5:
            dia = local.date()
            while dia.weekday() >= 5 or _momento(dia, 9, zona) >= resuelto:
                dia -= timedelta(days=1)
            llegada = _momento(dia, rnd.choice((9, 9.5, 10, 11, 12)), zona)
        llegada = max(llegada, tk.creado + timedelta(minutes=20))
        # Se pide después de abrir el ticket y antes de ir, en horario (antes salía «Asistencia pedida» de madrugada).
        pedida = _hacia_atras_en_horario(llegada - timedelta(minutes=rnd.randint(30, 180)), zona, rnd)
        if not tk.creado < pedida < llegada:
            pedida = tk.creado + min(timedelta(minutes=10), (llegada - tk.creado) / 2)
        with reloj.en(pedida):
            a = asvc.crear(db, t, tk, coord, externa=None if propio else externa, ejecutor=ejecutor, modalidad="presencial",
                           fecha=llegada, duracion=60, direccion=empresa.direccion if empresa else "", persona=contacto.nombre if contacto else "",
                           telefono=contacto.telefono if contacto else "", instrucciones=f"Revisar en el sitio: {tk.asunto.lower()}.")
            a.estado, a.aceptada_en = "aceptada", reloj.momento
        minutos = min(rnd.choice((35, 45, 60, 75, 90)), max(20, int((resuelto - llegada).total_seconds() // 60) - 5))
        a.llegada_en, a.salida_en, a.minutos = llegada, llegada + timedelta(minutes=minutos), minutos
        a.km = rnd.choice((8, 12, 18, 24, 32, 46))
        a.trabajo_realizado = RESUMENES.get(next((c for x, c, _p, _r in hechos if x is tk), ""), "Revisado y solucionado en el sitio.")
        a.materiales = rnd.choice(("Ninguno", "Latiguillo de red", "Fuente de alimentación", "Ninguno"))
        with reloj.en(a.salida_en):
            asvc.firmar(db, t, a, tk, firma_png(rnd, contacto.nombre if contacto else "Firma"), contacto.nombre if contacto else "Responsable")
            asvc.sincronizar_cita(db, a, tk)
        if rnd.random() < 0.5 and a.salida_en + timedelta(days=1) < limite:
            with reloj.en(a.salida_en + timedelta(days=1, hours=1)):
                asvc.validar(db, t, a, tk, coord)
        n += 1
    # Previstas: los abiertos más recientes que necesitan ir.
    abiertos = [tk for tk, _cat, presencial, r in hechos if presencial and r is None and tk.empresa_id and tk.estado in ("abierto", "nuevo")]
    for i, tk in enumerate(abiertos[-4:]):
        empresa = empresas.get(tk.empresa_id)
        contacto = db.get(Contacto, tk.contacto_id) if tk.contacto_id else None
        dia = hoy + timedelta(days=1 + i)
        while dia.weekday() >= 5:
            dia += timedelta(days=1)
        fecha = _momento(dia, rnd.choice((9, 10, 11.5, 16)), zona)
        externa_aqui = i == 1 and externa is not None
        pedida = _hacia_atras_en_horario(limite - timedelta(minutes=rnd.randint(30, 600)), zona, rnd)
        with reloj.en(max(pedida, tk.creado + timedelta(minutes=10))):
            a = asvc.crear(db, t, tk, coord, externa=externa if externa_aqui else None,
                           ejecutor=None if externa_aqui else (db.get(Usuario, tk.asignado_id) if tk.asignado_id else rnd.choice(tecnicos)),
                           modalidad="presencial", fecha=fecha, duracion=rnd.choice((60, 90, 120)),
                           direccion=empresa.direccion if empresa else "", persona=contacto.nombre if contacto else "",
                           telefono=contacto.telefono if contacto else "", instrucciones=f"Revisar en el sitio: {tk.asunto.lower()}.")
            asvc.sincronizar_cita(db, a, tk)
        n += 1
    return n


def _agenda(db, t, rnd, zona, hoy, gente, coord, empresas, es_it) -> int:
    """Citas del equipo en los últimos diez días y las dos próximas semanas (la vista de mes se ve llena)."""
    sitios = [e.nombre for e in empresas.values() if e.activo] or [t.nombre]
    titulos = (["Revisión preventiva · {s}", "Inventario de equipos · {s}", "Reunión de seguimiento · {s}", "Formación de Microsoft 365 · {s}",
                "Cambio de equipos · {s}", "Revisión de la wifi · {s}"] if not es_it else
               ["Revisión preventiva · {s}", "Inventario de equipos · {s}", "Reunión con el responsable · {s}", "Formación del personal · {s}",
                "Cambio de equipos · {s}", "Revisión de la wifi · {s}"])
    n = 0
    for u in gente:
        for desplaza in range(-DIAS, 15):
            dia = hoy + timedelta(days=desplaza)
            if dia.weekday() >= 5 or rnd.random() < 0.45:
                continue
            for _ in range(rnd.choice((1, 1, 2))):
                inicio = _momento(dia, rnd.choice((8.5, 9, 10, 11, 12, 15, 16)), zona)
                sitio = rnd.choice(sitios)
                db.add(Cita(tenant_id=t.id, usuario_id=u.id, titulo=rnd.choice(titulos).format(s=sitio)[:160], inicio=inicio,
                            fin=inicio + timedelta(minutes=rnd.choice((30, 60, 60, 90, 120))), lugar=sitio, creado_por_id=coord.id,
                            avisado=desplaza < 0))
                n += 1
    return n


def _hacia_atras_en_horario(momento: datetime, zona, rnd: random.Random) -> datetime:
    """Como _en_horario, pero hacia atrás (al mismo día por la mañana o al laborable anterior): nunca cae en el futuro."""
    local = momento.astimezone(zona)
    if local.weekday() < 5 and 8 <= local.hour + local.minute / 60 < 18.5:
        return momento
    dia = local.date() - timedelta(days=1 if local.hour < 8 else 0)
    while dia.weekday() >= 5:
        dia -= timedelta(days=1)
    return _momento(dia, rnd.uniform(8.5, 12.0), zona)


def _repartir(paso: datetime, cierre: datetime, restantes: int) -> datetime:
    """Siguiente hora cuando quedan «restantes» mensajes por colocar entre «paso» y «cierre». Sin hueco, un segundo más: antes
    era al menos un minuto por mensaje y, con la demo cargada a primera hora (8:10-10:30) y un mensaje ya cerca de «ahora», los
    siguientes caían en el futuro (prueba test_demo_conserva_cuentas_y_diez_dias, 20/10/2026 a las 08:59)."""
    hueco = cierre - paso
    return paso + hueco / restantes if hueco > timedelta(seconds=restantes) else paso + timedelta(seconds=1)


def _fijos_en_horario(db, t, zona, rnd, ahora) -> None:
    """Los tickets de la parte fija de la demo (scripts/demo.py) tienen la apertura a cualquier hora y todos sus mensajes a la
    hora de la carga (se veía «Abierta 05:44» y la conversación entera a las 20:44 en el informe). Se pasan al horario laboral
    y los mensajes se reparten uno tras otro desde la apertura, sin llegar al futuro. Los de la actividad ya van con su hora."""
    tope = ahora - timedelta(minutes=2)
    for tk in db.execute(select(Ticket).where(Ticket.tenant_id == t.id)).scalars():
        msgs = list(db.execute(select(Mensaje).where(Mensaje.ticket_id == tk.id).order_by(Mensaje.creado)).scalars())
        # Los de la actividad tienen su primer mensaje justo a la hora de apertura (reloj simulado); los fijos, no.
        # Los creados «ahora» por reiniciar_demo (cargada de noche) también se pasan al horario.
        local = tk.creado.astimezone(zona)
        de_noche = not 8 <= local.hour + local.minute / 60 < 18.5
        if not msgs or (any(abs(m.creado - tk.creado) < timedelta(minutes=1) for m in msgs) and not de_noche):
            continue
        carga = [m for m in msgs if m.creado >= msgs[-1].creado - timedelta(minutes=5)]
        tk.creado = _hacia_atras_en_horario(tk.creado, zona, rnd)
        orden = [carga[0]] + [m for m in msgs if m not in carga] + carga[1:]
        orden[0].creado = paso = tk.creado
        for i, m in enumerate(orden[1:], start=1):
            nuevo = _en_horario(paso + timedelta(minutes=rnd.randint(15, 150)), zona, rnd)
            if nuevo >= tope:
                # No cabe en otro día: el resto, repartido en lo que queda de esa jornada (hasta las 18:25 o hasta ahora).
                cierre = min(tope, datetime.combine(paso.astimezone(zona).date(), time(18, 25), zona))
                nuevo = _repartir(paso, cierre, len(orden) - i + 1)
            m.creado = paso = nuevo
        respuesta = next((m.creado for m in orden if m.autor_usuario_id and m.tipo == "publico"), None)
        if respuesta is not None:
            tk.primera_respuesta_en = respuesta
        if tk.resuelto_en is not None:
            tk.resuelto_en = paso
        tk.actualizado = paso
        svc.aplicar_sla(db, t, tk, desde=tk.creado)
    for r in db.execute(select(RegistroTiempo).where(RegistroTiempo.tenant_id == t.id)).scalars():
        nuevo = _hacia_atras_en_horario(r.inicio, zona, rnd)
        if nuevo != r.inicio:
            r.inicio, r.fin = nuevo, nuevo + (r.fin - r.inicio) if r.fin else None


def _agenda_en_horario(db, t, zona, rnd) -> None:
    """La parte fija de la demo pone algunas citas y asistencias a «ahora + N horas»: si se carga por la tarde caían de noche o
    en fin de semana. Se pasan al horario laboral (las asistencias ya hechas sin firma dibujada recalculan su huella)."""
    def mover(momento: datetime) -> datetime:
        local = momento.astimezone(zona)
        if local.weekday() < 5 and 8 <= local.hour < 18:
            return momento
        dia = local.date()
        while dia.weekday() >= 5:
            dia += timedelta(days=1)
        return _momento(dia, rnd.choice((9, 10, 11, 12, 16)), zona)

    for a in db.execute(select(Asistencia).where(Asistencia.tenant_id == t.id)).scalars():
        tk = db.get(Ticket, a.ticket_id)
        if a.estado in ("propuesta", "aceptada") and a.fecha_prevista:
            a.fecha_prevista = mover(a.fecha_prevista)
            asvc.sincronizar_cita(db, a, tk)
        elif a.llegada_en and not a.firma_ruta:
            nueva = mover(a.llegada_en)
            if nueva != a.llegada_en:
                dif = nueva - a.llegada_en
                a.llegada_en += dif
                a.salida_en = a.salida_en + dif if a.salida_en else None
                a.firmado_en = a.firmado_en + dif if a.firmado_en else None
                a.fecha_prevista = a.llegada_en
                if a.huella:
                    a.huella = asvc.huella_parte(a, tk, "")
                asvc.sincronizar_cita(db, a, tk)
    for c in db.execute(select(Cita).where(Cita.tenant_id == t.id, Cita.asistencia_id.is_(None))).scalars():
        nueva = mover(c.inicio)
        if nueva != c.inicio:
            c.fin, c.inicio = nueva + (c.fin - c.inicio), nueva


def _pedidos(db, t, rnd, zona, hoy, limite, reloj, hechos, coord, empresas) -> int:
    """Pedidos de material repartidos en los días, en distintos estados."""
    admin = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.rol.in_(("administracion", "admin")))
                       .order_by(Usuario.rol.desc())).scalars().first() or coord
    lista = [("Tóner para la impresora", [(2, "Tóner negro de alta capacidad", "")], "material"),
             ("Cambio del disco del equipo lento", [(1, "Disco SSD 1 TB", ""), (1, "Adaptador de 2,5\"", "")], "ampliacion"),
             ("Teclado y ratón nuevos", [(1, "Teclado y ratón inalámbricos", "")], "material"),
             ("Monitor adicional para el puesto", [(1, "Monitor 27\" con USB-C", "monitor")], "equipo_nuevo"),
             ("Punto de acceso para ampliar la wifi", [(1, "Punto de acceso wifi 6", "red"), (1, "Inyector PoE", "")], "material")]
    n = 0
    candidatos = [tk for tk, _c, _p, _r in hechos if tk.empresa_id][::3]
    for i, (descripcion, lineas, motivo) in enumerate(lista):
        if i >= len(candidatos):
            break
        tk = candidatos[i]
        empresa = empresas.get(tk.empresa_id)
        # Cada paso en horario laboral (antes salían presupuestos a las 6:45 o aceptaciones a las 20:43) y nunca en el futuro.
        base = _en_horario(tk.creado + timedelta(hours=2), zona, rnd)
        if base >= limite:
            continue
        with reloj.en(base):
            p = it.crear_pedido(db, t, coord, empresa, contacto=db.get(Contacto, tk.contacto_id) if tk.contacto_id else None, ticket=tk,
                                motivo=motivo, descripcion=descripcion, lineas=lineas)
        fase = i % 4
        presupuesto = _en_horario(base + timedelta(hours=20), zona, rnd)
        aceptado = _en_horario(presupuesto + timedelta(hours=rnd.randint(2, 6)), zona, rnd)
        pedido = _en_horario(aceptado + timedelta(hours=rnd.randint(1, 3)), zona, rnd)
        if fase >= 1 and presupuesto < limite:
            with reloj.en(presupuesto):
                it.presupuestar(db, t, p, f"P-{hoy.year}-{140 + i:04d}", admin)
            if fase >= 2 and aceptado < limite:
                with reloj.en(aceptado):
                    it.aceptar(db, t, p, "Responsable", aceptado - timedelta(minutes=rnd.randint(20, 60)), admin)
                if fase >= 3 and pedido < limite:
                    with reloj.en(pedido):
                        it.pedir(db, t, p, "Distribuciones Informáticas del Atlántico", f"PC-{56000 + i}", hoy + timedelta(days=2), admin)
        n += 1
    return n


def _conocimiento(db, t, rnd, reloj, hechos, tecnicos) -> int:
    """Artículos escritos por el equipo a partir de tickets resueltos: unos solo internos y otros también para mostrar."""
    n = 0
    for cat, titulo, sintomas, causa, interna, mostrar in ARTICULOS:
        origen = next(((tk, r) for tk, c, _p, r in hechos if c == cat and r is not None), None)
        if origen is None:
            continue
        tk, resuelto = origen
        autor = db.get(Usuario, tk.asignado_id) if tk.asignado_id else rnd.choice(tecnicos)
        with reloj.en(resuelto + timedelta(minutes=40)):
            a = ArticuloConocimiento(tenant_id=t.id, titulo=titulo, sintomas=sintomas, causa=causa, solucion=interna, solucion_mostrar=mostrar,
                                     categoria=cat, estado="publicado", publico=bool(mostrar), origen="ticket", ticket_origen_id=tk.id,
                                     creado_por_id=autor.id, revisado_por_id=autor.id)
            db.add(a)
            db.flush()
            conocimiento.marcar_resultado(db, tk, a, "sirvio", autor)
        # Después ha servido en otros tickets parecidos.
        for otro, c, _p, r in hechos:
            if c == cat and otro is not tk and r is not None and r > resuelto and rnd.random() < 0.6:
                with reloj.en(r - timedelta(minutes=10)):
                    conocimiento.marcar_resultado(db, otro, a, "sirvio" if rnd.random() < 0.85 else "no_sirvio",
                                                  db.get(Usuario, otro.asignado_id) if otro.asignado_id else autor)
                a.ultima_vez = r
        n += 1
    return n


def _avisos(db, t, rnd, hechos, ahora) -> None:
    """Avisos del equipo: asignaciones y respuestas; los de las últimas horas, sin leer."""
    for tk, _cat, _p, _r in hechos:
        if not tk.asignado_id:
            continue
        reciente = (ahora - tk.creado) < timedelta(hours=20)
        db.add(Notificacion(tenant_id=t.id, usuario_id=tk.asignado_id, titulo=f"Te han asignado el ticket {tk.codigo}", texto=tk.asunto[:500],
                            enlace=f"/tickets/{tk.numero}", leida=not reciente, enviada=True, enviar_desde=tk.creado, creado=tk.creado))


def _auditoria(db, t, rnd, zona, hoy, limite, dias) -> None:
    """Accesos de cada día laborable (personal) y algunos del portal, con su IP, para que la auditoría tenga historia."""
    gente = list(db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.activo.is_(True), Usuario.password_hash.is_not(None))).scalars())
    for atras in range(dias, -1, -1):
        dia = hoy - timedelta(days=atras)
        if dia.weekday() >= 5:
            continue
        for u in gente:
            if u.rol in ("cliente", "it_interino") and rnd.random() < 0.6:
                continue
            momento = _momento(dia, rnd.uniform(7.9, 9.2) if u.rol not in ("cliente", "it_interino") else rnd.uniform(9, 17), zona)
            if momento >= limite:
                continue
            ip = f"83.{rnd.randint(40, 60)}.{rnd.randint(1, 250)}.{rnd.randint(1, 250)}"
            db.add(Auditoria(tenant_id=t.id, usuario_id=u.id, usuario_nombre=u.nombre, accion="acceso", detalle={}, ip=ip, creado=momento))
            if u.rol in ("admin", "coordinador") and rnd.random() < 0.3:
                db.add(Auditoria(tenant_id=t.id, usuario_id=u.id, usuario_nombre=u.nombre, accion=rnd.choice(("ticket_asignado", "ticket_modificado", "grupos_cambiados")),
                                 objeto="ticket", detalle={}, ip=ip, creado=momento + timedelta(minutes=rnd.randint(20, 300))))
