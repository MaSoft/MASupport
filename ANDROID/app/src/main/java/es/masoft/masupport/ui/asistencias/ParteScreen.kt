package es.masoft.masupport.ui.asistencias

import android.graphics.BitmapFactory
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.navigation.NavHostController
import es.masoft.masupport.Graph
import es.masoft.masupport.core.Fotos
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.trabajos.Sincronizar
import es.masoft.masupport.ui.SE_ENVIARA
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.accion
import es.masoft.masupport.ui.common.AddRow
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.EstadoFirma
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.FormSwitch
import es.masoft.masupport.ui.common.GroupHeader
import es.masoft.masupport.ui.common.PanelFirma
import es.masoft.masupport.ui.common.SaveBar
import es.masoft.masupport.ui.common.rememberCarga
import es.masoft.masupport.ui.local
import java.io.File
import java.time.Duration
import java.time.LocalDateTime

private const val MAX_FOTOS = 10

/**
 * Parte de la asistencia. Al enviarlo, el servidor lo cierra con la fecha, el nombre de quien firma y una huella que
 * demuestra que no se ha cambiado después (firma electrónica simple, eIDAS art. 25.1). Sin cobertura se guarda y se
 * envía al volver, con la hora real de salida.
 */
@Composable
fun ParteScreen(g: Graph, nav: NavHostController, numero: Int) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val aviso = remember { SnackbarHostState() }
    val c = rememberCarga("parte$numero") { g.repo.asistencia(numero) }
    var trabajo by remember { mutableStateOf("") }
    var materiales by remember { mutableStateOf("") }
    var minutos by remember { mutableStateOf("") }
    var km by remember { mutableStateOf("") }
    var firmante by remember { mutableStateOf("") }
    var sinFirma by remember { mutableStateOf(false) }
    var motivo by remember { mutableStateOf("") }
    var enviando by remember { mutableStateOf(false) }
    val fotos = remember { mutableStateListOf<ByteArray>() }
    val firma = remember { EstadoFirma() }
    val salida = remember { LocalDateTime.now() }

    LaunchedEffect(c.datos) {
        c.datos?.let { a ->
            if (trabajo.isEmpty()) trabajo = a.trabajo
            if (materiales.isEmpty()) materiales = a.materiales
            if (km.isEmpty() && a.km > 0) km = a.km.toString()
            if (firmante.isEmpty()) firmante = a.persona
            if (minutos.isEmpty()) minutos = local(a.llegada)?.let { Duration.between(it, salida).toMinutes().coerceAtLeast(1).toString() }.orEmpty()
        }
    }

    val fotoUri = remember { mutableStateOf<Uri?>(null) }
    val camara = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val u = fotoUri.value
        if (ok && u != null && fotos.size < MAX_FOTOS) Fotos.preparar(ctx, u)?.let { fotos.add(it) }
        u?.let { runCatching { ctx.contentResolver.delete(it, null, null) } }
    }
    val galeria = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(MAX_FOTOS)) { uris ->
        for (u in uris) { if (fotos.size >= MAX_FOTOS) break; Fotos.preparar(ctx, u)?.let { fotos.add(it) } }
    }

    val listo = trabajo.isNotBlank() && !enviando && (if (sinFirma) motivo.isNotBlank() else firmante.isNotBlank() && !firma.vacia)
    Scaffold(
        topBar = { BarraMarca("Parte · asistencia $numero", c.datos?.cliente,
            navegacion = { IconButton(onClick = { nav.popBackStack() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Volver") } }) },
        snackbarHost = { SnackbarHost(aviso) },
        bottomBar = {
            SaveBar("Enviar el parte", enabled = listo) {
                enviando = true
                val campos = buildMap {
                    put("trabajo", trabajo.trim()); put("materiales", materiales.trim()); put("minutos", minutos.ifBlank { "0" })
                    put("km", km.ifBlank { "0" })
                    put("salida", salida.atZone(java.time.ZoneId.systemDefault()).toInstant().toString())
                    if (sinFirma) { put("sin_firma", "1"); put("motivo_sin_firma", motivo.trim()) } else put("firmante", firmante.trim())
                }
                scope.accion(aviso) {
                    try {
                        val r = g.repo.parte(numero, campos, fotos.toList(), if (sinFirma) null else firma.png())
                        if (r == Hecho.Pendiente) Sincronizar.enviarYa(g.ctx)
                        nav.popBackStack()
                        if (r == Hecho.Pendiente) SE_ENVIARA else null
                    } finally { enviando = false }
                }
            }
        },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize().imePadding().verticalScroll(rememberScrollState())) {
            GroupHeader("Trabajo realizado")
            Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedTextField(trabajo, { trabajo = it.take(8000) }, Modifier.fillMaxWidth().height(130.dp), label = { Text("Qué se ha hecho") })
                OutlinedTextField(materiales, { materiales = it.take(4000) }, Modifier.fillMaxWidth(), label = { Text("Materiales") })
                OutlinedTextField(minutos, { minutos = it.filter(Char::isDigit).take(4) }, Modifier.fillMaxWidth(), label = { Text("Minutos") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                if (c.datos?.modalidad == "presencial") OutlinedTextField(km, { km = it.filter(Char::isDigit).take(4) }, Modifier.fillMaxWidth(),
                    label = { Text("Kilómetros (ida y vuelta)") }, supportingText = { Text("Desde tu punto de partida hasta el cliente y la vuelta") },
                    singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
            }
            GroupHeader("Fotos", count = "${fotos.size} de $MAX_FOTOS")
            if (fotos.isNotEmpty()) LazyRow(Modifier.padding(12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                itemsIndexed(fotos) { i, f ->
                    val bmp = remember(f) { BitmapFactory.decodeByteArray(f, 0, f.size)?.asImageBitmap() }
                    Box {
                        if (bmp != null) Image(bmp, "Foto ${i + 1}", Modifier.size(96.dp).clip(MaterialTheme.shapes.small), contentScale = ContentScale.Crop)
                        IconButton(onClick = { fotos.removeAt(i) }, Modifier.align(Alignment.TopEnd).padding(2.dp).size(28.dp)
                            .background(MaterialTheme.colorScheme.surface, CircleShape)) {
                            Icon(Icons.Default.Close, "Quitar foto", Modifier.size(18.dp), tint = Tono.peligro)
                        }
                    }
                }
            }
            if (fotos.size < MAX_FOTOS) Column(Modifier.padding(horizontal = 16.dp)) {
                AddRow("Hacer una foto") {
                    val dir = File(ctx.cacheDir, "fotos").apply { mkdirs() }
                    val f = File.createTempFile("parte_", ".jpg", dir)
                    val u = FileProvider.getUriForFile(ctx, ctx.packageName + ".archivos", f)
                    fotoUri.value = u
                    camara.launch(u)
                }
                AddRow("Elegir de la galería") { galeria.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }
            }
            GroupHeader("Conformidad")
            FitText("Firma quien recibe el trabajo (tú no firmas)",
                Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            FormSwitch("Sin firma", sinFirma, { sinFirma = it }, "Nadie puede firmar")
            if (sinFirma) {
                OutlinedTextField(motivo, { motivo = it.take(300) }, Modifier.fillMaxWidth().padding(16.dp), label = { Text("Motivo") }, singleLine = true)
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
            FitText("Al enviarlo, el parte queda cerrado y no se puede cambiar.", Modifier.padding(16.dp), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
