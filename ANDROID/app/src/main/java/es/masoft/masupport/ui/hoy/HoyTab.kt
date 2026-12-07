package es.masoft.masupport.ui.hoy

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.ui.platform.LocalContext
import kotlinx.coroutines.launch
import androidx.compose.material3.IconButton
import es.masoft.masupport.core.Escaner
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.outlined.CalendarMonth
import androidx.compose.material.icons.outlined.Timer
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.ui.Rutas
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.GroupHeader
import es.masoft.masupport.ui.common.IconBubble
import es.masoft.masupport.ui.common.RowDivider
import es.masoft.masupport.ui.common.rememberCarga
import es.masoft.masupport.ui.duracion
import es.masoft.masupport.ui.SE_ENVIARA
import es.masoft.masupport.ui.accion
import es.masoft.masupport.ui.common.PREVIEW_TAG
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import es.masoft.masupport.ui.hora
import es.masoft.masupport.ui.local
import es.masoft.masupport.trabajos.Sincronizar
import kotlinx.coroutines.delay
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.time.LocalDate

/** Mi día (personal propio): cronómetro en marcha, contadores como la esquina de Timer y las citas de hoy. */
@Composable
fun HoyTab(g: Graph, nav: NavHostController) {
    val scope = rememberCoroutineScope()
    val ctxLocal = LocalContext.current  // el lector de códigos se abre desde la actividad
    val avisos = remember { SnackbarHostState() }
    val yo = rememberCarga("yo") { g.repo.yo() }
    val agenda = rememberCarga("agenda") { g.repo.agenda() }
    var confirmarSalida by remember { mutableStateOf(false) }
    var preguntaCerrada by remember { mutableStateOf(false) }
    yo.datos?.fichaje?.let { f ->
        if (f.aplica && f.estado == "fuera" && !f.fichado_hoy && !preguntaCerrada && !yo.deCache && !PreguntaFichaje.omitida(g.ctx, f.dia))
            PreguntarFichar(yo.datos?.nombre.orEmpty(), onFichar = {
                preguntaCerrada = true
                scope.accion(avisos) { fichar(g, "entrada").also { yo.recargar() } }
            }, onAhoraNo = { preguntaCerrada = true; PreguntaFichaje.omitir(g.ctx, f.dia) })
    }
    if (confirmarSalida) ConfirmarSalida(onSi = {
        confirmarSalida = false
        scope.accion(avisos) { fichar(g, "salida").also { yo.recargar() } }
    }, onNo = { confirmarSalida = false })
    Scaffold(topBar = { BarraMarca("Hoy", yo.datos?.empresa?.nombre, onRecargar = { yo.recargar(); agenda.recargar() }, acciones = {
                 // IT interno (servidor 0.25.0): escanear la etiqueta QR de un equipo abre su ficha.
                 if (yo.datos?.empresa?.tipo == "it_interno") IconButton(onClick = {
                     Escaner.equipoQr(ctxLocal, { id -> nav.navigate(Rutas.equipo(id)) }) { m -> scope.launch { avisos.showSnackbar(m) } }
                 }) { Icon(Icons.Outlined.QrCodeScanner, "Escanear la etiqueta de un equipo") }
             }) },
             snackbarHost = { SnackbarHost(avisos) }) { pad ->
        LazyColumn(Modifier.padding(pad).fillMaxSize()) {
            item { EstadoDeCarga(yo) }
            yo.datos?.let { y ->
                val cronos = cronosDe(y)
                if (y.fichaje.aplica) item {
                    TarjetaJornada(y.fichaje, cronos.any { it.enMarcha }) { a ->
                        if (a == "salida") confirmarSalida = true
                        else scope.accion(avisos) { fichar(g, a).also { yo.recargar() } }
                    }
                }
                items(cronos, key = { "crono_${it.ticket}" }) { c ->
                    fun hacer(ruta: String, que: String) = scope.accion(avisos) {
                        val r = g.repo.accion(ruta, buildJsonObject { put("ticket", c.ticket); put("momento", g.repo.ahoraIso()) }, "$que #${c.ticket}")
                        yo.recargar()
                        if (r == Hecho.Pendiente) { Sincronizar.enviarYa(g.ctx); SE_ENVIARA } else null
                    }
                    TarjetaCrono(c, onAbrir = { nav.navigate(Rutas.ticket(c.ticket)) }, onPausar = { hacer("/cronometro/pausar", "Pausar cronómetro") },
                        onReanudar = { hacer("/cronometro/reanudar", "Reanudar cronómetro") }, onParar = { hacer("/cronometro/parar", "Parar cronómetro") })
                }
                y.dia?.let { d ->
                    item {
                        Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Cifra("Hoy", duracion(d.hoy), Modifier.weight(1f))
                            Cifra("Sin registrar", duracion(d.sin_registrar), Modifier.weight(1f))
                            Cifra("Tickets", d.tickets.toString(), Modifier.weight(1f))
                        }
                    }
                }
            }
            item { GroupHeader("Agenda de hoy") }
            val hoy = LocalDate.now()
            val citas = agenda.datos?.citas.orEmpty().filter { local(it.inicio)?.toLocalDate() == hoy }
            if (agenda.datos != null && citas.isEmpty()) item { FitText("Sin citas hoy", Modifier.padding(16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
            items(citas) { c ->
                Row(Modifier.fillMaxWidth().clickable(enabled = c.asistencia != null || c.ticket != null) {
                    c.asistencia?.let { nav.navigate(Rutas.asistencia(it)) } ?: c.ticket?.let { nav.navigate(Rutas.ticket(it)) }
                }.padding(horizontal = 16.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconBubble(Icons.Outlined.CalendarMonth, if (c.asistencia != null) Tono.asistencias else Tono.agenda, 36.dp)
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(c.titulo, style = MaterialTheme.typography.bodyLarge, maxLines = 2)
                        FitText("${hora(local(c.inicio))}–${hora(local(c.fin))}" + if (c.lugar.isNotBlank()) " · ${c.lugar}" else "",
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                RowDivider(start = 64.dp)
            }
        }
    }
}

@Composable
private fun Cifra(etiqueta: String, valor: String, modifier: Modifier) {
    Card(modifier, colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLowest), elevation = CardDefaults.cardElevation(1.dp)) {
        Column(Modifier.padding(12.dp)) {
            FitText(etiqueta, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            FitText(valor, style = MaterialTheme.typography.titleLarge, maxLines = 1)
        }
    }
}

/** Cronómetros del servidor 0.5.0 o, con uno anterior, el único en marcha. */
fun cronosDe(y: es.masoft.masupport.data.Yo): List<es.masoft.masupport.data.CronoT> =
    y.cronometros.ifEmpty { listOfNotNull(y.cronometro?.let { es.masoft.masupport.data.CronoT(it.ticket, it.asunto, "en_marcha", it.inicio, ticket_codigo = it.ticket_codigo) }) }

/** Fichar (entrada, pausa, reanudar, salida). Sin cobertura se guarda con su hora y se envía después. */
suspend fun fichar(g: Graph, accion: String): String? {
    val r = g.repo.accion("/fichaje", buildJsonObject { put("accion", accion); put("momento", g.repo.ahoraIso()) }, when (accion) {
        "entrada" -> "Fichar entrada"; "pausa" -> "Pausar fichaje"; "reanudar" -> "Reanudar jornada"; else -> "Fichar salida" })
    if (r == Hecho.Pendiente) { Sincronizar.enviarYa(g.ctx); return SE_ENVIARA }
    return when (accion) { "entrada" -> "Jornada iniciada"; "pausa" -> "Pausa iniciada: no cuenta como trabajo"; "reanudar" -> "Jornada reanudada"; else -> "Jornada finalizada" }
}

/** Tarjeta del cronómetro en marcha, con el tiempo contando cada segundo. [inicio]: hora ISO del servidor. */
@Composable
fun Cronometro(ticket: Int, asunto: String, inicio: String, onAbrir: () -> Unit, onParar: () -> Unit) {
    val desde = remember(inicio) { runCatching { java.time.OffsetDateTime.parse(inicio).toInstant().toEpochMilli() }.getOrDefault(System.currentTimeMillis()) }
    var ahora by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(desde) { while (true) { ahora = System.currentTimeMillis(); delay(1000) } }
    val seg = ((ahora - desde) / 1000).coerceAtLeast(0)
    Card(Modifier.fillMaxWidth().padding(12.dp).clickable(onClick = onAbrir),
         colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
        Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.Timer, null, tint = MaterialTheme.colorScheme.onTertiaryContainer)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text("%d:%02d:%02d".format(seg / 3600, (seg % 3600) / 60, seg % 60), style = MaterialTheme.typography.headlineSmall,
                    fontWeight = FontWeight.SemiBold, color = MaterialTheme.colorScheme.onTertiaryContainer)
                Text("#$ticket · $asunto", Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onTertiaryContainer, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Button(onClick = onParar, colors = ButtonDefaults.buttonColors(containerColor = Tono.ok)) {
                Icon(Icons.Default.Stop, null)
                Spacer(Modifier.width(4.dp))
                Text("Parar")
            }
        }
    }
}
