package es.masoft.masupport.ui.common

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.outlined.ExpandLess
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp

/**
 * Error explicado (1.1.0, petición del usuario: «explicando exactamente qué pasó antes de la parafernalia técnica»):
 * arriba, en llano, qué ha pasado y qué hacer; debajo, plegado, el detalle técnico; y si hay arreglo, su botón.
 */
@Composable
fun ErrorBox(text: String, tech: String?, modifier: Modifier = Modifier, fixLabel: String? = null, onFix: (() -> Unit)? = null) {
    val bg = MaterialTheme.colorScheme.errorContainer
    val fg = MaterialTheme.colorScheme.onErrorContainer
    var open by remember(text, tech) { mutableStateOf(false) }
    Column(modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp).background(bg, RoundedCornerShape(12.dp)).padding(12.dp)) {
        Row(verticalAlignment = Alignment.Top) {
            Icon(Icons.Outlined.ErrorOutline, null, Modifier.size(20.dp), tint = fg)
            Spacer(Modifier.width(10.dp))
            Text(text, Modifier.weight(1f).testTag(PREVIEW_TAG), color = fg, style = MaterialTheme.typography.bodyMedium)
        }
        if (fixLabel != null && onFix != null) {
            Button(onClick = onFix, Modifier.padding(start = 30.dp, top = 8.dp)) { Text(fixLabel) }
        }
        if (!tech.isNullOrBlank()) TechDetail(tech, open, fg) { open = !open }
    }
}

/** «Ver detalle técnico»: plegado de serie; el texto se puede seleccionar para copiarlo. */
@Composable
fun TechDetail(tech: String, open: Boolean, color: Color = MaterialTheme.colorScheme.onSurfaceVariant, onToggle: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(top = 6.dp)) {
        Row(Modifier.clickable(onClick = onToggle).padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Spacer(Modifier.width(30.dp))
            Text(if (open) "Ocultar detalle técnico" else "Ver detalle técnico", color = color, style = MaterialTheme.typography.labelLarge)
            Icon(if (open) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore, null, Modifier.size(18.dp), tint = color)
        }
        if (open) SelectionContainer {
            Text(tech, Modifier.padding(start = 30.dp, top = 2.dp).testTag(PREVIEW_TAG), color = color,
                style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace))
        }
    }
}
