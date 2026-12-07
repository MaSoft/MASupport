package es.masoft.masupport.ui.vincular

import android.os.Build
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ConfirmationNumber
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import es.masoft.masupport.BuildConfig
import es.masoft.masupport.Graph
import es.masoft.masupport.data.QrVinculo
import es.masoft.masupport.net.ApiError
import es.masoft.masupport.net.JSON
import es.masoft.masupport.ui.common.ErrorBox
import es.masoft.masupport.ui.common.FitText
import es.masoft.masupport.ui.go

/** Primera pantalla: vincular el móvil con la cuenta de la web (QR de «Mi perfil») o con correo y contraseña. */
@Composable
fun VincularScreen(g: Graph) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var conCorreo by remember { mutableStateOf(false) }
    var ocupado by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<Pair<String, String?>?>(null) }
    var servidor by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var clave by remember { mutableStateOf("") }
    var codigo by remember { mutableStateOf("") }
    var pideCodigo by remember { mutableStateOf(false) }
    val dispositivo = "${Build.MANUFACTURER} ${Build.MODEL}".trim().take(80)

    fun fallo(e: Throwable) {
        ocupado = false
        if (e is ApiError && e.codigo == 401 && e.message?.contains("doble factor") == true) pideCodigo = true
        error = (e.message ?: "No se ha podido vincular") to (e as? ApiError)?.tecnico
    }

    Column(
        Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Spacer(Modifier.height(32.dp))
        Box(Modifier.size(84.dp).background(Color(0xFF1A3A5C), RoundedCornerShape(22.dp)), contentAlignment = Alignment.Center) {
            Icon(Icons.Outlined.ConfirmationNumber, null, Modifier.size(46.dp), tint = Color.White)
        }
        Spacer(Modifier.height(16.dp))
        Text("MASupport", style = MaterialTheme.typography.headlineMedium)
        FitText("Tickets, asistencias y partes en el móvil", Modifier.padding(top = 4.dp), style = MaterialTheme.typography.bodyLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
        Spacer(Modifier.height(28.dp))
        error?.let { (t, tec) -> ErrorBox(t, tec); Spacer(Modifier.height(8.dp)) }
        if (!conCorreo) {
            Button(onClick = {
                error = null
                val opts = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build()
                GmsBarcodeScanning.getClient(ctx, opts).startScan().addOnSuccessListener { b ->
                    val qr = runCatching { JSON.decodeFromString(QrVinculo.serializer(), b.rawValue.orEmpty()) }.getOrNull()
                    if (qr == null) { error = "Este código QR no es de MASupport" to null; return@addOnSuccessListener }
                    ocupado = true
                    scope.go(::fallo) { g.repo.vincularQr(qr, dispositivo); ocupado = false }
                }.addOnFailureListener { e -> error = "No se ha podido abrir el lector de QR" to e.message }
            }, Modifier.fillMaxWidth(), enabled = !ocupado) {
                Icon(Icons.Outlined.QrCodeScanner, null)
                Spacer(Modifier.size(8.dp))
                FitText("Vincular con QR")
            }
            FitText("En la web: Mi perfil › Vincular un móvil", Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(20.dp))
            OutlinedButton(onClick = { conCorreo = true; error = null }, Modifier.fillMaxWidth(), enabled = !ocupado) { FitText("Entrar con correo") }
        } else {
            Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedTextField(servidor, { servidor = it }, Modifier.fillMaxWidth(), label = { Text("Dirección del soporte") },
                    placeholder = { Text(if (BuildConfig.DEBUG) "http://10.0.2.2:8000" else "soporte.empresa.es") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
                OutlinedTextField(email, { email = it.trim() }, Modifier.fillMaxWidth(), label = { Text("Correo") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email))
                OutlinedTextField(clave, { clave = it }, Modifier.fillMaxWidth(), label = { Text("Contraseña") }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
                if (pideCodigo) OutlinedTextField(codigo, { codigo = it.filter(Char::isDigit).take(6) }, Modifier.fillMaxWidth(),
                    label = { Text("Código del doble factor") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword))
                Button(onClick = {
                    error = null
                    ocupado = true
                    scope.go(::fallo) { g.repo.entrar(servidor, email, clave, codigo.ifBlank { null }, dispositivo); ocupado = false }
                }, Modifier.fillMaxWidth(), enabled = !ocupado && servidor.isNotBlank() && email.contains('@') && clave.isNotEmpty()) { FitText("Entrar") }
                OutlinedButton(onClick = { conCorreo = false; error = null }, Modifier.fillMaxWidth(), enabled = !ocupado) { FitText("Volver") }
            }
        }
        if (ocupado) { Spacer(Modifier.height(20.dp)); CircularProgressIndicator() }
        Spacer(Modifier.height(40.dp))
        FitText("Aplicación desarrollada por Masoft.es", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.outline)
    }
}
