package es.masoft.masupport

import es.masoft.masupport.net.Api
import es.masoft.masupport.net.ApiError
import es.masoft.masupport.net.JSON
import es.masoft.masupport.net.Parte
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import java.time.OffsetDateTime
import java.time.ZoneOffset

/**
 * Servidor falso para capturas y pruebas: datos realistas de un soporte técnico (como la demo de la web).
 * [vacio]: todas las listas vacías. [sinRed]: todo falla como sin cobertura. [externo]: técnico de una subcontrata.
 * Guarda lo que se le envía en [enviados] (ruta, clave de idempotencia).
 */
class FakeApi(var vacio: Boolean = false, var sinRed: Boolean = false, var externo: Boolean = false, var conCrono: Boolean = true,
              /** Control horario: trabajando | en_pausa | fuera. [fichadoHoy] = false con «fuera»: sale la pregunta de fichar. */
              var jornada: String = "trabajando", var fichadoHoy: Boolean = true, var cronoPausado: Boolean = false,
              /** El ticket 7 está escalado (con [escalado] = false, se puede escalar desde el menú). */
              var escalado: Boolean = true) : Api("https://soporte.prueba.es", "t") {
    val enviados = mutableListOf<Pair<String, String?>>()
    private val claves = mutableSetOf<String>()

    private fun iso(minutos: Long): String = OffsetDateTime.now(ZoneOffset.UTC).plusMinutes(minutos).toString()

    override fun get(ruta: String): JsonElement {
        if (sinRed) throw ApiError(0, "Sin conexión con el servidor. Se enviará cuando vuelva la cobertura.")
        val r = ruta.substringBefore('?')
        val texto = when {
            r == "/yo" -> """{"nombre":"${if (externo) "Sergio Gil" else "Ana Rodríguez"}","email":"ana@demo.es","rol":"${if (externo) "externo_tecnico" else "tecnico"}",
                "externo":$externo,"empresa":{"nombre":"Masoft Soporte","color":"#1a3a5c"},
                "dia":${if (externo) "null" else """{"hoy":200,"sin_registrar":35,"tickets":4,"sesiones":6,"pendientes":2,"revisar":0}"""},
                "cronometro":${if (conCrono && !externo && !cronoPausado) """{"ticket":7,"asunto":"Copia de seguridad fallida en el NAS de la oficina","inicio":"${iso(-47)}"}""" else "null"},
                "cronometros":${if (conCrono && !externo) """[
                    {"ticket":7,"asunto":"Copia de seguridad fallida en el NAS de la oficina","estado":"${if (cronoPausado) "pausado" else "en_marcha"}","inicio":"${iso(-47)}","acumulado_seg":${if (cronoPausado) 2820 else 0}},
                    {"ticket":9,"asunto":"Instalar programa de facturación en dos equipos","estado":"pausado","inicio":"${iso(-180)}","acumulado_seg":1520}]""" else "[]"},
                "max_cronometros":2,
                "fichaje":${if (externo) """{"aplica":false}""" else """{"aplica":true,"estado":"$jornada","nombre":"","desde":${if (jornada == "fuera") "null" else "\"${iso(-35)}\""},
                    "entrada":${if (jornada == "fuera") "null" else "\"${iso(-230)}\""},"trabajado_seg":${if (jornada == "fuera") 0 else 11400},"hoy_min":${if (fichadoHoy && jornada == "fuera") 470 else 190},
                    "fichado_hoy":$fichadoHoy,"dia":"${java.time.LocalDate.now()}"}"""},
                "avisos_sin_leer":3}"""
            r == "/tickets" -> if (vacio) """{"tickets":[]}""" else """{"tickets":[
                {"numero":7,"asunto":"Copia de seguridad fallida en el NAS de la oficina","estado":"abierto","prioridad":"alta","empresa":"Hotel Puerto Azul","asignado_a_mi":true,"vence":"${iso(-30)}","escalado":true},
                {"numero":9,"asunto":"Instalar programa de facturación en dos equipos","estado":"abierto","prioridad":"media","empresa":"Asesoría Teide","asignado_a_mi":true,"vence":"${iso(600)}","atencion":"respuesta"},
                {"numero":5,"asunto":"Wifi de clientes caída","estado":"pendiente","prioridad":"urgente","empresa":"Hotel Puerto Azul","asignado_a_mi":true,"vence":"${iso(90)}"},
                {"numero":1,"asunto":"No imprime la impresora de recepción","estado":"abierto","prioridad":"baja","empresa":"Ferretería La Laguna S.L.","asignado_a_mi":true,"vence":"${iso(1440)}","atencion":"reabierto"}]}"""
            r.startsWith("/tickets/") -> """{"numero":7,"asunto":"Copia de seguridad fallida en el NAS de la oficina","estado":"abierto","prioridad":"alta",
                "empresa":"Hotel Puerto Azul","asignado_a_mi":true,"vence":"${iso(-30)}","mi_tiempo":95,"tipo":"incidencia","categoria":"Copias de seguridad","atencion":"reabierto",
                "escalado":${if (escalado) """{"tipo":"apoyo","tipo_texto":"Necesito apoyo técnico","motivo":"El RAID necesita un disco nuevo: pedir presupuesto","por":"Ana Rodríguez","fecha":"${iso(-50)}"}""" else "null"},
                "destacado":{"nota":"Revisar el NAS el viernes"},"seguido":false,"puede_seguir":false,
                "contacto":{"nombre":"Antonio Romero","email":"antonio@hotelpuertoazul.es","telefono":"638 745 742"},
                "mensajes":[
                 {"tipo":"publico","autor":"Antonio Romero","texto":"El aviso de la copia nocturna indica error en el NAS. Desde el lunes no se hace.","fecha":"${iso(-1500)}","de_cliente":true,"directivo":true},
                 {"tipo":"sistema","autor":"MASupport","texto":"Asignado a Ana Rodríguez","fecha":"${iso(-1490)}"},
                 {"tipo":"publico","autor":"Ana Rodríguez","texto":"Hola, Antonio. Lo revisamos en remoto esta mañana.","fecha":"${iso(-1400)}","de_cliente":false},
                 {"tipo":"interno","autor":"Ana Rodríguez","texto":"Un disco del RAID da errores SMART: pedir asistencia presencial.","fecha":"${iso(-120)}","de_cliente":false},
                 {"tipo":"interno","autor":"Laura Martín","texto":"Prioriza este: es del director del hotel.","fecha":"${iso(-60)}","de_cliente":false,"de_coordinacion":true},
                 {"tipo":"it","autor":"Pablo Herrera","texto":"El NAS tiene la garantía en vigor hasta marzo: podemos pedir el disco al fabricante.","fecha":"${iso(-40)}","de_cliente":true}]}"""
            r == "/asistencias" -> if (vacio) """{"asistencias":[]}""" else """{"asistencias":[${asis(2, "en_curso")},${asis(5, "propuesta")},${asis(3, "aceptada")},${asis(4, "terminada")}]}"""
            r.startsWith("/asistencias/") -> asis(r.substringAfterLast('/').toIntOrNull() ?: 2, estadoDe(r.substringAfterLast('/').toIntOrNull() ?: 2))
            r == "/agenda" -> if (vacio) """{"citas":[]}""" else """{"citas":[
                {"titulo":"Asistencia 3: Lentitud en el servidor de archivos","inicio":"${iso(60)}","fin":"${iso(120)}","lugar":"Calle Principal 75, Tenerife","asistencia":3},
                {"titulo":"Revisión mensual Asesoría Teide","inicio":"${iso(200)}","fin":"${iso(260)}","lugar":"Asesoría Teide","ticket":9},
                {"titulo":"Instalación del programa de facturación","inicio":"${iso(1500)}","fin":"${iso(1590)}","lugar":"Asesoría Teide"},
                {"titulo":"Asistencia 5: Wifi de clientes caída","inicio":"${iso(2900)}","fin":"${iso(2990)}","lugar":"Hotel Puerto Azul","asistencia":5}]}"""
            r.startsWith("/equipos/") -> EQUIPO
            r.startsWith("/pedidos/") -> PEDIDO
            r == "/marcas" -> if (vacio) """{"destacados":[],"seguimiento":[],"novedades":[]}""" else """{"destacados":[
                {"numero":9,"asunto":"Instalar programa de facturación en dos equipos","estado":"abierto","prioridad":"media","empresa":"Asesoría Teide","asignado_a_mi":true,"nota":"Llamar el lunes para la licencia"}],
                "seguimiento":[],"novedades":[]}"""
            r == "/avisos" -> """{"avisos":[{"id":"a1","titulo":"Te han asignado el ticket #9","texto":"Instalar programa de facturación","urgente":false,"leido":false,"notificar":true}]}"""
            else -> throw ApiError(404, "No encontrado")
        }
        return JSON.parseToJsonElement(texto)
    }

    private fun estadoDe(n: Int) = when (n) { 2 -> "en_curso"; 5 -> "propuesta"; 3 -> "aceptada"; 4 -> "terminada"; else -> "en_curso" }

    private fun asis(n: Int, estado: String): String {
        val texto = mapOf("en_curso" to "En curso", "propuesta" to "Pendiente de aceptar", "aceptada" to "Aceptada", "terminada" to "Parte por validar")[estado]
        val asunto = mapOf(2 to "Copia de seguridad fallida en el NAS", 5 to "Wifi de clientes caída", 3 to "Lentitud en el servidor de archivos", 4 to "Pantalla azul en el portátil")[n]
        return """{"numero":$n,"estado":"$estado","estado_texto":"$texto","asunto":"$asunto","cliente":"Hotel Puerto Azul","modalidad":"presencial",
            "fecha":"${iso(if (estado == "terminada") -300 else 60L * n)}","direccion":"Calle Principal 75, Puerto de la Cruz","es_mia":true,"persona":"Antonio Romero",
            "telefono":"638 745 742","instrucciones":"Comprobar los discos del NAS y cambiar el que falle. Llave en recepción.",
            "problema":"El aviso de la copia nocturna indica error en el NAS.","subcontrata":${if (externo) "\"TecnoCanarias Servicios\"" else "null"},
            "duracion_prevista":90,"llegada":${if (estado == "en_curso" || estado == "terminada") "\"${iso(-40)}\"" else "null"},
            "trabajo":"${if (estado == "terminada") "Sustituido el disco 2 del RAID y comprobada la copia." else ""}","minutos":${if (estado == "terminada") 55 else 0},
            "firmante":"${if (estado == "terminada") "Antonio Romero" else ""}",
            "espera":"${if (n == 3) "Esperando material" else ""}",
            "pedidos":${if (n == 3) """[{"numero":2,"estado":"pedido","estado_texto":"Pedido al proveedor","recibir":true}]""" else "[]"},
            "equipos":${if (n == 2) """[{"id":"e1","nombre":"Servidor Synology DS923+ · S/N 2380QMR8E1234","tipo":"servidor","tipo_texto":"Servidor","papel":"afectado","papel_texto":"Revisado","estado":"en_uso","estado_texto":"En uso"},
                {"id":"e2","nombre":"Portátil HP ProBook 450 G10 · S/N 5CG4091ABC","tipo":"portatil","tipo_texto":"Portátil","papel":"instalado","papel_texto":"Entregado","estado":"preparando","estado_texto":"Preparando"}]""" else "[]"},
            "equipos_cliente":${if (n == 2) """[{"id":"e3","nombre":"Portátil HP ProBook 440 G8 · S/N 5CD1234XYZ","tipo":"portatil","tipo_texto":"Portátil","etiqueta":"HPA-DIR"},
                {"id":"e4","nombre":"Sobremesa Lenovo ThinkCentre M70q · S/N MJ0GH12K","tipo":"sobremesa","tipo_texto":"Sobremesa","etiqueta":"HPA-REC1"},
                {"id":"e5","nombre":"Móvil Samsung Galaxy A55 · S/N R58X12ABCDE","tipo":"movil","tipo_texto":"Móvil","etiqueta":"HPA-M03"}]""" else "[]"},
            "cambia_equipos":${n == 2 && !externo}}"""
    }

    private val EQUIPO = """{"id":"e2","nombre":"Portátil HP ProBook 450 G10 · S/N 5CG4091ABC","tipo":"portatil","tipo_texto":"Portátil","marca":"HP",
        "modelo":"ProBook 450 G10","numero_serie":"5CG4091ABC","etiqueta":"HPA-DIR2","estado":"preparando","estado_texto":"Preparando","cliente":"Hotel Puerto Azul",
        "nombre_red":"DIRECCION-2","ubicacion":"Dirección, planta 1","persona":"David Castro",
        "configuraciones":[{"id":"c1","nombre":"Portátil de oficina","estado":"en_curso","pasos":[
            {"texto":"Actualizar el sistema y los controladores","hecho":true,"por":"Ana Rodríguez"},
            {"texto":"Unir a Entra ID con la cuenta del usuario","hecho":true,"por":"Ana Rodríguez"},
            {"texto":"Activar el cifrado del disco (BitLocker)","hecho":true,"por":"Ana Rodríguez"},
            {"texto":"Instalar Microsoft 365 y el antivirus","hecho":false},
            {"texto":"Configurar OneDrive y la copia de seguridad","hecho":false},
            {"texto":"Pegar la etiqueta de inventario","hecho":false}]}],
        "plantillas":[{"id":"p1","nombre":"Portátil de oficina"},{"id":"p2","nombre":"Equipo de dirección con VPN"}]}"""

    private val PEDIDO = """{"numero":2,"estado":"pedido","estado_texto":"Pedido al proveedor","cliente":"Hotel Puerto Azul",
        "proveedor":"Distribuciones Informáticas del Atlántico","recibir":true,"lineas":[
        {"id":"l1","descripcion":"Punto de acceso Ubiquiti UniFi U6 Pro","cantidad":2,"recibidas":0,"equipo":true,"tipo_texto":"Red"},
        {"id":"l2","descripcion":"Inyector PoE","cantidad":2,"recibidas":1,"equipo":false}]}"""

    private fun enviar(ruta: String, clave: String?): JsonElement {
        if (sinRed) throw ApiError(0, "Sin conexión con el servidor. Se enviará cuando vuelva la cobertura.")
        if (clave != null && !claves.add(clave)) return JsonObject(emptyMap())  // idempotencia como el servidor
        enviados += ruta to clave
        return JsonObject(emptyMap())
    }

    override fun post(ruta: String, cuerpo: JsonObject?, clave: String?): JsonElement {
        if (ruta == "/sesion" || ruta == "/vincular") return JSON.parseToJsonElement("""{"token":"mas_ab12cd34_secreto","usuario":{"nombre":"Ana Rodríguez","rol":"tecnico"}}""")
        return enviar(ruta, clave)
    }

    override fun multipart(ruta: String, partes: List<Parte>, clave: String?): JsonElement = enviar(ruta, clave)

    override fun delete(ruta: String): JsonElement = JsonObject(emptyMap())
}
