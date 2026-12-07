package es.masoft.masupport.ui.agenda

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
import androidx.compose.material.icons.outlined.CalendarMonth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.ui.Rutas
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.Vacio
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.ColorBar
import es.masoft.masupport.ui.common.DayHeader
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.common.RowDivider
import es.masoft.masupport.ui.common.rememberCarga
import es.masoft.masupport.ui.hora
import es.masoft.masupport.ui.local

/** Próximas tres semanas agrupadas por día (cabecera de día de MAConta). Las asistencias, en naranja. */
@Composable
fun AgendaTab(g: Graph, nav: NavHostController) {
    val c = rememberCarga("agenda") { g.repo.agenda() }
    Scaffold(topBar = { BarraMarca("Agenda", onRecargar = { c.recargar() }) }) { pad ->
        LazyColumn(Modifier.padding(pad).fillMaxSize()) {
            item { EstadoDeCarga(c) }
            val citas = c.datos?.citas.orEmpty()
            if (c.datos != null && citas.isEmpty()) item { Vacio(Icons.Outlined.CalendarMonth, "Sin citas en las próximas semanas") }
            citas.groupBy { local(it.inicio)?.toLocalDate() }.forEach { (dia, delDia) ->
                if (dia != null) item(key = "d_$dia") { DayHeader(dia, "${delDia.size}") }
                items(delDia) { ct ->
                    Row(Modifier.fillMaxWidth().clickable(enabled = ct.asistencia != null || ct.ticket != null) {
                        ct.asistencia?.let { nav.navigate(Rutas.asistencia(it)) } ?: ct.ticket?.let { nav.navigate(Rutas.ticket(it)) }
                    }.padding(end = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                        ColorBar(if (ct.asistencia != null) Tono.asistencias else Tono.agenda)
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f).padding(vertical = 11.dp)) {
                            Text(ct.titulo, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyLarge, maxLines = 2)
                            if (ct.lugar.isNotBlank()) Text(ct.lugar, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                        }
                        Column(horizontalAlignment = Alignment.End) {
                            FitText(hora(local(ct.inicio)), style = MaterialTheme.typography.titleSmall.copy(fontWeight = FontWeight.SemiBold), maxLines = 1)
                            FitText(hora(local(ct.fin)), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                        }
                    }
                    RowDivider(start = 16.dp)
                }
            }
        }
    }
}
