package es.masoft.masupport.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.CalendarMonth
import androidx.compose.material.icons.outlined.ConfirmationNumber
import androidx.compose.material.icons.outlined.Handyman
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Today
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.navigation.NamedNavArgument
import androidx.navigation.NavBackStackEntry
import androidx.navigation.NavGraphBuilder
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import es.masoft.masupport.Graph
import es.masoft.masupport.ui.agenda.AgendaTab
import es.masoft.masupport.ui.ajustes.AjustesTab
import es.masoft.masupport.ui.asistencias.AsistenciaScreen
import es.masoft.masupport.ui.asistencias.AsistenciasTab
import es.masoft.masupport.ui.asistencias.ParteScreen
import es.masoft.masupport.ui.common.CompactBottomBar
import es.masoft.masupport.ui.common.TabDef
import es.masoft.masupport.ui.hoy.HoyTab
import es.masoft.masupport.ui.it.ActaScreen
import es.masoft.masupport.ui.it.EquipoScreen
import es.masoft.masupport.ui.it.PedidoScreen
import es.masoft.masupport.ui.tickets.TicketScreen
import es.masoft.masupport.ui.tickets.TicketsTab
import es.masoft.masupport.ui.vincular.VincularScreen

object Rutas {
    const val MAIN = "main"
    const val TICKET = "ticket/{n}"
    const val ASISTENCIA = "asistencia/{n}"
    const val PARTE = "parte/{n}"
    const val EQUIPO = "equipo/{id}?a={a}"
    const val PEDIDO = "pedido/{n}"
    const val ACTA = "acta/{id}?t={t}"
    fun ticket(n: Int) = "ticket/$n"
    fun asistencia(n: Int) = "asistencia/$n"
    fun parte(n: Int) = "parte/$n"
    fun equipo(id: String, asistencia: Int = 0) = "equipo/$id?a=$asistencia"
    fun pedido(n: Int) = "pedido/$n"
    fun acta(id: String, tipo: String) = "acta/$id?t=$tipo"
}

/** Pestañas según el rol: el personal propio ve tickets y su día; los externos, solo asistencias y agenda. */
enum class Pestana(val def: TabDef) {
    HOY(TabDef("Hoy", Icons.Outlined.Today)),
    TICKETS(TabDef("Tickets", Icons.Outlined.ConfirmationNumber)),
    ASISTENCIAS(TabDef("Asistencias", Icons.Outlined.Handyman)),
    AGENDA(TabDef("Agenda", Icons.Outlined.CalendarMonth)),
    AJUSTES(TabDef("Ajustes", Icons.Outlined.Settings)),
}

fun pestanasDe(rol: String): List<Pestana> =
    if (rol.startsWith("externo")) listOf(Pestana.ASISTENCIAS, Pestana.AGENDA, Pestana.AJUSTES) else Pestana.entries

@Composable
fun AppRoot(g: Graph, nav: NavHostController = rememberNavController(), pestana: Pestana? = null, abrir: String? = null) {
    val cuenta by g.sesion.cuenta.collectAsState()
    if (cuenta == null) {
        VincularScreen(g)
        return
    }
    LaunchedEffect(abrir) { abrir?.let { nav.navigate(it) } }
    NavHost(nav, startDestination = Rutas.MAIN) {
        pantalla(Rutas.MAIN) { Pestanas(g, nav, cuenta!!.rol, pestana) }
        pantalla(Rutas.TICKET, listOf(navArgument("n") { type = NavType.IntType })) { e -> TicketScreen(g, nav, e.arguments?.getInt("n") ?: 0) }
        pantalla(Rutas.ASISTENCIA, listOf(navArgument("n") { type = NavType.IntType })) { e -> AsistenciaScreen(g, nav, e.arguments?.getInt("n") ?: 0) }
        pantalla(Rutas.PARTE, listOf(navArgument("n") { type = NavType.IntType })) { e -> ParteScreen(g, nav, e.arguments?.getInt("n") ?: 0) }
        pantalla(Rutas.EQUIPO, listOf(navArgument("id") { type = NavType.StringType }, navArgument("a") { type = NavType.IntType; defaultValue = 0 })) { e ->
            EquipoScreen(g, nav, e.arguments?.getString("id").orEmpty(), e.arguments?.getInt("a") ?: 0) }
        pantalla(Rutas.PEDIDO, listOf(navArgument("n") { type = NavType.IntType })) { e -> PedidoScreen(g, nav, e.arguments?.getInt("n") ?: 0) }
        pantalla(Rutas.ACTA, listOf(navArgument("id") { type = NavType.StringType }, navArgument("t") { type = NavType.StringType; defaultValue = "entrega" })) { e ->
            ActaScreen(g, nav, e.arguments?.getString("id").orEmpty(), e.arguments?.getString("t") ?: "entrega") }
    }
}

@Composable
fun Pestanas(g: Graph, nav: NavHostController, rol: String, inicial: Pestana? = null) {
    val lista = pestanasDe(rol)
    var sel by rememberSaveable { mutableIntStateOf(lista.indexOf(inicial).coerceAtLeast(0)) }
    Scaffold(contentWindowInsets = WindowInsets(0), bottomBar = { CompactBottomBar(lista.map { it.def }, sel) { sel = it } }) { pad ->
        Column(Modifier.padding(pad).fillMaxSize()) {
            when (lista.getOrElse(sel) { lista.first() }) {
                Pestana.HOY -> HoyTab(g, nav)
                Pestana.TICKETS -> TicketsTab(g, nav)
                Pestana.ASISTENCIAS -> AsistenciasTab(g, nav)
                Pestana.AGENDA -> AgendaTab(g, nav)
                Pestana.AJUSTES -> AjustesTab(g)
            }
        }
    }
}

/** Pantalla encima de las pestañas, respetando la barra de navegación del móvil (lección de MAnimo 1.4.1). */
private fun NavGraphBuilder.pantalla(ruta: String, args: List<NamedNavArgument> = emptyList(), content: @Composable (NavBackStackEntry) -> Unit) =
    composable(ruta, args) { e ->
        Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).then(if (ruta == Rutas.MAIN) Modifier else Modifier.navigationBarsPadding())) { content(e) }
    }
