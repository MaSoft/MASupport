package es.masoft.masupport

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import es.masoft.masupport.ui.AppRoot
import es.masoft.masupport.ui.theme.MASupportTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT))
        super.onCreate(savedInstanceState)
        val g = Graph.get(this)
        setContent {
            val tema by g.sesion.tema.collectAsState()
            val oscuro = when (tema) { 1 -> false; 2 -> true; else -> isSystemInDarkTheme() }
            MASupportTheme(darkTheme = oscuro) { AppRoot(g) }
        }
    }
}
