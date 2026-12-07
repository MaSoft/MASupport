package es.masoft.masupport.ui.common

import android.graphics.Bitmap
import android.graphics.Paint
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.snapshots.SnapshotStateList
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import java.io.ByteArrayOutputStream

/** Trazos de la firma (cada trazo, una lista de puntos) y el tamaño del lienzo donde se dibujaron. */
class EstadoFirma {
    val trazos: SnapshotStateList<SnapshotStateList<Offset>> = mutableStateListOf()
    var tamano: IntSize = IntSize.Zero
    val vacia get() = trazos.none { it.size > 1 }
    fun borrar() = trazos.clear()

    /** PNG de la firma sobre fondo blanco (600×240), lo que se envía al servidor. */
    fun png(): ByteArray? {
        if (vacia || tamano.width == 0) return null
        val w = 600
        val h = 240
        val esc = minOf(w / tamano.width.toFloat(), h / tamano.height.toFloat())
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = android.graphics.Canvas(bmp)
        c.drawColor(android.graphics.Color.WHITE)
        val p = Paint().apply { color = android.graphics.Color.rgb(15, 23, 42); strokeWidth = 4f; style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND; isAntiAlias = true }
        for (t in trazos) for (i in 1 until t.size) c.drawLine(t[i - 1].x * esc, t[i - 1].y * esc, t[i].x * esc, t[i].y * esc, p)
        return ByteArrayOutputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it); it.toByteArray() }
    }
}

/** Recuadro para firmar con el dedo. */
@Composable
fun PanelFirma(estado: EstadoFirma, modifier: Modifier = Modifier) {
    val linea = MaterialTheme.colorScheme.outline
    Box(
        modifier.fillMaxWidth().height(180.dp).background(Color.White, MaterialTheme.shapes.small).border(2.dp, linea, MaterialTheme.shapes.small)
            .onSizeChanged { estado.tamano = it }.testTag("firma")
            .pointerInput(Unit) {
                detectDragGestures(
                    onDragStart = { o -> estado.trazos.add(mutableStateListOf(o)) },
                    onDrag = { cambio, _ -> estado.trazos.lastOrNull()?.add(cambio.position) },
                )
            },
        contentAlignment = Alignment.Center,
    ) {
        if (estado.vacia) Text("Firme aquí", color = linea, style = MaterialTheme.typography.bodyLarge)
        Canvas(Modifier.matchParentSize()) {
            for (t in estado.trazos) {
                if (t.size < 2) continue
                val path = Path().apply { moveTo(t[0].x, t[0].y); for (i in 1 until t.size) lineTo(t[i].x, t[i].y) }
                drawPath(path, Color(0xFF0F172A), style = Stroke(width = 3.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
            }
        }
    }
}
