package es.masoft.masupport

import android.app.Application
import android.content.Context
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.Density
import androidx.test.core.app.ApplicationProvider
import com.github.takahirom.roborazzi.captureScreenRoboImage
import es.masoft.masupport.ui.theme.MASupportTheme
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** Capturas de TODAS las pantallas: claro, oscuro y letra al 130 %. Carpeta: MASUPPORT_SHOTS. */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class, qualifiers = "es-rES-w360dp-h780dp-xxhdpi")
class CapturasTest(private val indice: Int, private val variante: String) {
    @get:Rule val compose = createComposeRule()
    private val dir = File(System.getProperty("masupport.shots") ?: "build/shots").apply { mkdirs() }

    @Test fun captura() {
        val ctx = ApplicationProvider.getApplicationContext<Context>()
        val c = casos(ctx)[indice]
        compose.setContent {
            val d = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(d.density, if (variante == "letra130") 1.3f else 1f)) {
                MASupportTheme(darkTheme = variante == "oscuro") { c.contenido() }
            }
        }
        compose.asentar()
        compose.tocar(c)
        captureScreenRoboImage(File(dir, "${c.nombre}_$variante.png").path)
    }

    companion object {
        const val TOTAL = 40

        @JvmStatic
        @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-{1}")
        fun params(): List<Array<Any>> = (0 until TOTAL).flatMap { i -> listOf("claro", "oscuro", "letra130").map { arrayOf<Any>(i, it) } }
    }
}
