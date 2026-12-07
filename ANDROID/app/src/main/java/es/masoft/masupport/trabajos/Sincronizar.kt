package es.masoft.masupport.trabajos

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import es.masoft.masupport.Graph
import es.masoft.masupport.MainActivity
import es.masoft.masupport.R
import java.util.concurrent.TimeUnit

/**
 * Cada 15 minutos (con red): envía lo que quedó pendiente sin cobertura y muestra los avisos nuevos.
 * Desconexión digital (art. 88 LOPDGDD): solo se notifica lo que el servidor marca «notificar» (ya empezó la jornada
 * de la persona); lo demás se ve al abrir la app, sin sonar.
 */
class Sincronizar(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val g = Graph.get(applicationContext)
        if (g.sesion.cuenta.value == null) return Result.success()
        g.repo.enviarPendientes()
        runCatching { avisar(applicationContext, g) }
        return Result.success()
    }

    companion object {
        const val CANAL = "avisos"
        private const val PERIODICO = "masupport_sincronizar"
        private const val YA = "masupport_enviar_ya"

        private val red = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        fun programar(ctx: Context) {
            WorkManager.getInstance(ctx).enqueueUniquePeriodicWork(PERIODICO, ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<Sincronizar>(15, TimeUnit.MINUTES).setConstraints(red).build())
        }

        /** Enviar en cuanto haya red (tras guardar algo sin cobertura). */
        fun enviarYa(ctx: Context) {
            WorkManager.getInstance(ctx).enqueueUniqueWork(YA, ExistingWorkPolicy.REPLACE,
                OneTimeWorkRequestBuilder<Sincronizar>().setConstraints(red).build())
        }

        private suspend fun avisar(ctx: Context, g: Graph) {
            val avisos = g.repo.avisos().datos.avisos
            val sp = ctx.getSharedPreferences("masupport_avisos", Context.MODE_PRIVATE)
            val vistos = sp.getStringSet("vistos", emptySet()).orEmpty()
            val nuevos = avisos.filter { !it.leido && it.notificar && it.id !in vistos }
            if (nuevos.isEmpty()) return
            val permitido = ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
            if (permitido) {
                val abrir = PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                for (a in nuevos.take(5)) {
                    val n = NotificationCompat.Builder(ctx, CANAL).setSmallIcon(R.drawable.ic_stat_aviso).setContentTitle(a.titulo)
                        .setContentText(a.texto).setStyle(NotificationCompat.BigTextStyle().bigText(a.texto)).setContentIntent(abrir)
                        .setAutoCancel(true).setPriority(if (a.urgente) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT).build()
                    @Suppress("MissingPermission")
                    NotificationManagerCompat.from(ctx).notify(a.id.hashCode(), n)
                }
            }
            // Se recuerdan los últimos 200 para no repetir la notificación
            sp.edit().putStringSet("vistos", (vistos + nuevos.map { it.id }).toList().takeLast(200).toSet()).commit()
        }
    }
}
