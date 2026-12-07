package es.masoft.masupport

import android.content.Context
import android.os.Build
import es.masoft.masupport.core.Sesion
import es.masoft.masupport.data.AppDatabase
import es.masoft.masupport.data.Repo
import es.masoft.masupport.net.Api

/** Piezas de la app (una instancia de cada una). Sin inyector, como MASyncMov: las pruebas montan las suyas. */
class Graph(val ctx: Context, val db: AppDatabase, val sesion: Sesion, apiDe: ((String, String?) -> Api)? = null) {
    val repo = if (apiDe != null) Repo(db, sesion, ctx.filesDir, apiDe) else Repo(db, sesion, ctx.filesDir)

    companion object {
        @Volatile private var instance: Graph? = null

        fun get(ctx: Context): Graph = instance ?: synchronized(this) {
            instance ?: Graph(ctx.applicationContext, AppDatabase.open(ctx.applicationContext),
                // En las pruebas del PC no existe el almacén de claves de Android
                Sesion(ctx.applicationContext, cifra = Build.FINGERPRINT != "robolectric")).also { instance = it }
        }

        fun forTests(g: Graph): Graph = g.also { instance = it }
    }
}
