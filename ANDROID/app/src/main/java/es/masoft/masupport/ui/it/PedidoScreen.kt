package es.masoft.masupport.ui.it

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.core.Escaner
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.data.LineaT
import es.masoft.masupport.trabajos.Sincronizar
import es.masoft.masupport.ui.Etiqueta
import es.masoft.masupport.ui.SE_ENVIARA
import es.masoft.masupport.ui.accion
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.GroupHeader
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.common.RowDivider
import es.masoft.masupport.ui.common.SaveBar
import es.masoft.masupport.ui.common.rememberCarga
import kotlinx.serialization.json.add
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

/**
 * Recepción del material de un pedido: por cada equipo se lee la etiqueta con la cámara (o se escribe el número de
 * serie) y entra en el inventario del cliente; el resto de material se cuenta por unidades. Sin precios.
 */
@Composable
fun PedidoScreen(g: Graph, nav: NavHostController, numero: Int) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val aviso = remember { SnackbarHostState() }
    val c = rememberCarga("pedido$numero") { g.repo.pedido(numero) }
    val series = remember { mutableStateMapOf<String, androidx.compose.runtime.snapshots.SnapshotStateList<String>>() }
    val unidades = remember { mutableStateMapOf<String, Int>() }
    val escritos = remember { mutableStateMapOf<String, String>() }
    val p = c.datos
    val pendientes = p?.lineas?.filter { it.recibidas < it.cantidad }.orEmpty()
    fun lista(l: LineaT) = series.getOrPut(l.id) { mutableStateListOf() }
    fun cuantas(l: LineaT) = if (l.equipo) maxOf(lista(l).size, unidades[l.id] ?: 0) else unidades[l.id] ?: 0
    val hay = pendientes.any { cuantas(it) > 0 }

    Scaffold(
        topBar = { BarraMarca("Pedido $numero", p?.cliente, onRecargar = { c.recargar() },
            navegacion = { IconButton(onClick = { nav.popBackStack() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Volver") } }) },
        snackbarHost = { SnackbarHost(aviso) },
        bottomBar = {
            if (p != null && p.recibir && pendientes.isNotEmpty()) SaveBar("Registrar la recepción", enabled = hay) {
                val cuerpo = buildJsonObject {
                    putJsonArray("lineas") {
                        pendientes.filter { cuantas(it) > 0 }.forEach { l ->
                            addJsonObject { put("id", l.id); put("unidades", unidades[l.id] ?: 0); putJsonArray("series") { lista(l).forEach { add(it) } } }
                        }
                    }
                }
                scope.accion(aviso) {
                    val r = g.repo.accion("/pedidos/$numero/recibir", cuerpo, "Recepción del pedido $numero")
                    series.clear(); unidades.clear(); c.recargar()
                    if (r == Hecho.Pendiente) { Sincronizar.enviarYa(g.ctx); SE_ENVIARA } else "Recepción registrada"
                }
            }
        },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize().imePadding().verticalScroll(rememberScrollState())) {
            EstadoDeCarga(c)
            if (p != null) {
                Column(Modifier.padding(16.dp)) {
                    Row { Etiqueta(p.estado_texto.ifBlank { p.estado }, colorPedido(p.estado)) }
                    if (p.proveedor.isNotBlank()) Text(p.proveedor, Modifier.padding(top = 8.dp).testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (!p.recibir || pendientes.isEmpty()) FitText(if (pendientes.isEmpty()) "Todo el material está recibido." else "Este pedido aún no se puede recibir.",
                    Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodyMedium)
                p.lineas.forEach { l ->
                    GroupHeader(l.descripcion, count = "${l.recibidas + (if (l.recibidas < l.cantidad) cuantas(l) else 0)} de ${l.cantidad}")
                    if (p.recibir && l.recibidas < l.cantidad) {
                        val faltan = l.cantidad - l.recibidas
                        if (l.equipo) {
                            lista(l).forEachIndexed { i, s ->
                                Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                                    Text(s, Modifier.weight(1f).testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyLarge)
                                    IconButton(onClick = { lista(l).removeAt(i) }) { Icon(Icons.Default.Close, "Quitar $s", tint = MaterialTheme.colorScheme.outline) }
                                }
                                RowDivider(start = 16.dp)
                            }
                            if (lista(l).size < faltan) Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                                OutlinedButton(onClick = {
                                    Escaner.numeroDeSerie(ctx, { s -> if (s !in lista(l)) lista(l).add(s) }, { m -> scope.accion(aviso) { m } })
                                }, Modifier.fillMaxWidth()) { Icon(Icons.Outlined.QrCodeScanner, null); Spacer(Modifier.width(8.dp)); FitText("Leer la etiqueta", maxLines = 1) }
                                Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                                    OutlinedTextField(escritos[l.id].orEmpty(), { escritos[l.id] = it.take(80) }, Modifier.weight(1f), label = { Text("Número de serie") },
                                        singleLine = true)
                                    IconButton(onClick = {
                                        val s = escritos[l.id].orEmpty().trim()
                                        if (s.isNotEmpty() && s !in lista(l)) lista(l).add(s)
                                        escritos[l.id] = ""
                                    }, enabled = escritos[l.id].orEmpty().isNotBlank()) { Icon(Icons.Default.Add, "Añadir el número") }
                                }
                                FitText("Cada número entra en el inventario del cliente como «Por preparar».", Modifier.padding(top = 4.dp),
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        } else {
                            Contador(unidades[l.id] ?: 0, faltan) { unidades[l.id] = it }
                        }
                    }
                }
                Spacer(Modifier.padding(bottom = 24.dp))
            }
        }
    }
}

@Composable
private fun Contador(valor: Int, maximo: Int, onCambio: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        FitText("Llegan ahora", Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
        IconButton(onClick = { onCambio((valor - 1).coerceAtLeast(0)) }, enabled = valor > 0) { Icon(Icons.Default.Remove, "Una menos") }
        FitText("$valor", style = MaterialTheme.typography.titleMedium, maxLines = 1)
        IconButton(onClick = { onCambio((valor + 1).coerceAtMost(maximo)) }, enabled = valor < maximo) { Icon(Icons.Default.Add, "Una más") }
    }
}
