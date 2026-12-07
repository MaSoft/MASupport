package es.masoft.masupport.core

import android.content.Context
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning

/**
 * Lector de códigos de Google (el mismo del QR de vinculación): no necesita permiso de cámara en la app.
 * Formatos de las etiquetas de número de serie (Code 128/39/93, EAN, UPC, ITF) y QR/Data Matrix.
 */
object Escaner {
    private val FORMATOS = intArrayOf(Barcode.FORMAT_CODE_39, Barcode.FORMAT_CODE_93, Barcode.FORMAT_EAN_13, Barcode.FORMAT_EAN_8,
        Barcode.FORMAT_UPC_A, Barcode.FORMAT_UPC_E, Barcode.FORMAT_ITF, Barcode.FORMAT_QR_CODE, Barcode.FORMAT_DATA_MATRIX)

    fun numeroDeSerie(ctx: Context, onLeido: (String) -> Unit, onError: (String) -> Unit) {
        val opts = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_CODE_128, *FORMATOS).build()
        GmsBarcodeScanning.getClient(ctx, opts).startScan()
            .addOnSuccessListener { b -> limpiar(b.rawValue.orEmpty())?.let(onLeido) ?: onError("El código no tiene un número de serie") }
            .addOnFailureListener { onError("No se ha podido abrir el lector") }
    }

    /** Etiqueta QR del inventario (servidor 0.25.0): «https://…/equipos/<id>» → id del equipo. */
    fun equipoQr(ctx: Context, onLeido: (String) -> Unit, onError: (String) -> Unit) {
        val opts = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build()
        GmsBarcodeScanning.getClient(ctx, opts).startScan()
            .addOnSuccessListener { b -> idDeEquipo(b.rawValue.orEmpty())?.let(onLeido) ?: onError("Ese código no es una etiqueta de equipo de MASupport") }
            .addOnFailureListener { onError("No se ha podido abrir el lector") }
    }

    private val EQUIPO = Regex("/equipos/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:[/?#]|$)")

    fun idDeEquipo(texto: String): String? = EQUIPO.find(texto.trim())?.groupValues?.get(1)?.lowercase()

    /** Etiquetas tipo «S/N: ABC123» o «SN ABC123» → «ABC123». Vacío o demasiado largo → null. */
    fun limpiar(texto: String): String? {
        val t = texto.trim().replace(Regex("^(S/?N|SERIAL(\\s*NO)?|N[º°]?\\s*DE\\s*SERIE)\\s*[:.#]?\\s*", RegexOption.IGNORE_CASE), "").trim()
        return t.takeIf { it.isNotEmpty() && it.length <= 80 && !it.contains('\n') }
    }
}
