package es.masoft.masupport.ui.it

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.data.ConfigT
import es.masoft.masupport.data.EquipoDetalle
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.data.PlantillaT
import es.masoft.masupport.trabajos.Sincronizar
import es.masoft.masupport.ui.Etiqueta
import es.masoft.masupport.ui.Rutas
import es.masoft.masupport.ui.SE_ENVIARA
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.accion
import es.masoft.masupport.ui.common.AddRow
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.DetailSheet
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.GroupHeader
import es.masoft.masupport.ui.common.InfoLine
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.common.RowDivider
import es.masoft.masupport.ui.common.rememberCarga
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Ficha del equipo para el técnico: datos y configuración por pasos (marcar cada paso). Sin cobertura, cada paso queda
 * en la cola y se marca al momento en pantalla.
 */
@Composable
fun EquipoScreen(g: Graph, nav: NavHostController, id: String, asistencia: Int) {
    val scope = rememberCoroutineScope()
    val aviso = remember { SnackbarHostState() }
    val c = rememberCarga("equipo$id") { g.repo.equipo(id) }
    // Pasos marcados en esta pantalla aún sin respuesta del servidor (se ven al momento, también sin cobertura).
    val marcados = remember { mutableStateMapOf<String, Boolean>() }
    var elegir by remember { mutableStateOf(false) }

    fun enviar(ruta: String, cuerpo: kotlinx.serialization.json.JsonObject, que: String, recargar: Boolean) = scope.accion(aviso) {
        val r = g.repo.accion(ruta, cuerpo, que)
        if (recargar) c.recargar()
        if (r == Hecho.Pendiente) { Sincronizar.enviarYa(g.ctx); SE_ENVIARA } else null
    }

    Scaffold(
        topBar = { BarraMarca("Equipo", c.datos?.cliente, onRecargar = { marcados.clear(); c.recargar() },
            navegacion = { IconButton(onClick = { nav.popBackStack() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Volver") } }) },
        snackbarHost = { SnackbarHost(aviso) },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize().verticalScroll(rememberScrollState())) {
            EstadoDeCarga(c)
            c.datos?.let { e ->
                Datos(e)
                GroupHeader("Configuración")
                if (e.configuraciones.isEmpty()) FitText("Aún no se ha configurado con MASupport.", Modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                e.configuraciones.forEach { conf ->
                    Configuracion(conf, { i -> marcados["${conf.id}:$i"] ?: conf.pasos[i].hecho }) { i, hecho ->
                        marcados["${conf.id}:$i"] = hecho
                        enviar("/configuraciones/${conf.id}/paso", buildJsonObject { put("indice", i); put("hecho", hecho) }, "Paso de «${conf.nombre}»", false)
                    }
                }
                if (e.plantillas.isNotEmpty()) Column(Modifier.padding(horizontal = 16.dp)) { AddRow("Empezar una configuración") { elegir = true } }
                if (e.actas) {
                    GroupHeader("Actas")
                    Column(Modifier.padding(horizontal = 16.dp)) {
                        AddRow("Acta de entrega (firma en el móvil)") { nav.navigate(Rutas.acta(e.id, "entrega")) }
                        if (e.persona_id != null) AddRow("Acta de devolución") { nav.navigate(Rutas.acta(e.id, "devolucion")) }
                    }
                }
                Spacer(Modifier.padding(bottom = 24.dp))
                if (elegir) DetailSheet("Plantilla de configuración", e.plantillas, { it.nombre }, { null }, null, { p: PlantillaT ->
                    elegir = false
                    enviar("/equipos/${e.id}/configurar", buildJsonObject { put("plantilla", p.id); if (asistencia > 0) put("asistencia", asistencia) },
                        "Configuración «${p.nombre}»", true)
                }) { elegir = false }
            }
        }
    }
}

@Composable
private fun Datos(e: EquipoDetalle) {
    Column(Modifier.padding(16.dp)) {
        Text(listOf(e.tipo_texto, e.marca, e.modelo).filter { it.isNotBlank() }.joinToString(" "), Modifier.testTag(PREVIEW_TAG),
            style = MaterialTheme.typography.titleLarge)
        Row(Modifier.padding(top = 8.dp)) { Etiqueta(e.estado_texto.ifBlank { e.estado }, colorEquipo(e.estado)) }
        Column(Modifier.padding(top = 10.dp)) {
            if (e.numero_serie.isNotBlank()) InfoLine("Nº de serie", e.numero_serie)
            if (e.etiqueta.isNotBlank()) InfoLine("Etiqueta", e.etiqueta)
            if (e.nombre_red.isNotBlank()) InfoLine("En la red", e.nombre_red)
            InfoLine("Lo usa", e.persona ?: "—")
            if (e.ubicacion.isNotBlank()) InfoLine("Ubicación", e.ubicacion)
        }
    }
}

@Composable
private fun Configuracion(conf: ConfigT, hecho: (Int) -> Boolean, onMarcar: (Int, Boolean) -> Unit) {
    val total = conf.pasos.size.coerceAtLeast(1)
    val listos = conf.pasos.indices.count(hecho)
    Column(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(conf.nombre, Modifier.weight(1f).testTag(PREVIEW_TAG), style = MaterialTheme.typography.titleSmall)
            Etiqueta(if (listos == conf.pasos.size) "Terminada" else "$listos de ${conf.pasos.size}", if (listos == conf.pasos.size) Tono.ok else Tono.alta)
        }
        LinearProgressIndicator(progress = { listos / total.toFloat() }, Modifier.fillMaxWidth().padding(vertical = 8.dp))
    }
    conf.pasos.forEachIndexed { i, p ->
        val h = hecho(i)
        Row(Modifier.fillMaxWidth().clickable { onMarcar(i, !h) }.padding(start = 4.dp, end = 16.dp, top = 2.dp, bottom = 2.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Checkbox(h, { onMarcar(i, it) })
            Column(Modifier.weight(1f)) {
                Text(p.texto, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyMedium,
                    color = if (h) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                    textDecoration = if (h) TextDecoration.LineThrough else null)
                if (h && p.por.isNotBlank()) Text(p.por, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        RowDivider(start = 52.dp)
    }
    Spacer(Modifier.width(1.dp).padding(bottom = 8.dp))
}
