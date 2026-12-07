package es.masoft.masupport.ui.it

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.outlined.Inventory2
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import es.masoft.masupport.core.Escaner
import es.masoft.masupport.data.AsistenciaT
import es.masoft.masupport.data.EquipoT
import es.masoft.masupport.data.PedidoBreve
import es.masoft.masupport.ui.Etiqueta
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.common.AddRow
import es.masoft.masupport.ui.common.Chevron
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.GroupHeader
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.common.RowDivider

/** Colores de los estados de pedidos y equipos (los de la web). */
fun colorPedido(e: String): Color = when (e) {
    "solicitado" -> Tono.media
    "presupuestado" -> Tono.aviso
    "aceptado", "pedido" -> Color(0xFF1D4ED8)
    "parcial" -> Tono.alta
    "recibido" -> Tono.ok
    "rechazado" -> Tono.urgente
    else -> Tono.gris
}

fun colorEquipo(e: String): Color = when (e) {
    "por_preparar" -> Tono.media
    "preparando" -> Tono.alta
    "en_uso" -> Tono.ok
    "reparacion" -> Tono.aviso
    else -> Tono.gris
}

fun colorPapel(p: String): Color = when (p) { "instalado" -> Tono.ok; "retirado" -> Tono.gris; else -> Color(0xFF1D4ED8) }

val PAPELES = listOf("afectado" to "Revisado", "instalado" to "Entregado", "retirado" to "Retirado")

/** Aviso de material pendiente: la asistencia no se puede empezar. */
@Composable
fun AvisoEspera(texto: String) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp).background(Tono.aviso.copy(alpha = 0.14f), MaterialTheme.shapes.small)
        .padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Outlined.Inventory2, null, tint = Tono.aviso)
        Spacer(Modifier.width(10.dp))
        FitText("$texto: no se puede empezar hasta que llegue", Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
    }
}

/** Pedidos de la asistencia. Los que se pueden recibir abren la recepción. */
@Composable
fun SeccionMaterial(pedidos: List<PedidoBreve>, onAbrir: (Int) -> Unit) {
    if (pedidos.isEmpty()) return
    GroupHeader("Material", count = pedidos.size.toString())
    pedidos.forEach { p ->
        Row(Modifier.fillMaxWidth().then(if (p.recibir) Modifier.clickable { onAbrir(p.numero) } else Modifier).padding(horizontal = 16.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically) {
            FitText("Pedido ${p.numero}", Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge, maxLines = 1)
            Etiqueta(p.estado_texto.ifBlank { p.estado }, colorPedido(p.estado))
            if (p.recibir) Chevron()
        }
        RowDivider(start = 16.dp)
    }
}

/** Equipos de la asistencia (revisados, entregados, retirados) y botón para añadir. */
@Composable
fun SeccionEquipos(a: AsistenciaT, onAbrir: (String) -> Unit, onQuitar: (EquipoT) -> Unit, onAnadir: () -> Unit) {
    if (a.equipos.isEmpty() && !a.cambia_equipos) return
    GroupHeader("Equipos", count = a.equipos.size.takeIf { it > 0 }?.toString())
    a.equipos.forEach { e ->
        Row(Modifier.fillMaxWidth().clickable { onAbrir(e.id) }.padding(start = 16.dp, end = 4.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(e.nombre, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyLarge, maxLines = 2)
                Row(Modifier.padding(top = 4.dp)) { Etiqueta(e.papel_texto.ifBlank { e.papel }, colorPapel(e.papel)) }
            }
            if (a.cambia_equipos) IconButton(onClick = { onQuitar(e) }) { Icon(Icons.Default.Close, "Quitar ${e.nombre}", tint = MaterialTheme.colorScheme.outline) }
            else Chevron()
        }
        RowDivider(start = 16.dp)
    }
    if (a.cambia_equipos) Column(Modifier.padding(horizontal = 16.dp)) {
        AddRow("Añadir un equipo", onAnadir)
        Text("Al firmar el parte, los entregados pasan a «En uso» y los retirados a «Retirado».", style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/**
 * Añadir un equipo a la asistencia: leer la etiqueta con la cámara, escribir el número de serie o elegirlo de la lista
 * del cliente (agrupada por tipo, plegable). Después, qué se hace con él.
 */
@Composable
fun SheetAnadirEquipo(lista: List<EquipoT>, onElegir: (equipo: EquipoT?, serie: String?, papel: String) -> Unit, onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    var serie by remember { mutableStateOf("") }
    var elegido by remember { mutableStateOf<Pair<EquipoT?, String?>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    val abiertos = remember { mutableStateMapOf<String, Boolean>() }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        val sel = elegido
        if (sel == null) {
            LazyColumn(Modifier.fillMaxWidth().navigationBarsPadding().imePadding()) {
                item {
                    Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        FitText("Añadir un equipo", style = MaterialTheme.typography.titleMedium)
                        Button(onClick = {
                            error = null
                            Escaner.numeroDeSerie(ctx, { s -> elegido = (lista.firstOrNull { it.numero_serie.equals(s, true) } to s) }, { error = it })
                        }, Modifier.fillMaxWidth()) { Icon(Icons.Outlined.QrCodeScanner, null); Spacer(Modifier.width(8.dp)); FitText("Leer la etiqueta", maxLines = 1) }
                        error?.let { FitText(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                        OutlinedTextField(serie, { serie = it.take(80) }, Modifier.fillMaxWidth(), label = { Text("Número de serie") }, singleLine = true)
                        OutlinedButton(onClick = { elegido = (lista.firstOrNull { it.numero_serie.equals(serie.trim(), true) } to serie.trim()) },
                            Modifier.fillMaxWidth(), enabled = serie.isNotBlank()) { FitText("Buscar este número", maxLines = 1) }
                    }
                }
                if (lista.isNotEmpty()) {
                    item { Spacer(Modifier.padding(top = 8.dp)) }
                    lista.groupBy { it.tipo_texto.ifBlank { "Otros" } }.toSortedMap().forEach { (tipo, del) ->
                        item(key = "t_$tipo") {
                            val abierto = abiertos[tipo] ?: false
                            GroupHeader(tipo, count = del.size.toString(), expanded = abierto, onClick = { abiertos[tipo] = !abierto })
                        }
                        if (abiertos[tipo] == true) items(del, key = { it.id }) { e ->
                            Column(Modifier.fillMaxWidth().clickable { elegido = e to null }.padding(horizontal = 16.dp, vertical = 10.dp)) {
                                Text(e.nombre, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyLarge)
                                if (e.etiqueta.isNotBlank()) Text(e.etiqueta, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            RowDivider(start = 16.dp)
                        }
                    }
                }
                item { Spacer(Modifier.padding(bottom = 16.dp)) }
            }
        } else {
            Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 16.dp)) {
                val (eq, s) = sel
                FitText(eq?.nombre ?: "Nº de serie $s", Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.titleMedium)
                if (eq == null) FitText("Si no está en el inventario del cliente, el servidor lo avisará.", Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                FitText("¿Qué haces con él?", Modifier.padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 4.dp), style = MaterialTheme.typography.labelLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                PAPELES.forEach { (clave, texto) ->
                    Row(Modifier.fillMaxWidth().clickable { onElegir(eq, if (eq == null) s else null, clave) }.padding(horizontal = 16.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Etiqueta(texto, colorPapel(clave))
                        Spacer(Modifier.width(12.dp))
                        FitText(when (clave) { "instalado" -> "Lo dejo al cliente"; "retirado" -> "Me lo llevo o se da de baja"; else -> "Lo reviso o reparo" },
                            Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                    }
                    RowDivider(start = 16.dp)
                }
            }
        }
    }
}
