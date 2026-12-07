"""Genera presentacion_MASupport.html (raíz del proyecto): presentación comercial para clientes, un solo archivo con las
capturas dentro (WebP en base64), para enviarla o abrirla sin conexión. Mismo diseño que la de MAKeeping.

Uso:  python gen_presentacion.py          (necesita Pillow)
Capturas: carpeta capturas/ = las de masoft.es (MASOFT\\WEB\\MASOFT\\assets\\masupport, demo multiempresa con guiones, datos
ficticios). Textos sacados de masupport.jsx de la web, comprobados contra el código.
Reglas de MASupport: solo multiempresa (IT interno parado), NADA de importes. No prometer lo que no hace (p. ej. el borrado
automático a los 7 días del fin de la prueba NO está implementado: no se menciona).
"""
import base64
import io
import pathlib
import sys

try:
    from PIL import Image
except ImportError:
    sys.exit("Falta Pillow: pip install pillow")

AQUI = pathlib.Path(__file__).resolve().parent
CAPT = AQUI / "capturas"
SALIDA = AQUI.parent.parent / "presentacion_MASupport.html"
FECHA = "Noviembre 2026"


def img(nombre: str, ancho: int) -> str:
    ruta = CAPT / f"{nombre}.webp"
    if not ruta.is_file():
        sys.exit(f"Falta la captura {ruta}")
    with Image.open(ruta) as im:
        if im.width <= ancho:  # ya es WebP del tamaño justo: tal cual, sin volver a comprimir
            return "data:image/webp;base64," + base64.b64encode(ruta.read_bytes()).decode()
        im = im.convert("RGB").resize((ancho, round(im.height * ancho / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=86, method=6)
    return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()


def web(nombre: str, url: str) -> str:
    return (f'<figure class="navegador"><div class="barra"><i></i><i></i><i></i><span>{url}</span></div>'
            f'<img src="{img(nombre, 1440)}" alt=""></figure>')


def movil(nombre: str, clase: str = "") -> str:
    return f'<figure class="movil {clase}"><img src="{img(nombre, 560)}" alt=""></figure>'


# Icono de la app (ic_launcher): ticket blanco con el detalle rojo de la marca sobre azul marino
LOGO = ('<svg viewBox="22 22 64 64" aria-hidden="true"><rect x="22" y="22" width="64" height="64" rx="16" fill="#1a3a5c"/>'
        '<path fill="#fff" d="M30,38 Q30,34 34,34 L74,34 Q78,34 78,38 L78,46 Q73,47 73,54 Q73,61 78,62 L78,70 Q78,74 74,74 L34,74 '
        'Q30,74 30,70 L30,62 Q35,61 35,54 Q35,47 30,46 Z"/><path fill="#1a3a5c" d="M60,38h3v5h-3z M60,48h3v5h-3z M60,58h3v5h-3z '
        'M60,68h3v2h-3z"/><path fill="#e8563f" d="M40,48h14v4H40z M40,56h10v4H40z"/></svg>')

URL = "suempresa.masupport.es"


def puntos(*items: tuple[str, str]) -> str:
    return '<ul class="puntos">' + "".join(f"<li><b>{t}</b><span>{d}</span></li>" for t, d in items) + "</ul>"


def diapo(contenido: str, clase: str = "") -> str:
    return f'<section class="diapo {clase}">{contenido}</section>'


def cabecera(etiqueta: str, titulo: str, sub: str = "") -> str:
    return (f'<header class="cab"><span class="etiqueta">{etiqueta}</span><h2>{titulo}</h2>'
            + (f"<p>{sub}</p>" if sub else "") + "</header>")


def tarjetas(items, clase: str = "") -> str:
    return f'<div class="rejilla3 {clase}">' + "".join(f'<div class="tarjeta"><h3>{h}</h3><p>{p}</p></div>' for h, p in items) + "</div>"


def franja(*t: str) -> str:
    return '<div class="franja">' + "".join(f"<span>{x}</span>" for x in t) + "</div>"


def lado(nombre: str, url: str, *pts, corta: bool = False) -> str:
    return f'<div class="dos"><div class="grande{" corta" if corta else ""}">{web(nombre, url)}</div>{puntos(*pts)}</div>'


def pareja(a: tuple[str, str, str], b: tuple[str, str, str]) -> str:
    return ('<div class="dos-igual">' + "".join(f'<div>{web(n, u)}<p class="pie">{t}</p></div>' for n, u, t in (a, b)) + "</div>")


def construir() -> str:
    d = []
    # 1. Portada
    d.append(diapo(f"""
      <div class="portada-texto">
        <div class="marca">{LOGO}<span>MASupport</span></div>
        <h1>El soporte informático,<br><em>ordenado de principio a fin</em></h1>
        <p class="lema">Tickets, coordinación, agenda, visitas con parte firmado, tiempo, material, inventario y un portal para
        sus clientes, en una sola plataforma. Para empresas que dan soporte informático a otras empresas.</p>
        <p class="firma">Masoft.es · {FECHA}</p>
      </div>
      <div class="portada-img">{web("ticket", URL)}{movil("movil_ticket", "flota")}</div>
    """, "portada"))

    # 2. El reto
    d.append(diapo(cabecera("El reto", "El soporte, repartido en demasiados sitios",
                            "Programa de tickets, agenda, hojas de horas, partes en papel y correo: cada cosa por su lado.") +
                   tarjetas([
                       ("Peticiones por todas partes", "Correos, llamadas y mensajes que llegan a personas distintas, sin número ni plazo."),
                       ("Plazos que se escapan", "Nadie ve a tiempo lo que va a vencer ni quién está sobrecargado."),
                       ("Horas que no se registran", "El tiempo se apunta al final del día, de memoria, o no se apunta."),
                       ("Partes en papel", "Visitas sin firma clara, kilómetros y materiales que se pierden por el camino."),
                       ("«¿Cómo va lo mío?»", "Clientes que llaman para preguntar en qué punto está su incidencia."),
                       ("Cifras que hay que preparar", "Informes para clientes y dirección hechos a mano en hojas de cálculo."),
                   ], "roja") +
                   '<div class="destacado">MASupport reúne todo eso <b>en un solo sitio</b>: cada paso deja rastro en el ticket, '
                   'quién, qué y cuándo.</div>'))

    # 3. La solución
    d.append(diapo(cabecera("La solución", "Todo el soporte, en un solo sitio",
                            "Cada empresa de soporte tiene su espacio, separado del resto, con su equipo, sus clientes y su dirección.") + """
      <div class="cifras">
        <div><span>3</span><b>vías de entrada</b><p>Portal, correo y teléfono, en una sola bandeja</p></div>
        <div><span>8</span><b>perfiles</b><p>Cada persona ve y hace solo lo que le toca</p></div>
        <div><span>2</span><b>barreras entre empresas</b><p>En el código y en la propia base de datos</p></div>
        <div><span class="txt">Web + Android</span><p>En la oficina, en casa del cliente y en el móvil</p></div>
      </div>""" + tarjetas([
        ("Para su equipo", "Cada técnico sabe qué tiene, qué vence y dónde tiene que estar. El tiempo se registra trabajando, no rellenando hojas al final del día."),
        ("Para quien coordina", "La cola, la carga de cada persona, los escalados y las reclamaciones a la vista, y las cifras de cada técnico y de cada cliente sin preparar nada."),
        ("Para sus clientes", "Un portal con su nombre donde abren solicitudes, ven en qué punto están, aprueban presupuestos y consultan sus equipos."),
    ]) + '<div class="destacado">Hecho a partir de años de trabajo diario en soporte informático: <b>lo que se necesita a las ocho de la mañana con la cola llena</b>.</div>'))

    # 4. Cómo trabaja
    d.append(diapo(cabecera("Cómo trabaja", "De la llamada al informe, sin perder nada") + """
      <ol class="flujo">
        <li><b>Entra la incidencia</b><small>Portal · correo · teléfono</small><span>El cliente la abre en su portal, escribe al correo de soporte o llama. Todo llega numerado, con su empresa, su contacto y su plazo.</span></li>
        <li><b>Se reparte</b><small>Coordinación · plazos</small><span>Coordinación ve la cola sin asignar, la carga de cada técnico y lo que vence. Asignar o reasignar es un clic.</span></li>
        <li><b>Se resuelve</b><small>Conversación · visita · parte</small><span>Conversación con el cliente, notas internas, cronómetro, pedido de material y, si hace falta, visita con parte firmado en pantalla.</span></li>
        <li><b>Se mide</b><small>Estadísticas · valoraciones</small><span>Plazos cumplidos, tiempo por cliente y por técnico, valoraciones e informes en PDF. El tiempo facturable sale a Excel.</span></li>
      </ol>""" + f'<div class="ancha baja">{web("tickets", URL + "/tickets")}</div>'))

    # 5. Inicio del técnico
    d.append(diapo(cabecera("El técnico", "Cada técnico sabe qué tiene y qué vence") +
                   lado("inicio_tecnico", URL + " · Inicio",
                        ("Sus tickets ordenados por plazo", "Lo que vence, en rojo."),
                        ("El tiempo de hoy", "Registrado y pendiente de registrar, siempre a la vista."),
                        ("Configuraciones pendientes", "Equipos por preparar con su plantilla paso a paso."),
                        ("Su agenda de hoy y mañana", "Citas y visitas, cada una con su ticket."))))

    # 6. Ficha del ticket
    d.append(diapo(cabecera("Tickets", "Toda la historia de una incidencia en una pantalla",
                            "Plazos con horario laboral y festivos, estados con motivo que ve el cliente, personas en copia, fusionar, destacar, seguir y escalar.") +
                   lado("ticket", URL + " · Ticket #56",
                        ("Conversación con el cliente", "Y notas internas en amarillo que el cliente nunca ve."),
                        ("Espera con motivo", "«Esperando el material del pedido 9»: el cliente lo ve en su portal."),
                        ("Cronómetro, escalado y propiedades", "A un clic, sin salir del ticket."),
                        ("Pedido de material desde el ticket", "Administración lo recibe y lo sigue hasta la entrega."))))

    # 7. Tiempo
    d.append(diapo(cabecera("Tiempo", "El tiempo se registra solo, trabajando",
                            "Cronómetro por ticket, «Mi tiempo» del día para revisar y confirmar, bolsas de horas por cliente y tiempo facturable con mínimo y redondeo.") +
                   pareja(("cronometros", URL + " · Cronómetros", "El que está en marcha, los detenidos con su tiempo de hoy y los tickets asignados, para empezar a contar con un clic."),
                          ("mi_tiempo", URL + " · Mi tiempo", "Cada registro del día con su ticket, sus minutos y su nota. Se revisa, se confirma el día y se ven los últimos siete días."))))

    # 8. Coordinación
    d.append(diapo(cabecera("Coordinación", "La cola, la carga y los problemas, de un vistazo") +
                   lado("coordinacion", URL + " · Coordinación",
                        ("Escalados y reclamaciones", "Las situaciones de conflicto con un cliente, las primeras y en rojo."),
                        ("Cola sin asignar con su plazo", "Asignar es elegir a la persona en la misma lista."),
                        ("Carga de cada persona", "Abiertos y fuera de plazo de cada técnico."),
                        ("Reasignar sin perder nada", "Se conserva el tiempo que cada uno ha dedicado."))))

    # 9. Agenda
    d.append(diapo(cabecera("Agenda", "Agenda personal y del equipo",
                            "Semana y mes; las citas se arrastran de un día a otro o de un técnico a otro, y las visitas salen solas de los tickets.") +
                   pareja(("agenda_equipo_mes", URL + " · Agenda del equipo", "Todo el equipo en el mes: reuniones, mantenimientos, visitas y llamadas de seguimiento, cada una con su ticket."),
                          ("agenda_equipo", URL + " · Agenda del día", "Una columna por técnico; las citas se arrastran de una persona a otra para pasárselas."))))

    # 10. Asistencias
    d.append(diapo(cabecera("Asistencias", "Visitas con parte firmado en pantalla",
                            "Presenciales o remotas, con instrucciones, kilómetros, materiales y la firma del cliente.") + f"""
      <div class="dos"><div class="grande corta">{web("asistencia", URL + " · Asistencia 10")}</div>
      <div class="moviles mini">{movil("movil_asistencia")}</div></div>""" +
                   franja("La huella del parte indica que no se ha modificado después de firmar", "Parte en PDF",
                          "Coordinación valida o devuelve para corregir", "También para subcontratas")))

    # 11. Pedidos
    d.append(diapo(cabecera("Material", "Pedidos de material, del presupuesto a la entrega",
                            "Soporte pide, Administración presupuesta en sus programas, el cliente acepta en su portal y el material se sigue hasta la entrega.") +
                   pareja(("pedidos", URL + " · Pedidos", "En administración, pendiente del cliente, pedido al proveedor y recibido. Sin importes en la plataforma."),
                          ("pedido", URL + " · Pedido", "Qué hace falta y para qué cliente. Administración registra el presupuesto y si el cliente lo acepta."))))

    # 12. Clientes e inventario
    d.append(diapo(cabecera("Clientes", "Cada cliente, con su contrato y sus equipos") +
                   pareja(("empresa", URL + " · Empresa cliente", "Datos, contrato con sus plazos, bolsa de horas consumida, contactos, conexión con su Intune y últimos tickets."),
                          ("equipo_ficha", URL + " · Equipo", "Número de serie, quién lo usa, garantía, cambios de equipo con borrado de datos registrado, configuración y asistencias."))))

    # 13. Conocimiento
    d.append(diapo(cabecera("Base de conocimiento", "Lo que se resuelve una vez, sirve para siempre",
                            "Cada artículo con su solución interna y la que puede ver el cliente. Aparecen solos en los tickets parecidos y se sugieren al cliente al escribir.") +
                   pareja(("conocimiento", URL + " · Conocimiento", "Artículos por categoría con sus usos y su porcentaje de acierto; internos o visibles para el cliente."),
                          ("articulo", URL + " · Artículo", "Síntomas, causa y solución interna; aparte, la solución que verá el cliente en su portal."))))

    # 14. Portal del cliente
    d.append(diapo(cabecera("Portal de sus clientes", "Menos llamadas preguntando «¿cómo va lo mío?»",
                            "Sus clientes abren y siguen sus solicitudes, aprueban presupuestos y consultan sus equipos y la ayuda, con su marca y su dirección.") + f"""
      <div class="dos"><div class="grande corta">{web("portal_ticket", URL + " · Portal")}</div>
      <div class="moviles mini">{movil("movil_portal_nueva")}{movil("movil_portal_ticket")}</div></div>""" +
                   franja("Las notas internas nunca le llegan", "Diagnóstico descargable del ordenador al abrir una solicitud",
                          "Ayuda con soluciones paso a paso")))

    # 15. Estadísticas
    d.append(diapo(cabecera("Estadísticas e informes", "Las cifras, sin preparar nada",
                            "Por técnico, por empresa cliente, por categoría y por vía de entrada, con comparativa del periodo anterior.") +
                   pareja(("estadisticas", URL + " · Estadísticas", "Tickets nuevos y resueltos, plazos, satisfacción, tiempo registrado y facturable."),
                          ("equipo", URL + " · Equipo", "Resueltos, plazos cumplidos, primera respuesta, valoración y tiempo de cada persona frente a la media.")) +
                   franja("Informes en PDF para sus clientes, con aprobación previa de coordinación", "Valoraciones de los clientes", "Tiempo facturable a Excel")))

    # 16. Equipo interno
    d.append(diapo(cabecera("Su equipo", "Control horario y documentación al personal") +
                   pareja(("horario_equipo", URL + " · Control horario", "Quién está trabajando ahora, las horas del mes de cada persona y las correcciones de fichaje por aprobar."),
                          ("documentacion", URL + " · Documentación", "Nóminas, avisos y protocolos con acuse de lectura y conformidad, y aviso de lo que sigue sin leer."))))

    # 17. Móvil y tema oscuro
    d.append(diapo(cabecera("En el móvil", "En la oficina, en casa del cliente y en el bolsillo",
                            "Toda la plataforma se adapta al móvil. Además, los técnicos tienen una app Android con sus tickets, sus asistencias, el parte con firma y el cronómetro.") + f"""
      <div class="dos"><div class="moviles cuatro">{movil("movil_ticket")}{movil("movil_asistencia")}{movil("movil_portal_ticket")}{movil("movil_portal_nueva")}</div>
      <div class="oscuro">{web("oscuro_inicio", URL + " · Tema oscuro")}<p class="pie">Cada persona elige tema claro u oscuro, también sus clientes.</p></div></div>""" +
                   franja("App Android para los técnicos", "Vinculación con un código QR de un solo uso", "Portal del cliente también en el móvil", "Parte firmado con el dedo en pantalla")))

    # 18. Integraciones
    d.append(diapo(cabecera("Se adapta a cómo trabaja", "Integraciones y extras") +
                   tarjetas([
                       ("Correo de Microsoft 365 o cualquier otro", "Buzones de Microsoft 365 o por IMAP/SMTP: el correo entra como ticket y las respuestas salen desde su dirección."),
                       ("Entrar con Microsoft", "Inicio de sesión con la cuenta de Microsoft (Entra ID) además de usuario y contraseña, y equipos importados de Intune."),
                       ("Traiga sus datos", "Importación desde Freshdesk, Zendesk, Jira, GLPI y otros, y exportación de todo a Excel, CSV o JSON cuando quiera."),
                       ("Subcontratas", "Autónomos y empresas externas reciben solo sus asistencias, con su propio responsable y sus técnicos."),
                       ("Asistente de IA opcional", "Prepara respuestas, resúmenes y artículos como sugerencia, siempre revisada por una persona y con los datos personales anonimizados."),
                       ("Su dominio", "Su empresa entra por su dirección en masupport.es y, si quiere, también por un dominio suyo, con HTTPS automático."),
                   ]) + '<div class="destacado">Sin atarle: <b>exporte todo</b> a Excel, CSV o JSON cuando quiera.</div>'))

    # 19. Perfiles
    d.append(diapo(cabecera("Perfiles", "Cada persona ve solo lo suyo",
                            "La regla se comprueba en el servidor en cada petición, no solo en lo que se ve en pantalla.") + """
      <div class="tabla">
        <div><b>Administrador</b><span>Todo lo de su empresa: equipo, clientes, ajustes, buzones, plazos, datos legales y exportaciones.</span></div>
        <div><b>Coordinación</b><span>Reparte y reasigna, atiende escalados, valida partes, aprueba informes y ve la agenda y las cifras del equipo.</span></div>
        <div><b>Supervisión</b><span>Lo mismo que coordinación, limitado a sus grupos.</span></div>
        <div><b>Técnico</b><span>Sus tickets, sus asistencias, su tiempo y su agenda. Nada que no le corresponda.</span></div>
        <div><b>Administración</b><span>Los pedidos (presupuesto, aceptación y compra), el control horario y los kilómetros.</span></div>
        <div><b>Subcontratas</b><span>Solo las asistencias que se les encargan, con su responsable y sus técnicos.</span></div>
        <div><b>IT propio del cliente</b><span>Si el cliente tiene su propio informático: consulta los tickets y el inventario de su empresa y deja notas.</span></div>
        <div><b>Clientes</b><span>Su portal: sus solicitudes (o las de su empresa, si tienen ese permiso), pedidos, equipos y ayuda.</span></div>
      </div>"""))

    # 20. Seguridad: base de datos
    d.append(diapo(cabecera("Seguridad", "Sus datos y los de sus clientes, protegidos desde la base de datos",
                            "La seguridad no es un añadido: está en cómo se diseñó MASupport desde el primer día.") + """
      <div class="capas">
        <div><span>1</span><b>En el código</b><p>Cada consulta filtra por la empresa de la sesión.</p></div>
        <i>+</i>
        <div><span>2</span><b>En la base de datos</b><p>PostgreSQL aplica sus propias reglas por fila y empresa.</p></div>
        <i>=</i>
        <div class="fin"><span>✓</span><b>Doble barrera</b><p>Aunque fallara una, la otra impide ver datos de otra empresa.</p></div>
      </div>""" + tarjetas([
        ("Falla cerrado", "Si una petición no tiene empresa fijada, la base de datos no devuelve ninguna fila. Un error nunca abre la puerta: la cierra."),
        ("La aplicación no puede saltárselo", "Se conecta con un usuario sin privilegio para evitar esas reglas. Solo las migraciones usan el propietario de las tablas."),
        ("Consultas parametrizadas", "Nunca se compone SQL con lo que escribe el usuario. Así se evita la inyección SQL."),
    ]) + '<div class="destacado">Comprobado con cada perfil contra todos los tickets de la demostración: <b>sin una sola fuga entre empresas ni entre personas</b>.</div>'))

    # 21. Seguridad: aplicación
    d.append(diapo(cabecera("Seguridad", "Accesos, aplicación y copias") +
                   tarjetas([
                       ("Contraseñas y accesos", "Contraseñas cifradas (mínimo 12 caracteres), bloqueo tras 5 intentos fallidos y doble factor con códigos de recuperación."),
                       ("Navegador blindado", "HTTPS siempre, protección CSRF en todos los formularios, política de contenidos estricta y cookies seguras."),
                       ("Secretos cifrados", "Claves de buzones, de Microsoft y de Intune se guardan cifradas y no se vuelven a mostrar."),
                       ("Adjuntos controlados", "Tamaño y tipos limitados, nombre aleatorio fuera de la parte pública y descarga solo con permiso."),
                       ("App móvil", "Cada móvil se vincula con un código QR de un solo uso que caduca a los 10 minutos y se puede revocar."),
                       ("Auditoría y copias", "Accesos, permisos, exportaciones y supresiones registrados. Copia diaria cifrada, conservada 14 días."),
                   ]) +
                   '<div class="destacado">Masoft da de alta las empresas y ve recuentos, <b>nunca el contenido de sus tickets</b>. '
                   'RGPD, LOPDGDD, LSSI y eIDAS (el parte firmado es firma electrónica simple).</div>'))

    # 22. Preguntas
    d.append(diapo(cabecera("Preguntas frecuentes", "Lo que nos preguntan siempre") +
                   '<div class="rejilla2">' + "".join(f'<div class="tarjeta"><h3>{q}</h3><p>{a}</p></div>' for q, a in [
                       ("¿Tengo que instalar algo?", "No. Funciona en el navegador, también en el móvil. La app Android para los técnicos es opcional."),
                       ("¿Un cliente puede ver lo de otro?", "No. Cada empresa cliente ve solo lo suyo, y entre empresas de soporte la separación está en la propia base de datos."),
                       ("¿Puedo traer mis tickets de otro programa?", "Sí: desde Freshdesk o Zendesk directamente, y desde Jira, GLPI y otros con un archivo exportado."),
                       ("¿MASupport factura?", "No. Registra tiempos, partes y kilómetros, y exporta el tiempo facturable a Excel para su programa de facturación."),
                       ("¿Funciona con Microsoft 365?", "Sí: buzones de Microsoft 365, inicio de sesión con Microsoft (Entra ID) e importación de equipos desde Intune."),
                       ("¿La IA lee mis datos?", "Solo si el administrador la activa. Siempre sugiere (una persona decide), anonimiza los datos personales y deja registro."),
                       ("¿Puedo usar mi propio dominio?", "Sí. Su empresa entra por su dirección en masupport.es y, si quiere, también por un dominio suyo, con HTTPS automático."),
                       ("¿Y mis subcontratas?", "Autónomos y empresas externas entran con su propio acceso y ven solo las asistencias que se les encargan."),
                   ]) + "</div>"))

    # 23. Prueba
    d.append(diapo(cabecera("Prueba gratuita", "Pruébelo 30 días, gratis",
                            "Totalmente funcional y sin coste. Si contrata, sigue trabajando con todo lo que ya tiene en la plataforma.") + """
      <ol class="pasos tres">
        <li><b>Nos la pide</b><span>Por correo o desde masoft.es.</span></li>
        <li><b>Damos de alta su empresa</b><span>Y le enviamos el acceso. Entra con el navegador; la app Android, si la quiere, se descarga desde su perfil.</span></li>
        <li><b>Empieza a trabajar</b><span>Invita a su equipo y a sus clientes. Le ayudamos a traer sus datos de Freshdesk, Zendesk, Jira, GLPI u otros.</span></li>
      </ol>
      <div class="cifras">
        <div><span>30</span><b>días gratis</b><p>MASupport totalmente funcional, sin coste.</p></div>
        <div><span>0</span><b>instalación</b><p>Se entra con el navegador desde el primer día.</p></div>
        <div><span>100 %</span><b>de sus datos</b><p>Exportables a Excel, CSV o JSON en cualquier momento.</p></div>
        <div><span class="txt">Sin compromiso</span><p>Si contrata, sigue con todo lo que ya tiene en la plataforma.</p></div>
      </div>"""))

    # 24. Cierre
    d.append(diapo(f"""
      <div class="cierre">
        <div class="marca grande-marca">{LOGO}<span>MASupport</span></div>
        <h2>Cada técnico sabe qué tiene,<br>quien coordina lo ve todo y sus clientes, también</h2>
        <p>Le preparamos una demostración y su prueba de 30 días.</p>
        <p class="firma">Desarrollado por Masoft.es</p>
      </div>""", "portada fin"))
    return "\n".join(d)


PLANTILLA = """<!DOCTYPE html>
<html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>MASupport · Presentación</title>
<style>
:root{--marino:#1a3a5c;--marino2:#0f2740;--azul:#2563eb;--verde:#16a34a;--rojo:#dc2626;--marca:#e8563f;--texto:#132033;--suave:#5b6b80;
--fondo:#f4f6fa;--borde:#dde3ea}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%;background:#0b1626;font-family:"Segoe UI",Inter,Roboto,system-ui,sans-serif;color:var(--texto);overflow:hidden}
#escena{position:fixed;inset:0;display:flex;align-items:center;justify-content:center}
#lienzo{width:1600px;height:900px;position:relative;transform-origin:center center;flex:none}
.diapo{position:absolute;inset:0;background:var(--fondo);padding:56px 72px 64px;display:flex;flex-direction:column;gap:26px;
 opacity:0;visibility:hidden;transition:opacity .35s ease;overflow:hidden;border-radius:6px}
.diapo.activa{opacity:1;visibility:visible}
.diapo::after{content:"MASupport · Masoft.es";position:absolute;left:72px;bottom:24px;font-size:14px;color:#94a3b8;letter-spacing:.04em}
.diapo.portada::after{display:none}
.cab .etiqueta{display:inline-block;font-size:14px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--azul);margin-bottom:10px}
.cab h2{font-size:42px;font-weight:600;line-height:1.1;color:var(--marino2)}
.cab p{font-size:20px;color:var(--suave);margin-top:10px;max-width:1380px;line-height:1.4}
.portada{background:radial-gradient(1200px 700px at 85% 20%,#24527f 0%,transparent 60%),linear-gradient(135deg,#0f2740,#1a3a5c 60%,#173252);
 color:#fff;flex-direction:row;align-items:center;gap:40px}
.portada-texto{flex:0 0 720px}
.marca{display:flex;align-items:center;gap:16px;font-size:30px;font-weight:600;letter-spacing:.01em}
.marca svg{width:58px;height:58px;border-radius:16px;box-shadow:0 0 0 2px rgba(255,255,255,.25)}
.portada h1{font-size:50px;font-weight:300;line-height:1.1;margin:38px 0 24px}
.portada h1 em{font-style:normal;font-weight:600;color:#93c5fd}
.lema{font-size:21px;line-height:1.5;color:#cbd5e1}
.firma{margin-top:40px;font-size:17px;color:#93a4bb;letter-spacing:.05em}
.portada-img{flex:1;position:relative;height:620px}
.portada-img .navegador{position:absolute;right:-160px;top:30px;width:860px;transform:perspective(1800px) rotateY(-9deg)}
.portada-img .movil.flota{position:absolute;left:-10px;bottom:-10px;width:230px}
.fin{justify-content:center;text-align:center}
.cierre{display:flex;flex-direction:column;align-items:center;gap:26px}
.cierre h2{font-size:48px;font-weight:300;line-height:1.18}
.cierre p{font-size:23px;color:#cbd5e1}
.grande-marca{font-size:40px}.grande-marca svg{width:80px;height:80px}
.navegador{background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 30px 60px -20px rgba(15,39,64,.45),0 0 0 1px rgba(15,39,64,.08)}
.navegador .barra{height:30px;background:#e8edf3;display:flex;align-items:center;gap:7px;padding:0 12px}
.navegador .barra i{width:11px;height:11px;border-radius:50%;background:#cbd3dd}
.navegador .barra i:nth-child(1){background:#f87171}.navegador .barra i:nth-child(2){background:#fbbf24}.navegador .barra i:nth-child(3){background:#34d399}
.navegador .barra span{margin-left:14px;font-size:13px;color:#64748b;background:#fff;border-radius:6px;padding:3px 14px;flex:1;max-width:420px}
.navegador img{display:block;width:100%}
.movil{background:#111;border-radius:34px;padding:9px;box-shadow:0 30px 50px -18px rgba(15,39,64,.5)}
.movil img{display:block;width:100%;border-radius:26px}
.dos{display:flex;gap:40px;align-items:flex-start;flex:1;min-height:0}
.dos .grande{flex:0 0 1000px}
.dos .grande .navegador img{max-height:560px;object-fit:cover;object-position:top}
.dos .grande.corta .navegador img{max-height:480px}
.ancha{flex:1;min-height:0;display:flex;justify-content:center;align-items:flex-start}
.ancha .navegador{width:1240px}.ancha .navegador img{max-height:520px;object-fit:cover;object-position:top}
.ancha.baja .navegador{width:1100px}.ancha.baja .navegador img{max-height:300px}
.dos-igual{display:flex;gap:36px;flex:1;align-items:flex-start}.dos-igual>div{flex:1}
.dos-igual .navegador img{max-height:440px;object-fit:cover;object-position:top}
.pie{font-size:18px;color:var(--suave);margin-top:16px;line-height:1.4}
.moviles{display:flex;gap:22px;align-items:flex-start;justify-content:center}
.moviles.mini .movil{width:205px}
.moviles.cuatro{flex:0 0 820px}.moviles.cuatro .movil{width:190px}
.oscuro{flex:1}.oscuro .navegador img{max-height:400px;object-fit:cover;object-position:top}
.puntos{list-style:none;display:flex;flex-direction:column;gap:22px;flex:1}
.puntos li{display:flex;flex-direction:column;gap:5px;padding-left:22px;border-left:4px solid var(--azul)}
.puntos b{font-size:22px;color:var(--marino2);font-weight:600}
.puntos span{font-size:18px;color:var(--suave);line-height:1.4}
.franja{display:flex;flex-wrap:wrap;gap:12px}
.franja span{background:#fff;border:1px solid var(--borde);border-radius:999px;padding:10px 20px;font-size:17px;color:var(--marino2)}
.franja span::before{content:"✓";color:var(--verde);font-weight:700;margin-right:9px}
.destacado{margin-top:auto;margin-bottom:30px;background:linear-gradient(135deg,#0f2740,#1a3a5c);color:#fff;border-radius:16px;padding:28px 40px;font-size:25px;font-weight:300;line-height:1.4}
.destacado b{font-weight:600;color:#93c5fd}
.rejilla3{display:grid;grid-template-columns:repeat(3,1fr);gap:22px}
.rejilla2{display:grid;grid-template-columns:repeat(2,1fr);gap:20px}
.tarjeta{background:#fff;border:1px solid var(--borde);border-radius:14px;padding:26px 30px;border-top:5px solid var(--marino)}
.roja .tarjeta{border-top-color:var(--marca)}
.tarjeta h3{font-size:23px;font-weight:600;color:var(--marino2);margin-bottom:10px}
.tarjeta p{font-size:18px;line-height:1.45;color:var(--suave)}
.rejilla2 .tarjeta{padding:22px 28px}
.cifras{display:grid;grid-template-columns:repeat(4,1fr);gap:22px}
.cifras div{background:linear-gradient(135deg,#0f2740,#1a3a5c);color:#fff;border-radius:16px;padding:26px 28px;display:flex;flex-direction:column;gap:6px}
.cifras span{font-size:52px;font-weight:300;line-height:1;color:#93c5fd}
.cifras span.txt{font-size:38px;margin-bottom:6px}
.cifras b{font-size:20px;font-weight:600}.cifras p{font-size:16.5px;color:#cbd5e1;line-height:1.4}
.flujo{list-style:none;display:grid;grid-template-columns:repeat(4,1fr);gap:26px;counter-reset:f}
.flujo li{position:relative;background:#fff;border:1px solid var(--borde);border-radius:14px;padding:26px 24px;display:flex;flex-direction:column;gap:8px;counter-increment:f}
.flujo li::before{content:counter(f);width:42px;height:42px;border-radius:50%;background:var(--marino);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:20px;margin-bottom:6px}
.flujo li:not(:last-child)::after{content:"▶";position:absolute;right:-21px;top:40px;color:var(--azul);font-size:16px}
.flujo b{font-size:22px;color:var(--marino2)}.flujo small{font-size:13px;letter-spacing:.1em;text-transform:uppercase;color:var(--azul);font-weight:700}
.flujo span{font-size:16.5px;color:var(--suave);line-height:1.45}
.tabla{background:#fff;border:1px solid var(--borde);border-radius:14px;overflow:hidden}
.tabla div{display:grid;grid-template-columns:300px 1fr;padding:16px 28px;border-bottom:1px solid var(--borde);align-items:center}
.tabla div:nth-child(even){background:#f8fafc}.tabla div:last-child{border-bottom:0}
.tabla b{font-size:20px;color:var(--marino2)}.tabla span{font-size:18px;color:var(--suave)}
.capas{display:flex;align-items:stretch;gap:18px}
.capas div{flex:1;background:#fff;border:1px solid var(--borde);border-radius:14px;padding:24px 28px;display:grid;grid-template-columns:auto 1fr;column-gap:18px;row-gap:4px;align-items:center}
.capas div span{grid-row:1/3;width:48px;height:48px;border-radius:50%;background:var(--marino);color:#fff;display:flex;align-items:center;justify-content:center;font-size:22px;font-weight:700}
.capas div.fin{background:linear-gradient(135deg,#0f2740,#1a3a5c);color:#fff;border:0}.capas div.fin span{background:var(--verde)}
.capas b{font-size:22px}.capas p{font-size:17px;color:var(--suave)}.capas .fin p{color:#cbd5e1}
.capas i{font-style:normal;font-size:34px;color:var(--suave);align-self:center}
.pasos{list-style:none;display:grid;grid-template-columns:repeat(3,1fr);gap:22px;counter-reset:p}
.pasos li{background:#fff;border:1px solid var(--borde);border-radius:14px;padding:28px 28px;display:flex;flex-direction:column;gap:10px;counter-increment:p}
.pasos li::before{content:counter(p);width:44px;height:44px;border-radius:50%;background:var(--marino);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:20px;margin-bottom:6px}
.pasos b{font-size:23px;color:var(--marino2)}.pasos span{font-size:18px;color:var(--suave);line-height:1.45}
.aviso-demo{position:absolute;right:72px;bottom:22px;font-size:13px;color:#94a3b8}
.portada .aviso-demo{color:#7f91a8}
#controles{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);display:flex;align-items:center;gap:8px;
 background:rgba(15,39,64,.82);backdrop-filter:blur(6px);padding:6px 10px;border-radius:999px;color:#fff;font-size:14px;z-index:5;transition:opacity .3s}
#controles button{background:none;border:0;color:#fff;font-size:18px;width:34px;height:34px;border-radius:50%;cursor:pointer}
#controles button:hover{background:rgba(255,255,255,.15)}
#contador{min-width:64px;text-align:center;font-variant-numeric:tabular-nums}
#progreso{position:fixed;left:0;top:0;height:3px;background:var(--azul);z-index:5;transition:width .3s}
body.quieto #controles{opacity:0}
@media print{
 @page{size:1600px 900px;margin:0}
 html,body{overflow:visible;background:#fff;height:auto}
 #escena{position:static;display:block}#lienzo{transform:none!important;width:1600px;height:auto}
 .diapo{position:relative;opacity:1;visibility:visible;width:1600px;height:900px;page-break-after:always;border-radius:0;
  -webkit-print-color-adjust:exact;print-color-adjust:exact}
 #controles,#progreso{display:none}
}
</style></head><body>
<div id="progreso"></div>
<div id="escena"><div id="lienzo">
__DIAPOS__
</div></div>
<nav id="controles" aria-label="Navegación"><button id="ant" title="Anterior (←)">‹</button><span id="contador"></span>
<button id="sig" title="Siguiente (→)">›</button><button id="pant" title="Pantalla completa (F)">⛶</button></nav>
<script>
(function(){
 const d=[...document.querySelectorAll('.diapo')],lienzo=document.getElementById('lienzo');
 d.forEach(s=>{const a=document.createElement('span');a.className='aviso-demo';a.textContent='Capturas de la demostración, con empresas y personas ficticias';
   if(s.querySelector('img'))s.appendChild(a);});
 let i=0;try{const h=parseInt(location.hash.slice(1));if(h>0&&h<=d.length)i=h-1;}catch(e){}
 function ver(n){i=Math.max(0,Math.min(d.length-1,n));d.forEach((s,k)=>s.classList.toggle('activa',k===i));
  document.getElementById('contador').textContent=(i+1)+' / '+d.length;
  document.getElementById('progreso').style.width=((i+1)/d.length*100)+'%';
  try{history.replaceState(null,'','#'+(i+1));}catch(e){}}
 function escala(){const k=Math.min(innerWidth/1600,innerHeight/900);lienzo.style.transform='scale('+k+')';}
 addEventListener('resize',escala);escala();ver(i);
 addEventListener('keydown',e=>{
  if(['ArrowRight','PageDown',' ','Enter'].includes(e.key)){e.preventDefault();ver(i+1);}
  else if(['ArrowLeft','PageUp','Backspace'].includes(e.key)){e.preventDefault();ver(i-1);}
  else if(e.key==='Home')ver(0);else if(e.key==='End')ver(d.length-1);
  else if(e.key==='f'||e.key==='F')pantalla();});
 document.getElementById('ant').onclick=()=>ver(i-1);document.getElementById('sig').onclick=()=>ver(i+1);
 function pantalla(){if(!document.fullscreenElement)document.documentElement.requestFullscreen().catch(()=>{});else document.exitFullscreen();}
 document.getElementById('pant').onclick=pantalla;
 let x0=null;addEventListener('touchstart',e=>{x0=e.touches[0].clientX},{passive:true});
 addEventListener('touchend',e=>{if(x0===null)return;const dx=e.changedTouches[0].clientX-x0;if(Math.abs(dx)>50)ver(i+(dx<0?1:-1));x0=null;});
 let t;function mov(){document.body.classList.remove('quieto');clearTimeout(t);t=setTimeout(()=>document.body.classList.add('quieto'),2500);}
 addEventListener('mousemove',mov);mov();
})();
</script>
</body></html>
"""


def main() -> None:
    html = PLANTILLA.replace("__DIAPOS__", construir())
    SALIDA.write_text(html, encoding="utf-8")
    print(f"{SALIDA} ({SALIDA.stat().st_size / 1_048_576:.1f} MB)")


if __name__ == "__main__":
    main()
