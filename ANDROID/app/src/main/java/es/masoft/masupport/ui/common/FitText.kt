package es.masoft.masupport.ui.common

import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.text.TextAutoSize
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.LocalTextStyle
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.isSpecified
import androidx.compose.ui.unit.sp

/** Datos del usuario (avances de notas, usuario · web en listas, valores largos): pueden acabar en «…» o partirse. La auditoría los respeta. */
const val PREVIEW_TAG = "avance"

/**
 * Texto que nunca se corta ni sale con «…»: usa el tamaño más grande (hasta el de su estilo) que cabe en [maxLines] líneas,
 * sin bajar de [minSize]. Con 1 (pestañas, barras) solo encoge; con 2 (lo normal) pasa a dos líneas antes que quedar diminuto.
 */
@Composable
fun FitText(
    text: String,
    modifier: Modifier = Modifier,
    style: TextStyle = LocalTextStyle.current,
    color: Color = Color.Unspecified,
    minSize: TextUnit = 12.sp,
    textAlign: TextAlign? = null,
    maxLines: Int = 2,
) {
    val max = if (style.fontSize.isSpecified) style.fontSize else 14.sp
    // Una sola palabra (o cifra, fecha, hora) nunca se parte en dos líneas: encoge
    val lines = if (text.trim().contains(' ')) maxLines else 1
    val c = if (color != Color.Unspecified) color else if (style.color != Color.Unspecified) style.color else LocalContentColor.current
    BasicText(
        text = text,
        modifier = modifier,
        style = style.copy(color = c, textAlign = textAlign ?: style.textAlign),
        maxLines = lines,
        softWrap = lines > 1,
        autoSize = TextAutoSize.StepBased(minFontSize = minSize, maxFontSize = max, stepSize = 0.5.sp),
    )
}
