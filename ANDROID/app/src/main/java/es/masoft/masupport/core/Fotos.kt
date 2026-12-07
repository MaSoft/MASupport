package es.masoft.masupport.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.net.Uri
import androidx.exifinterface.media.ExifInterface
import java.io.ByteArrayOutputStream

/**
 * Fotos del parte: se giran según su orientación (EXIF) ANTES de comprimir (si no, salen tumbadas: lección de MAgenda),
 * se reducen a 1600 px y se envían en JPEG sin los metadatos originales (ni ubicación ni modelo del móvil).
 */
object Fotos {
    private const val LADO = 1600

    fun preparar(ctx: Context, uri: Uri): ByteArray? = runCatching {
        val bytes = ctx.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: return null
        preparar(bytes)
    }.getOrNull()

    fun preparar(bytes: ByteArray): ByteArray? {
        val giro = runCatching {
            when (ExifInterface(bytes.inputStream()).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)) {
                ExifInterface.ORIENTATION_ROTATE_90 -> 90f
                ExifInterface.ORIENTATION_ROTATE_180 -> 180f
                ExifInterface.ORIENTATION_ROTATE_270 -> 270f
                else -> 0f
            }
        }.getOrDefault(0f)
        val lim = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, lim)
        if (lim.outWidth <= 0) return null
        var muestra = 1
        while (maxOf(lim.outWidth, lim.outHeight) / (muestra * 2) >= LADO) muestra *= 2
        var bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = muestra }) ?: return null
        val esc = LADO.toFloat() / maxOf(bmp.width, bmp.height)
        val m = Matrix().apply { if (esc < 1f) postScale(esc, esc); if (giro != 0f) postRotate(giro) }
        if (!m.isIdentity) bmp = Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, m, true)
        return ByteArrayOutputStream().use { bmp.compress(Bitmap.CompressFormat.JPEG, 85, it); it.toByteArray() }
    }
}
