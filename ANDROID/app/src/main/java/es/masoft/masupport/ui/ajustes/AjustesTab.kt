package es.masoft.masupport.ui.ajustes

import android.Manifest
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Logout
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.outlined.AccountCircle
import androidx.compose.material.icons.outlined.CloudUpload
import androidx.compose.material.icons.outlined.ConfirmationNumber
import androidx.compose.material.icons.outlined.NotificationsActive
import androidx.compose.material.icons.outlined.Palette
import androidx.compose.material.icons.outlined.Send
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import es.masoft.masupport.BuildConfig
import es.masoft.masupport.Graph
import es.masoft.masupport.data.Estados
import es.masoft.masupport.ui.Tono
import es.masoft.masupport.ui.accion
import es.masoft.masupport.ui.common.BarraMarca
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.common.InfoLine
import es.masoft.masupport.ui.common.NavLine
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.common.Segmented
import es.masoft.masupport.ui.common.SettingsSection
import es.masoft.masupport.ui.fecha
import es.masoft.masupport.ui.hora
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId

@Composable
fun AjustesTab(g: Graph) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val aviso = remember { SnackbarHostState() }
    val cuenta by g.sesion.cuenta.collectAsState()
    val tema by g.sesion.tema.collectAsState()
    val pendientes by g.repo.pendientes().collectAsState(initial = emptyList())
    var abierta by rememberSaveable { mutableStateOf<String?>(null) }
    var confirmar by remember { mutableStateOf(false) }
    val permiso = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {}
    fun toggle(id: String) { abierta = if (abierta == id) null else id }

    Scaffold(topBar = { BarraMarca("Ajustes") }, snackbarHost = { SnackbarHost(aviso) }) { pad ->
        Column(Modifier.padding(pad).fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            SettingsSection("cuenta", "Mi cuenta", cuenta?.nombre.orEmpty(), Icons.Outlined.AccountCircle, Tono.cuenta, abierta, ::toggle) {
                InfoLine("Nombre", cuenta?.nombre.orEmpty())
                InfoLine("Rol", Estados.ROL[cuenta?.rol] ?: cuenta?.rol.orEmpty())
                InfoLine("Servidor", cuenta?.servidor?.removePrefix("https://").orEmpty())
                FitText("Contraseña, doble factor y móviles vinculados: en la web, Mi perfil.", Modifier.padding(vertical = 6.dp),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            SettingsSection("envios", "Pendiente de enviar", if (pendientes.isEmpty()) "Todo enviado" else "${pendientes.size} sin enviar",
                Icons.Outlined.CloudUpload, Tono.pendientes, abierta, ::toggle) {
                if (pendientes.isEmpty()) FitText("Lo hecho sin cobertura aparece aquí hasta que se envía.", Modifier.padding(vertical = 8.dp),
                    style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                for (op in pendientes) {
                    Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            val d = LocalDateTime.ofInstant(Instant.ofEpochMilli(op.creado), ZoneId.systemDefault())
                            Text(op.descripcion, Modifier.testTag(PREVIEW_TAG), style = MaterialTheme.typography.bodyMedium)
                            Text(if (op.error.isNotEmpty()) "No aceptado: ${op.error}" else "Hecho el ${fecha(d)} a las ${hora(d)}", Modifier.testTag(PREVIEW_TAG),
                                style = MaterialTheme.typography.bodySmall, color = if (op.error.isNotEmpty()) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        if (op.error.isNotEmpty()) IconButton(onClick = { scope.launch { g.repo.descartar(op) } }) { Icon(Icons.Default.Close, "Descartar", tint = Tono.peligro) }
                    }
                }
                if (pendientes.any { it.error.isEmpty() }) NavLine("Enviar ahora", Icons.Outlined.Send) {
                    scope.accion(aviso) { val quedan = g.repo.enviarPendientes(); if (quedan == 0) "Todo enviado" else "Sin conexión: quedan $quedan" }
                }
            }
            SettingsSection("avisos", "Avisos", "Tickets asignados, asistencias y citas", Icons.Outlined.NotificationsActive, Tono.media, abierta, ::toggle) {
                FitText("Fuera de tu horario los avisos no suenan: los verás al empezar tu jornada.", Modifier.padding(vertical = 6.dp),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                NavLine("Permitir notificaciones", Icons.Outlined.NotificationsActive) {
                    if (Build.VERSION.SDK_INT >= 33) permiso.launch(Manifest.permission.POST_NOTIFICATIONS)
                    else runCatching { ctx.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName)) }
                }
            }
            SettingsSection("tema", "Apariencia", listOf("Como el móvil", "Claro", "Oscuro")[tema], Icons.Outlined.Palette, Tono.tema, abierta, ::toggle) {
                Segmented(listOf("Móvil", "Claro", "Oscuro"), tema, Modifier.padding(vertical = 8.dp)) { g.sesion.setTema(it) }
            }
            SettingsSection("salir", "Desvincular este móvil", "Deja de tener acceso desde aquí", Icons.AutoMirrored.Outlined.Logout, Tono.peligro, abierta, ::toggle,
                onOpen = { confirmar = true })
            Spacer(Modifier.height(16.dp))
            Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                Box(Modifier.size(44.dp).background(Color(0xFF1A3A5C), RoundedCornerShape(12.dp)), contentAlignment = Alignment.Center) {
                    Icon(Icons.Outlined.ConfirmationNumber, null, Modifier.size(24.dp), tint = Color.White)
                }
                FitText("MASupport ${BuildConfig.VERSION_NAME}", Modifier.padding(top = 6.dp), style = MaterialTheme.typography.labelLarge)
                FitText("Aplicación desarrollada por masoft.es", Modifier.clickable {
                    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://masoft.es"))) }
                }, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
            }
        }
    }
    if (confirmar) AlertDialog(onDismissRequest = { confirmar = false },
        title = { Text("Desvincular este móvil") },
        text = { Text(if (pendientes.isEmpty()) "Tendrás que volver a vincularlo para usarlo." else "Hay ${pendientes.size} cosas sin enviar que se perderán.") },
        confirmButton = { TextButton(onClick = { confirmar = false; scope.launch { g.repo.desvincular() } }) { Text("Desvincular", color = MaterialTheme.colorScheme.error) } },
        dismissButton = { TextButton(onClick = { confirmar = false }) { Text("Cancelar") } })
}

