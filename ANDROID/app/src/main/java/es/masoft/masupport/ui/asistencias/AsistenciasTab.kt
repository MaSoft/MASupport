package es.masoft.masupport.ui.asistencias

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
import androidx.compose.material.icons.outlined.Handyman
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.data.AsistenciaT
import es.masoft.masupport.ui.Etiqueta
import es.masoft.masupport.ui.Rutas
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.Vacio
import es.masoft.masupport.ui.colorEstado
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.GroupHeader
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.common.RowDivider
import es.masoft.masupport.ui.common.rememberCarga
import es.masoft.masupport.ui.fecha
import es.masoft.masupport.ui.hora
import es.masoft.masupport.ui.local

/** Grupos en el orden en que hay que atenderlas. */
private val GRUPOS = listOf(
    "Para hacer ahora" to listOf("en_curso", "devuelta"),
    "Pendientes de aceptar" to listOf("propuesta"),
    "Aceptadas" to listOf("aceptada"),
    "Enviadas a validar" to listOf("terminada"),
)

@Composable
fun AsistenciasTab(g: Graph, nav: NavHostController) {
    val c = rememberCarga("asistencias") { g.repo.asistencias() }
    Scaffold(topBar = { BarraMarca("Asistencias", onRecargar = { c.recargar() }) }) { pad ->
        LazyColumn(Modifier.padding(pad).fillMaxSize()) {
            item { EstadoDeCarga(c) }
            val lista = c.datos?.asistencias.orEmpty()
            if (c.datos != null && lista.isEmpty()) item { Vacio(Icons.Outlined.Handyman, "No tienes asistencias pendientes") }
            for ((titulo, estados) in GRUPOS) {
                val del = lista.filter { it.estado in estados }
                if (del.isEmpty()) continue
                item(key = "g_$titulo") { GroupHeader(titulo, count = del.size.toString()) }
                items(del, key = { it.numero }) { a -> FilaAsistencia(a) { nav.navigate(Rutas.asistencia(a.numero)) } }
            }
        }
    }
}

@Composable
fun FilaAsistencia(a: AsistenciaT, onClick: () -> Unit) {
    val d = local(a.fecha)
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 11.dp), verticalAlignment = Alignment.Top) {
        Column(Modifier.weight(1f)) {
            Text(a.asunto, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(listOfNotNull(a.cliente, if (a.modalidad == "remota") "Remota" else a.direccion.ifBlank { null }).joinToString(" · "),
                Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1,
                overflow = TextOverflow.Ellipsis)
            Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Etiqueta(a.estado_texto.ifBlank { a.estado }, colorEstado(a.estado))
                Spacer(Modifier.width(8.dp))
                if (d != null) FitText("${fecha(d)} · ${hora(d)}", Modifier.weight(1f), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (a.espera.isNotBlank() && a.estado in listOf("propuesta", "aceptada", "devuelta"))
                Row(Modifier.padding(top = 4.dp)) { Etiqueta(a.espera, Tono.aviso) }
        }
        FitText("${a.numero}", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.outline, maxLines = 1)
    }
    RowDivider(start = 16.dp)
}
