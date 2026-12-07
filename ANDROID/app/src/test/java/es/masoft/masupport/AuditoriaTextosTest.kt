package es.masoft.masupport

import android.app.Application
import android.content.Context
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import androidx.test.core.app.ApplicationProvider
import es.masoft.masupport.ui.common.PREVIEW_TAG
import es.masoft.masupport.ui.theme.MASupportTheme
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Auditoría de textos (como MASyncMov y MAnimo): cada pantalla en 360 dp y 411 dp con la letra al 100 %, 130 % y 150 %.
 * Falla si un texto de la interfaz sale con «…», recortado, partido a mitad de palabra o diminuto. Los datos del
 * usuario (asuntos, nombres, mensajes) llevan PREVIEW_TAG y pueden acabar en «…».
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class, qualifiers = "es-rES-w420dp-h900dp-xxhdpi")
class AuditoriaTextosTest(private val indice: Int) {
    @get:Rule val compose = createComposeRule()

    private data class Cfg(val ancho: Int, val letra: Float) { override fun toString() = "${ancho}dp/letra ${(letra * 100).toInt()}%" }
    private val cfgs = listOf(Cfg(360, 1f), Cfg(360, 1.3f), Cfg(360, 1.5f), Cfg(411, 1f), Cfg(411, 1.3f), Cfg(411, 1.5f))

    private fun problemas(): List<String> {
        val out = mutableListOf<String>()
        fun recorrer(n: SemanticsNode) {
            val texto = n.config.getOrNull(SemanticsProperties.Text)?.joinToString(" ") { it.text }
            val get = n.config.getOrNull(SemanticsActions.GetTextLayoutResult)
            val datos = n.config.getOrNull(SemanticsProperties.TestTag) == PREVIEW_TAG
            if (texto != null && texto.isNotBlank() && get != null && !datos) {
                val rs = mutableListOf<TextLayoutResult>()
                get.action?.invoke(rs)
                rs.firstOrNull()?.let { r ->
                    val b = n.size
                    val ult = r.lineCount - 1
                    val cortado = ult >= 0 && r.getLineEnd(ult, visibleEnd = true) < r.layoutInput.text.trimEnd().length
                    val ancho = (0..ult).any { r.getLineRight(it) - r.getLineLeft(it) > r.size.width + 2f }
                    val alto = r.size.height > b.height + 2 && b.height > 0
                    val anchoCaja = r.size.width > b.width + 2 && b.width > 0
                    val puntos = (0..ult).any { r.isLineEllipsized(it) }
                    val raw = r.layoutInput.text.text
                    val partida = (0 until ult).any { i -> val e = r.getLineEnd(i)
                        e in 1 until raw.length && !raw[e - 1].isWhitespace() && !raw[e].isWhitespace() && raw[e - 1] != '-' && raw[e - 1] != '/' }
                    val fs = r.layoutInput.style.fontSize
                    val diminuta = fs.isSp && fs.value < 11f
                    if (puntos || cortado || ancho || alto || anchoCaja || diminuta || partida) {
                        out += "«${texto.take(60)}» " + listOfNotNull(if (puntos) "con …" else null, if (cortado && !puntos) "no se ve entero" else null,
                            if (ancho) "se sale de ancho" else null, if (alto) "cortado por abajo" else null, if (anchoCaja) "cortado de ancho" else null,
                            if (diminuta) "letra diminuta (${fs.value} sp)" else null, if (partida) "palabra partida" else null).joinToString(", ")
                    }
                }
            }
            n.children.forEach { recorrer(it) }
        }
        compose.onAllNodes(isRoot(), useUnmergedTree = true).fetchSemanticsNodes().forEach { recorrer(it) }
        return out
    }

    @Test fun auditar() {
        val ctx = ApplicationProvider.getApplicationContext<Context>()
        val c = casos(ctx)[indice]
        var cfg by mutableStateOf(cfgs.first())
        compose.setContent {
            val d = LocalDensity.current
            val fija = androidx.compose.runtime.remember(d.density, cfg.letra) { Density(d.density, cfg.letra) }
            CompositionLocalProvider(LocalDensity provides fija) { MASupportTheme { Box(Modifier.requiredSize(cfg.ancho.dp, 780.dp)) { c.contenido() } } }
        }
        compose.asentar()
        compose.tocar(c)
        val todo = mutableListOf<String>()
        for (k in cfgs) { cfg = k; compose.asentar(); problemas().forEach { todo += "${c.nombre} · $k · $it" } }
        val informe = todo.distinct()
        if (informe.isNotEmpty()) println("AUDITORIA\n" + informe.joinToString("\n"))
        assertTrue("Textos cortados en ${c.nombre}:\n" + informe.joinToString("\n"), informe.isEmpty())
    }

    companion object {
        @JvmStatic
        @ParameterizedRobolectricTestRunner.Parameters(name = "{0}")
        fun params(): List<Array<Any>> = (0 until CapturasTest.TOTAL).map { arrayOf<Any>(it) }
    }
}
