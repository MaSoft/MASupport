package es.masoft.masupport.ui.common

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.CloudOff
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import es.masoft.masupport.data.Leido
import es.masoft.masupport.net.ApiError
import es.masoft.masupport.ui.fecha
import es.masoft.masupport.ui.hora
import es.masoft.masupport.ui.theme.brandBarColors
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId

/** Estado de una carga: datos, si vienen de la caché (sin conexión), error y si está cargando. */
@Stable
class Carga<T> {
    var datos by mutableStateOf<T?>(null)
    var deCache by mutableStateOf(false)
    var ts by mutableStateOf(0L)
    var error by mutableStateOf<ApiError?>(null)
    var cargando by mutableStateOf(true)
    internal var vuelta by mutableIntStateOf(0)
    fun recargar() { vuelta++ }
}

/** Carga [cargar] al entrar y cada vez que se pide recargar. [clave]: lo que identifica la consulta. */
@Composable
fun <T> rememberCarga(clave: Any, cargar: suspend () -> Leido<T>): Carga<T> {
    val c = remember(clave) { Carga<T>() }
    LaunchedEffect(clave, c.vuelta) {
        c.cargando = true
        try {
            val l = cargar()
            c.datos = l.datos; c.deCache = l.deCache; c.ts = l.ts; c.error = null
        } catch (e: ApiError) {
            c.error = e
        } catch (e: Exception) {
            c.error = ApiError(-1, e.message ?: "Error", e.toString())
        } finally {
            c.cargando = false
        }
    }
    return c
}

/** Barra superior azul de la marca con el botón de recargar. */
@Composable
fun BarraMarca(titulo: String, subtitulo: String? = null, onRecargar: (() -> Unit)? = null, navegacion: @Composable () -> Unit = {},
               acciones: @Composable () -> Unit = {}) {
    CenterAlignedTopAppBar(
        title = {
            androidx.compose.foundation.layout.Column(horizontalAlignment = Alignment.CenterHorizontally) {
                FitText(titulo, style = MaterialTheme.typography.titleMedium, maxLines = 1)
                if (subtitulo != null) FitText(subtitulo, style = MaterialTheme.typography.labelSmall, maxLines = 1)
            }
        },
        navigationIcon = navegacion,
        actions = {
            acciones()
            if (onRecargar != null) IconButton(onClick = onRecargar) { Icon(Icons.Outlined.Refresh, "Actualizar") }
        },
        colors = brandBarColors(),
    )
}

/** Avisos de la carga: «sin conexión (datos de…)», error o rueda de carga inicial. */
@Composable
fun <T> EstadoDeCarga(c: Carga<T>) {
    if (c.deCache) {
        val d = LocalDateTime.ofInstant(Instant.ofEpochMilli(c.ts), ZoneId.systemDefault())
        NoticeStrip(Icons.Outlined.CloudOff, "Sin conexión · datos del ${fecha(d)} a las ${hora(d)}",
            MaterialTheme.colorScheme.secondaryContainer, MaterialTheme.colorScheme.onSecondaryContainer, onClick = { c.recargar() }) {}
    }
    val e = c.error
    if (e != null && c.datos == null) ErrorBox(e.message ?: "Error", e.tecnico, fixLabel = "Reintentar", onFix = { c.recargar() })
    if (c.cargando && c.datos == null && e == null) Box(Modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
}
