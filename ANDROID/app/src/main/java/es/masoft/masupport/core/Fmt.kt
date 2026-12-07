package es.masoft.masupport.core

import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.TextStyle
import java.util.Locale

/** Fechas DD/MM/YYYY y hora aparte (convención de todas las apps Masoft) y tamaños. */
object Fmt {
    private val ES = Locale("es", "ES")
    private val DATE = DateTimeFormatter.ofPattern("dd/MM/yyyy")
    private val TIME = DateTimeFormatter.ofPattern("HH:mm")
    private val zone: ZoneId get() = ZoneId.systemDefault()

    fun dateTime(ts: Long): LocalDateTime = LocalDateTime.ofInstant(Instant.ofEpochMilli(ts), zone)

    fun date(d: LocalDate): String = d.format(DATE)
    fun date(ts: Long): String = dateTime(ts).toLocalDate().format(DATE)
    fun time(t: LocalTime): String = t.format(TIME)
    fun time(ts: Long): String = dateTime(ts).toLocalTime().format(TIME)
    fun weekdayShort(d: LocalDate): String = d.dayOfWeek.getDisplayName(TextStyle.SHORT, ES).trimEnd('.')

    /** «Hoy 10:32», «Ayer 18:05», «Mañana 03:00» o «12/10/2026 10:32». */
    fun whenShort(ts: Long, today: LocalDate = LocalDate.now()): String {
        val dt = dateTime(ts)
        val d = dt.toLocalDate()
        val day = when (d) { today -> "Hoy"; today.minusDays(1) -> "Ayer"; today.plusDays(1) -> "Mañana"; else -> date(d) }
        return "$day ${dt.toLocalTime().format(TIME)}"
    }

    fun size(b: Long): String = when {
        b < 0 -> ""
        b < 1024 -> "$b B"
        b < 1024 * 1024 -> "%.0f KB".format(ES, b / 1024.0)
        b < 1024L * 1024 * 1024 -> "%.1f MB".format(ES, b / 1024.0 / 1024.0)
        else -> "%.2f GB".format(ES, b / 1024.0 / 1024.0 / 1024.0)
    }

    fun duration(ms: Long): String {
        val s = ms / 1000
        return if (s >= 3600) "%d h %02d min".format(s / 3600, (s % 3600) / 60) else "%d:%02d".format(s / 60, s % 60)
    }

    /** «cada 15 minutos», «cada 2 horas», «cada día». */
    fun every(min: Int): String = when {
        min < 60 -> "cada $min minutos"
        min == 60 -> "cada hora"
        min % 1440 == 0 -> if (min == 1440) "cada día" else "cada ${min / 1440} días"
        min % 60 == 0 -> "cada ${min / 60} horas"
        else -> "cada $min minutos"
    }
}
