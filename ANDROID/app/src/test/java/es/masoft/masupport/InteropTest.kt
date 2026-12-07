package es.masoft.masupport

import android.app.Application
import android.content.Context
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.unit.IntSize
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import es.masoft.masupport.core.Sesion
import es.masoft.masupport.data.AppDatabase
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.ui.common.EstadoFirma
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Contra el servidor REAL de desarrollo con los datos de demostración (MASUPPORT_SERVIDOR=http://localhost:8765 y
 * MASUPPORT_ASISTENCIA=número de una asistencia aceptada de ana@demo.es). Sin esas variables no se ejecuta.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class)
class InteropTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private val servidor = System.getenv("MASUPPORT_SERVIDOR")

    @Test fun recorridoReal() = runBlocking {
        assumeTrue("Sin servidor de desarrollo", servidor != null)
        val db = Room.inMemoryDatabaseBuilder(ctx, AppDatabase::class.java).allowMainThreadQueries().build()
        val g = Graph.forTests(Graph(ctx, db, Sesion(ctx, cifra = false)))
        val c = g.repo.entrar(servidor!!, "ana@demo.es", "Demo-MASupport-2026", null, "Prueba Robolectric")
        assertEquals("tecnico", c.rol)
        val yo = g.repo.yo().datos
        assertEquals("Ana Rodríguez", yo.nombre)
        val mios = g.repo.tickets("mios").datos.tickets
        assertTrue(mios.isNotEmpty())
        val n = mios.first().numero
        assertEquals(Hecho.Enviado, g.repo.accion("/cronometro/iniciar", buildJsonObject { put("ticket", n); put("momento", g.repo.ahoraIso()) }, "crono"))
        assertEquals(n, g.repo.yo().datos.cronometro?.ticket)
        assertEquals(Hecho.Enviado, g.repo.accion("/cronometro/parar", buildJsonObject { put("momento", g.repo.ahoraIso()) }, "parar"))
        assertEquals(Hecho.Enviado, g.repo.accion("/tickets/$n/mensajes", buildJsonObject { put("texto", "Nota desde la prueba de la APK"); put("interno", true) }, "nota"))
        assertTrue(g.repo.ticket(n).datos.mensajes.any { it.texto == "Nota desde la prueba de la APK" })
        // Gestión IT: el pedido que solicitó y el equipo recibido con él (demo).
        val p = g.repo.pedido(1).datos
        assertEquals(1, p.numero)
        assertTrue(p.lineas.isNotEmpty())
        g.repo.asistencias().datos.asistencias.forEach { g.repo.asistencia(it.numero) }
        System.getenv("MASUPPORT_ASISTENCIA")?.toIntOrNull()?.let { a ->
            assertEquals(Hecho.Enviado, g.repo.accion("/asistencias/$a/llegada", buildJsonObject { put("momento", g.repo.ahoraIso()) }, "llegada"))
            val firma = EstadoFirma().apply { tamano = IntSize(300, 120); trazos.add(androidx.compose.runtime.mutableStateListOf(Offset(10f, 60f), Offset(150f, 20f), Offset(290f, 90f))) }
            assertEquals(Hecho.Enviado, g.repo.parte(a, mapOf("trabajo" to "Revisión desde la APK", "materiales" to "", "minutos" to "25", "firmante" to "Cliente de prueba"),
                emptyList(), firma.png()))
            assertEquals("terminada", g.repo.asistencia(a).datos.estado)
        }
        g.repo.desvincular()
    }
}
