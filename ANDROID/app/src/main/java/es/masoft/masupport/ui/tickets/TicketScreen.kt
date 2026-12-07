package es.masoft.masupport.ui.tickets

import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material3.RadioButton
import androidx.compose.foundation.clickable
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.Send
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.outlined.Call
import androidx.compose.material.icons.outlined.Email
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.Star
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.data.Estados
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.data.MensajeT
import es.masoft.masupport.trabajos.Sincronizar
import es.masoft.masupport.ui.Etiqueta
import es.masoft.masupport.ui.SE_ENVIARA
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.accion
import es.masoft.masupport.ui.colorEstado
import es.masoft.masupport.ui.colorPrioridad
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.DetailSheet
import es.masoft.masupport.ui.common.EstadoDeCarga
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.FormSwitch
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.duracion
import es.masoft.masupport.ui.fecha
import es.masoft.masupport.ui.hora
import es.masoft.masupport.ui.local
import es.masoft.masupport.ui.common.rememberCarga
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

@Composable
fun TicketScreen(g: Graph, nav: NavHostController, numero: Int) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val aviso = remember { SnackbarHostState() }
    val c = rememberCarga("ticket$numero") { g.repo.ticket(numero) }
    val yo = rememberCarga("yo_t$numero") { g.repo.yo() }
    var responder by remember { mutableStateOf(false) }
    var estado by remember { mutableStateOf(false) }
    var motivoPara by remember { mutableStateOf<String?>(null) }
    var resolver by remember { mutableStateOf(false) }
    var tiempo by remember { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var escalar by remember { mutableStateOf(false) }
    var destacar by remember { mutableStateOf(false) }
    val crono = yo.datos?.let { es.masoft.masupport.ui.hoy.cronosDe(it) }?.firstOrNull { it.ticket == numero }

    fun hecho(r: Hecho): String? = if (r == Hecho.Pendiente) { Sincronizar.enviarYa(g.ctx); SE_ENVIARA } else null

    Scaffold(
        topBar = {
            BarraMarca(c.datos?.codigo?.ifBlank { null } ?: "#$numero", c.datos?.empresa, onRecargar = { c.recargar(); yo.recargar() },
                navegacion = { IconButton(onClick = { nav.popBackStack() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Volver") } },
                acciones = {
                    IconButton(onClick = { menu = true }) { Icon(Icons.Outlined.MoreVert, "Más") }
                    DropdownMenu(menu, { menu = false }) {
                        DropdownMenuItem(text = { Text("Cambiar el estado") }, onClick = { menu = false; estado = true })
                        DropdownMenuItem(text = { Text("Añadir tiempo a mano") }, onClick = { menu = false; tiempo = true })
                        val d = c.datos
                        DropdownMenuItem(text = { Text(if (d?.destacado != null) "Editar destacado" else "Destacar") }, onClick = { menu = false; destacar = true })
                        if (d?.destacado != null) DropdownMenuItem(text = { Text("Quitar de destacados") }, onClick = {
                            menu = false
                            scope.accion(aviso) { hecho(g.repo.accion("/tickets/$numero/marca/destacado", buildJsonObject { put("quitar", true) }, "Quitar destacado #$numero")).also { c.recargar() } ?: "Quitado de destacados" }
                        })
                        if (d?.puede_seguir == true) DropdownMenuItem(text = { Text(if (d.seguido) "Dejar de seguir" else "Seguir el ticket") }, onClick = {
                            menu = false
                            val quitar = d.seguido
                            scope.accion(aviso) {
                                hecho(g.repo.accion("/tickets/$numero/marca/seguimiento", buildJsonObject { if (quitar) put("quitar", true) }, "Seguimiento #$numero"))
                                    .also { c.recargar() } ?: if (quitar) "Ya no lo sigues" else "En seguimiento"
                            }
                        })
                        if (d != null && d.escalado == null) DropdownMenuItem(text = { Text("Escalar a coordinación") }, onClick = { menu = false; escalar = true })
                    }
                })
        },
        snackbarHost = { SnackbarHost(aviso) },
        bottomBar = {
            Column(Modifier.background(MaterialTheme.colorScheme.surface)) {
                HorizontalDivider()
                Row(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 16.dp, vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    fun crono(ruta: String, que: String, tambienTicket: Boolean = false) = scope.accion(aviso) {
                        hecho(g.repo.accion(ruta, buildJsonObject { put("ticket", numero); put("momento", g.repo.ahoraIso()); if (ruta.endsWith("iniciar")) put("varios", true) },
                            "$que #$numero")).also { yo.recargar(); if (tambienTicket) c.recargar() }
                    }
                    if (crono != null) {
                        if (crono.enMarcha) FilledTonalIconButton(onClick = { crono("/cronometro/pausar", "Pausar cronómetro") }) { Icon(Icons.Filled.Pause, "Pausar") }
                        else FilledTonalIconButton(onClick = { crono("/cronometro/reanudar", "Reanudar cronómetro") }) { Icon(Icons.Filled.PlayArrow, "Reanudar") }
                        FilledIconButton(onClick = { crono("/cronometro/parar", "Parar cronómetro", tambienTicket = true) },
                            colors = IconButtonDefaults.filledIconButtonColors(containerColor = Tono.ok)) { Icon(Icons.Filled.Stop, "Parar y guardar") }
                    } else OutlinedButton(onClick = {
                        scope.accion(aviso) {
                            val r = hecho(g.repo.accion("/cronometro/iniciar", buildJsonObject { put("ticket", numero); put("momento", g.repo.ahoraIso()); put("varios", true) },
                                "Empezar cronómetro #$numero"))
                            yo.recargar()
                            // Solo avisa: no fichar no impide trabajar.
                            val f = yo.datos?.fichaje
                            r ?: if (f != null && f.aplica && f.estado == "fuera") "Usuario sin fichar: ficha la entrada en «Hoy»"
                                 else if (f != null && f.aplica && f.estado == "en_pausa") "Tienes el fichaje en pausa: reanúdalo en «Hoy»" else null
                        }
                    }, Modifier.weight(1f)) { FitText("Cronómetro", maxLines = 1) }
                    Button(onClick = { responder = true }, Modifier.weight(1f)) { FitText("Responder", maxLines = 1) }
                }
            }
        },
    ) { pad ->
        LazyColumn(Modifier.padding(pad).fillMaxSize()) {
            item { EstadoDeCarga(c) }
            c.datos?.let { t ->
                item {
                    Column(Modifier.padding(16.dp)) {
                        Text(t.asunto, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.titleLarge)
                        Etiquetas {
                            Etiqueta(Estados.NOMBRES[t.estado] ?: t.estado, colorEstado(t.estado))
                            Etiqueta(Estados.PRIORIDAD[t.prioridad] ?: t.prioridad, colorPrioridad(t.prioridad))
                            t.categoria?.let { Etiqueta(it, Tono.gris) }
                            when (t.atencion) {
                                "reabierto" -> Etiqueta("Reabierto por el cliente", Tono.peligro)
                                "respuesta" -> Etiqueta("El cliente ha respondido", Tono.media)
                            }
                        }
                        t.escalado?.let { e ->
                            Column(Modifier.fillMaxWidth().padding(top = 10.dp).background(Tono.peligro.copy(alpha = 0.10f), MaterialTheme.shapes.small).padding(10.dp)) {
                                Text("Escalado: ${e.tipo_texto}", Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.labelLarge, color = Tono.peligro)
                                Text(e.motivo, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall)
                                if (e.por.isNotBlank()) Text("${e.por} · ${fecha(local(e.fecha))} ${hora(local(e.fecha))}", style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                        t.destacado?.let { dd ->
                            Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                                Icon(Icons.Outlined.Star, "Destacado", Modifier.padding(end = 4.dp), tint = Tono.aviso)
                                Text(dd.nota.ifBlank { "Destacado" }, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                        t.motivo_espera?.takeIf { t.estado in Estados.ESPERAS }?.let {
                            Text("Espera: $it", Modifier.padding(top = 6.dp).testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        FitText("Mi tiempo: ${duracion(t.mi_tiempo)}", Modifier.padding(top = 6.dp), style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                        t.contacto?.let { ct ->
                            Row(Modifier.fillMaxWidth().padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(ct.nombre, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.Medium)
                                    if (ct.email.isNotBlank()) Text(ct.email, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                if (ct.telefono.isNotBlank()) IconButton(onClick = { runCatching { ctx.startActivity(Intent(Intent.ACTION_DIAL, Uri.parse("tel:${ct.telefono}"))) } }) {
                                    Icon(Icons.Outlined.Call, "Llamar", tint = MaterialTheme.colorScheme.primary) }
                                if (ct.email.isNotBlank()) IconButton(onClick = { runCatching { ctx.startActivity(Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:${ct.email}"))) } }) {
                                    Icon(Icons.Outlined.Email, "Correo", tint = MaterialTheme.colorScheme.primary) }
                            }
                        }
                    }
                    HorizontalDivider()
                }
                items(t.mensajes) { m -> Mensaje(m) }
                item { Spacer(Modifier.height(24.dp)) }
            }
        }
    }

    if (responder) Responder(sinCliente = c.datos?.contacto == null, onDismiss = { responder = false }) { texto, interno, despues ->
        responder = false
        scope.accion(aviso) {
            hecho(g.repo.accion("/tickets/$numero/mensajes", buildJsonObject {
                put("texto", texto); put("interno", interno); if (despues != null) put("estado_despues", despues)
            }, "Respuesta en #$numero")).also { c.recargar() } ?: "Enviado"
        }
    }
    if (estado) DetailSheet("Estado del ticket", Estados.NOMBRES.keys.toList(), { Estados.NOMBRES[it].orEmpty() }, {
        when (it) {
            "pendiente", "tercero" -> "Pide el motivo (lo ve el cliente); el plazo se para"
            "aparcado" -> "No cuenta para plazos ni estadísticas"
            "resuelto" -> "Encuesta, resumen al cliente o sin notificar"
            else -> null
        }
    }, c.datos?.estado, onPick = { e ->
        estado = false
        when (e) {
            in Estados.ESPERAS -> motivoPara = e
            "resuelto" -> resolver = true
            else -> scope.accion(aviso) { hecho(g.repo.accion("/tickets/$numero/estado", buildJsonObject { put("estado", e) }, "Estado de #$numero")).also { c.recargar() } }
        }
    }, onDismiss = { estado = false })
    motivoPara?.let { e ->
        Motivo(Estados.NOMBRES[e].orEmpty(), c.datos?.motivo_espera.orEmpty(), onDismiss = { motivoPara = null }) { motivo ->
            motivoPara = null
            scope.accion(aviso) {
                hecho(g.repo.accion("/tickets/$numero/estado", buildJsonObject { put("estado", e); put("motivo", motivo) }, "Estado de #$numero")).also { c.recargar() }
            }
        }
    }
    if (resolver) Resolver(onDismiss = { resolver = false }) { modo, texto ->
        resolver = false
        scope.accion(aviso) {
            hecho(g.repo.accion("/tickets/$numero/estado", buildJsonObject {
                put("estado", "resuelto"); put("cierre_modo", modo); if (modo == "resumen") put("cierre_texto", texto)
            }, "Resolver #$numero")).also { c.recargar() } ?: when (modo) { "resumen" -> "Resuelto: resumen enviado"; "sin_aviso" -> "Resuelto sin avisar al cliente"; else -> "Resuelto" }
        }
    }
    if (escalar) Escalar(onDismiss = { escalar = false }) { tipo, motivo ->
        escalar = false
        scope.accion(aviso) {
            hecho(g.repo.accion("/tickets/$numero/escalar", buildJsonObject { put("tipo", tipo); put("motivo", motivo) }, "Escalar #$numero"))
                .also { c.recargar() } ?: "Escalado: se ha avisado a coordinación"
        }
    }
    if (destacar) Destacar(c.datos?.destacado?.nota.orEmpty(), onDismiss = { destacar = false }) { nota ->
        destacar = false
        scope.accion(aviso) {
            hecho(g.repo.accion("/tickets/$numero/marca/destacado", buildJsonObject { put("nota", nota) }, "Destacar #$numero")).also { c.recargar() } ?: "Destacado"
        }
    }
    if (tiempo) TiempoManual(onDismiss = { tiempo = false }) { minutos, nota ->
        tiempo = false
        scope.accion(aviso) {
            hecho(g.repo.accion("/tickets/$numero/tiempo", buildJsonObject { put("minutos", minutos); put("nota", nota); put("inicio", g.repo.ahoraIso()) }, "Tiempo en #$numero"))
                .also { c.recargar() } ?: "Tiempo añadido"
        }
    }
}

@Composable
private fun Mensaje(m: MensajeT) {
    val d = local(m.fecha)
    if (m.tipo == "sistema") {
        FitText("${m.texto} · ${fecha(d)} ${hora(d)}", Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.outline, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
        return
    }
    // Directivo del cliente: violeta, distinto del azul del cliente y del amarillo de las notas internas. Las notas de
    // coordinación o administración en un ticket de otra persona, en rojo (como en la web).
    val fondo = when { m.tipo == "it" -> Tono.directivo.copy(alpha = 0.12f); m.de_coordinacion -> Tono.peligro.copy(alpha = 0.10f)
        m.tipo == "interno" -> Tono.aviso.copy(alpha = 0.12f)
        m.directivo -> Tono.directivo.copy(alpha = 0.12f)
        m.de_cliente -> Tono.media.copy(alpha = 0.08f); else -> Tono.ok.copy(alpha = 0.08f) }
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 5.dp).background(fondo, MaterialTheme.shapes.small).padding(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (m.tipo == "interno") { Icon(Icons.Outlined.Lock, "Nota interna", Modifier.padding(end = 4.dp), tint = if (m.de_coordinacion) Tono.peligro else Tono.aviso) }
            if (m.directivo) { Icon(Icons.Outlined.Star, "Directivo", Modifier.padding(end = 4.dp), tint = Tono.directivo) }
            Text(m.autor, Modifier.weight(1f).testTag(PREVIEW_TAG), style = MaterialTheme.typography.labelLarge, maxLines = 1)
            if (m.directivo) Text("Directivo", Modifier.padding(end = 8.dp), style = MaterialTheme.typography.labelSmall, color = Tono.directivo)
            if (m.de_coordinacion) Text("Coordinación", Modifier.padding(end = 8.dp), style = MaterialTheme.typography.labelSmall, color = Tono.peligro)
            if (m.tipo == "it") Text("IT del cliente", Modifier.padding(end = 8.dp), style = MaterialTheme.typography.labelSmall, color = Tono.directivo)
            Text("${fecha(d)} ${hora(d)}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Text(m.texto, Modifier.padding(top = 4.dp).testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyMedium,
            color = if (m.de_coordinacion) Tono.peligro else MaterialTheme.colorScheme.onSurface)
    }
}

@Composable
private fun Responder(sinCliente: Boolean, onDismiss: () -> Unit, onEnviar: (String, Boolean, String?) -> Unit) {
    var texto by remember { mutableStateOf("") }
    var interno by remember { mutableStateOf(sinCliente) }
    var resolver by remember { mutableStateOf(false) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().imePadding().navigationBarsPadding()) {
            Text(if (interno) "Nota interna" else "Responder al cliente", Modifier.padding(horizontal = 20.dp, vertical = 8.dp), style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(texto, { texto = it }, Modifier.fillMaxWidth().padding(horizontal = 16.dp).height(160.dp), placeholder = { Text("Escribe…") })
            if (!sinCliente) FormSwitch("Interna", interno, { interno = it }, "Solo la ve el equipo")
            if (!interno) FormSwitch("Resolver", resolver, { resolver = it }, "Marcar resuelto al enviar (con la encuesta de valoración)")
            Button(onClick = { onEnviar(texto.trim(), interno, if (resolver && !interno) "resuelto" else null) }, Modifier.fillMaxWidth().padding(16.dp),
                enabled = texto.isNotBlank()) { FitText("Enviar") }
        }
    }
}

/** Etiquetas en fila que pasan a la línea siguiente si no caben (letra grande, pantallas estrechas). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Etiquetas(contenido: @Composable () -> Unit) {
    FlowRow(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) { contenido() }
}

@Composable
private fun Motivo(estado: String, actual: String, onDismiss: () -> Unit, onGuardar: (String) -> Unit) {
    var motivo by remember { mutableStateOf(actual) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().imePadding().navigationBarsPadding().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(estado, style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(motivo, { motivo = it.take(300) }, Modifier.fillMaxWidth(), label = { Text("Motivo de la espera") },
                placeholder = { Text("p. ej. Respuesta del proveedor") }, supportingText = { Text("Lo ve el cliente en su portal") })
            Button(onClick = { onGuardar(motivo.trim()) }, Modifier.fillMaxWidth().padding(bottom = 16.dp), enabled = motivo.isNotBlank()) { FitText("Guardar") }
        }
    }
}

/** Resolver: la encuesta de valoración (o el aviso, si está desactivada), un resumen del trabajo o sin notificar, como en la web. */
@Composable
private fun Resolver(onDismiss: () -> Unit, onResolver: (String, String) -> Unit) {
    var modo by remember { mutableStateOf("encuesta") }
    var texto by remember { mutableStateOf("") }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().imePadding().navigationBarsPadding().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Resolver el ticket", style = MaterialTheme.typography.titleMedium)
            for ((clave, titulo, detalle) in listOf(
                Triple("encuesta", "Enviar la encuesta de valoración", "Aviso de resuelto con el enlace para valorar"),
                Triple("resumen", "Enviar un resumen del trabajo", "Tu texto y el tiempo dedicado"),
                Triple("sin_aviso", "Resolver sin notificar", "No se envía nada al cliente"))) {
                Row(Modifier.fillMaxWidth().clickable { modo = clave }.padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(selected = modo == clave, onClick = { modo = clave })
                    Column(Modifier.weight(1f)) {
                        FitText(titulo, style = MaterialTheme.typography.bodyLarge)
                        FitText(detalle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
            if (modo == "resumen") OutlinedTextField(texto, { texto = it.take(6000) }, Modifier.fillMaxWidth().height(150.dp),
                placeholder = { Text("Qué pasaba y qué se ha hecho") })
            Button(onClick = { onResolver(modo, texto.trim()) }, Modifier.fillMaxWidth().padding(bottom = 16.dp),
                enabled = modo != "resumen" || texto.isNotBlank()) { FitText("Marcar resuelto") }
        }
    }
}

/** Escalar a coordinación: los mismos tipos que la web; motivo obligatorio. */
@Composable
private fun Escalar(onDismiss: () -> Unit, onEnviar: (String, String) -> Unit) {
    var tipo by remember { mutableStateOf("apoyo") }
    var motivo by remember { mutableStateOf("") }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().imePadding().navigationBarsPadding().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("Escalar a coordinación", style = MaterialTheme.typography.titleMedium)
            for ((clave, texto) in listOf("apoyo" to "Necesito apoyo técnico", "administracion" to "Ticket para administración",
                "externo" to "Ticket para soporte externo", "conflicto" to "Situación de conflicto", "otros" to "Otros")) {
                Row(Modifier.fillMaxWidth().clickable { tipo = clave }, verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(selected = tipo == clave, onClick = { tipo = clave })
                    FitText(texto, style = MaterialTheme.typography.bodyLarge)
                }
            }
            OutlinedTextField(motivo, { motivo = it.take(2000) }, Modifier.fillMaxWidth().height(120.dp), label = { Text("Motivo") },
                placeholder = { Text(if (tipo == "otros") "De qué se trata" else "Qué pasa y qué necesitas") })
            Button(onClick = { onEnviar(tipo, motivo.trim()) }, Modifier.fillMaxWidth().padding(bottom = 16.dp), enabled = motivo.isNotBlank()) { FitText("Escalar") }
        }
    }
}

/** Destacar con mis observaciones (solo las veo yo). */
@Composable
private fun Destacar(actual: String, onDismiss: () -> Unit, onGuardar: (String) -> Unit) {
    var nota by remember { mutableStateOf(actual) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().imePadding().navigationBarsPadding().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Destacar", style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(nota, { nota = it.take(4000) }, Modifier.fillMaxWidth().height(120.dp), label = { Text("Observaciones (opcional)") },
                supportingText = { Text("Solo las ves tú") })
            Button(onClick = { onGuardar(nota.trim()) }, Modifier.fillMaxWidth().padding(bottom = 16.dp)) { FitText("Guardar") }
        }
    }
}

@Composable
private fun TiempoManual(onDismiss: () -> Unit, onGuardar: (Int, String) -> Unit) {
    var minutos by remember { mutableStateOf("") }
    var nota by remember { mutableStateOf("") }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().imePadding().navigationBarsPadding().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Añadir tiempo", style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(minutos, { minutos = it.filter(Char::isDigit).take(4) }, Modifier.fillMaxWidth(), label = { Text("Minutos") }, singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
            OutlinedTextField(nota, { nota = it.take(500) }, Modifier.fillMaxWidth(), label = { Text("Nota") }, singleLine = true)
            Button(onClick = { onGuardar(minutos.toIntOrNull() ?: 0, nota) }, Modifier.fillMaxWidth().padding(bottom = 16.dp),
                enabled = (minutos.toIntOrNull() ?: 0) in 1..1440) { FitText("Guardar") }
        }
    }
}

