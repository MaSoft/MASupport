package es.masoft.masupport

import android.app.Application
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.unit.IntSize
import androidx.test.core.app.ApplicationProvider
import es.masoft.masupport.core.Fotos
import es.masoft.masupport.data.Hecho
import es.masoft.masupport.data.QrVinculo
import es.masoft.masupport.net.ApiError
import es.masoft.masupport.ui.common.EstadoFirma
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.ByteArrayOutputStream

/** Sin cobertura: lo hecho se guarda en orden y se envía una sola vez al volver la red; caché para ver sin red. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class)
class RepoTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()

    @Test fun sinCoberturaSeGuardaYSeEnviaUnaVez() = runBlocking {
        val api = FakeApi()
        val g = montar(ctx, api)
        api.sinRed = true
        assertEquals(Hecho.Pendiente, g.repo.accion("/asistencias/3/llegada", buildJsonObject { put("momento", g.repo.ahoraIso()) }, "llegada"))
        assertEquals(Hecho.Pendiente, g.repo.parte(3, mapOf("trabajo" to "Hecho", "firmante" to "Cliente"), emptyList(), byteArrayOf(1, 2, 3)))
        assertEquals(2, g.db.dao().operaciones().size)
        assertEquals(2, g.repo.enviarPendientes())      // sigue sin red: no se pierde nada
        api.sinRed = false
        assertEquals(0, g.repo.enviarPendientes())
        assertEquals(listOf("/asistencias/3/llegada", "/asistencias/3/parte"), api.enviados.map { it.first })   // en orden
        assertEquals(0, g.repo.enviarPendientes())
        assertEquals(2, api.enviados.size)              // no se repite
        assertTrue("los archivos del parte se borran tras enviarlo", java.io.File(ctx.filesDir, "pendientes").listFiles().orEmpty().isEmpty())
    }

    @Test fun conCoberturaSeEnviaAlMomento() = runBlocking {
        val api = FakeApi()
        val g = montar(ctx, api)
        assertEquals(Hecho.Enviado, g.repo.accion("/tickets/7/estado", buildJsonObject { put("estado", "resuelto") }, "estado"))
        assertTrue(g.db.dao().operaciones().isEmpty())
        assertNotNull(api.enviados.single().second)     // con clave de idempotencia
    }

    @Test fun sinRedSeVeLaCache() = runBlocking {
        val api = FakeApi()
        val g = montar(ctx, api)
        val primero = g.repo.tickets("mios")
        assertTrue(!primero.deCache && primero.datos.tickets.isNotEmpty())
        api.sinRed = true
        val luego = g.repo.tickets("mios")
        assertTrue(luego.deCache)
        assertEquals(primero.datos.tickets.size, luego.datos.tickets.size)
    }

    @Test fun direccionDelServidorSoloHttps() {
        val g = montar(ctx, FakeApi())
        assertEquals("https://soporte.empresa.es", g.repo.servidorValido("soporte.empresa.es/"))
        // La versión de pruebas permite http (servidor del PC); la de verdad no (BuildConfig.DEBUG = false)
        runCatching { g.repo.servidorValido("ftp://x") }.exceptionOrNull().let { assertTrue(it is ApiError) }
    }

    @Test fun qrDeOtraAppSeRechaza() = runBlocking {
        val g = montar(ctx, FakeApi(), vinculado = false)
        val e = runCatching { g.repo.vincularQr(QrVinculo(masupport = 0, url = "https://x.es", codigo = "abc"), "Móvil") }.exceptionOrNull()
        assertTrue(e is ApiError)
        val c = g.repo.vincularQr(QrVinculo(1, "https://soporte.prueba.es", "codigo"), "Móvil")
        assertEquals("Ana Rodríguez", c.nombre)
        assertNotNull(g.sesion.cuenta.value)
    }

    @Test fun firmaEnPng() {
        val f = EstadoFirma()
        assertNull(f.png())
        f.tamano = IntSize(300, 120)
        f.trazos.add(androidx.compose.runtime.mutableStateListOf(Offset(10f, 10f), Offset(150f, 60f), Offset(290f, 100f)))
        val png = f.png()!!
        val bmp = BitmapFactory.decodeByteArray(png, 0, png.size)
        assertEquals(600, bmp.width)
        assertEquals(240, bmp.height)
    }

    @Test fun fotoReducidaAJpeg() {
        val grande = Bitmap.createBitmap(3200, 2400, Bitmap.Config.ARGB_8888)
        val png = ByteArrayOutputStream().use { grande.compress(Bitmap.CompressFormat.PNG, 100, it); it.toByteArray() }
        val jpg = Fotos.preparar(png)!!
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(jpg, 0, jpg.size, o)
        assertTrue(maxOf(o.outWidth, o.outHeight) <= 1600)
        assertEquals(0xFF.toByte(), jpg[0]); assertEquals(0xD8.toByte(), jpg[1])   // JPEG
    }
}
