"""Diez días de actividad de la demo MULTIEMPRESA contados como en una empresa de verdad (0.27.0, petición del usuario,
21/10/2026: «a cada paso veo más chapuzas… más interacción entre los personajes existentes y coherencia laboral»).

Sustituye a scripts/demo_actividad.py en las empresas multiempresa (IT interno queda parado y sigue con aquel). En vez de
frases sueltas al azar, cada ticket sigue un GUION con su conversación entera:

- Quién pide: un contacto de la empresa a la que le pasa eso (el datáfono, en la ferretería o el hotel; el certificado,
  en la asesoría o la clínica…). Los que no tienen portal escriben por correo o llaman (y lo registra Laura).
- Quién lo atiende: el técnico habitual del cliente si es de su grupo (Ana: ferretería y hotel; Javier: clínica y
  asesoría) o el otro del grupo; el supervisor (Carlos) entra en lo complicado.
- Los personajes se hablan: Laura prioriza, reasigna y atiende los escalados; Carlos ayuda y revisa; Ana y Javier se
  consultan en notas internas; Rosa (Administración) presupuesta, compra y atiende lo que es suyo; TecnoCanarias hace las
  instalaciones; el IT del hotel y de la asesoría aporta lo que sabe; el cliente contesta con sentido y aprueba los pedidos.
- Horario laboral de verdad: de lunes a viernes de 8:15 a 17:00 (como sus fichajes), nada en festivos (los de la política
  de plazos, p. ej. el 12/10), visitas con hueco libre en la agenda de quien va y nunca a la hora de comer.
- La agenda (citas azules) sale del trabajo: reunión de los lunes, revisión de plazos de los viernes, mantenimientos
  preventivos de cada cliente con su técnico, entrega del proyecto, cambio del disco con el proveedor, formación,
  llamadas de seguimiento de lo que espera y conexiones remotas, cada una con su ticket o sus notas. Nada se pisa.
- Además: nóminas del mes pasado enviadas por Administración, y dos reclamaciones de clientes (escalados externos), una
  respondida y otra pendiente.

Nada se envía: los correos generados se marcan como no enviados al final de la carga y los avisos, como ya entregados.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select

from app.modelos import (
    ArticuloConocimiento, Asistencia, Auditoria, Categoria, Cita, Contacto, Empresa, EmpresaExterna, Grupo, GrupoMiembro,
    Mensaje, Notificacion, PoliticaSla, RegistroTiempo, Tenant, Ticket, Usuario,
)
from app.servicios import asistencias as asvc
from app.servicios import conocimiento, documentacion, it, marcas, reclamaciones, tiempo
from app.servicios import tickets as svc
from app.servicios.sla import festivos as leer_festivos
from scripts.demo_actividad import ARTICULOS, Reloj, _repartir, firma_png

DIAS = 10
JORNADA = (8.25, 17.0)  # el equipo ficha de 8:00-8:20 a 17:00-17:40
COMIDA = (13.5, 14.75)
FESTIVOS: set[date] = set()

EMPRESAS = {"FE": "Ferretería La Laguna S.L.", "CL": "Clínica Dental Atlántico", "AS": "Asesoría Teide", "HO": "Hotel Puerto Azul"}
HABITUAL = {"FE": "Ana Rodríguez", "HO": "Ana Rodríguez", "CL": "Javier Díaz", "AS": "Javier Díaz"}
KM = {"FE": 22, "CL": 6, "AS": 4, "HO": 72}  # ida y vuelta desde la oficina de Santa Cruz
# Más personas de cada cliente (las de demo.py son dos por empresa): sin portal, escriben por correo o llaman.
CONTACTOS_EXTRA = {"FE": [("Rubén Morales", "Encargado de almacén", "almacen")], "CL": [("Isabel Medina", "Odontóloga", "isabel"),
                   ("Raquel Díaz", "Recepción", "recepcion")], "AS": [("Miguel Suárez", "Asesor laboral", "miguel")],
                   "HO": [("Sonia Pérez", "Jefa de recepción", "recepcion"), ("Tomás Gil", "Jefe de mantenimiento", "mantenimiento")]}
PERSONAS_NUEVAS = ["Marta Cabrera", "Raúl Febles", "Carla Expósito", "Iván Perdomo", "Nerea Gil"]
ARCHIVOS = ["Previsión de tesorería 2026.xlsx", "Pedidos a proveedores octubre.xlsx", "Cuadrante de turnos.xlsx", "Inventario de almacén.xlsx"]


class Fmt(dict):
    def __missing__(self, clave):
        return ""


@dataclass
class Guion:
    clave: str
    asunto: str
    cuerpo: str
    categoria: str
    tipo: str
    grupo: str
    donde: tuple
    pasos: tuple
    resumen: str
    impacto: str | None = "me_limita"
    pedido: tuple | None = None  # (motivo, descripción, [(unidades, línea, tipo de equipo)])
    articulo: str = ""
    encuesta: bool = False
    unico: bool = False
    origen: str = ""


TODAS = ("FE", "CL", "AS", "HO")
GUIONES = [
    Guion("outlook", "Outlook pide la contraseña continuamente", "Desde esta mañana Outlook no para de pedirme la contraseña y no descarga el correo.",
          "Correo y Microsoft 365", "incidencia", "Sistemas", TODAS, (
              ("tec", "pub", "Buenos días, {cont}. ¿Ha cambiado la contraseña de su cuenta en los últimos días? Si es así, el equipo puede tener guardada la antigua."),
              ("cont", "pub", "Sí, la cambié el viernes porque me avisó de que caducaba."),
              ("tec", "nota", "Credenciales antiguas en el Administrador de credenciales de Windows. Lo borro en remoto."),
              ("tec", "tiempo", (20, "Revisión remota del perfil de Outlook")),
              ("tec", "pub", "Hemos borrado la contraseña antigua que guardaba el equipo. Al abrir Outlook se la pedirá una sola vez. ¿Nos confirma si ya descarga el correo?"),
              ("cont", "pub", "Confirmado, ya me llega todo. Muchas gracias."),
              ("tec", "resolver", "")),
          "Se borraron las credenciales antiguas guardadas en el equipo tras el cambio de contraseña; Outlook vuelve a sincronizar el correo.",
          articulo="Correo y Microsoft 365"),
    Guion("impresora_blanco", "La impresora saca las hojas en blanco", "La multifunción de la oficina saca las hojas en blanco aunque el tóner está recién cambiado.",
          "Impresoras", "incidencia", "Sistemas", ("FE", "CL", "AS"), (
              ("tec", "pub", "Hola, {cont}. ¿Puede imprimir la página de configuración desde el panel de la impresora (Menú › Informes) y decirnos si también sale en blanco?"),
              ("cont", "pub", "Sí, también sale en blanco."),
              ("tec", "nota", "Si la página de configuración sale en blanco no es el controlador: es la unidad de imagen. {otro}, ¿nos queda alguna en el almacén?"),
              ("otro", "nota", "Queda una en la estantería de repuestos, la de la HP. Te la dejo en tu mesa."),
              ("tec", "visita", "Cambiar la unidad de imagen de la multifunción y hacer una página de prueba."),
              ("tec", "pub", "Sustituida la unidad de imagen. La página de prueba sale perfecta."),
              ("tec", "resolver", "")),
          "Unidad de imagen desgastada: sustituida en el sitio y comprobada la impresión.", articulo="Impresoras"),
    Guion("wifi_sala", "La wifi se corta en la sala de reuniones", "En la sala de reuniones la wifi se cae cada pocos minutos; en el resto de la oficina va bien.",
          "Redes y wifi", "incidencia", "Redes", ("AS", "CL", "HO"), (
              ("tec", "pub", "Buenos días, {cont}. Lo estamos revisando en la controladora. ¿Le pasa con todos los dispositivos o solo con los portátiles?"),
              ("cont", "pub", "Con todos, también con los móviles."),
              ("tec", "nota", "El punto de acceso de la sala comparte el canal 6 con el del pasillo y tiene 31 dispositivos conectados. Lo paso al canal 11 y bajo la potencia."),
              ("tec", "tiempo", (30, "Ajuste de canales en la controladora")),
              ("tec", "pub", "Hemos cambiado el canal del punto de acceso de la sala, que se pisaba con el del pasillo. ¿Puede comprobarlo en la próxima reunión y nos cuenta?"),
              ("tec", "pend", "Que nos confirme tras la próxima reunión si se sigue cortando"),
              ("cont", "pub", "Hemos tenido una reunión de dos horas y no se ha cortado ni una vez."),
              ("sup", "nota", "Bien visto, {tec}. Revisad los canales del resto de puntos de esa controladora, que se montaron todos igual."),
              ("tec", "resolver", "")),
          "Interferencia de canal entre dos puntos de acceso: cambiado el canal y ajustada la potencia. Revisados también los demás puntos de la oficina.",
          articulo="Redes y wifi"),
    Guion("datafono", "El datáfono no conecta con el banco", "El datáfono del mostrador da error de comunicación y no podemos cobrar con tarjeta.",
          "Aplicaciones de gestión", "incidencia", "Redes", ("FE", "HO"), (
              ("coord", "nota", "{tec}, ponlo el primero: no pueden cobrar con tarjeta."),
              ("tec", "pub", "Hola, {cont}. Nos ponemos ahora mismo. ¿Qué código de error aparece en la pantalla del datáfono?"),
              ("cont", "pub", "Pone «Error de comunicación E-05»."),
              ("tec", "nota", "E-05 es falta de salida a internet. En el switch del mostrador el puerto 7 está bloqueado; lo reactivo en remoto."),
              ("tec", "tiempo", (15, "Revisión del switch del mostrador")),
              ("tec", "pub", "Hemos reactivado la conexión del datáfono en el switch. Pruebe a cobrar ahora, por favor."),
              ("cont", "pub", "Ya cobra. Gracias por la rapidez."),
              ("tec", "resolver", "")),
          "Puerto del switch del mostrador bloqueado: reactivado y comprobado un cobro con tarjeta.", impacto="no_puedo_trabajar", encuesta=True),
    Guion("certificado", "Instalar el certificado digital renovado", "Nos ha llegado el certificado digital renovado de la empresa y hay que instalarlo en mi equipo.",
          "Software", "peticion", "Sistemas", ("AS", "CL"), (
              ("tec", "pub", "Buenos días, {cont}. Necesitamos el archivo del certificado (.pfx). Por seguridad, no nos escriba aquí la contraseña: se la pediremos por teléfono durante la conexión."),
              ("cont", "pub", "Lo tengo guardado en el escritorio. ¿Cuándo os conectáis?"),
              ("tec", "pub", "Le llamamos en diez minutos y lo instalamos en remoto."),
              ("tec", "tiempo", (20, "Instalación del certificado en remoto")),
              ("tec", "pub", "Instalado y probado en la sede electrónica de la Agencia Tributaria con Edge y Chrome. Hemos borrado el archivo del escritorio para que no quede a mano."),
              ("tec", "resolver", "")),
          "Certificado instalado en el almacén de Windows y probado en la sede electrónica; eliminado el archivo .pfx del escritorio.", impacto="puedo_trabajar"),
    Guion("copia_fallida", "Aviso de copia de seguridad fallida", "Os reenvío el aviso que nos ha llegado esta noche del NAS: «Tarea de copia nocturna: error».",
          "Copias de seguridad", "notificacion", "Sistemas", ("AS", "HO"), (
              ("tec", "nota", "La copia falló por falta de espacio en el disco USB de destino (98 % ocupado)."),
              ("otro", "nota", "Ese disco lo compramos en julio y está bien. Mejor bajar las versiones que guarda que cambiarlo."),
              ("tec", "tiempo", (25, "Revisión de la tarea de copia del NAS")),
              ("tec", "nota", "Retención reducida a 30 versiones y copia lanzada a mano: termina correctamente."),
              ("tec", "pub", "Les informamos de que la copia de anoche falló por falta de espacio en el disco de destino. Hemos ajustado las versiones que se guardan y la copia de hoy ha terminado bien. No tienen que hacer nada."),
              ("tec", "resolver", "")),
          "Disco de destino lleno: ajustada la retención a 30 versiones y comprobada una copia completa.", impacto=None, origen="correo"),
    Guion("disco_lento", "El ordenador tarda mucho en arrancar", "Mi equipo tarda más de diez minutos en arrancar y luego va lentísimo.",
          "Hardware", "incidencia", "Sistemas", TODAS, (
              ("tec", "pub", "Hola, {cont}. Nos conectamos en remoto para revisarlo; deje el equipo encendido, por favor."),
              ("tec", "tiempo", (30, "Diagnóstico del disco en remoto")),
              ("tec", "nota", "El disco mecánico tiene 212 sectores reasignados y sube cada día: va a fallar. Propongo cambiarlo por un SSD y clonarlo."),
              ("tec", "pedido", ""),
              ("tec", "pub", "El disco de su equipo está empezando a fallar. Hemos pedido un SSD para cambiarlo; mientras tanto, guarde los documentos en la carpeta compartida, por favor."),
              ("tec", "espera", ""),
              ("tec", "visita", "Clonar el disco al SSD nuevo y comprobar el arranque y los documentos."),
              ("tec", "pub", "Cambiado el disco por el SSD nuevo: el equipo arranca en menos de un minuto y conserva todos sus documentos y programas."),
              ("cont", "pub", "Va como nuevo, gracias."),
              ("tec", "resolver", "")),
          "Disco mecánico con sectores dañados: sustituido por un SSD clonado; arranque en menos de un minuto.",
          pedido=("ampliacion", "Cambio del disco del equipo, que está fallando, por un SSD.", [(1, "Disco SSD 1 TB SATA", ""), (1, "Adaptador de 2,5\" a 3,5\"", "")]),
          articulo="Hardware"),
    Guion("alta", "Alta de una persona nueva el lunes", "El lunes se incorpora una persona nueva y necesita correo y acceso a los programas.",
          "Usuarios y accesos", "peticion", "Sistemas", TODAS, (
              ("tec", "pub", "Buenos días, {cont}. Para prepararlo necesitamos el nombre completo, el puesto y a qué carpetas y programas tendrá acceso."),
              ("cont", "pub", "Se llama {persona_nueva}. Necesita correo, la carpeta de Administración y el programa de facturación."),
              ("tec", "nota", "No quedan licencias libres de Microsoft 365 Business Standard en su suscripción. Lo escalo a Administración."),
              ("tec", "escalar_admin", "Hace falta comprar una licencia de Microsoft 365 Business Standard para el alta de {persona_nueva}"),
              ("rosa", "atender", "Licencia comprada y añadida a su suscripción."),
              ("tec", "tiempo", (40, "Alta de usuario, correo y permisos")),
              ("tec", "pub", "Ya está creado el usuario de {persona_nueva} con su correo, la carpeta de Administración y el programa de facturación. Le daremos la contraseña inicial a usted por teléfono para que se la entregue el lunes."),
              ("tec", "resolver", "")),
          "Alta completa: cuenta con licencia de Microsoft 365, carpeta de Administración y programa de facturación; contraseña inicial entregada por teléfono.",
          impacto="puedo_trabajar"),
    Guion("phishing", "Correo sospechoso con un enlace", "Me ha llegado un correo que parece del banco pidiendo que confirme los datos de la cuenta. No he pulsado nada.",
          "Seguridad", "consulta", "Sistemas", TODAS, (
              ("tec", "pub", "Gracias por avisar, {cont}: ha hecho muy bien en no pulsar. Reenvíenos el correo como adjunto y bórrelo después."),
              ("cont", "pub", "Ya os lo he reenviado."),
              ("tec", "nota", "Suplantación del banco con un dominio registrado hace dos días. Bloqueado el remitente en el filtro y borrado de los buzones de la empresa donde había llegado."),
              ("tec", "tiempo", (15, "Análisis del correo y limpieza de buzones")),
              ("tec", "pub", "Era un intento de fraude. Lo hemos bloqueado y eliminado de los buzones de sus compañeros, que también lo habían recibido. Si llega algo parecido, haga lo mismo."),
              ("tec", "resolver", "")),
          "Correo fraudulento que suplantaba al banco: remitente bloqueado y mensaje eliminado de todos los buzones.", impacto="puedo_trabajar", articulo="Seguridad"),
    Guion("archivo", "Recuperar un archivo borrado", "He borrado sin querer una hoja de cálculo de la carpeta compartida. ¿Se puede recuperar?",
          "Copias de seguridad", "peticion", "Sistemas", ("FE", "AS", "HO"), (
              ("tec", "pub", "Seguro que sí, {cont}. ¿Recuerda el nombre del archivo y cuándo lo usó por última vez?"),
              ("cont", "pub", "Se llama «{archivo}». Lo usé ayer por la tarde."),
              ("tec", "tiempo", (15, "Restauración desde versiones anteriores")),
              ("tec", "pub", "Recuperado desde las versiones anteriores de la carpeta, tal como estaba ayer a última hora. Lo tiene en su sitio."),
              ("cont", "pub", "¡Está todo! Mil gracias."),
              ("tec", "resolver", "")),
          "Archivo recuperado desde las versiones anteriores de la carpeta compartida.", articulo="Copias de seguridad", encuesta=True),
    Guion("internet", "Internet va muy lento en toda la oficina", "Desde primera hora internet va lentísimo en todos los equipos.",
          "Redes y wifi", "incidencia", "Redes", TODAS, (
              ("tec", "pub", "Buenos días, {cont}. Vemos la línea al 15 % de su velocidad desde primera hora. Abrimos avería con el operador y les vamos informando."),
              ("tec", "terc", "Avería abierta con el operador de la línea"),
              ("tec", "nota", "Operador: avería en la central, referencia AV-{n}. Dan 24 horas."),
              ("coord", "nota", "{tec}, si mañana a mediodía sigue igual, pásamelo y lo reclamo yo al comercial del operador."),
              ("", "dia_siguiente", ""),
              ("tec", "pub", "El operador ha reparado la avería de la central y la línea vuelve a su velocidad contratada. ¿Nos lo confirma?"),
              ("cont", "pub", "Sí, va perfecto."),
              ("tec", "resolver", "")),
          "Avería en la central del operador: abierta, seguida y comprobada la velocidad tras la reparación."),
    Guion("telefono", "Teléfono sin línea", "El teléfono de mi puesto no da tono desde esta mañana.",
          "Telefonía", "incidencia", "Redes", ("HO", "CL", "AS"), (
              ("tec", "nota", "La extensión no aparece registrada en la centralita."),
              ("tec", "pub", "Hola, {cont}. ¿Puede comprobar que el cable de red del teléfono está bien conectado a la pared?"),
              ("cont", "pub", "Está conectado: la pantalla se enciende pero no da tono."),
              ("tec", "visita", "Revisar la toma de red del puesto y el registro de la extensión en la centralita."),
              ("tec", "pub", "La toma de red de la pared estaba dañada. Hemos cambiado la roseta y el cable: ya tiene tono y entran las llamadas."),
              ("tec", "resolver", "")),
          "Roseta de red dañada: sustituida junto con el cable; extensión registrada y probada.", articulo="Telefonía"),
    Guion("erp", "Error al emitir facturas en el programa de gestión", "Al emitir una factura sale un error de base de datos y no deja terminar.",
          "Aplicaciones de gestión", "incidencia", "Sistemas", ("FE", "AS"), (
              ("tec", "pub", "Hola, {cont}. ¿Qué mensaje exacto aparece? Si puede, adjunte una captura de pantalla."),
              ("cont", "pub", "Sale «Error 1205: bloqueo en la base de datos» al darle a emitir."),
              ("tec", "escalar_apoyo", "Bloqueos en la base de datos del programa de gestión: necesito a alguien con experiencia en SQL Server"),
              ("coord", "atender", "Se encarga {sup} contigo."),
              ("sup", "nota", "Había una sesión colgada desde ayer en el puesto del almacén que bloqueaba la tabla de facturas. Cerrada; dejo programado un reinicio nocturno del servicio."),
              ("tec", "pub", "Ya puede facturar: una sesión del programa se había quedado colgada y bloqueaba las facturas. Hemos programado una revisión cada noche para que no se repita."),
              ("cont", "pub", "Facturando sin problema. Gracias a los dos."),
              ("tec", "resolver", "")),
          "Sesión colgada que bloqueaba la tabla de facturas: cerrada y programado el reinicio nocturno del servicio.", impacto="no_puedo_trabajar"),
    Guion("monitor", "El monitor tiene rayas verticales", "Al monitor de mi puesto le han salido rayas verticales y casi no se ve.",
          "Hardware", "incidencia", "Sistemas", ("FE", "CL", "AS"), (
              ("tec", "pub", "Hola, {cont}. ¿Las rayas salen también al encender, antes de que aparezca Windows?"),
              ("cont", "pub", "Sí, desde que lo enciendo."),
              ("tec", "nota", "Si salen desde el arranque es el panel del monitor. Tiene más de cinco años y ya no tiene garantía: pido uno nuevo."),
              ("tec", "pedido", ""),
              ("tec", "pub", "Es una avería del propio monitor y ya no tiene garantía. Hemos pedido uno nuevo; mientras tanto le dejamos uno de préstamo."),
              ("tec", "espera", ""),
              ("tec", "visita", "Instalar el monitor nuevo y retirar el de préstamo."),
              ("tec", "pub", "Instalado el monitor nuevo y retirado el de préstamo."),
              ("tec", "resolver", "")),
          "Panel del monitor averiado: sustituido por uno nuevo, que queda en el inventario.",
          pedido=("sustitucion", "Monitor averiado (rayas en el panel) fuera de garantía.", [(1, "Monitor 24\" Full HD con altura regulable", "monitor")]), encuesta=True),
    Guion("baja", "Baja de un trabajador el viernes", "El viernes es el último día de un compañero. Hay que quitarle los accesos.",
          "Usuarios y accesos", "peticion", "Sistemas", TODAS, (
              ("tec", "pub", "Recibido, {cont}. ¿Quiere que conservemos su correo y que lo reciba otra persona?"),
              ("cont", "pub", "Sí, que le llegue a {otro_cont}."),
              ("tec", "tiempo", (25, "Baja programada y buzón compartido")),
              ("tec", "pub", "Hecho: el viernes a las 15:00 se bloquea la cuenta, su buzón pasa a ser compartido con acceso para {otro_cont} y se libera la licencia."),
              ("tec", "resolver", "")),
          "Baja programada: cuenta bloqueada, buzón convertido en compartido para la persona indicada y licencia liberada.", impacto="puedo_trabajar"),
    Guion("excel", "Excel se cierra solo con un archivo grande", "Al abrir la hoja de previsiones Excel se cierra sin avisar.",
          "Software", "incidencia", "Sistemas", TODAS, (
              ("tec", "pub", "Hola, {cont}. ¿Le pasa con todos los archivos o solo con ese?"),
              ("cont", "pub", "Solo con ese, que es bastante grande."),
              ("coord", "reasignar", "{tec} está hoy de visitas toda la mañana: lo coge {otro}."),
              ("tec", "nota", "Complemento antiguo de PDF que se carga con cada libro y falla con los grandes. Lo desactivo."),
              ("tec", "tiempo", (20, "Revisión de complementos de Office")),
              ("tec", "pub", "Hemos desactivado un complemento antiguo que hacía que Excel se cerrara con archivos grandes. ¿Puede abrirlo de nuevo?"),
              ("cont", "pub", "Ahora abre bien. Gracias."),
              ("tec", "resolver", "")),
          "Complemento antiguo de PDF que cerraba Excel con libros grandes: desactivado.", encuesta=True),
    Guion("wifi_almacen", "Ampliar la wifi al almacén", "Queremos cobertura wifi en el almacén para usar la pistola de inventario.",
          "Redes y wifi", "peticion", "Redes", ("FE",), (
              ("tec", "pub", "Buenos días, {cont}. Es viable con un punto de acceso en el almacén cableado desde el armario de red. Preparamos el pedido para que lo aprueben."),
              ("tec", "pedido", ""),
              ("tec", "espera", ""),
              ("tec", "nota", "Material recibido. El cableado lo hace TecnoCanarias, que tiene la escalera y la canaleta."),
              ("ext", "visita", "Tender el cable desde el armario de red, instalar el punto de acceso del almacén y comprobar la cobertura con la pistola."),
              ("tec", "pub", "TecnoCanarias ha instalado el punto de acceso. Hemos comprobado la cobertura en todo el almacén con la pistola de inventario."),
              ("tec", "resolver", "")),
          "Instalado un punto de acceso en el almacén con cableado desde el armario de red; cobertura comprobada.", impacto="puedo_trabajar", unico=True,
          pedido=("material", "Ampliar la wifi al almacén para la pistola de inventario.", [(1, "Punto de acceso wifi 6 para interior", "red"), (1, "Inyector PoE", ""),
                                                                                          (1, "Cable de red y canaleta (25 m)", "")])),
    Guion("wifi_huespedes", "Los huéspedes no ven la página de acceso a la wifi", "Los huéspedes se conectan a la wifi pero no les aparece la página para aceptar las condiciones.",
          "Redes y wifi", "incidencia", "Redes", ("HO",), (
              ("tec", "pub", "Buenos días, {cont}. Lo revisamos ya en la controladora."),
              ("it", "nota", "Esta noche se fue la luz en el hotel y el router se reinició; puede venir de ahí."),
              ("tec", "nota", "Gracias, {it}. Tras el corte, el router arrancó con el DNS de fábrica y el portal no se resuelve. Lo corrijo."),
              ("tec", "tiempo", (25, "Configuración del router y del portal cautivo")),
              ("tec", "pub", "Ya aparece la página de acceso: tras el corte de luz de anoche el router había perdido parte de su configuración. La hemos dejado guardada para que no vuelva a pasar."),
              ("cont", "pub", "Confirmado desde recepción, ya entran los huéspedes."),
              ("tec", "resolver", "")),
          "Tras un corte de luz el router perdió la configuración del DNS del portal: corregida y guardada.", unico=True),
    Guion("nominas_programa", "Actualizar el programa de nóminas antes del cierre", "Ha salido la actualización del programa de nóminas y hay que instalarla antes del cierre de mes.",
          "Aplicaciones de gestión", "peticion", "Sistemas", ("AS",), (
              ("it", "nota", "La actualización pide copia de la base de datos antes; la copia del NAS de anoche terminó bien."),
              ("tec", "pub", "Buenos días, {cont}. La instalamos a mediodía, cuando nadie esté usando el programa, y les avisamos al terminar."),
              ("tec", "tiempo", (45, "Actualización del programa de nóminas")),
              ("tec", "pub", "Actualizado el programa en el servidor y en los cuatro puestos. Hemos comprobado que abre las empresas y calcula una nómina de prueba."),
              ("tec", "resolver", "")),
          "Programa de nóminas actualizado en el servidor y en los puestos tras comprobar la copia; probado el cálculo.", impacto="puedo_trabajar", unico=True),
    Guion("radiografia", "El programa de radiografías no abre las imágenes", "Al abrir la ficha de un paciente, el programa de radiografías se queda en blanco y no carga las imágenes.",
          "Aplicaciones de gestión", "incidencia", "Sistemas", ("CL",), (
              ("coord", "nota", "{tec}, la clínica tiene pacientes en el sillón: prioridad alta."),
              ("tec", "pub", "Hola, {cont}. ¿Le pasa en todos los gabinetes o solo en uno?"),
              ("cont", "pub", "En el gabinete 2. En el 1 sí las abre."),
              ("tec", "nota", "El gabinete 2 perdió la unidad de red de las imágenes tras la actualización de Windows de anoche. La vuelvo a conectar con su usuario."),
              ("tec", "tiempo", (20, "Revisión remota del gabinete 2")),
              ("tec", "pub", "Ya debería abrir las imágenes en el gabinete 2: tras la actualización de anoche había perdido la conexión con la carpeta de las radiografías. ¿Lo comprueba?"),
              ("cont", "pub", "Sí, ya las abre. Gracias."),
              ("tec", "resolver", "")),
          "Unidad de red de las imágenes desconectada tras una actualización de Windows: vuelta a conectar y comprobada.", impacto="no_puedo_trabajar"),
]
POR_CLAVE = {g.clave: g for g in GUIONES}
PRIMEROS = ["impresora_blanco", "outlook", "phishing", "archivo", "telefono", "disco_lento", "wifi_sala", "monitor"]  # los primeros días: así hay artículos de todo

VALORACIONES_BUENAS = [(5, "Rapidísimos, muchas gracias."), (5, ""), (5, "Muy amables, como siempre."), (4, ""), (5, "Perfecto."),
                       (4, "Bien, aunque tuvimos que esperar un poco.")]
VALORACIONES_LENTAS = [(3, "Se solucionó, pero tardó varios días."), (2, "Demasiado tiempo esperando una respuesta."), (4, "")]


# ---- Horario --------------------------------------------------------------------------------------------------------

def laborable(d: date) -> bool:
    return d.weekday() < 5 and d not in FESTIVOS


def _momento(dia: date, hora: float, zona) -> datetime:
    h = int(hora)
    return datetime.combine(dia, time(h, int(round((hora - h) * 60)) % 60), zona).astimezone(timezone.utc)


def _hora(m: datetime, zona) -> float:
    local = m.astimezone(zona)
    return local.hour + local.minute / 60


def en_horario(m: datetime, zona, rnd: random.Random) -> datetime:
    """Lo que caería fuera de la jornada del equipo (o en festivo) pasa al siguiente día laborable por la mañana."""
    local = m.astimezone(zona)
    if laborable(local.date()) and JORNADA[0] <= _hora(m, zona) < JORNADA[1]:
        return m
    dia = local.date() + timedelta(days=0 if _hora(m, zona) < JORNADA[0] else 1)
    while not laborable(dia):
        dia += timedelta(days=1)
    return _momento(dia, rnd.uniform(8.3, 9.8), zona)


def hacia_atras(m: datetime, zona, rnd: random.Random) -> datetime:
    local = m.astimezone(zona)
    if laborable(local.date()) and JORNADA[0] <= _hora(m, zona) < JORNADA[1]:
        return m
    dia = local.date() - timedelta(days=1 if _hora(m, zona) < JORNADA[0] else 0)
    while not laborable(dia):
        dia -= timedelta(days=1)
    return _momento(dia, rnd.uniform(9.0, 12.5), zona)


def siguiente_laborable(d: date) -> date:
    d += timedelta(days=1)
    while not laborable(d):
        d += timedelta(days=1)
    return d


class Agenda:
    """Huecos de cada persona: ninguna cita, visita o reunión se pisa y nada cae a la hora de comer."""

    def __init__(self, db, t: Tenant, zona):
        self.zona = zona
        self.ocupado: dict = {}
        for c in db.execute(select(Cita).where(Cita.tenant_id == t.id)).scalars():
            self.reservar(c.usuario_id, c.inicio, c.fin)

    def reservar(self, uid, ini: datetime, fin: datetime) -> None:
        self.ocupado.setdefault(uid, []).append((ini, fin))

    def libre(self, uids, ini: datetime, fin: datetime) -> bool:
        a, b = _hora(ini, self.zona), _hora(fin, self.zona)
        if not (b <= COMIDA[0] or a >= COMIDA[1]):
            return False
        return all(fin <= x or ini >= y for u in uids for x, y in self.ocupado.get(u, []))

    def hueco(self, uids, desde: datetime, minutos: int, dias: int = 10, ultima: float = 16.5) -> datetime | None:
        """Primer momento a partir de «desde», en media hora en punto, en que todos están libres."""
        local = desde.astimezone(self.zona)
        dia = local.date()
        for _ in range(dias * 2):
            if laborable(dia):
                h = max(8.5, _hora(desde, self.zona)) if dia == local.date() else 8.5
                h = (int(h * 2) + (1 if h * 2 != int(h * 2) else 0)) / 2
                while h + minutos / 60 <= max(ultima, 8.5 + minutos / 60):
                    ini = _momento(dia, h, self.zona)
                    fin = ini + timedelta(minutes=minutos)
                    if ini >= desde and self.libre(uids, ini, fin):
                        return ini
                    h += 0.5
            dia += timedelta(days=1)
        return None


# ---- Contexto ---------------------------------------------------------------------------------------------------------

@dataclass
class Ctx:
    db: object
    t: Tenant
    rnd: random.Random
    zona: object
    ahora: datetime
    hoy: date
    limite: datetime
    reloj: Reloj
    ag: Agenda = None
    usuarios: dict = field(default_factory=dict)
    empresas: dict = field(default_factory=dict)
    contactos: dict = field(default_factory=dict)
    portal: set = field(default_factory=set)
    grupos: dict = field(default_factory=dict)
    miembros: dict = field(default_factory=dict)
    categorias: dict = field(default_factory=dict)
    externa: EmpresaExterna | None = None
    it_de: dict = field(default_factory=dict)
    hechos: list = field(default_factory=list)
    n_pedido: int = 0
    usados: set = field(default_factory=set)

    def u(self, nombre: str) -> Usuario | None:
        return self.usuarios.get(nombre)

    @property
    def coord(self) -> Usuario:
        return self.u("Laura Martín") or next(x for x in self.usuarios.values() if x.rol in ("coordinador", "admin"))

    @property
    def sup(self) -> Usuario | None:
        return self.u("Carlos Pérez")

    @property
    def rosa(self) -> Usuario:
        return self.u("Rosa Delgado") or self.coord


class RelojDemo(Reloj):
    MODULOS = Reloj.MODULOS + (reclamaciones, it)


def generar(db, t: Tenant, semilla: int = 21, dias: int = DIAS) -> dict:
    rnd = random.Random(semilla)
    zona = ZoneInfo(t.zona_horaria or "Europe/Madrid")
    ahora = datetime.now(timezone.utc)
    pol = db.execute(select(PoliticaSla).where(PoliticaSla.tenant_id == t.id, PoliticaSla.por_defecto.is_(True))).scalars().first()
    FESTIVOS.clear()
    FESTIVOS.update(leer_festivos(pol.festivos if pol else ""))
    reloj = RelojDemo(db)
    ctx = Ctx(db=db, t=t, rnd=rnd, zona=zona, ahora=ahora, hoy=ahora.astimezone(zona).date(), limite=ahora - timedelta(minutes=8), reloj=reloj)
    try:
        return _generar(ctx, dias)
    finally:
        reloj.cerrar()


def _preparar(ctx: Ctx) -> None:
    db, t = ctx.db, ctx.t
    ctx.usuarios = {u.nombre: u for u in db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.activo.is_(True))).scalars()}
    por_nombre = {e.nombre: e for e in db.execute(select(Empresa).where(Empresa.tenant_id == t.id)).scalars()}
    ctx.empresas = {k: por_nombre[v] for k, v in EMPRESAS.items() if v in por_nombre}
    dominios = {k: (e.dominios_correo or "").split(",")[0].strip() or "cliente.demo" for k, e in ctx.empresas.items()}
    for k, lista in CONTACTOS_EXTRA.items():
        e = ctx.empresas.get(k)
        if e is None:
            continue
        for nombre, cargo, usuario in lista:
            if not db.execute(select(Contacto).where(Contacto.tenant_id == t.id, Contacto.nombre == nombre)).first():
                db.add(Contacto(tenant_id=t.id, empresa_id=e.id, nombre=nombre, cargo=cargo, email=f"{usuario}@{dominios[k]}",
                                telefono=f"6{ctx.rnd.randint(10, 99)} {ctx.rnd.randint(100, 999)} {ctx.rnd.randint(100, 999)}",
                                nivel="autorizado" if cargo.startswith("Jefa") else "usuario"))
    db.flush()
    for k, e in ctx.empresas.items():
        ctx.contactos[k] = list(db.execute(select(Contacto).where(Contacto.tenant_id == t.id, Contacto.empresa_id == e.id,
                                                                 Contacto.activo.is_(True)).order_by(Contacto.nombre)).scalars())
    ctx.portal = set(db.execute(select(Usuario.contacto_id).where(Usuario.tenant_id == t.id, Usuario.contacto_id.is_not(None),
                                                                   Usuario.activo.is_(True))).scalars())
    ctx.grupos = {g.nombre: g for g in db.execute(select(Grupo).where(Grupo.tenant_id == t.id)).scalars()}
    for m in db.execute(select(GrupoMiembro).where(GrupoMiembro.tenant_id == t.id)).scalars():
        ctx.miembros.setdefault(m.grupo_id, []).append(m.usuario_id)
    ctx.categorias = {c.nombre: c for c in db.execute(select(Categoria).where(Categoria.tenant_id == t.id)).scalars()}
    ctx.externa = db.execute(select(EmpresaExterna).where(EmpresaExterna.tenant_id == t.id, EmpresaExterna.tipo == "empresa")).scalars().first()
    for u in ctx.usuarios.values():
        if u.rol == "it_interino" and u.empresa_id:
            ctx.it_de[u.empresa_id] = u


def _generar(ctx: Ctx, dias: int) -> dict:
    db, t = ctx.db, ctx.t
    _preparar(ctx)
    # Las citas sueltas de la parte fija (demo.py) se sustituyen por la agenda coherente de abajo.
    db.execute(delete(Cita).where(Cita.tenant_id == t.id, Cita.asistencia_id.is_(None)))
    _fijos_en_horario(ctx)
    _asistencias_fijas_en_horario(ctx)
    db.flush()
    ctx.ag = Agenda(db, t, ctx.zona)
    _reuniones(ctx, dias)
    cola = list(PRIMEROS)
    for atras in range(dias, -1, -1):
        dia = ctx.hoy - timedelta(days=atras)
        if laborable(dia):
            n = ctx.rnd.randint(4, 7)
        else:
            n = ctx.rnd.choice((0, 0, 1))  # algún correo o solicitud del portal en fin de semana o festivo: se atiende el laborable siguiente
        horas = sorted(ctx.rnd.uniform(8.3, 16.6) if laborable(dia) else ctx.rnd.uniform(10.0, 13.0) for _ in range(n))
        for hora in horas:
            t0 = _momento(dia, hora, ctx.zona)
            if t0 > ctx.limite - timedelta(minutes=30):
                continue
            g = POR_CLAVE[cola.pop(0)] if cola else _elegir(ctx)
            _vivir(ctx, g, t0, atras, festivo=not laborable(dia))
    _reclamaciones(ctx)
    citas = _agenda(ctx)
    articulos = _conocimiento(ctx)
    _nominas(ctx)
    _avisos(ctx)
    _auditoria(ctx, dias)
    db.flush()
    return {"tickets": len(ctx.hechos), "citas": citas, "articulos": articulos}


def _elegir(ctx: Ctx) -> Guion:
    opciones = [g for g in GUIONES if not (g.unico and g.clave in ctx.usados)]
    return ctx.rnd.choice(opciones)


# ---- Cada ticket con su guion ----------------------------------------------------------------------------------------

def _tecnico(ctx: Ctx, g: Guion, clave_empresa: str) -> Usuario:
    grupo = ctx.grupos.get(g.grupo)
    ids = ctx.miembros.get(grupo.id, []) if grupo else []
    del_grupo = [u for u in ctx.usuarios.values() if u.id in ids and u.rol in ("tecnico", "supervisor")]
    habitual = ctx.u(HABITUAL.get(clave_empresa, ""))
    if habitual is not None and habitual in del_grupo and ctx.rnd.random() < 0.8:
        return habitual
    tecnicos = [u for u in del_grupo if u.rol == "tecnico"] or del_grupo
    if del_grupo and ctx.rnd.random() < 0.2 and ctx.sup in del_grupo:
        return ctx.sup
    return ctx.rnd.choice(tecnicos) if tecnicos else ctx.coord


def _otro(ctx: Ctx, tec: Usuario) -> Usuario:
    """Otra persona del equipo para consultar o pasar el ticket: el otro técnico o, si no, el supervisor."""
    otros = [u for u in ctx.usuarios.values() if u.rol == "tecnico" and u.id != tec.id]
    return otros[0] if otros else (ctx.sup if ctx.sup and ctx.sup.id != tec.id else ctx.coord)


def _primer(nombre: str) -> str:
    return (nombre or "").split()[0] if nombre else ""


def _responsable(ctx: Ctx, k: str, contacto: Contacto) -> tuple[str, Contacto | None]:
    """Quién aprueba un presupuesto en el cliente: su directivo, si no un autorizado, si no su IT o quien lo pidió."""
    lista = ctx.contactos.get(k, [])
    for nivel in ("directivo", "autorizado"):
        c = next((x for x in lista if x.nivel == nivel), None)
        if c is not None:
            return c.nombre, c
    e = ctx.empresas.get(k)
    it_u = ctx.it_de.get(e.id) if e else None
    if it_u is not None:
        return f"{it_u.nombre} (IT del cliente)", None
    return contacto.nombre, contacto


def _vivir(ctx: Ctx, g: Guion, t0: datetime, atras: int, festivo: bool = False) -> None:
    db, t, rnd = ctx.db, ctx.t, ctx.rnd
    k = rnd.choice([x for x in g.donde if x in ctx.empresas] or list(ctx.empresas))
    candidatos = ctx.contactos.get(k, [])
    if not candidatos:
        return
    contacto = rnd.choice(candidatos)
    con_portal = contacto.id in ctx.portal
    origen = g.origen or ("portal" if con_portal and rnd.random() < 0.6 else rnd.choice(("correo", "correo", "telefono")))
    if festivo and origen == "telefono":
        origen = "correo"
    ctx.usados.add(g.clave)
    coord = ctx.coord
    cuerpo = g.cuerpo if origen != "telefono" else f"Llama {contacto.nombre} ({contacto.cargo or ctx.empresas[k].nombre}): {g.cuerpo}"
    grupo = ctx.grupos.get(g.grupo)
    cat = ctx.categorias.get(g.categoria)
    with ctx.reloj.en(t0):
        tk = svc.crear_ticket(db, t, asunto=g.asunto, cuerpo=cuerpo, origen=origen, contacto=contacto, tipo=g.tipo,
                              grupo_id=grupo.id if grupo else None, creado_por=coord if origen == "telefono" else None, avisar_cliente=False,
                              categoria_id=cat.id if cat else None, impacto=g.impacto if origen == "portal" else None)
    resuelto = None
    try:
        resuelto = _recorrido(ctx, g, tk, k, contacto, t0, atras)
    finally:
        ctx.hechos.append((tk, g, resuelto))


def _recorrido(ctx: Ctx, g: Guion, tk: Ticket, k: str, contacto: Contacto, t0: datetime, atras: int):
    db, t, rnd, zona = ctx.db, ctx.t, ctx.rnd, ctx.zona
    coord = ctx.coord
    tec = _tecnico(ctx, g, k)
    pasos = list(g.pasos)
    # Hasta dónde ha llegado: lo de hoy y ayer suele estar a medias; de lo antiguo, alguno espera todavía.
    corte = len(pasos)
    if atras == 0:
        corte = rnd.randint(0, max(0, len(pasos) - 2))
    elif atras == 1 and rnd.random() < 0.5:
        corte = rnd.randint(1, len(pasos) - 1)
    elif rnd.random() < 0.08:
        espera = next((i for i, p in enumerate(pasos) if p[1] in ("pend", "terc", "espera")), None)
        if espera is not None:
            corte = espera + 1
    pasos = pasos[:corte]
    # Variables del texto (el mismo nombre en todos los pasos del ticket).
    otros_cont = [c for c in ctx.contactos.get(k, []) if c.id != contacto.id]
    e = ctx.empresas[k]
    it_u = ctx.it_de.get(e.id)
    fmt = Fmt(cont=_primer(contacto.nombre), sup=_primer(ctx.sup.nombre) if ctx.sup else "Carlos", coord=_primer(coord.nombre),
              empresa=e.nombre, n=str(rnd.randint(40000, 89999)), persona_nueva=rnd.choice(PERSONAS_NUEVAS), archivo=rnd.choice(ARCHIVOS),
              otro_cont=otros_cont[0].nombre if otros_cont else "la persona que nos indique", it=_primer(it_u.nombre) if it_u else "")
    linea = {"t": t0}
    largos = any(p[1] in ("visita", "pedido", "espera", "terc", "dia_siguiente", "pend") for p in pasos)

    def avanzar(minimo: int, maximo: int) -> bool:
        nuevo = en_horario(linea["t"] + timedelta(minutes=rnd.randint(minimo, maximo)), zona, rnd)
        if nuevo >= ctx.limite:
            return False
        linea["t"] = nuevo
        return True

    # Asignación: el reparto automático del grupo (si lo hay y es de los que pueden) o coordinación.
    if atras == 0 and rnd.random() < 0.25:
        return None  # en la cola sin asignar
    auto = db.get(Usuario, tk.asignado_id) if tk.asignado_id else None
    if auto is not None and auto.rol in ("tecnico", "supervisor"):
        tec = auto
    if not avanzar(4, 25):
        return None
    if auto is None or auto.id != tec.id:
        with ctx.reloj.en(linea["t"]):
            svc.asignar(db, t, tk, tec, actor=coord, avisar=False)
    otro = _otro(ctx, tec)
    # Ágil (85 %): lo corto se resuelve dentro de su plazo (así salen bien las prioridades altas y la clínica 24×7).
    escala = 1.0
    if not largos and rnd.random() < 0.85 and tk.vence_resolucion:
        fin_dia = datetime.combine(linea["t"].astimezone(zona).date(), time(16, 50), zona)
        ventana = (min(tk.vence_resolucion - timedelta(minutes=15), fin_dia) - linea["t"]).total_seconds() / 60
        previsto = sum(_espera_tipica(p) for p in pasos)
        if previsto > ventana > previsto * 0.3:
            escala = max(0.25, ventana / previsto)
    estado = {"pedido": None, "escalado": None, "visita_hecha": None}
    for actor, accion, texto in pasos:
        fmt.update(tec=_primer(tec.nombre), otro=_primer(otro.nombre))
        if accion == "dia_siguiente":
            dia = siguiente_laborable(linea["t"].astimezone(zona).date())
            nuevo = _momento(dia, rnd.uniform(8.6, 10.6), zona)
            if nuevo >= ctx.limite:
                return None
            linea["t"] = nuevo
            continue
        if accion == "visita":
            if not _visita(ctx, tk, tec, k, contacto, actor == "ext", texto.format_map(fmt), linea, estado, g):
                return None
            continue
        if accion == "espera":
            if not _espera_material(ctx, tk, tec, k, contacto, linea, estado):
                return None
            continue
        lo, hi = _GAPS.get((actor, accion), _GAPS.get(accion, (5, 30)))
        if not avanzar(max(1, int(lo * escala)), max(2, int(hi * escala))):
            return None
        momento = linea["t"]
        txt = texto.format_map(fmt) if isinstance(texto, str) else texto
        with ctx.reloj.en(momento):
            if accion == "pub" and actor == "cont":
                svc.responder(db, t, tk, txt, contacto=contacto, origen="portal" if contacto.id in ctx.portal else "correo", avisar=False)
            elif accion == "pub":
                svc.responder(db, t, tk, txt, usuario=tec, avisar=False)
            elif accion == "nota":
                quien = {"tec": tec, "otro": otro, "sup": ctx.sup or otro, "coord": coord}.get(actor, tec)
                if actor == "it":
                    if it_u is None:
                        continue
                    db.add(Mensaje(tenant_id=t.id, ticket_id=tk.id, autor_usuario_id=it_u.id, autor_nombre=it_u.nombre, tipo="it", cuerpo=txt, origen="web"))
                else:
                    svc.responder(db, t, tk, txt, usuario=quien, interno=True, avisar=False)
            elif accion == "tiempo":
                minutos, nota = texto
                db.add(RegistroTiempo(tenant_id=t.id, ticket_id=tk.id, usuario_id=tec.id, inicio=momento, fin=momento + timedelta(minutes=minutos),
                                      minutos=minutos, estado="confirmado" if atras >= 1 else "pendiente", origen=rnd.choice(("cronometro", "cronometro", "manual")),
                                      nota=nota, confirmado_en=momento + timedelta(hours=7) if atras >= 1 else None))
                linea["t"] = momento + timedelta(minutes=minutos)
            elif accion == "pend":
                svc.cambiar_estado(db, t, tk, "pendiente", tec, avisar_cliente=False, motivo=txt)
            elif accion == "terc":
                svc.cambiar_estado(db, t, tk, "tercero", tec, avisar_cliente=False, motivo=txt)
            elif accion in ("escalar_apoyo", "escalar_admin"):
                estado["escalado"] = marcas.escalar(db, t, tk, tec, "apoyo" if accion == "escalar_apoyo" else "administracion", txt)
            elif accion == "atender" and estado["escalado"] is not None:
                marcas.atender(db, t, tk, estado["escalado"], ctx.rosa if actor == "rosa" else coord, txt)
            elif accion == "reasignar":
                svc.responder(db, t, tk, txt, usuario=coord, interno=True, avisar=False)
                svc.asignar(db, t, tk, otro, actor=coord, avisar=False)
                tec, otro = otro, tec
            elif accion == "pedido":
                ctx.n_pedido += 1
                motivo, descripcion, lineas = g.pedido
                estado["pedido"] = it.crear_pedido(db, t, tec, ctx.empresas[k], contacto=contacto, ticket=tk, motivo=motivo,
                                                   descripcion=descripcion, lineas=lineas)
            elif accion == "resolver":
                if g.encuesta or rnd.random() < 0.4:
                    svc.resolver(db, t, tk, tec, "encuesta")
                    if rnd.random() < 0.75:
                        lento = momento - t0 > timedelta(hours=26)
                        tk.satisfaccion, tk.satisfaccion_comentario = rnd.choice(VALORACIONES_LENTAS if lento else VALORACIONES_BUENAS)
                else:
                    svc.resolver(db, t, tk, tec, "resumen", g.resumen)
    if not pasos or pasos[-1][1] != "resolver":
        return None
    resuelto = linea["t"]
    # Cierre automático a los tres días (lo antiguo); de lo resuelto con pedido o visita, el parte ya está firmado.
    if atras >= 6 and resuelto + timedelta(days=3) < ctx.limite and rnd.random() < 0.85:
        with ctx.reloj.en(en_horario(resuelto + timedelta(days=3), zona, rnd)):
            svc.cambiar_estado(db, t, tk, "cerrado", None, avisar_cliente=False)
    return resuelto


_GAPS = {("cont", "pub"): (15, 140), ("tec", "pub"): (5, 40), "nota": (3, 25), ("otro", "nota"): (10, 50), ("sup", "nota"): (20, 80),
         ("coord", "nota"): (1, 10), ("it", "nota"): (15, 90), "pend": (1, 5), "terc": (2, 8), "escalar_apoyo": (3, 15),
         "escalar_admin": (3, 15), "atender": (10, 40), "reasignar": (10, 40), "resolver": (3, 15), "pedido": (5, 20), "tiempo": (2, 10)}


def _espera_tipica(p) -> int:
    lo, hi = _GAPS.get((p[0], p[1]), _GAPS.get(p[1], (5, 30)))
    return (lo + hi) // 2 + (p[2][0] if p[1] == "tiempo" else 0)


def _visita(ctx: Ctx, tk: Ticket, tec: Usuario, k: str, contacto: Contacto, externa: bool, instrucciones: str, linea: dict,
            estado: dict, g: Guion) -> bool:
    """Visita al cliente: se pide, se busca hueco en la agenda de quien va (o de Sergio, de TecnoCanarias), se avisa al
    cliente de la fecha y, si ya ha pasado, se hace: parte con llegada, salida, kilómetros, materiales y firma."""
    db, t, rnd, zona = ctx.db, ctx.t, ctx.rnd, ctx.zona
    ejecutor = ctx.u("Sergio Gil") if externa else tec
    if ejecutor is None or (externa and ctx.externa is None):
        ejecutor, externa = tec, False
    pedida = en_horario(linea["t"] + timedelta(minutes=rnd.randint(5, 25)), zona, rnd)
    if pedida >= ctx.limite:
        return False
    duracion = rnd.choice((60, 60, 90))
    llegada = ctx.ag.hueco([ejecutor.id], pedida + timedelta(minutes=rnd.randint(50, 180)), duracion + 15)
    if llegada is None:
        return False
    e = ctx.empresas[k]
    creador = ctx.coord if externa or rnd.random() < 0.6 else tec
    with ctx.reloj.en(pedida):
        a = asvc.crear(db, t, tk, creador, externa=ctx.externa if externa else None, ejecutor=ejecutor, modalidad="presencial", fecha=llegada,
                       duracion=duracion, direccion=e.direccion or "", persona=contacto.nombre, telefono=contacto.telefono or "", instrucciones=instrucciones)
        if externa:
            a.estado, a.aceptada_en = "aceptada", pedida + timedelta(minutes=rnd.randint(20, 50))
        quien = f"{ejecutor.nombre}, de {ctx.externa.nombre}" if externa else ejecutor.nombre
        svc.responder(db, t, tk, f"Hemos programado una visita para el {llegada.astimezone(zona):%d/%m/%Y} a las {llegada.astimezone(zona):%H:%M}. "
                                 f"Irá {quien}.", usuario=tec, avisar=False)
        asvc.sincronizar_cita(db, a, tk)
    ctx.ag.reservar(ejecutor.id, llegada, llegada + timedelta(minutes=duracion))
    minutos = duracion + rnd.choice((-15, -10, 0, 0, 10))
    salida = llegada + timedelta(minutes=minutos)
    if salida >= ctx.limite:
        if llegada < ctx.limite:  # está allí ahora mismo
            a.estado, a.llegada_en = "en_curso", llegada
        return False
    a.llegada_en, a.salida_en, a.minutos, a.km = llegada, salida, minutos, KM.get(k, 12)
    a.trabajo_realizado = g.resumen
    p = estado.get("pedido")
    a.materiales = "; ".join(lin.descripcion for lin in it.lineas_de(db, p)) if p is not None else rnd.choice(("Ninguno", "Ninguno", "Latiguillo de red"))
    with ctx.reloj.en(salida):
        asvc.firmar(db, t, a, tk, firma_png(rnd, contacto.nombre), contacto.nombre)
        asvc.sincronizar_cita(db, a, tk)
    validar = en_horario(salida + timedelta(hours=rnd.randint(16, 26)), zona, rnd)
    if rnd.random() < 0.6 and validar < ctx.limite:
        with ctx.reloj.en(validar):
            asvc.validar(db, t, a, tk, ctx.coord)
    linea["t"] = salida + timedelta(minutes=rnd.randint(10, 25))
    return True


def _espera_material(ctx: Ctx, tk: Ticket, tec: Usuario, k: str, contacto: Contacto, linea: dict, estado: dict) -> bool:
    """El pedido sigue su camino: Rosa presupuesta, el cliente lo aprueba, Rosa lo pide y el técnico lo recibe."""
    db, t, rnd, zona = ctx.db, ctx.t, ctx.rnd, ctx.zona
    p = estado.get("pedido")
    if p is None:
        return True
    rosa = ctx.rosa
    momento = linea["t"] + timedelta(minutes=2)
    with ctx.reloj.en(momento):
        svc.cambiar_estado(db, t, tk, "tercero", tec, avisar_cliente=False, motivo=f"Esperando el material del pedido {p.numero}")
    t_pres = en_horario(momento + timedelta(minutes=rnd.randint(60, 240)), zona, rnd)
    t_acep = en_horario(t_pres + timedelta(minutes=rnd.randint(40, 300)), zona, rnd)
    t_ped = en_horario(t_acep + timedelta(minutes=rnd.randint(20, 90)), zona, rnd)
    entrega = siguiente_laborable(t_ped.astimezone(zona).date())
    if rnd.random() < 0.5:
        entrega = siguiente_laborable(entrega)
    t_rec = _momento(entrega, rnd.uniform(9.3, 11.0), zona)
    if t_pres >= ctx.limite:
        return False
    with ctx.reloj.en(t_pres):
        it.presupuestar(db, t, p, f"P-{ctx.hoy.year}-{150 + ctx.n_pedido:04d}", rosa)
    if t_acep >= ctx.limite:
        return False
    nombre, resp = _responsable(ctx, k, contacto)
    with ctx.reloj.en(t_acep):
        if resp is not None:
            svc.responder(db, t, tk, f"Aprobado el presupuesto {p.numero_presupuesto}. Adelante.", contacto=resp,
                          origen="portal" if resp.id in ctx.portal else "correo", avisar=False)
    with ctx.reloj.en(t_acep + timedelta(minutes=rnd.randint(5, 30))):
        it.aceptar(db, t, p, nombre, t_acep, rosa)
    if t_ped >= ctx.limite:
        return False
    with ctx.reloj.en(t_ped):
        it.pedir(db, t, p, "Distribuciones Informáticas del Atlántico", f"PC-{56100 + ctx.n_pedido}", entrega, rosa)
    if t_rec >= ctx.limite:
        return False
    with ctx.reloj.en(t_rec):
        lineas = it.lineas_de(db, p)
        it.recibir(db, t, p, {str(x.id): (x.cantidad, [f"SN{rnd.randint(10**7, 10**8 - 1)}"] if x.tipo_equipo else []) for x in lineas}, tec)
        svc.cambiar_estado(db, t, tk, "abierto", tec, avisar_cliente=False)
    linea["t"] = t_rec
    return True


# ---- Reclamaciones de clientes (escalados externos) -------------------------------------------------------------------

def _reclamaciones(ctx: Ctx) -> None:
    """Dos tickets que se quedaron sin seguimiento: la directiva de la ferretería reclama (pendiente de respuesta) y el IT
    del hotel reclamó y coordinación ya le contestó y programó la visita."""
    db, t, rnd, zona = ctx.db, ctx.t, ctx.rnd, ctx.zona
    casos = [("FE", "La impresora de etiquetas de precios imprime descolocado",
              "Las etiquetas de precios salen desplazadas y no se pueden pegar en los estantes.", "Ana Rodríguez",
              [("tec", "Hola, ¿nos puedes mandar una foto de cómo salen las etiquetas?"),
               ("cont", "Os la adjunto: el texto sale medio centímetro más abajo."),
               ("nota", "Es el controlador nuevo de la Zebra. He pedido al fabricante la versión anterior; cuando llegue lo instalo.")],
              "María López", "sin_informacion", "Llevamos una semana con las etiquetas mal y nadie nos dice nada de cómo va.", None),
             ("HO", "La impresora de facturas de recepción se atasca", "La impresora de recepción se atasca con cada factura de salida.", "Ana Rodríguez",
              [("tec", "Buenos días. ¿Se atasca siempre en la bandeja de abajo?"), ("cont", "Sí, siempre en la de abajo.")],
              "Carlos Mendoza", "sin_respuesta", "Desde el martes no nos contesta nadie y en recepción tenemos cola de huéspedes cada mañana al salir.",
              "Tienes toda la razón, Carlos: se nos quedó sin seguimiento. Mañana a primera hora va Ana con el kit de rodillos y no se va hasta dejarla bien.")]
    for k, asunto, cuerpo, tec_nombre, conversacion, quien_nombre, motivo, explicacion, respuesta in casos:
        e, tec, quien = ctx.empresas.get(k), ctx.u(tec_nombre), ctx.u(quien_nombre)
        contactos = [c for c in ctx.contactos.get(k, []) if c.id in ctx.portal] or ctx.contactos.get(k, [])
        if e is None or tec is None or quien is None or not contactos:
            continue
        contacto = next((c for c in contactos if c.nivel != "directivo"), contactos[0])
        dia = ctx.hoy - timedelta(days=9)
        while not laborable(dia):
            dia -= timedelta(days=1)
        t0 = _momento(dia, rnd.uniform(9.0, 11.0), zona)
        cat = ctx.categorias.get("Impresoras")
        with ctx.reloj.en(t0):
            tk = svc.crear_ticket(db, t, asunto=asunto, cuerpo=cuerpo, origen="portal" if contacto.id in ctx.portal else "correo", contacto=contacto,
                                  categoria_id=cat.id if cat else None, grupo_id=ctx.grupos["Sistemas"].id if "Sistemas" in ctx.grupos else None,
                                  impacto="me_limita", avisar_cliente=False)
        momento = t0
        for i, (quien_msg, texto) in enumerate(conversacion):
            momento = en_horario(momento + timedelta(minutes=rnd.randint(20, 120) if i else rnd.randint(10, 30)), zona, rnd)
            with ctx.reloj.en(momento):
                if i == 0:
                    svc.asignar(db, t, tk, tec, actor=ctx.coord, avisar=False)
                if quien_msg == "cont":
                    svc.responder(db, t, tk, texto, contacto=contacto, origen="portal" if contacto.id in ctx.portal else "correo", avisar=False)
                else:
                    svc.responder(db, t, tk, texto, usuario=tec, interno=quien_msg == "nota", avisar=False)
        desde = reclamaciones.desde_cuando(db, t, tk)
        if desde is None:
            continue
        cuando = en_horario(max(desde + timedelta(minutes=rnd.randint(30, 120)), momento + timedelta(hours=1)), zona, rnd)
        if cuando >= ctx.limite - timedelta(minutes=30):
            continue
        with ctx.reloj.en(cuando):
            esc = reclamaciones.reclamar(db, t, tk, quien, motivo, explicacion)
        ctx.hechos.append((tk, None, None))
        if respuesta:
            resp_t = en_horario(cuando + timedelta(minutes=rnd.randint(25, 90)), zona, rnd)
            if resp_t >= ctx.limite:
                continue
            with ctx.reloj.en(resp_t):
                reclamaciones.atender(db, t, esc, ctx.coord, respuesta)
                svc.responder(db, t, tk, f"{_primer(tec.nombre)}, prioridad máxima: el cliente ha reclamado. Ve mañana a primera hora con el kit de rodillos.",
                              usuario=ctx.coord, interno=True, avisar=False)
            dia_v = siguiente_laborable(resp_t.astimezone(zona).date())
            llegada = ctx.ag.hueco([tec.id], _momento(dia_v, 8.5, zona), 75)
            if llegada is not None:
                with ctx.reloj.en(resp_t + timedelta(minutes=5)):
                    a = asvc.crear(db, t, tk, ctx.coord, externa=None, ejecutor=tec, modalidad="presencial", fecha=llegada, duracion=60,
                                   direccion=e.direccion or "", persona=contacto.nombre, telefono=contacto.telefono or "",
                                   instrucciones="Cambiar los rodillos de la bandeja 2 y probar varias facturas de salida.")
                    asvc.sincronizar_cita(db, a, tk)
                ctx.ag.reservar(tec.id, llegada, llegada + timedelta(minutes=60))
                if llegada + timedelta(minutes=60) < ctx.limite:
                    a.llegada_en, a.salida_en, a.minutos, a.km = llegada, llegada + timedelta(minutes=55), 55, KM.get(k, 12)
                    a.trabajo_realizado, a.materiales = "Cambiados los rodillos de la bandeja 2; probadas diez facturas de salida sin atascos.", "Kit de rodillos"
                    with ctx.reloj.en(a.salida_en):
                        asvc.firmar(db, t, a, tk, firma_png(rnd, contacto.nombre), contacto.nombre)
                        asvc.sincronizar_cita(db, a, tk)
                        svc.resolver(db, t, tk, tec, "resumen", "Cambiados los rodillos de la bandeja 2 de la impresora de recepción; probadas diez facturas sin atascos.")


# ---- Agenda -----------------------------------------------------------------------------------------------------------

def _cita(ctx: Ctx, gente, titulo: str, inicio: datetime, minutos: int, lugar: str, notas: str, ticket: Ticket | None = None,
          creador: Usuario | None = None) -> int:
    n = 0
    for u in gente:
        if u is None:
            continue
        fin = inicio + timedelta(minutes=minutos)
        ctx.db.add(Cita(tenant_id=ctx.t.id, usuario_id=u.id, titulo=titulo[:160], inicio=inicio, fin=fin, lugar=lugar[:300], notas=notas[:2000],
                        ticket_id=ticket.id if ticket else None, creado_por_id=(creador or ctx.coord).id, avisado=inicio < ctx.ahora,
                        aviso_min=15))
        ctx.ag.reservar(u.id, inicio, fin)
        n += 1
    return n


def _equipo(ctx: Ctx) -> list[Usuario]:
    return [u for u in ctx.usuarios.values() if u.rol in ("coordinador", "supervisor", "tecnico")]


def _reuniones(ctx: Ctx, dias: int) -> int:
    """Antes que nada (las visitas ya buscarán hueco alrededor): reunión de los lunes y revisión de plazos de los viernes."""
    n = 0
    desde, hasta = ctx.hoy - timedelta(days=dias), ctx.hoy + timedelta(days=14)
    lunes = desde - timedelta(days=desde.weekday())
    oficina = "Oficina · sala de reuniones"
    while lunes <= hasta:
        d = lunes
        while not laborable(d) and d < lunes + timedelta(days=4):
            d += timedelta(days=1)
        if desde <= d <= hasta:
            ini = ctx.ag.hueco([u.id for u in _equipo(ctx)], _momento(d, 9.0, ctx.zona), 30, dias=1, ultima=11)
            if ini:
                n += _cita(ctx, _equipo(ctx), "Reunión semanal del equipo", ini, 30, oficina,
                           "Orden del día: tickets fuera de plazo, escalados abiertos, asistencias y pedidos de la semana, y quién está de vacaciones.")
        viernes = lunes + timedelta(days=4)
        while not laborable(viernes) and viernes > lunes:
            viernes -= timedelta(days=1)
        if desde <= viernes <= hasta and ctx.sup is not None:
            ini = ctx.ag.hueco([ctx.coord.id, ctx.sup.id], _momento(viernes, 12.5, ctx.zona), 30, dias=1, ultima=13.5)
            if ini:
                n += _cita(ctx, [ctx.coord, ctx.sup], "Revisión semanal de plazos y valoraciones", ini, 30, oficina,
                           "Repasar en Equipo los tickets fuera de plazo y las valoraciones de 1-2 estrellas de la semana; decidir apoyos para la siguiente.")
        lunes += timedelta(days=7)
    return n


def _agenda(ctx: Ctx) -> int:
    db, t, zona, hoy = ctx.db, ctx.t, ctx.zona, ctx.hoy
    n = 0

    def dia_a(delta: int) -> date:
        d = hoy + timedelta(days=delta)
        while not laborable(d):
            d += timedelta(days=1 if delta >= 0 else -1)
        return d

    def ticket(asunto: str) -> Ticket | None:
        return db.execute(select(Ticket).where(Ticket.tenant_id == t.id, Ticket.asunto == asunto)).scalars().first()

    # Mantenimiento preventivo mensual de cada cliente con su técnico habitual (dos ya hechos, dos por venir).
    for k, delta in (("HO", -4), ("CL", -6), ("FE", 3), ("AS", 8)):
        e, u = ctx.empresas.get(k), ctx.u(HABITUAL[k])
        if e is None or u is None:
            continue
        resp = next((c for c in ctx.contactos.get(k, []) if c.nivel in ("directivo", "autorizado")), None) or (ctx.contactos.get(k) or [None])[0]
        ini = ctx.ag.hueco([u.id], _momento(dia_a(delta), 9.0, zona), 120, dias=3)
        if ini:
            n += _cita(ctx, [u], f"Mantenimiento preventivo mensual · {e.nombre}", ini, 120, e.direccion or e.nombre,
                       "Revisar copias de seguridad, actualizaciones pendientes, espacio en disco, antivirus, SAI y tóner de las impresoras."
                       + (f" Contacto: {resp.nombre} ({resp.telefono})." if resp else ""))
    # Proyecto del hotel, proveedor de la cabina y formación (los tickets de la parte fija).
    ana, javier, sup, coord = ctx.u("Ana Rodríguez"), ctx.u("Javier Díaz"), ctx.sup, ctx.coord
    hotel, asesoria, ferreteria = ctx.empresas.get("HO"), ctx.empresas.get("AS"), ctx.empresas.get("FE")
    sobremesas, lentitud = ticket("Preparar los sobremesas nuevos de recepción"), ticket("Lentitud en el servidor de archivos")
    if ana and hotel:
        ini = ctx.ag.hueco([ana.id], _momento(dia_a(6), 9.0, zona), 150, dias=3)
        if ini:
            n += _cita(ctx, [ana], "Entrega de los sobremesas de recepción", ini, 150, hotel.direccion or hotel.nombre,
                       "Llevar los tres sobremesas preparados y pasar los datos de cada puesto. La llave de la sala de servidores la tiene recepción; contacto: David Castro.",
                       sobremesas)
    if sup and hotel and lentitud:
        jueves = hoy + timedelta(days=(3 - hoy.weekday()) % 7 or 7)
        while not laborable(jueves):
            jueves += timedelta(days=1)
        ini = ctx.ag.hueco([sup.id], _momento(jueves, 10.0, zona), 90, dias=2)
        if ini:
            n += _cita(ctx, [sup], "Cambio del disco degradado con el proveedor de la cabina", ini, 90, hotel.direccion or hotel.nombre,
                       "El proveedor trae el disco. Comprobar que el RAID termina de reconstruirse antes de irse y avisar a recepción del corte de 10 minutos.",
                       lentitud)
    if javier and asesoria:
        ini = ctx.ag.hueco([javier.id], _momento(dia_a(9), 12.0, zona), 120, dias=3)
        if ini:
            n += _cita(ctx, [javier], f"Formación de Microsoft 365 · {asesoria.nombre}", ini, 120, asesoria.direccion or asesoria.nombre,
                       "Sesión para el personal de la asesoría: OneDrive, Teams y el buzón compartido. Llevar el proyector pequeño.")
    if ferreteria:
        maria = next((c for c in ctx.contactos.get("FE", []) if c.nivel == "directivo"), None)
        ini = ctx.ag.hueco([coord.id], _momento(dia_a(5), 10.0, zona), 60, dias=3)
        if ini:
            n += _cita(ctx, [coord], f"Reunión mensual de servicio · {ferreteria.nombre}", ini, 60, ferreteria.direccion or ferreteria.nombre,
                       f"Con {maria.nombre if maria else 'la gerencia'}: informe del mes, reclamación de las etiquetas, tickets abiertos y el pedido del almacén.")
    if hotel and sup:
        ini = ctx.ag.hueco([coord.id, sup.id], _momento(dia_a(14), 11.0, zona), 60, dias=3)
        if ini:
            n += _cita(ctx, [coord, sup], "Seguimiento del proyecto «Renovación de equipos de recepción»", ini, 60, hotel.direccion or hotel.nombre,
                       "Con David Castro: estado de los sobremesas entregados, fecha para el portátil de dirección y horas consumidas del proyecto.", sobremesas)
    # Llamadas de seguimiento de lo que espera al cliente o a un tercero, y conexiones remotas de lo abierto hoy.
    esperando = [tk for tk, g, _r in ctx.hechos if tk.estado in ("pendiente", "tercero") and tk.asignado_id][-4:]
    for tk in esperando:
        u, c = db.get(Usuario, tk.asignado_id), db.get(Contacto, tk.contacto_id) if tk.contacto_id else None
        ini = ctx.ag.hueco([u.id], _momento(siguiente_laborable(hoy), 10.0, zona), 15, dias=3)
        if ini and c:
            n += _cita(ctx, [u], f"Llamada de seguimiento · {tk.codigo}", ini, 15, "Por teléfono",
                       f"Llamar a {c.nombre} ({c.telefono or 'sin teléfono'}) sobre «{tk.asunto}». Espera: {tk.motivo_espera or '—'}.", tk, creador=u)
    remotos = [tk for tk, g, _r in ctx.hechos if g is not None and tk.estado == "abierto" and tk.asignado_id
               and not any(p[1] == "visita" for p in g.pasos) and tk.creado.astimezone(zona).date() == hoy][-3:]
    for tk in remotos:
        u, c = db.get(Usuario, tk.asignado_id), db.get(Contacto, tk.contacto_id) if tk.contacto_id else None
        ini = ctx.ag.hueco([u.id], max(ctx.ahora + timedelta(minutes=30), _momento(hoy, 8.5, zona)), 30, dias=2)
        if ini and c:
            n += _cita(ctx, [u], f"Conexión remota · {tk.codigo}", ini, 30, "En remoto",
                       f"{c.nombre} deja el equipo encendido; si no responde, llamar al {c.telefono or 'teléfono de la empresa'}.", tk, creador=u)
    return n


# ---- Conocimiento, nóminas, avisos y auditoría ------------------------------------------------------------------------

def _conocimiento(ctx: Ctx) -> int:
    """Artículos que escribe el técnico a partir de un ticket resuelto de su tema (y que luego sirven en otros)."""
    db, t, rnd = ctx.db, ctx.t, ctx.rnd
    n = 0
    for cat, titulo, sintomas, causa, interna, mostrar in ARTICULOS:
        candidatos = [(tk, g, r) for tk, g, r in ctx.hechos if g is not None and g.articulo == cat and r is not None]
        if not candidatos:
            continue
        tk, g, resuelto = candidatos[0]
        autor = db.get(Usuario, tk.asignado_id) if tk.asignado_id else ctx.coord
        with ctx.reloj.en(en_horario(resuelto + timedelta(minutes=30), ctx.zona, rnd)):
            a = ArticuloConocimiento(tenant_id=t.id, titulo=titulo, sintomas=sintomas, causa=causa, solucion=interna, solucion_mostrar=mostrar,
                                     categoria=cat, estado="publicado", publico=bool(mostrar), origen="ticket", ticket_origen_id=tk.id,
                                     creado_por_id=autor.id, revisado_por_id=(ctx.sup or autor).id)
            db.add(a)
            db.flush()
            conocimiento.marcar_resultado(db, tk, a, "sirvio", autor)
        for otro, _g, r in candidatos[1:]:
            if r > resuelto:
                with ctx.reloj.en(r - timedelta(minutes=5)):
                    conocimiento.marcar_resultado(db, otro, a, "sirvio", db.get(Usuario, otro.asignado_id) if otro.asignado_id else autor)
                a.ultima_vez = r
        n += 1
    return n


def _nominas(ctx: Ctx) -> None:
    """Administración envía la nómina del mes pasado a cada persona del equipo (una por persona, con su PDF y «Recibí
    conforme»). La demo no lleva importes: el PDF es un documento de ejemplo."""
    db, t, zona, rnd = ctx.db, ctx.t, ctx.zona, ctx.rnd
    rosa = ctx.u("Rosa Delgado")
    if rosa is None:
        return
    from app.servicios.informes import MESES
    primero = ctx.hoy.replace(day=1)
    ultimo = primero - timedelta(days=1)
    dia = ultimo
    while not laborable(dia):
        dia -= timedelta(days=1)
    mes = f"{MESES[ultimo.month - 1].lower()} de {ultimo.year}"
    # El personal de la demo (nunca las cuentas reales que se conservan al recargar, como admin@masoft.es).
    validos = {u.id for u in documentacion.posibles_destinatarios(db, t)}
    gente = [u for n in ("Luis Grillo", "Laura Martín", "Carlos Pérez", "Ana Rodríguez", "Javier Díaz")
             if (u := ctx.u(n)) is not None and u.id in validos]
    for i, u in enumerate(sorted(gente, key=lambda x: x.nombre)):
        envio = _momento(dia, 12.0 + i * 0.05, zona)
        with ctx.reloj.en(envio):
            d = documentacion.enviar(db, t, rosa, tipo="nomina", titulo=f"Nómina de {mes}", pide_aceptacion=True,
                                     texto=f"Hola, {_primer(u.nombre)}: tienes disponible tu nómina de {mes}. Revísala y pulsa «Acepto» como recibí conforme.",
                                     destinatarios_ids={u.id}, archivo=(f"nomina_{ultimo:%Y_%m}_{u.nombre.split()[0].lower()}.pdf", _pdf_nomina(t, u, mes)))
            db.flush()
        dd = documentacion.destinatario(db, d, u.id)
        if dd is None or rnd.random() < 0.15:
            continue  # alguno sin abrir todavía
        leido = en_horario(envio + timedelta(hours=rnd.randint(1, 30)), zona, rnd)
        if leido >= ctx.limite:
            continue
        with ctx.reloj.en(leido):
            documentacion.marcar_leido(dd, "203.0.113.45")
            if rnd.random() < 0.85:
                documentacion.responder(d, dd, "acepto", "", "203.0.113.45")


def _pdf_nomina(t: Tenant, u: Usuario, mes: str) -> bytes:
    import io

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(60, 780, f"Nómina de {mes}")
    c.setFont("Helvetica", 11)
    c.drawString(60, 750, f"Persona trabajadora: {u.nombre}")
    c.drawString(60, 732, f"Empresa: {(t.datos_legales or {}).get('razon_social') or t.nombre}")
    c.drawString(60, 700, "Documento de ejemplo de la demostración de MASupport.")
    c.drawString(60, 682, "En una empresa real, aquí va el recibo de salarios en PDF que prepara la gestoría.")
    c.showPage()
    c.save()
    return buf.getvalue()


def _avisos(ctx: Ctx) -> None:
    for tk, _g, _r in ctx.hechos:
        if not tk.asignado_id:
            continue
        reciente = (ctx.ahora - tk.creado) < timedelta(hours=20)
        ctx.db.add(Notificacion(tenant_id=ctx.t.id, usuario_id=tk.asignado_id, titulo=f"Te han asignado el ticket {tk.codigo}", texto=tk.asunto[:500],
                                enlace=f"/tickets/{tk.numero}", leida=not reciente, enviada=True, enviar_desde=tk.creado, creado=tk.creado))


def _auditoria(ctx: Ctx, dias: int) -> None:
    """Accesos de cada día laborable, siempre después de fichar la entrada (el equipo) o en horario de oficina (clientes)."""
    db, t, rnd, zona = ctx.db, ctx.t, ctx.rnd, ctx.zona
    for atras in range(dias, -1, -1):
        dia = ctx.hoy - timedelta(days=atras)
        if not laborable(dia):
            continue
        for u in ctx.usuarios.values():
            if not u.password_hash:
                continue
            cliente = u.rol in ("cliente", "it_interino", "externo_responsable", "externo_tecnico")
            if cliente and rnd.random() < 0.6:
                continue
            momento = _momento(dia, rnd.uniform(8.35, 9.0) if not cliente else rnd.uniform(9.0, 16.5), zona)
            if momento >= ctx.limite:
                continue
            ip = f"83.{rnd.randint(40, 60)}.{rnd.randint(1, 250)}.{rnd.randint(1, 250)}"
            db.add(Auditoria(tenant_id=t.id, usuario_id=u.id, usuario_nombre=u.nombre, accion="acceso", detalle={}, ip=ip, creado=momento))


# ---- La parte fija (demo.py y reiniciar_demo.py), en horario ----------------------------------------------------------

def _fijos_en_horario(ctx: Ctx) -> None:
    """Los tickets fijos se crean «ahora menos N horas» y sus mensajes a la hora de la carga: se pasan a la jornada del
    equipo (sin festivos) y los mensajes se reparten uno tras otro desde la apertura, sin llegar al futuro."""
    db, t, zona, rnd = ctx.db, ctx.t, ctx.zona, ctx.rnd
    tope = ctx.ahora - timedelta(minutes=2)
    for tk in db.execute(select(Ticket).where(Ticket.tenant_id == t.id)).scalars():
        msgs = list(db.execute(select(Mensaje).where(Mensaje.ticket_id == tk.id).order_by(Mensaje.creado)).scalars())
        if not msgs:
            continue
        carga = [m for m in msgs if m.creado >= msgs[-1].creado - timedelta(minutes=5)]
        tk.creado = hacia_atras(tk.creado, zona, rnd)
        orden = [carga[0]] + [m for m in msgs if m not in carga] + carga[1:]
        orden[0].creado = paso = tk.creado
        for i, m in enumerate(orden[1:], start=1):
            nuevo = en_horario(paso + timedelta(minutes=rnd.randint(15, 150)), zona, rnd)
            if nuevo >= tope:
                cierre = min(tope, datetime.combine(paso.astimezone(zona).date(), time(16, 55), zona))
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
        nuevo = hacia_atras(r.inicio, zona, rnd)
        if nuevo != r.inicio:
            r.inicio, r.fin = nuevo, nuevo + (r.fin - r.inicio) if r.fin else None


def _asistencias_fijas_en_horario(ctx: Ctx) -> None:
    """Las asistencias fijas van a «ahora ± N horas»: las previstas pasan a un hueco laborable futuro y las hechas, a uno
    pasado (recalculando la huella de los partes sin firma dibujada)."""
    db, t, zona, rnd = ctx.db, ctx.t, ctx.zona, ctx.rnd
    for a in db.execute(select(Asistencia).where(Asistencia.tenant_id == t.id)).scalars():
        tk = db.get(Ticket, a.ticket_id)
        if a.estado in ("propuesta", "aceptada") and a.fecha_prevista:
            m = a.fecha_prevista
            if not (laborable(m.astimezone(zona).date()) and 8.5 <= _hora(m, zona) <= 16.0 and not COMIDA[0] <= _hora(m, zona) < COMIDA[1]) or m <= ctx.ahora:
                dia = max(m.astimezone(zona).date(), ctx.hoy)
                while not laborable(dia) or _momento(dia, 9.0, zona) <= ctx.ahora:
                    dia += timedelta(days=1)
                a.fecha_prevista = _momento(dia, rnd.choice((9, 10, 11.5, 15.5)), zona)
            asvc.sincronizar_cita(db, a, tk)
        elif a.llegada_en and not a.firma_ruta:
            nueva = hacia_atras(a.llegada_en, zona, rnd)
            if COMIDA[0] <= _hora(nueva, zona) < COMIDA[1]:
                nueva = _momento(nueva.astimezone(zona).date(), 11.0, zona)
            if nueva != a.llegada_en:
                dif = nueva - a.llegada_en
                a.llegada_en += dif
                a.salida_en = a.salida_en + dif if a.salida_en else None
                a.firmado_en = a.firmado_en + dif if a.firmado_en else None
                a.fecha_prevista = a.llegada_en
                if a.huella:
                    a.huella = asvc.huella_parte(a, tk, "")
            asvc.sincronizar_cita(db, a, tk)
