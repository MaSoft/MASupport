package es.masoft.masupport.ui.common

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import es.masoft.masupport.ui.theme.themed

/** Barrita de color a la izquierda de una fila (tipo de cita, como el color de categoría de MAgenda). */
@Composable
fun ColorBar(color: Color) {
    Box(Modifier.width(4.dp).height(44.dp).background(themed(color), RoundedCornerShape(topEnd = 3.dp, bottomEnd = 3.dp)))
}
