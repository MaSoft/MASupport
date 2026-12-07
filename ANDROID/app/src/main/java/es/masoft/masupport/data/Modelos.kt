package es.masoft.masupport.data

import kotlinx.serialization.Serializable

/** Lo que devuelve la API (/api/v1). Campos opcionales con valor por defecto: el servidor puede añadir más sin romper. */

@Serializable
data class Dia(val hoy: Int = 0, val sin_registrar: Int = 0, val tickets: Int = 0, val sesiones: Int = 0, val pendientes: Int = 0, val revisar: Int = 0)

@Serializable
data class CronoActivo(val ticket: Int, val asunto: String = "", val inicio: String, val ticket_codigo: String = "")

/** Cronómetro de un ticket (hasta [Yo.max_cronometros] en marcha a la vez y los que se quiera en pausa). */
@Serializable
data class CronoT(val ticket: Int, val asunto: String = "", val estado: String = "en_marcha", val inicio: String = "",
                  val acumulado_seg: Long = 0, val segundos: Long = 0, val ticket_codigo: String = "") {
    val enMarcha get() = estado == "en_marcha"
    /** Código visible del ticket («INC-001000» con la numeración elegida por la empresa; servidores antiguos: «#12»). */
    val ref get() = ticket_codigo.ifBlank { "#$ticket" }
}

/** Control horario (registro de jornada). [estado]: fuera | trabajando | en_pausa. */
@Serializable
data class FichajeT(val aplica: Boolean = false, val estado: String = "fuera", val nombre: String = "", val desde: String? = null,
                    val entrada: String? = null, val trabajado_seg: Long = 0, val hoy_min: Int = 0, val fichado_hoy: Boolean = false,
                    val dia: String = "")

@Serializable
data class RespuestaFichaje(val ok: Boolean = true, val error: String = "", val fichaje: FichajeT? = null)

@Serializable
data class EmpresaYo(val nombre: String = "", val color: String = "#1a3a5c", val tipo: String = "soporte")

@Serializable
data class Yo(
    val nombre: String = "", val email: String = "", val rol: String = "", val externo: Boolean = false,
    val empresa: EmpresaYo = EmpresaYo(), val dia: Dia? = null, val cronometro: CronoActivo? = null, val avisos_sin_leer: Int = 0,
    // Servidor 0.5.0 o posterior (con uno anterior llegan vacíos y la app trabaja como antes).
    val cronometros: List<CronoT> = emptyList(), val max_cronometros: Int = 1, val fichaje: FichajeT = FichajeT(),
)

@Serializable
data class TicketResumen(
    val numero: Int, val asunto: String = "", val estado: String = "", val prioridad: String = "media", val empresa: String? = null,
    val asignado_a_mi: Boolean = false, val actualizado: String? = null, val vence: String? = null,
    /** «reabierto» (el cliente lo reabrió: rojo) o «respuesta» (el cliente ha respondido: azul); null si no espera nada. */
    val atencion: String? = null,
    val escalado: Boolean = false,
    /** Solo en Destacados y Seguimiento: mis observaciones, si está archivado y las novedades sin leer. */
    val nota: String = "", val archivado: Boolean = false, val sin_leer: Int = 0,
    val codigo: String = "",
) {
    /** Código visible («INC-001000» con la numeración elegida por la empresa; servidores antiguos: «#12»). */
    val ref get() = codigo.ifBlank { "#$numero" }
}

@Serializable
data class EscaladoT(val tipo: String = "", val tipo_texto: String = "", val motivo: String = "", val por: String = "", val fecha: String? = null)

@Serializable
data class DestacadoT(val nota: String = "")

@Serializable
data class NovedadT(val ticket: Int = 0, val asunto: String = "", val texto: String = "", val fecha: String? = null, val leida: Boolean = true,
                    val ticket_codigo: String = "") {
    val ref get() = ticket_codigo.ifBlank { "#$ticket" }
}

/** Destacados y seguimiento personales (como en la web) y las últimas novedades de lo que sigo. */
@Serializable
data class Marcas(val destacados: List<TicketResumen> = emptyList(), val seguimiento: List<TicketResumen> = emptyList(),
                  val novedades: List<NovedadT> = emptyList())

@Serializable
data class ListaTickets(val tickets: List<TicketResumen> = emptyList())

@Serializable
data class ContactoT(val nombre: String = "", val email: String = "", val telefono: String = "")

@Serializable
data class MensajeT(val tipo: String = "publico", val autor: String = "", val texto: String = "", val fecha: String? = null, val de_cliente: Boolean = false,
                    val directivo: Boolean = false, val de_coordinacion: Boolean = false)

@Serializable
data class TicketDetalle(
    val numero: Int, val asunto: String = "", val estado: String = "", val prioridad: String = "media", val empresa: String? = null,
    val asignado_a_mi: Boolean = false, val vence: String? = null, val contacto: ContactoT? = null,
    val mensajes: List<MensajeT> = emptyList(), val mi_tiempo: Int = 0,
    val tipo: String = "incidencia", val categoria: String? = null, val motivo_espera: String? = null,
    val atencion: String? = null,
    val escalado: EscaladoT? = null, val destacado: DestacadoT? = null, val seguido: Boolean = false, val puede_seguir: Boolean = false,
    val codigo: String = "",
)

@Serializable
data class AsistenciaT(
    val numero: Int, val estado: String = "", val estado_texto: String = "", val asunto: String = "", val cliente: String? = null,
    val modalidad: String = "presencial", val fecha: String? = null, val direccion: String = "", val es_mia: Boolean = false,
    val persona: String = "", val telefono: String = "", val instrucciones: String = "", val problema: String = "",
    val subcontrata: String? = null, val duracion_prevista: Int = 60, val llegada: String? = null, val salida: String? = null,
    val trabajo: String = "", val materiales: String = "", val minutos: Int = 0, val km: Int = 0, val firmante: String = "",
    val motivo_devolucion: String = "", val motivo_rechazo: String = "",
    // Gestión IT: «Esperando presupuesto/material» (no se puede empezar), pedidos, equipos y equipos del cliente para añadir.
    val espera: String = "", val pedidos: List<PedidoBreve> = emptyList(), val equipos: List<EquipoT> = emptyList(),
    val equipos_cliente: List<EquipoT> = emptyList(), val cambia_equipos: Boolean = false, val equipos_parte: String = "",
)

@Serializable
data class PedidoBreve(val numero: Int, val estado: String = "", val estado_texto: String = "", val recibir: Boolean = false)

@Serializable
data class EquipoT(
    val id: String, val nombre: String = "", val tipo: String = "", val tipo_texto: String = "", val marca: String = "", val modelo: String = "",
    val numero_serie: String = "", val etiqueta: String = "", val estado: String = "", val estado_texto: String = "",
    val papel: String = "", val papel_texto: String = "",
)

@Serializable
data class PasoT(val texto: String = "", val hecho: Boolean = false, val por: String = "", val nota: String = "")

@Serializable
data class ConfigT(val id: String, val nombre: String = "", val estado: String = "", val pasos: List<PasoT> = emptyList())

@Serializable
data class PlantillaT(val id: String, val nombre: String = "")

@Serializable
data class EquipoDetalle(
    val id: String, val nombre: String = "", val tipo: String = "", val tipo_texto: String = "", val marca: String = "", val modelo: String = "",
    val numero_serie: String = "", val etiqueta: String = "", val estado: String = "", val estado_texto: String = "",
    val cliente: String? = null, val nombre_red: String = "", val ubicacion: String = "", val persona: String? = null, val garantia: String? = null,
    val configuraciones: List<ConfigT> = emptyList(), val plantillas: List<PlantillaT> = emptyList(),
    // Servidor 0.25.0 (IT interno): acta de entrega o devolución firmada en el móvil.
    val persona_id: String? = null, val actas: Boolean = false,
)

@Serializable
data class EmpleadoT(val id: String, val nombre: String = "", val departamento: String = "")

@Serializable
data class DatosActa(val equipo: EquipoT? = null, val persona_id: String? = null, val empleados: List<EmpleadoT> = emptyList())

@Serializable
data class LineaT(val id: String, val descripcion: String = "", val cantidad: Int = 1, val recibidas: Int = 0, val equipo: Boolean = false,
                  val tipo_texto: String = "")

@Serializable
data class PedidoDetalle(
    val numero: Int, val estado: String = "", val estado_texto: String = "", val cliente: String? = null, val proveedor: String = "",
    val entrega_prevista: String? = null, val recibir: Boolean = false, val lineas: List<LineaT> = emptyList(),
)

@Serializable
data class ListaAsistencias(val asistencias: List<AsistenciaT> = emptyList())

@Serializable
data class CitaT(val titulo: String = "", val inicio: String, val fin: String, val lugar: String = "", val notas: String = "",
                 val asistencia: Int? = null, val ticket: Int? = null)

@Serializable
data class ListaCitas(val citas: List<CitaT> = emptyList())

@Serializable
data class AvisoT(val id: String, val titulo: String = "", val texto: String = "", val enlace: String = "", val urgente: Boolean = false,
                  val leido: Boolean = false, val fecha: String? = null, val notificar: Boolean = true)

@Serializable
data class ListaAvisos(val avisos: List<AvisoT> = emptyList())

@Serializable
data class RespuestaToken(val token: String, val usuario: UsuarioT)

@Serializable
data class UsuarioT(val nombre: String = "", val rol: String = "")

/** Contenido del QR de «Vincular un móvil» (web › Mi perfil). */
@Serializable
data class QrVinculo(val masupport: Int = 0, val url: String = "", val codigo: String = "")

object Estados {
    val NOMBRES = mapOf("nuevo" to "Nuevo", "abierto" to "Abierto", "pendiente" to "Esperando al cliente", "tercero" to "Esperando a un tercero",
                        "aparcado" to "Aparcado", "resuelto" to "Resuelto", "cerrado" to "Cerrado")
    /** Piden el motivo (lo ve el cliente). */
    val ESPERAS = setOf("pendiente", "tercero")
    val PRIORIDAD = mapOf("urgente" to "Urgente", "alta" to "Alta", "media" to "Media", "baja" to "Baja")
    val ROL = mapOf("admin" to "Administrador", "coordinador" to "Coordinador", "supervisor" to "Supervisor", "tecnico" to "Técnico",
                    "externo_responsable" to "Responsable externo", "externo_tecnico" to "Técnico externo")
}
