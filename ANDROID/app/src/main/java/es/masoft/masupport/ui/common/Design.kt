package es.masoft.masupport.ui.common

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.ChevronLeft
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import es.masoft.masupport.ui.theme.themed

/*
 * Lenguaje visual comun, el mismo de MAConta y MAgenda: barra inferior compacta, cabeceras de dia, filas de
 * formulario con etiqueta a la izquierda, tarjetas de Ajustes desplegables y barra de Guardar fija.
 */

/** Rojo de la marca para el boton + (igual que MAConta). */
val FabRed = Color(0xFFE8563F)

// ---- Barra inferior ------------------------------------------------------------------------------

data class TabDef(val label: String, val icon: ImageVector)

/**
 * Barra inferior compacta (56dp frente a los 80dp de Material): mas sitio para el contenido. Cada pestaña ocupa un ancho
 * proporcional a su texto (no a partes iguales): asi «Preocupaciones» no se encoge al lado de «Hoy», tampoco con letra grande.
 */
@Composable
fun CompactBottomBar(tabs: List<TabDef>, selected: Int, badge: Int = -1, onSelect: (Int) -> Unit) {
    Surface(color = MaterialTheme.colorScheme.surfaceContainer) {
        Column(Modifier.navigationBarsPadding()) {
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            Row(Modifier.fillMaxWidth().height(56.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
                tabs.forEachIndexed { i, t ->
                    val sel = i == selected
                    val color = if (sel) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant
                    Column(
                        Modifier.weight(t.label.length + 3f).fillMaxHeight()
                            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { onSelect(i) },
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                    ) {
                        Box(
                            Modifier.clip(RoundedCornerShape(12.dp))
                                .background(if (sel) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent)
                                .padding(horizontal = 14.dp, vertical = 2.dp),
                        ) {
                            BadgedBox(badge = { if (i == badge) Badge() }) { Icon(t.icon, t.label, Modifier.size(22.dp), tint = color) }
                        }
                        FitText(t.label, Modifier.padding(top = 2.dp, start = 1.dp, end = 1.dp), style = MaterialTheme.typography.labelSmall, color = color,
                            maxLines = 1, minSize = 11.sp)
                    }
                }
            }
        }
    }
}

// ---- Cabeceras ---------------------------------------------------------------------------------

/** ‹ Septiembre 2026 › para el titulo de la barra superior. Tocar el texto = volver a hoy. */
@Composable
fun PeriodSwitcher(label: String, hint: String?, onPrev: () -> Unit, onNext: () -> Unit, modifier: Modifier = Modifier, onLabelClick: (() -> Unit)? = null) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onPrev) { Icon(Icons.Default.ChevronLeft, "Anterior") }
        Column(
            Modifier.weight(1f, fill = false)
                .then(if (onLabelClick != null) Modifier.clip(MaterialTheme.shapes.small).clickable(onClick = onLabelClick) else Modifier)
                .padding(horizontal = 4.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            FitText(label, style = MaterialTheme.typography.titleMedium)
            if (hint != null) FitText(hint, style = MaterialTheme.typography.labelSmall, color = LocalContentColor.current.copy(alpha = 0.75f))
        }
        IconButton(onClick = onNext) { Icon(Icons.Default.ChevronRight, "Siguiente") }
    }
}

/** Cabecera de grupo (categoria, letra...): fondo suave, punto de color opcional, contador y flecha. */
@Composable
fun GroupHeader(title: String, color: Color? = null, count: String? = null, expanded: Boolean? = null, onClick: (() -> Unit)? = null) {
    val rot by animateFloatAsState(if (expanded == false) -90f else 0f, label = "grupo")
    Row(
        Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainerLow)
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(start = 16.dp, end = 12.dp, top = 9.dp, bottom = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (color != null) { Box(Modifier.size(12.dp).clip(CircleShape).background(themed(color))); Spacer(Modifier.width(10.dp)) }
        Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
        if (count != null) Text(count, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (expanded != null) {
            Spacer(Modifier.width(6.dp))
            Icon(Icons.Default.ExpandMore, null, Modifier.size(20.dp).rotate(rot), tint = MaterialTheme.colorScheme.outline)
        }
    }
}

/** Divisor fino entre filas de una lista. */
@Composable
fun RowDivider(start: androidx.compose.ui.unit.Dp = 0.dp) =
    HorizontalDivider(Modifier.padding(start = start), color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.6f))

// ---- Formularios (editores) --------------------------------------------------------------------

/** Fila de formulario de MAConta: etiqueta de 84dp a la izquierda, valor a la derecha, divisor. */
@Composable
fun FormRow(label: String, onClick: (() -> Unit)? = null, content: @Composable RowScope.() -> Unit) {
    Row(
        Modifier.fillMaxWidth().then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(horizontal = 16.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        FitText(label, Modifier.width(88.dp).padding(end = 6.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        content()
    }
    HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
}

/** Valor elegido (o el texto de ayuda en gris si no hay). */
@Composable
fun RowScope.PickedText(value: String, placeholder: String, color: Color? = null) {
    if (value.isEmpty()) Text(placeholder, Modifier.weight(1f), color = MaterialTheme.colorScheme.outline, style = MaterialTheme.typography.bodyLarge)
    else Text(value, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge,
        color = color ?: MaterialTheme.colorScheme.onSurface)
}

/** Fila de formulario con interruptor. */
@Composable
fun FormSwitch(label: String, checked: Boolean, onChange: (Boolean) -> Unit, hint: String? = null) {
    FormRow(label, onClick = { onChange(!checked) }) {
        Text(hint.orEmpty(), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        Switch(checked, onChange)
    }
}

/** Flecha gris al final de una fila que abre algo. */
@Composable
fun Chevron() = Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = MaterialTheme.colorScheme.outline)

/** Barra inferior fija de los editores: secundario opcional + Guardar. */
@Composable
fun SaveBar(saveLabel: String = "Guardar", secondary: String? = null, onSecondary: (() -> Unit)? = null, enabled: Boolean = true, onSave: () -> Unit) {
    Column {
        HorizontalDivider()
        Row(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 16.dp, vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            if (secondary != null && onSecondary != null) OutlinedButton(onClick = onSecondary, modifier = Modifier.weight(1f)) { FitText(secondary) }
            Button(onClick = onSave, enabled = enabled, modifier = Modifier.weight(1f)) { FitText(saveLabel) }
        }
    }
}

// ---- Tarjetas de Ajustes -----------------------------------------------------------------------

/** Tarjeta desplegable con icono en circulo de color, titulo y una linea (se abre una a la vez). */
@Composable
fun SettingsSection(
    id: String,
    title: String,
    description: String,
    icon: ImageVector,
    color: Color,
    open: String?,
    onToggle: (String) -> Unit,
    /** Tarjeta de un solo destino: al tocarla abre su pantalla (flecha a la derecha, no se despliega). */
    onOpen: (() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit = {},
) {
    val expanded = onOpen == null && open == id
    val rot by animateFloatAsState(if (expanded) 180f else 0f, label = "chevron")
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLowest),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(Modifier.fillMaxWidth().clickable { if (onOpen != null) onOpen() else onToggle(id) }.padding(horizontal = 14.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            IconBubble(icon, color)
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f)) {
                // Nunca «…»: si no cabe, la letra se reduce (también con la letra grande del móvil)
                FitText(title, style = MaterialTheme.typography.titleMedium)
                FitText(description, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (onOpen != null) Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, "Abrir", tint = MaterialTheme.colorScheme.outline)
            else Icon(Icons.Default.ExpandMore, if (expanded) "Contraer" else "Expandir", Modifier.rotate(rot), tint = MaterialTheme.colorScheme.outline)
        }
        AnimatedVisibility(expanded) {
            Column(Modifier.fillMaxWidth().padding(start = 16.dp, end = 12.dp, bottom = 8.dp)) {
                HorizontalDivider(Modifier.padding(bottom = 2.dp), color = MaterialTheme.colorScheme.outlineVariant)
                content()
            }
        }
    }
}

/** Icono en circulo de color suave. */
@Composable
fun IconBubble(icon: ImageVector, color: Color, size: androidx.compose.ui.unit.Dp = 40.dp) {
    val tint = themed(color)
    Box(Modifier.size(size).clip(CircleShape).background(tint.copy(alpha = 0.15f)), contentAlignment = Alignment.Center) {
        Icon(icon, null, Modifier.size(size * 0.55f), tint = tint)
    }
}

@Composable
fun SLabel(text: String) {
    Text(text, Modifier.padding(top = 10.dp, bottom = 6.dp), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
}

@Composable
fun Segmented(options: List<String>, selected: Int, modifier: Modifier = Modifier, onSelect: (Int) -> Unit) {
    SingleChoiceSegmentedButtonRow(modifier.fillMaxWidth()) {
        options.forEachIndexed { i, label ->
            SegmentedButton(selected = i == selected, onClick = { onSelect(i) }, shape = SegmentedButtonDefaults.itemShape(i, options.size), icon = {}) {
                FitText(label, style = MaterialTheme.typography.labelLarge)
            }
        }
    }
}

@Composable
fun SwitchLine(title: String, subtitle: String?, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().clickable { onChange(!checked) }.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            if (subtitle != null) Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Switch(checked, onChange)
    }
}

@Composable
fun NavLine(title: String, icon: ImageVector, value: String? = null, valueColor: Color? = null, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).clickable(onClick = onClick).padding(vertical = 12.dp, horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.width(14.dp))
        // El título nunca se parte; el valor ocupa lo que queda y, si es largo, pasa de línea alineado a la derecha
        if (value == null) Text(title, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
        else {
            Text(title, style = MaterialTheme.typography.bodyLarge, softWrap = false)
            Text(value, Modifier.weight(1f).padding(horizontal = 6.dp), style = MaterialTheme.typography.bodyMedium,
                color = valueColor ?: MaterialTheme.colorScheme.onSurfaceVariant, textAlign = androidx.compose.ui.text.style.TextAlign.End)
        }
        Chevron()
    }
}

@Composable
fun InfoLine(label: String, value: String) {
    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
        FitText(label, Modifier.width(96.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        FitText(value, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
    }
}

/** Franja de aviso a todo el ancho (como "Filtro activo" de MAConta). */
@Composable
fun NoticeStrip(icon: ImageVector, text: String, container: Color, content: Color, onClick: () -> Unit, trailing: (@Composable () -> Unit)? = null) {
    Row(
        Modifier.fillMaxWidth().background(container).clickable(onClick = onClick).padding(start = 16.dp, end = 4.dp).height(44.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, Modifier.size(18.dp), tint = content)
        Text(text, Modifier.weight(1f).padding(start = 8.dp), color = content, style = MaterialTheme.typography.labelLarge)
        if (trailing != null) trailing() else Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = content)
    }
}

/**
 * Pestañas internas con el MISMO tamaño de letra en todas: se reduce lo justo para que quepa la
 * etiqueta más larga (con letra grande del móvil "Pendientes" no queda más pequeña que "Hoy").
 */
@Composable
fun EqualTabRow(labels: List<String>, selected: Int, onSelect: (Int) -> Unit) {
    androidx.compose.foundation.layout.BoxWithConstraints(Modifier.fillMaxWidth()) {
        val measurer = androidx.compose.ui.text.rememberTextMeasurer()
        val base = MaterialTheme.typography.titleSmall
        val density = androidx.compose.ui.platform.LocalDensity.current
        val avail = with(density) { (maxWidth / labels.size - 32.dp).toPx() }
        fun fitsAt(fs: Float) = labels.none { l ->
            measurer.measure(l, base.copy(fontSize = androidx.compose.ui.unit.TextUnit(fs, androidx.compose.ui.unit.TextUnitType.Sp)), maxLines = 1, softWrap = false).size.width > avail
        }
        val size = remember(labels, avail, base, density.fontScale) {
            var fs = base.fontSize.value
            while (fs > 12f && !fitsAt(fs)) fs -= 0.5f
            androidx.compose.ui.unit.TextUnit(fs, androidx.compose.ui.unit.TextUnitType.Sp)
        }
        // Muchas pestañas (p. ej. 7 en Ajustes > Widgets): si ni con letra de 12 caben enteras, fila desplazable
        // con la letra normal. Nunca se recortan los textos.
        if (!remember(labels, avail, base, density.fontScale) { fitsAt(size.value) }) {
            androidx.compose.material3.ScrollableTabRow(selectedTabIndex = selected, edgePadding = 0.dp) {
                labels.forEachIndexed { i, l ->
                    androidx.compose.material3.Tab(selected = i == selected, onClick = { onSelect(i) },
                        text = { Text(l, style = base, maxLines = 1, softWrap = false) })
                }
            }
            return@BoxWithConstraints
        }
        androidx.compose.material3.TabRow(selectedTabIndex = selected) {
            labels.forEachIndexed { i, l ->
                androidx.compose.material3.Tab(selected = i == selected, onClick = { onSelect(i) },
                    text = { Text(l, style = base.copy(fontSize = size), maxLines = 1, softWrap = false) })
            }
        }
    }
}

// ---- Botones y accesos que se adaptan --------------------------------------------------------------

/**
 * Botones en una fila si caben enteros; si no (pantalla estrecha o letra grande del móvil), uno debajo de otro a todo el
 * ancho. Nunca se corta el texto de un botón.
 */
@Composable
fun AdaptiveButtons(modifier: Modifier = Modifier, spacing: androidx.compose.ui.unit.Dp = 8.dp, content: @Composable () -> Unit) {
    androidx.compose.ui.layout.Layout(content, modifier.fillMaxWidth()) { ms, c ->
        val gap = spacing.roundToPx()
        val max = c.maxWidth
        val wants = ms.map { it.maxIntrinsicWidth(androidx.compose.ui.unit.Constraints.Infinity) }
        val inRow = ms.size > 1 && wants.sum() + gap * (ms.size - 1) <= max
        if (inRow) {
            // Lo que sobra se reparte a partes iguales: botones del mismo peso visual sin cortar ninguno
            val extra = (max - wants.sum() - gap * (ms.size - 1)) / ms.size
            val ps = ms.mapIndexed { i, m -> val w = wants[i] + extra; m.measure(androidx.compose.ui.unit.Constraints.fixedWidth(w)) }
            val h = ps.maxOf { it.height }
            layout(max, h) { var x = 0; ps.forEach { p -> p.placeRelative(x, (h - p.height) / 2); x += p.width + gap } }
        } else {
            val ps = ms.map { it.measure(androidx.compose.ui.unit.Constraints.fixedWidth(max)) }
            val h = ps.sumOf { it.height } + gap * (ps.size - 1).coerceAtLeast(0)
            layout(max, h) { var y = 0; ps.forEach { p -> p.placeRelative(0, y); y += p.height + gap } }
        }
    }
}

/** Flecha «abrir» en la cabecera de una tarjeta (en lugar de un botón de texto que no cabe con letra grande). */
@Composable
fun CardOpen(description: String, onClick: () -> Unit) {
    IconButton(onClick = onClick) { Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, description, tint = MaterialTheme.colorScheme.primary) }
}
