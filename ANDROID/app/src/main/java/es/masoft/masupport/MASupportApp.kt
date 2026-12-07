package es.masoft.masupport

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import es.masoft.masupport.trabajos.Sincronizar

class MASupportApp : Application() {
    override fun onCreate() {
        super.onCreate()
        getSystemService(NotificationManager::class.java)?.createNotificationChannel(
            NotificationChannel(Sincronizar.CANAL, "Avisos de MASupport", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Tickets asignados, asistencias y citas"
            })
        Sincronizar.programar(this)
    }
}
