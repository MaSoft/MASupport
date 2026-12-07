package es.masoft.masupport.ui.it

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.data.EmpleadoT
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.trabajos.Sincronizar
import es.masoft.masupport.ui.SE_ENVIARA
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.accion
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.EstadoFirma
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.FormRow
import es.masoft.masupport.ui.common.FormSwitch
import es.masoft.masupport.ui.common.GroupHeader
import es.masoft.masupport.ui.common.PanelFirma
import es.masoft.masupport.ui.common.SaveBar
import es.masoft.masupport.ui.common.rememberCarga
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.util.Base64

/**
 * Acta de entrega o devolución de un equipo (IT interno, servidor 0.25.0): elige el empleado, firma con el dedo y se
 * envía. El servidor guarda el PDF con su huella, como en la web. Sin cobertura queda en la cola y se envía al volver.
 */
@Composable
fun ActaScreen(g: Graph, nav: NavHostController, id: String, tipo: String) {
    val scope = rememberCoroutineScope()
    val aviso = remember { SnackbarHostState() }
    val c = rememberCarga("acta$id") { g.repo.datosActa(id) }
    val entrega = tipo != "devolucion"
    var empleado by remember { mutableStateOf<EmpleadoT?>(null) }
    var elegir by remember { mutableStateOf(false) }
    var accesorios by remember { mutableStateOf("") }
    var estado by remember { mutableStateOf("") }
    var observaciones by remember { mutableStateOf("") }
    var firmante by remember { mutableStateOf("") }
    var sinFirma by remember { mutableStateOf(false) }
    var motivo by remember { mutableStateOf("") }
    var enviando by remember { mutableStateOf(false) }
    val firma = remember { EstadoFirma() }

    LaunchedEffect(c.datos) {
        c.datos?.let { d -> if (empleado == null) empleado = d.empleados.firstOrNull { it.id == d.persona_id } }
    }
    LaunchedEffect(empleado) { empleado?.let { if (firmante.isBlank()) firmante = it.nombre } }

    val listo = empleado != null && !enviando && (if (sinFirma) motivo.isNotBlank() else firmante.isNotBlank() && !firma.vacia)
    Scaffold(
        topBar = { BarraMarca(if (entrega) "Acta de entrega" else "Acta de devolución", c.datos?.equipo?.nombre,
            navegacion = { IconButton(onClick = { nav.popBackStack() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Volver") } }) },
        snackbarHost = { SnackbarHost(aviso) },
        bottomBar = {
            SaveBar("Guardar el acta", enabled = listo) {
                enviando = true
                val png = if (sinFirma) null else firma.png()
                val cuerpo = buildJsonObject {
                    put("tipo", if (entrega) "entrega" else "devolucion")
                    put("contacto_id", empleado!!.id)
                    put("accesorios", accesorios.trim()); put("estado_equipo", estado.trim()); put("observaciones", observaciones.trim())
                    if (png != null) { put("firma", "data:image/png;base64," + Base64.getEncoder().encodeToString(png)); put("firmante", firmante.trim()) }
                    else put("motivo_sin_firma", motivo.trim())
                }
                scope.accion(aviso) {
                    try {
                        val r = g.repo.accion("/equipos/$id/acta", cuerpo, if (entrega) "Acta de entrega" else "Acta de devolución")
                        if (r == Hecho.Pendiente) Sincronizar.enviarYa(g.ctx)
                        nav.popBackStack()
                        if (r == Hecho.Pendiente) SE_ENVIARA else null
                    } finally { enviando = false }
                }
            }
        },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize().imePadding().verticalScroll(rememberScrollState())) {
            EstadoDeCarga(c)
            c.datos?.let { d ->
                GroupHeader(if (entrega) "Se entrega a" else "Lo devuelve")
                FormRow("Empleado", onClick = { elegir = true }) {
                    Text(empleado?.let { "${it.nombre}${if (it.departamento.isNotBlank()) " · " + it.departamento else ""}" } ?: "Elegir",
                        Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium,
                        color = if (empleado == null) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface)
                    Icon(Icons.Default.ExpandMore, null, Modifier.rotate(-90f))
                }
                FitText(if (entrega) "Al guardar, el equipo pasa a ser suyo (y de su departamento)." else "Al guardar, el equipo queda sin persona asignada.",
                    Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                GroupHeader("Equipo")
                Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedTextField(accesorios, { accesorios = it.take(500) }, Modifier.fillMaxWidth(), label = { Text("Accesorios") },
                        placeholder = { Text("Cargador, funda…") }, singleLine = true)
                    OutlinedTextField(estado, { estado = it.take(300) }, Modifier.fillMaxWidth(), label = { Text("Estado del equipo") },
                        placeholder = { Text("Nuevo, buen estado…") }, singleLine = true)
                    OutlinedTextField(observaciones, { observaciones = it.take(4000) }, Modifier.fillMaxWidth().height(110.dp), label = { Text("Observaciones") })
                }
                GroupHeader("Conformidad")
                FormSwitch("Sin firma", sinFirma, { sinFirma = it }, "No puede firmar ahora")
                if (sinFirma) {
                    OutlinedTextField(motivo, { motivo = it.take(300) }, Modifier.fillMaxWidth().padding(16.dp), label = { Text("Motivo (queda en el acta)") }, singleLine = true)
                } else {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Box {
                            PanelFirma(firma)
                            if (!firma.vacia) IconButton(onClick = { firma.borrar() }, Modifier.align(Alignment.TopEnd).padding(4.dp)) {
                                Icon(Icons.Default.Close, "Borrar la firma", tint = Tono.peligro)
                            }
                        }
                        OutlinedTextField(firmante, { firmante = it.take(160) }, Modifier.fillMaxWidth(), label = { Text("Nombre de quien firma") }, singleLine = true)
                    }
                }
                Spacer(Modifier.height(24.dp))
                if (elegir) EmpleadoSheet(d.empleados, empleado, { empleado = it; firmante = it.nombre; elegir = false }) { elegir = false }
            }
        }
    }
}

/** Empleados agrupados por departamento (plegables) con buscador: al buscar se abren los grupos con coincidencias. */
@Composable
private fun EmpleadoSheet(empleados: List<EmpleadoT>, elegido: EmpleadoT?, onPick: (EmpleadoT) -> Unit, onDismiss: () -> Unit) {
    var q by remember { mutableStateOf("") }
    val abiertos = remember { mutableStateListOf<String>() }
    val grupos = remember(empleados) { empleados.groupBy { it.departamento.ifBlank { "Sin departamento" } }.toSortedMap(String.CASE_INSENSITIVE_ORDER) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Text("Empleado", Modifier.padding(horizontal = 20.dp, vertical = 8.dp), style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(q, { q = it.take(60) }, Modifier.fillMaxWidth().padding(horizontal = 16.dp), singleLine = true,
            leadingIcon = { Icon(Icons.Default.Search, null) }, placeholder = { Text("Buscar por nombre o departamento") })
        val t = q.trim().lowercase()
        LazyColumn(Modifier.navigationBarsPadding().padding(top = 8.dp)) {
            grupos.forEach { (dep, gente) ->
                val coinciden = if (t.isEmpty()) gente else if (dep.lowercase().contains(t)) gente else gente.filter { it.nombre.lowercase().contains(t) }
                if (coinciden.isEmpty()) return@forEach
                val abierto = t.isNotEmpty() || dep in abiertos
                item(key = "g:$dep") {
                    GroupHeader(dep, count = coinciden.size.toString(), expanded = abierto,
                        onClick = { if (dep in abiertos) abiertos.remove(dep) else abiertos.add(dep) })
                }
                if (abierto) items(coinciden, key = { "e:" + it.id }) { e ->
                    Row(Modifier.fillMaxWidth().clickable { onPick(e) }.padding(start = 32.dp, end = 20.dp, top = 10.dp, bottom = 10.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Text(e.nombre, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                        if (e.id == elegido?.id) { Spacer(Modifier.width(8.dp)); Icon(Icons.Default.Check, null, tint = MaterialTheme.colorScheme.primary) }
                    }
                }
            }
        }
    }
}
