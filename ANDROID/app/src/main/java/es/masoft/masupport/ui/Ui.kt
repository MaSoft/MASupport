package es.masoft.masupport.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.theme.themed
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** Colores fijos (los mismos tonos que la web de MASupport). */
object Tono {
    val urgente = Color(0xFFDC2626)
    val alta = Color(0xFFEA580C)
    val media = Color(0xFF2563EB)
    val baja = Color(0xFF64748B)
    val ok = Color(0xFF16A34A)
    val aviso = Color(0xFFCA8A04)
    val gris = Color(0xFF94A3B8)
    val tickets = Color(0xFF2563EB)
    val asistencias = Color(0xFFEA580C)
    val agenda = Color(0xFF7C3AED)
    val directivo = Color(0xFF7C3AED)
    val tiempo = Color(0xFF16A34A)
    val cuenta = Color(0xFF1A3A5C)
    val pendientes = Color(0xFFCA8A04)
    val tema = Color(0xFF0D9488)
    val peligro = Color(0xFFDC2626)
    /** Asunto de un ticket que espera al equipo: reabierto por el cliente (rojo) o con respuesta suya (azul). */
    fun atencion(a: String?): Color? = when (a) { "reabierto" -> peligro; "respuesta" -> media; else -> null }
}

fun colorPrioridad(p: String) = when (p) { "urgente" -> Tono.urgente; "alta" -> Tono.alta; "media" -> Tono.media; else -> Tono.baja }

fun colorEstado(e: String) = when (e) {
    "nuevo", "propuesta" -> Tono.media
    "abierto", "aceptada" -> Color(0xFF1D4ED8)
    "pendiente", "terminada" -> Tono.aviso
    "tercero" -> Tono.directivo
    "en_curso" -> Tono.alta
    "resuelto", "validada" -> Tono.ok
    "rechazada", "devuelta" -> Tono.urgente
    else -> Tono.gris
}

/** Etiqueta pequeña de color (estado, prioridad). */
@Composable
fun Etiqueta(texto: String, color: Color) {
    val c = themed(color)
    Box(Modifier.clip(MaterialTheme.shapes.extraSmall).background(c.copy(alpha = 0.14f)).padding(horizontal = 8.dp, vertical = 2.dp)) {
        Text(texto, color = c, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

/** Estado vacío: icono y una línea (dentro de listas, sin scroll propio). */
@Composable
fun Vacio(icono: ImageVector, texto: String) {
    Column(Modifier.fillMaxWidth().padding(vertical = 48.dp, horizontal = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Icon(icono, null, Modifier.size(40.dp), tint = MaterialTheme.colorScheme.outline)
        FitText(texto, Modifier.padding(top = 10.dp), style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center)
    }
}

/** Fecha del servidor (ISO con zona) en la hora del móvil. */
fun local(iso: String?): LocalDateTime? = iso?.let { runCatching { OffsetDateTime.parse(it).atZoneSameInstant(ZoneId.systemDefault()).toLocalDateTime() }.getOrNull() }

private val FECHA = DateTimeFormatter.ofPattern("dd/MM/yyyy")
private val HORA = DateTimeFormatter.ofPattern("HH:mm")
fun fecha(d: LocalDateTime?) = d?.format(FECHA).orEmpty()
fun hora(d: LocalDateTime?) = d?.format(HORA).orEmpty()

/** «45 min», «1 h 05 min». */
fun duracion(min: Int): String = if (min < 60) "$min min" else if (min % 60 == 0) "${min / 60} h" else "%d h %02d min".format(min / 60, min % 60)

fun CoroutineScope.go(onError: (Throwable) -> Unit, block: suspend () -> Unit) = launch {
    try { block() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Throwable) { onError(e) }
}

/** Acción con el aviso de abajo: el error se enseña en una línea y lo pendiente se anuncia («se enviará al volver…»). */
fun CoroutineScope.accion(aviso: androidx.compose.material3.SnackbarHostState, block: suspend () -> String?) = launch {
    val texto = try { block() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Throwable) { e.message ?: "No se ha podido completar" }
    if (texto != null) aviso.showSnackbar(texto)
}

const val SE_ENVIARA = "Sin conexión: se enviará al volver la cobertura"
