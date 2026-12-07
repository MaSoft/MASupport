package es.masoft.masupport.net

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

/** Error con texto para la persona (lo que devuelve el servidor en «detail») y el código HTTP (0 = sin conexión). */
class ApiError(val codigo: Int, mensaje: String, val tecnico: String? = null) : Exception(mensaje) {
    val sinConexion get() = codigo == 0
    /** El servidor no reconoce el dispositivo: hay que volver a vincular. */
    val desvinculado get() = codigo == 401
}

/** Parte de un envío con archivos (parte firmado, fotos). */
class Parte(val nombre: String, val valor: String? = null, val archivo: ByteArray? = null, val nombreArchivo: String? = null, val tipo: String = "application/octet-stream")

val JSON = Json { ignoreUnknownKeys = true; explicitNulls = false; coerceInputValues = true }

/**
 * Cliente de la API /api/v1 de MASupport con HttpURLConnection (sin librerías). Siempre HTTPS en la APK de verdad
 * (network_security_config). [clave] = «Idempotency-Key»: un reintento sin cobertura no aplica nada dos veces.
 */
open class Api(private val servidor: String, private val token: String?) {

    open fun get(ruta: String): JsonElement = enviar("GET", ruta, null, null)

    open fun post(ruta: String, cuerpo: JsonObject? = null, clave: String? = null): JsonElement = enviar("POST", ruta, cuerpo?.toString(), clave)

    open fun delete(ruta: String): JsonElement = enviar("DELETE", ruta, null, null)

    open fun multipart(ruta: String, partes: List<Parte>, clave: String? = null): JsonElement {
        val limite = "----masupport" + UUID.randomUUID().toString().replace("-", "")
        val out = ByteArrayOutputStream()
        fun w(s: String) = out.write(s.toByteArray(Charsets.UTF_8))
        for (p in partes) {
            w("--$limite\r\n")
            if (p.archivo != null) {
                w("Content-Disposition: form-data; name=\"${p.nombre}\"; filename=\"${p.nombreArchivo ?: "archivo"}\"\r\nContent-Type: ${p.tipo}\r\n\r\n")
                out.write(p.archivo)
                w("\r\n")
            } else {
                w("Content-Disposition: form-data; name=\"${p.nombre}\"\r\n\r\n${p.valor.orEmpty()}\r\n")
            }
        }
        w("--$limite--\r\n")
        return abrir("POST", ruta, out.toByteArray(), "multipart/form-data; boundary=$limite", clave)
    }

    private fun enviar(metodo: String, ruta: String, cuerpo: String?, clave: String?): JsonElement =
        abrir(metodo, ruta, cuerpo?.toByteArray(Charsets.UTF_8), if (cuerpo != null) "application/json" else null, clave)

    private fun abrir(metodo: String, ruta: String, cuerpo: ByteArray?, tipo: String?, clave: String?): JsonElement {
        val url = servidor.trimEnd('/') + "/api/v1" + ruta
        if (!url.startsWith("https://") && !url.startsWith("http://")) throw ApiError(-1, "La dirección del servidor no es válida")
        val c = try { URL(url).openConnection() as HttpURLConnection } catch (e: Exception) { throw ApiError(-1, "La dirección del servidor no es válida", e.message) }
        try {
            c.requestMethod = metodo
            c.connectTimeout = 15_000
            c.readTimeout = 60_000
            c.useCaches = false
            c.setRequestProperty("Accept", "application/json")
            if (token != null) c.setRequestProperty("Authorization", "Bearer $token")
            if (clave != null) c.setRequestProperty("Idempotency-Key", clave)
            if (cuerpo != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", tipo)
                c.setFixedLengthStreamingMode(cuerpo.size)
                c.outputStream.use { it.write(cuerpo) }
            }
            val codigo = c.responseCode
            val texto = (if (codigo < 400) c.inputStream else c.errorStream)?.use { it.readBytes().toString(Charsets.UTF_8) }.orEmpty()
            if (codigo >= 400) {
                val detalle = runCatching { JSON.parseToJsonElement(texto).jsonObject["detail"]?.jsonPrimitive?.content }.getOrNull()
                throw ApiError(codigo, detalle ?: mensajeDe(codigo), "HTTP $codigo $metodo $ruta: ${texto.take(300)}")
            }
            return if (texto.isBlank()) JsonObject(emptyMap()) else JSON.parseToJsonElement(texto)
        } catch (e: ApiError) {
            throw e
        } catch (e: javax.net.ssl.SSLException) {
            throw ApiError(-2, "La conexión segura con el servidor ha fallado", e.message)
        } catch (e: IOException) {
            throw ApiError(0, "Sin conexión con el servidor. Se enviará cuando vuelva la cobertura.", e.message)
        } finally {
            c.disconnect()
        }
    }

    private fun mensajeDe(codigo: Int) = when (codigo) {
        401 -> "Este móvil ya no está vinculado. Vuelve a vincularlo."
        403 -> "No tienes permiso para esto"
        404 -> "No encontrado"
        409 -> "Esa acción no se puede hacer ahora"
        429 -> "Demasiados intentos. Espera unos minutos."
        else -> "El servidor no ha podido completar la operación (error $codigo)"
    }
}
