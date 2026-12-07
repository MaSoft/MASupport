package es.masoft.masupport.ui.theme

import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.TopAppBarColors
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

// Azul marino Masoft (#1a3a5c) como marca; en oscuro, su version clara para contraste (como MAConta).
private val LightColors = lightColorScheme(
    primary = Color(0xFF1A3A5C),
    onPrimary = Color(0xFFFFFFFF),
    primaryContainer = Color(0xFFD3E4FA),
    onPrimaryContainer = Color(0xFF0B1F33),
    secondary = Color(0xFF2C5F8A),
    onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFDCE9F7),
    onSecondaryContainer = Color(0xFF0F2A44),
    tertiary = Color(0xFF16A34A),
    onTertiary = Color(0xFFFFFFFF),
    tertiaryContainer = Color(0xFFCFF4D8),
    onTertiaryContainer = Color(0xFF002109),
    error = Color(0xFFDC2626),
    onError = Color(0xFFFFFFFF),
    errorContainer = Color(0xFFFFDAD4),
    onErrorContainer = Color(0xFF410001),
    background = Color(0xFFF7F9FC),
    onBackground = Color(0xFF1A1A2E),
    surface = Color(0xFFF7F9FC),
    onSurface = Color(0xFF1A1A2E),
    surfaceVariant = Color(0xFFE1E5EC),
    onSurfaceVariant = Color(0xFF555B66),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    surfaceContainerLow = Color(0xFFF1F4F9),
    surfaceContainer = Color(0xFFEBEFF5),
    surfaceContainerHigh = Color(0xFFE5E9F0),
    surfaceContainerHighest = Color(0xFFDFE4EB),
    outline = Color(0xFF747B86),
    outlineVariant = Color(0xFFDDE3EA),
)

private val DarkColors = darkColorScheme(
    primary = Color(0xFF9CC4EE),
    onPrimary = Color(0xFF00325A),
    primaryContainer = Color(0xFF1E4A73),
    onPrimaryContainer = Color(0xFFD3E4FA),
    secondary = Color(0xFFB0CCEA),
    onSecondary = Color(0xFF17324D),
    secondaryContainer = Color(0xFF2C4A68),
    onSecondaryContainer = Color(0xFFDCE9F7),
    tertiary = Color(0xFF8FDA9F),
    onTertiary = Color(0xFF00390F),
    tertiaryContainer = Color(0xFF00531A),
    onTertiaryContainer = Color(0xFFCFF4D8),
    error = Color(0xFFFFB4A9),
    onError = Color(0xFF680002),
    errorContainer = Color(0xFF930003),
    onErrorContainer = Color(0xFFFFDAD4),
    background = Color(0xFF111418),
    onBackground = Color(0xFFE2E4E9),
    surface = Color(0xFF111418),
    onSurface = Color(0xFFE2E4E9),
    surfaceVariant = Color(0xFF42474E),
    onSurfaceVariant = Color(0xFFC2C7CF),
    surfaceContainerLowest = Color(0xFF0C0F13),
    surfaceContainerLow = Color(0xFF191C21),
    surfaceContainer = Color(0xFF1D2025),
    surfaceContainerHigh = Color(0xFF282B30),
    surfaceContainerHighest = Color(0xFF33363B),
    outline = Color(0xFF8C9199),
    outlineVariant = Color(0xFF42474E),
)

/** true en tema oscuro (para atenuar colores vivos). */
val LocalDarkTheme = staticCompositionLocalOf { false }

/** Colores vivos pensados para fondo claro: en oscuro se apagan un poco para no deslumbrar. */
@Composable
fun themed(c: Color): Color =
    if (!LocalDarkTheme.current) c else lerp(lerp(c, Color(0xFF7A7A7A), 0.22f), Color.Black, 0.18f)

/** Paleta para elegir el color de una categoria (validada en MAConta). */
object Palette {
    val colors: List<Int> = listOf(
        0xFF2A78D6, 0xFFEB6834, 0xFF1BAF7A, 0xFFEDA100, 0xFFE87BA4, 0xFF008300, 0xFF4A3AA7, 0xFFE34948,
        0xFF00ACC1, 0xFF6D4C41, 0xFF546E7A, 0xFFC0CA33, 0xFF8E24AA, 0xFF3949AB, 0xFFD81B60, 0xFF7CB342,
    ).map { it.toInt() }
    val holiday = Color(0xFFDC2626)
    val overdue = Color(0xFFDC2626)
    val intense = Color(0xFFE34948)
}

/** Color por defecto de lo que no tiene categoria. */
val NoCategoryColor = Color(0xFF2C5F8A)

@Composable
fun ColorDot(color: Color, size: Dp = 10.dp, modifier: Modifier = Modifier) {
    Box(modifier.size(size).clip(CircleShape).background(themed(color)))
}

/** Barras superiores con el azul marino de la marca (en oscuro, superficie elevada). */
@Composable
fun brandBarColors(): TopAppBarColors =
    if (LocalDarkTheme.current) TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)
    else TopAppBarDefaults.topAppBarColors(
        containerColor = Color(0xFF1A3A5C),
        titleContentColor = Color.White,
        navigationIconContentColor = Color.White,
        actionIconContentColor = Color.White,
        scrolledContainerColor = Color(0xFF1A3A5C),
    )

private val AppShapes = Shapes(
    extraSmall = RoundedCornerShape(6.dp),
    small = RoundedCornerShape(10.dp),
    medium = RoundedCornerShape(14.dp),
    large = RoundedCornerShape(20.dp),
    extraLarge = RoundedCornerShape(28.dp),
)

@Composable
fun MASupportTheme(darkTheme: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    CompositionLocalProvider(LocalDarkTheme provides darkTheme) {
        MaterialTheme(colorScheme = if (darkTheme) DarkColors else LightColors, shapes = AppShapes, content = content)
    }
}
