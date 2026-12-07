package es.masoft.masupport.core

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Servidor, token del dispositivo y datos de la persona vinculada. */
data class Cuenta(val servidor: String, val token: String, val nombre: String, val rol: String)

/**
 * La cuenta vinculada se guarda CIFRADA con una clave AES-256-GCM del almacén de claves de Android (no se puede sacar del
 * móvil). Sin la clave (otro móvil, copia de seguridad) el token no sirve de nada. Si el cifrado falla, no se guarda.
 */
class Sesion(ctx: Context, private val cifra: Boolean = true) {
    private val sp = ctx.getSharedPreferences("masupport_cuenta", Context.MODE_PRIVATE)
    private val _cuenta = MutableStateFlow(leer())
    val cuenta: StateFlow<Cuenta?> = _cuenta

    /** 0 = como el sistema, 1 = claro, 2 = oscuro. */
    private val _tema = MutableStateFlow(sp.getInt(K_TEMA, 0))
    val tema: StateFlow<Int> = _tema
    fun setTema(v: Int) { sp.edit().putInt(K_TEMA, v).commit(); _tema.value = v }

    fun guardar(c: Cuenta) {
        val datos = listOf(c.servidor, c.token, c.nombre, c.rol).joinToString("\u001F")
        sp.edit().putString(K_CUENTA, if (cifra) cifrar(datos) else datos).commit()
        _cuenta.value = c
    }

    fun olvidar() {
        sp.edit().remove(K_CUENTA).commit()
        _cuenta.value = null
    }

    private fun leer(): Cuenta? {
        val v = sp.getString(K_CUENTA, null) ?: return null
        val claro = if (cifra) runCatching { descifrar(v) }.getOrNull() ?: return null else v
        val p = claro.split("\u001F")
        return if (p.size == 4) Cuenta(p[0], p[1], p[2], p[3]) else null
    }

    private fun clave(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getEntry(ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build())
        return gen.generateKey()
    }

    private fun cifrar(texto: String): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, clave()) }
        val sal = c.doFinal(texto.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(c.iv, Base64.NO_WRAP) + ":" + Base64.encodeToString(sal, Base64.NO_WRAP)
    }

    private fun descifrar(v: String): String {
        val (iv, datos) = v.split(":", limit = 2).let { Base64.decode(it[0], Base64.NO_WRAP) to Base64.decode(it[1], Base64.NO_WRAP) }
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.DECRYPT_MODE, clave(), GCMParameterSpec(128, iv)) }
        return String(c.doFinal(datos), Charsets.UTF_8)
    }

    private companion object {
        const val K_CUENTA = "cuenta"
        const val K_TEMA = "tema"
        const val ALIAS = "masupport_cuenta_v1"
    }
}
