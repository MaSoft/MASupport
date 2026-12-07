package es.masoft.masupport.ui.asistencias

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.outlined.Call
import androidx.compose.material.icons.outlined.Directions
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.data.AsistenciaT
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.trabajos.Sincronizar
import es.masoft.masupport.ui.Etiqueta
import es.masoft.masupport.ui.Rutas
import es.masoft.masupport.ui.SE_ENVIARA
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.accion
import es.masoft.masupport.ui.colorEstado
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.GroupHeader
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.common.rememberCarga
import es.masoft.masupport.ui.duracion
import es.masoft.masupport.ui.fecha
import es.masoft.masupport.ui.hora
import es.masoft.masupport.ui.it.AvisoEspera
import es.masoft.masupport.ui.it.SeccionEquipos
import es.masoft.masupport.ui.it.SeccionMaterial
import es.masoft.masupport.ui.it.SheetAnadirEquipo
import es.masoft.masupport.ui.local
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

@Composable
fun AsistenciaScreen(g: Graph, nav: NavHostController, numero: Int) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val aviso = remember { SnackbarHostState() }
    val c = rememberCarga("asistencia$numero") { g.repo.asistencia(numero) }
    var rechazar by remember { mutableStateOf(false) }
    var anadir by remember { mutableStateOf(false) }

    fun accion(que: String, cuerpo: kotlinx.serialization.json.JsonObject = buildJsonObject {}) = scope.accion(aviso) {
        val r = g.repo.accion("/asistencias/$numero/$que", cuerpo, "Asistencia $numero: $que")
        c.recargar()
        if (r == Hecho.Pendiente) { Sincronizar.enviarYa(g.ctx); SE_ENVIARA } else null
    }

    Scaffold(
        topBar = { BarraMarca("Asistencia $numero", c.datos?.cliente, onRecargar = { c.recargar() },
            navegacion = { IconButton(onClick = { nav.popBackStack() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Volver") } }) },
        snackbarHost = { SnackbarHost(aviso) },
        bottomBar = {
            val a = c.datos
            if (a != null && a.es_mia && a.estado in listOf("propuesta", "aceptada", "en_curso", "devuelta")) {
                Column(Modifier.background(MaterialTheme.colorScheme.surface)) {
                    HorizontalDivider()
                    Row(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 16.dp, vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        when (a.estado) {
                            "propuesta" -> {
                                OutlinedButton(onClick = { rechazar = true }, Modifier.weight(1f)) { FitText("Rechazar", maxLines = 1) }
                                Button(onClick = { accion("aceptar") }, Modifier.weight(1f)) { FitText("Aceptar", maxLines = 1) }
                            }
                            "aceptada" -> {
                                OutlinedButton(onClick = { rechazar = true }, Modifier.weight(1f)) { FitText("Rechazar", maxLines = 1) }
                                Button(onClick = { accion("llegada", buildJsonObject { put("momento", g.repo.ahoraIso()) }) }, Modifier.weight(1f),
                                    enabled = a.espera.isBlank(), colors = ButtonDefaults.buttonColors(containerColor = Tono.ok)) {
                                    FitText(a.espera.ifBlank { if (a.modalidad == "presencial") "He llegado" else "Empezar" }) }
                            }
                            else -> Button(onClick = { nav.navigate(Rutas.parte(numero)) }, Modifier.weight(1f)) { FitText("Hacer el parte", maxLines = 1) }
                        }
                    }
                }
            }
        },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize().verticalScroll(rememberScrollState())) {
            EstadoDeCarga(c)
            c.datos?.let { a -> Detalle(a, onLlamar = { runCatching { ctx.startActivity(Intent(Intent.ACTION_DIAL, Uri.parse("tel:${a.telefono}"))) } },
                onRuta = { runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(a.direccion)))) } })
                SeccionMaterial(a.pedidos) { n -> nav.navigate(Rutas.pedido(n)) }
                SeccionEquipos(a, onAbrir = { id -> nav.navigate(Rutas.equipo(id, numero)) },
                    onQuitar = { e -> accion("equipos", buildJsonObject { put("equipo", e.id); put("quitar", true) }) }, onAnadir = { anadir = true })
                Spacer(Modifier.padding(bottom = 16.dp))
                if (anadir) SheetAnadirEquipo(a.equipos_cliente, onElegir = { e, serie, papel ->
                    anadir = false
                    accion("equipos", buildJsonObject { if (e != null) put("equipo", e.id) else put("serie", serie.orEmpty()); put("papel", papel) })
                }) { anadir = false }
            }
        }
    }
    if (rechazar) MotivoRechazo(onDismiss = { rechazar = false }) { motivo -> rechazar = false; accion("rechazar", buildJsonObject { put("motivo", motivo) }) }
}

@Composable
private fun Detalle(a: AsistenciaT, onLlamar: () -> Unit, onRuta: () -> Unit) {
    val d = local(a.fecha)
    Column(Modifier.padding(16.dp)) {
        Text(a.asunto, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.titleLarge)
        Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Etiqueta(a.estado_texto.ifBlank { a.estado }, colorEstado(a.estado))
        }
        if (d != null) FitText("${fecha(d)} · ${hora(d)} · ${duracion(a.duracion_prevista)}", Modifier.padding(top = 6.dp), style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    if (a.espera.isNotBlank() && a.estado in listOf("propuesta", "aceptada", "devuelta")) AvisoEspera(a.espera)
    if (a.estado == "devuelta" && a.motivo_devolucion.isNotBlank()) Aviso("Devuelta: ${a.motivo_devolucion}")
    if (a.estado == "rechazada" && a.motivo_rechazo.isNotBlank()) Aviso("Rechazada: ${a.motivo_rechazo}")
    GroupHeader("Dónde y con quién")
    Linea("Cliente", a.cliente ?: "—")
    if (a.modalidad == "presencial") Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) { Linea("Dirección", a.direccion.ifBlank { "—" }) }
        if (a.direccion.isNotBlank()) IconButton(onClick = onRuta) { Icon(Icons.Outlined.Directions, "Cómo llegar", tint = MaterialTheme.colorScheme.primary) }
    } else Linea("Modalidad", "Remota")
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) { Linea("Contacto", listOf(a.persona, a.telefono).filter { it.isNotBlank() }.joinToString(" · ").ifBlank { "—" }) }
        if (a.telefono.isNotBlank()) IconButton(onClick = onLlamar) { Icon(Icons.Outlined.Call, "Llamar", tint = MaterialTheme.colorScheme.primary) }
    }
    if (a.subcontrata != null) Linea("Subcontrata", a.subcontrata)
    GroupHeader("El trabajo")
    if (a.instrucciones.isNotBlank()) Linea("Instrucciones", a.instrucciones)
    if (a.problema.isNotBlank()) Linea("Problema", a.problema)
    if (a.llegada != null) Linea("Inicio", "${fecha(local(a.llegada))} ${hora(local(a.llegada))}")
    if (a.estado in listOf("terminada", "validada")) {
        Linea("Trabajo hecho", a.trabajo)
        Linea("Duración", duracion(a.minutos))
        Linea("Conforme", a.firmante)
        if (a.equipos_parte.isNotBlank()) Linea("Equipos", a.equipos_parte)
    }
}

@Composable
private fun Linea(etiqueta: String, valor: String) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 9.dp)) {
        FitText(etiqueta, Modifier.width(128.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(valor, Modifier.weight(1f).testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun Aviso(texto: String) {
    Text(texto, Modifier.fillMaxWidth().padding(horizontal = 12.dp).background(MaterialTheme.colorScheme.errorContainer, MaterialTheme.shapes.small).padding(12.dp)
        .testTag(PREVIEW_TAG), color = MaterialTheme.colorScheme.onErrorContainer, style = MaterialTheme.typography.bodyMedium)
}

@Composable
private fun MotivoRechazo(onDismiss: () -> Unit, onRechazar: (String) -> Unit) {
    var motivo by remember { mutableStateOf("") }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().imePadding().navigationBarsPadding().padding(horizontal = 16.dp)) {
            Text("Rechazar la asistencia", style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(motivo, { motivo = it.take(500) }, Modifier.fillMaxWidth().padding(vertical = 10.dp), label = { Text("Motivo") })
            Button(onClick = { onRechazar(motivo.trim()) }, Modifier.fillMaxWidth().padding(bottom = 16.dp), enabled = motivo.isNotBlank(),
                colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error)) { FitText("Rechazar") }
        }
    }
}
