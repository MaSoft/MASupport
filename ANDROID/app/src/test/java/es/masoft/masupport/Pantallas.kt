package es.masoft.masupport

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.test.hasScrollToNodeAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.ComposeContentTestRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performScrollToNode
import androidx.navigation.compose.rememberNavController
import androidx.room.Room
import es.masoft.masupport.core.Cuenta
import es.masoft.masupport.core.Sesion
import es.masoft.masupport.data.AppDatabase
import es.masoft.masupport.ui.AppRoot
import es.masoft.masupport.ui.Pestana
import es.masoft.masupport.ui.Rutas

/** Una pantalla para capturas y auditoría: nombre, qué tocar antes (texto o descripción) y el contenido. */
class Caso(val nombre: String, val toques: List<String> = emptyList(), val descripcion: String? = null, val contenido: @Composable () -> Unit)

/** Monta la app con el servidor falso. */
fun montar(ctx: Context, api: FakeApi, vinculado: Boolean = true): Graph {
    val db = Room.inMemoryDatabaseBuilder(ctx, AppDatabase::class.java).allowMainThreadQueries().build()
    val sesion = Sesion(ctx, cifra = false)
    if (vinculado) sesion.guardar(Cuenta("https://soporte.prueba.es", "mas_ab12cd34_secreto", if (api.externo) "Sergio Gil" else "Ana Rodríguez",
        if (api.externo) "externo_tecnico" else "tecnico")) else sesion.olvidar()
    return Graph.forTests(Graph(ctx, db, sesion) { _, _ -> api })
}

/** TODAS las pantallas (la misma lista para capturas y para la auditoría de textos). */
fun casos(ctx: Context): List<Caso> {
    fun app(api: FakeApi = FakeApi(), vinculado: Boolean = true, pestana: Pestana? = null, abrir: String? = null): @Composable () -> Unit = {
        val g = remember(api) { montar(ctx, api, vinculado) }
        AppRoot(g, rememberNavController(), pestana, abrir)
    }
    return listOf(
        Caso("01_vincular", contenido = app(vinculado = false)),
        Caso("02_vincular_correo", listOf("Entrar con correo"), contenido = app(vinculado = false)),
        Caso("03_hoy", contenido = app(pestana = Pestana.HOY)),
        Caso("04_tickets", contenido = app(pestana = Pestana.TICKETS)),
        Caso("05_ticket", contenido = app(abrir = Rutas.ticket(7))),
        Caso("06_ticket_responder", listOf("Responder"), contenido = app(abrir = Rutas.ticket(7))),
        Caso("07_ticket_estado", descripcion = "Más", toques = listOf("Cambiar el estado"), contenido = app(abrir = Rutas.ticket(7))),
        Caso("08_asistencias", contenido = app(pestana = Pestana.ASISTENCIAS)),
        Caso("09_asistencia_propuesta", contenido = app(abrir = Rutas.asistencia(5))),
        Caso("10_asistencia_aceptada", contenido = app(abrir = Rutas.asistencia(3))),
        Caso("11_asistencia_en_curso", contenido = app(abrir = Rutas.asistencia(2))),
        Caso("12_asistencia_terminada", contenido = app(abrir = Rutas.asistencia(4))),
        Caso("13_parte", contenido = app(abrir = Rutas.parte(2))),
        Caso("14_agenda", contenido = app(pestana = Pestana.AGENDA)),
        Caso("15_ajustes", contenido = app(pestana = Pestana.AJUSTES)),
        Caso("16_ajustes_cuenta", listOf("Mi cuenta"), contenido = app(pestana = Pestana.AJUSTES)),
        Caso("17_ajustes_pendientes", listOf("Pendiente de enviar"), contenido = app(pestana = Pestana.AJUSTES)),
        Caso("18_ajustes_tema", listOf("Apariencia"), contenido = app(pestana = Pestana.AJUSTES)),
        Caso("19_externo_asistencias", contenido = app(FakeApi(externo = true))),
        Caso("20_vacio_tickets", contenido = app(FakeApi(vacio = true), pestana = Pestana.TICKETS)),
        Caso("21_vacio_asistencias", contenido = app(FakeApi(vacio = true), pestana = Pestana.ASISTENCIAS)),
        Caso("22_vacio_agenda", contenido = app(FakeApi(vacio = true), pestana = Pestana.AGENDA)),
        Caso("23_sin_red", contenido = app(FakeApi(sinRed = true), pestana = Pestana.TICKETS)),
        Caso("24_hoy_sin_crono", contenido = app(FakeApi(conCrono = false), pestana = Pestana.HOY)),
        Caso("25_desvincular", listOf("Desvincular este móvil"), contenido = app(pestana = Pestana.AJUSTES)),
        Caso("26_equipo_configuracion", contenido = app(abrir = Rutas.equipo("e2", 2))),
        Caso("27_pedido_recibir", contenido = app(abrir = Rutas.pedido(2))),
        Caso("28_anadir_equipo", listOf("Añadir un equipo", "Portátil"), contenido = app(abrir = Rutas.asistencia(2))),
        Caso("29_papel_equipo", listOf("Añadir un equipo", "Portátil", "Portátil HP ProBook 440 G8 · S/N 5CD1234XYZ"), contenido = app(abrir = Rutas.asistencia(2))),
        Caso("30_equipo_plantilla", listOf("Empezar una configuración"), contenido = app(abrir = Rutas.equipo("e2", 2))),
        Caso("31_hoy_pregunta_fichar", contenido = app(FakeApi(jornada = "fuera", fichadoHoy = false), pestana = Pestana.HOY)),
        Caso("32_hoy_sin_fichar_con_crono", contenido = app(FakeApi(jornada = "fuera"), pestana = Pestana.HOY)),
        Caso("33_hoy_fichaje_en_pausa", contenido = app(FakeApi(jornada = "en_pausa"), pestana = Pestana.HOY)),
        Caso("34_ticket_crono_pausado", contenido = app(FakeApi(cronoPausado = true), abrir = Rutas.ticket(7))),
        Caso("35_hoy_finalizar_jornada", listOf("Finalizar"), contenido = app(pestana = Pestana.HOY)),
        Caso("36_ticket_motivo", descripcion = "Más", toques = listOf("Cambiar el estado", "Esperando a un tercero"), contenido = app(abrir = Rutas.ticket(7))),
        Caso("37_ticket_resolver", descripcion = "Más", toques = listOf("Cambiar el estado", "Resuelto", "Enviar un resumen del trabajo"), contenido = app(abrir = Rutas.ticket(7))),
        Caso("38_tickets_destacados", listOf("Destacados"), contenido = app(pestana = Pestana.TICKETS)),
        Caso("39_ticket_destacar", descripcion = "Más", toques = listOf("Editar destacado"), contenido = app(abrir = Rutas.ticket(7))),
        Caso("40_ticket_escalar", descripcion = "Más", toques = listOf("Escalar a coordinación"), contenido = app(FakeApi(escalado = false), abrir = Rutas.ticket(7))),
    )
}

@Composable
private fun <T> remember(key: Any, calc: () -> T): T = androidx.compose.runtime.remember(key, calc)

/** Toca lo que pide el caso (por texto, en orden; si está más abajo, se desplaza antes). */
fun ComposeContentTestRule.tocar(c: Caso) {
    c.descripcion?.let { onAllNodesWithContentDescription(it)[0].performClick(); asentar() }
    c.toques.forEach { t ->
        // La pantalla carga en otro hilo: con el equipo cargado 5 × 120 ms no bastaban (fallaba a ratos «Finalizar»)
        runCatching { waitUntil(5_000) { onAllNodesWithText(t).fetchSemanticsNodes().isNotEmpty() } }
        if (onAllNodesWithText(t).fetchSemanticsNodes().isEmpty())
            runCatching { onAllNodes(hasScrollToNodeAction())[0].performScrollToNode(hasText(t)); asentar() }
        onAllNodesWithText(t).let { n -> n[n.fetchSemanticsNodes().size - 1] }.also { runCatching { it.performScrollTo() }; asentar() }.performClick()
        asentar()
    }
}

/** Espera a que terminen las cargas (otro hilo). */
fun ComposeContentTestRule.asentar() {
    repeat(5) { waitForIdle(); Thread.sleep(120); org.robolectric.shadows.ShadowLooper.idleMainLooper() }
    waitForIdle()
}
