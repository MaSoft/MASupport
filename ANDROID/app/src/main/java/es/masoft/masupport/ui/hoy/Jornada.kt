package es.masoft.masupport.ui.hoy

import androidx.compose.ui.platform.LocalDensity
import android.content.Context
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.outlined.Schedule
import androidx.compose.material.icons.outlined.Timer
import androidx.compose.material.icons.outlined.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import es.masoft.masupport.data.CronoT
import es.masoft.masupport.data.FichajeT
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.hora
import es.masoft.masupport.ui.local
import kotlinx.coroutines.delay

private fun milis(iso: String?): Long? = iso?.let { runCatching { java.time.OffsetDateTime.parse(it).toInstant().toEpochMilli() }.getOrNull() }

/** Segundos que cuenta en vivo: [base] hasta [desdeIso] y, si [enMarcha], lo que pasa desde entonces. */
@Composable
private fun segundosVivos(base: Long, desdeIso: String?, enMarcha: Boolean): Long {
    val desde = remember(desdeIso) { milis(desdeIso) }
    var ahora by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(desde, enMarcha) { while (enMarcha) { ahora = System.currentTimeMillis(); delay(1000) } }
    return if (enMarcha && desde != null) base + ((ahora - desde) / 1000).coerceAtLeast(0) else base
}

fun reloj(seg: Long): String = "%d:%02d:%02d".format(seg / 3600, (seg % 3600) / 60, seg % 60)

/** «Ahora no» de la pregunta de fichar: no se vuelve a preguntar ese día (solo en este móvil). */
object PreguntaFichaje {
    private fun sp(ctx: Context) = ctx.getSharedPreferences("masupport_fichaje", Context.MODE_PRIVATE)
    fun omitida(ctx: Context, dia: String) = sp(ctx).getString("omitido", "") == dia
    fun omitir(ctx: Context, dia: String) = sp(ctx).edit().putString("omitido", dia).apply()
}

/**
 * Jornada (control horario). [trabajandoEnTickets]: hay cronómetros en marcha (si no ha fichado, se avisa).
 * [onAccion]: entrada | pausa | reanudar | salida.
 */
@Composable
fun TarjetaJornada(f: FichajeT, trabajandoEnTickets: Boolean, onAccion: (String) -> Unit) {
    val trabajando = f.estado == "trabajando"
    val desde = milis(f.desde)
    // Lo trabajado hasta el último fichaje: el servidor da el total a la hora de la consulta.
    val base = if (trabajando && desde != null) (f.trabajado_seg - (System.currentTimeMillis() - desde) / 1000).coerceAtLeast(0) else f.trabajado_seg
    val seg = segundosVivos(base, f.desde, trabajando)
    val (fondo, tinta) = when (f.estado) {
        "trabajando" -> MaterialTheme.colorScheme.primaryContainer to MaterialTheme.colorScheme.onPrimaryContainer
        "en_pausa" -> Tono.aviso.copy(alpha = 0.16f) to Color(0xFF854D0E)
        else -> Tono.urgente.copy(alpha = 0.10f) to Tono.urgente
    }
    Card(Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 12.dp), colors = CardDefaults.cardColors(containerColor = fondo)) {
        Column(Modifier.padding(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(if (f.estado == "fuera") Icons.Outlined.WarningAmber else Icons.Outlined.Schedule, null, tint = tinta)
                Spacer(Modifier.width(10.dp))
                Column(Modifier.weight(1f)) {
                    FitText(when (f.estado) { "trabajando" -> "Jornada en marcha"; "en_pausa" -> "Fichaje en pausa"; else -> "Sin fichar" },
                        style = MaterialTheme.typography.titleMedium, color = tinta, maxLines = 1)
                    if (f.estado != "fuera") FitText(reloj(seg) + (f.entrada?.let { " · entrada ${hora(local(it))}" } ?: ""),
                        style = MaterialTheme.typography.bodyMedium, color = tinta, maxLines = 1)
                    else FitText("Hoy ${f.hoy_min / 60}:%02d h".format(f.hoy_min % 60), style = MaterialTheme.typography.bodyMedium, color = tinta, maxLines = 1)
                }
            }
            if (trabajandoEnTickets && f.estado != "trabajando")
                Text(if (f.estado == "fuera") "Usuario sin fichar: tienes cronómetros en marcha." else "Tienes el fichaje en pausa y cronómetros en marcha.",
                    Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall, color = tinta)
            // Con la letra ampliada, sin icono: así caben «Reanudar» y «Finalizar» en pantallas estrechas.
            val conIcono = LocalDensity.current.fontScale < 1.3f
            Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                when (f.estado) {
                    "fuera" -> Button(onClick = { onAccion("entrada") }, Modifier.weight(1f)) {
                        Icon(Icons.Default.PlayArrow, null); Spacer(Modifier.width(4.dp)); FitText("Fichar entrada", maxLines = 1) }
                    "trabajando" -> {
                        OutlinedButton(onClick = { onAccion("pausa") }, Modifier.weight(1f)) {
                            if (conIcono) { Icon(Icons.Default.Pause, null); Spacer(Modifier.width(4.dp)) }; FitText("Pausar", maxLines = 1) }
                        OutlinedButton(onClick = { onAccion("salida") }, Modifier.weight(1f)) {
                            if (conIcono) { Icon(Icons.Default.Stop, null); Spacer(Modifier.width(4.dp)) }; FitText("Finalizar", maxLines = 1) }
                    }
                    else -> {
                        Button(onClick = { onAccion("reanudar") }, Modifier.weight(1f)) {
                            if (conIcono) { Icon(Icons.Default.PlayArrow, null); Spacer(Modifier.width(4.dp)) }; FitText("Reanudar", maxLines = 1) }
                        OutlinedButton(onClick = { onAccion("salida") }, Modifier.weight(1f)) {
                            if (conIcono) { Icon(Icons.Default.Stop, null); Spacer(Modifier.width(4.dp)) }; FitText("Finalizar", maxLines = 1) }
                    }
                }
            }
        }
    }
}

/** Primera vez que se abre la app en el día sin haber fichado. */
@Composable
fun PreguntarFichar(nombre: String, onFichar: () -> Unit, onAhoraNo: () -> Unit) {
    AlertDialog(onDismissRequest = onAhoraNo, title = { Text("Hola, ${nombre.substringBefore(' ')}") },
        text = { Text("Todavía no has fichado hoy. ¿Quieres fichar la entrada ahora?") },
        confirmButton = { Button(onClick = onFichar) { Text("Fichar entrada") } },
        dismissButton = { TextButton(onClick = onAhoraNo) { Text("Ahora no") } })
}

/** Confirmación antes de finalizar la jornada. */
@Composable
fun ConfirmarSalida(onSi: () -> Unit, onNo: () -> Unit) {
    AlertDialog(onDismissRequest = onNo, title = { Text("Finalizar la jornada") }, text = { Text("¿Fichar la salida de hoy?") },
        confirmButton = { Button(onClick = onSi) { Text("Finalizar") } }, dismissButton = { TextButton(onClick = onNo) { Text("Cancelar") } })
}

/** Cronómetro de un ticket: en marcha cuenta en vivo; en pausa queda fijo. */
@Composable
fun TarjetaCrono(c: CronoT, onAbrir: () -> Unit, onPausar: () -> Unit, onReanudar: () -> Unit, onParar: () -> Unit) {
    val seg = segundosVivos(c.acumulado_seg, c.inicio, c.enMarcha)
    val fondo = if (c.enMarcha) MaterialTheme.colorScheme.tertiaryContainer else MaterialTheme.colorScheme.surfaceContainerHigh
    val tinta = if (c.enMarcha) MaterialTheme.colorScheme.onTertiaryContainer else MaterialTheme.colorScheme.onSurfaceVariant
    Card(Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 10.dp).clickable(onClick = onAbrir), colors = CardDefaults.cardColors(containerColor = fondo)) {
        Row(Modifier.padding(start = 14.dp, end = 8.dp, top = 12.dp, bottom = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.Timer, null, tint = tinta)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(reloj(seg), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold, color = tinta)
                    if (!c.enMarcha) FitText("  En pausa", style = MaterialTheme.typography.labelMedium, color = Tono.aviso, maxLines = 1)
                }
                Text("${c.ref} · ${c.asunto}", Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyMedium, color = tinta,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (c.enMarcha) FilledTonalIconButton(onClick = onPausar) { Icon(Icons.Default.Pause, "Pausar") }
            else FilledTonalIconButton(onClick = onReanudar) { Icon(Icons.Default.PlayArrow, "Reanudar") }
            FilledTonalIconButton(onClick = onParar, colors = IconButtonDefaults.filledTonalIconButtonColors(containerColor = Tono.ok, contentColor = Color.White)) {
                Icon(Icons.Default.Stop, "Detener y guardar") }
        }
    }
}
