package es.masoft.masupport

import es.masoft.masupport.core.Escaner
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Etiqueta QR del inventario (servidor 0.25.0): de la dirección de la ficha sale el id del equipo. */
class EscanerTest {
    @Test
    fun idDeLaEtiqueta() {
        val id = "3f2b6c1e-8a4d-4c1b-9e2f-0a1b2c3d4e5f"
        assertEquals(id, Escaner.idDeEquipo("https://hoteles.masupport.es/equipos/$id"))
        assertEquals(id, Escaner.idDeEquipo("  https://soporte.empresa.es/equipos/${id.uppercase()}?x=1 "))
        assertNull(Escaner.idDeEquipo("https://hoteles.masupport.es/tickets/12"))
        assertNull(Escaner.idDeEquipo("S/N 5CG4091ABC"))
        assertNull(Escaner.idDeEquipo("https://x.es/equipos/${id}extra"))
    }
}
