package es.masoft.masupport.ui.tickets

import androidx.compose.foundation.clickable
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
import androidx.compose.material.icons.outlined.ConfirmationNumber
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.TextButton
import es.masoft.masupport.ui.accion
import kotlinx.serialization.json.buildJsonObject
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.data.Estados
import es.masoft.masupport.data.TicketResumen
import es.masoft.masupport.ui.Etiqueta
import es.masoft.masupport.ui.Rutas
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.Vacio
import es.masoft.masupport.ui.colorEstado
import es.masoft.masupport.ui.colorPrioridad
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.EqualTabRow
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.common.RowDivider
import es.masoft.masupport.ui.common.rememberCarga
import es.masoft.masupport.ui.fecha
import es.masoft.masupport.ui.hora
import es.masoft.masupport.ui.local
import java.time.LocalDateTime

@Composable
fun TicketsTab(g: Graph, nav: NavHostController) {
    var pest by rememberSaveable { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()
    val aviso = remember { SnackbarHostState() }
    val m = rememberCarga("marcas") { g.repo.marcas() }
    // Destacados y Seguimiento solo salen si hay alguno (aunque esté archivado), como en la web.
    val pestanas = buildList {
        add("Míos"); add("Todos")
        if (m.datos?.destacados.orEmpty().isNotEmpty()) add("Destacados")
        if (m.datos?.seguimiento.orEmpty().isNotEmpty()) add("Seguimiento")
    }
    val actual = pestanas.getOrElse(pest) { "Míos" }
    val vista = if (actual == "Míos") "mios" else "abiertos"
    val c = rememberCarga(vista) { g.repo.tickets(vista) }
    Scaffold(topBar = { BarraMarca("Tickets", onRecargar = { c.recargar(); m.recargar() }) }, snackbarHost = { SnackbarHost(aviso) }) { pad ->
        Column(Modifier.padding(pad).fillMaxSize()) {
            EqualTabRow(pestanas, pestanas.indexOf(actual)) { pest = it }
            when (actual) {
                "Destacados" -> {
                    EstadoDeCarga(m)
                    LazyColumn(Modifier.fillMaxSize()) {
                        items(m.datos?.destacados.orEmpty(), key = { "d${it.numero}" }) { t ->
                            FilaTicket(t, extra = (if (t.archivado) "Archivado · " else "") + t.nota.ifBlank { "Sin observaciones" }) { nav.navigate(Rutas.ticket(t.numero)) }
                        }
                    }
                }
                "Seguimiento" -> {
                    EstadoDeCarga(m)
                    val nov = m.datos?.novedades.orEmpty()
                    LazyColumn(Modifier.fillMaxSize()) {
                        items(m.datos?.seguimiento.orEmpty(), key = { "s${it.numero}" }) { t ->
                            FilaTicket(t, extra = (if (t.archivado) "Archivado · " else "") +
                                if (t.sin_leer > 0) "${t.sin_leer} ${if (t.sin_leer == 1) "novedad" else "novedades"} sin leer" else "Sin novedades") { nav.navigate(Rutas.ticket(t.numero)) }
                        }
                        if (nov.isNotEmpty()) {
                            item {
                                Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                                    Text("Novedades", Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                                    if (nov.any { !it.leida }) TextButton(onClick = {
                                        scope.accion(aviso) { g.repo.accion("/marcas/leidas", buildJsonObject {}, "Novedades leídas").also { m.recargar() }; "Marcadas como leídas" }
                                    }) { FitText("Marcar todo como leído", maxLines = 1) }
                                }
                            }
                            items(nov) { n ->
                                Column(Modifier.fillMaxWidth().clickable { nav.navigate(Rutas.ticket(n.ticket)) }.padding(horizontal = 16.dp, vertical = 8.dp)) {
                                    Text("${n.ref} ${n.asunto}", Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.labelLarge,
                                        fontWeight = if (n.leida) null else FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    Text(n.texto, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis)
                                }
                                RowDivider(start = 16.dp)
                            }
                        }
                    }
                }
                else -> {
                    EstadoDeCarga(c)
                    val lista = c.datos?.tickets.orEmpty()
                    LazyColumn(Modifier.fillMaxSize()) {
                        if (c.datos != null && lista.isEmpty()) item { Vacio(Icons.Outlined.ConfirmationNumber, "No hay tickets abiertos") }
                        items(lista, key = { it.numero }) { t -> FilaTicket(t) { nav.navigate(Rutas.ticket(t.numero)) } }
                    }
                }
            }
        }
    }
}

@Composable
fun FilaTicket(t: TicketResumen, extra: String? = null, onClick: () -> Unit) {
    val vence = local(t.vence)
    val vencido = vence != null && vence < LocalDateTime.now() && t.estado in listOf("nuevo", "abierto")
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 11.dp), verticalAlignment = Alignment.Top) {
        Text(t.ref, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold, color = MaterialTheme.colorScheme.primary)
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f)) {
            val tono = Tono.atencion(t.atencion)
            Text(t.asunto, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis,
                color = tono ?: MaterialTheme.colorScheme.onSurface, fontWeight = if (tono != null) FontWeight.SemiBold else null)
            Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                if (t.escalado) { Etiqueta("Escalado", Tono.peligro); Spacer(Modifier.width(6.dp)) }
                Etiqueta(Estados.NOMBRES[t.estado] ?: t.estado, colorEstado(t.estado))
                Spacer(Modifier.width(6.dp))
                Etiqueta(Estados.PRIORIDAD[t.prioridad] ?: t.prioridad, colorPrioridad(t.prioridad))
                Spacer(Modifier.width(8.dp))
                if (t.empresa != null) Text(t.empresa, Modifier.weight(1f).testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (vence != null && t.estado in listOf("nuevo", "abierto")) FitText(
                (if (vencido) "Vencido el " else "Vence el ") + "${fecha(vence)} a las ${hora(vence)}", Modifier.padding(top = 3.dp),
                style = MaterialTheme.typography.labelMedium, color = if (vencido) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
            if (extra != null) Text(extra, Modifier.padding(top = 3.dp).testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
    RowDivider(start = 16.dp)
}
