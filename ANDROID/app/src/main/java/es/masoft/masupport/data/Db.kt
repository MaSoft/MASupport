package es.masoft.masupport.data

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase
import kotlinx.coroutines.flow.Flow

/** Última respuesta de cada consulta (ver sin cobertura). */
@Entity(tableName = "cache")
data class CacheEntity(@PrimaryKey val clave: String, val json: String, val ts: Long)

/**
 * Operación pendiente de enviar (hecha sin cobertura o que falló). [clave] = Idempotency-Key: el servidor no la aplica
 * dos veces. [tipo] = json | multipart. [partes] = JSON con los campos y las rutas de los archivos guardados en la app.
 */
@Entity(tableName = "operaciones")
data class OpEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val clave: String,
    val tipo: String,
    val ruta: String,
    val cuerpo: String = "",
    val partes: String = "",
    val descripcion: String,
    val creado: Long,
    val intentos: Int = 0,
    val error: String = "",
)

@Dao
interface Dao_ {
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun guardar(c: CacheEntity)
    @Query("SELECT * FROM cache WHERE clave = :clave") suspend fun cache(clave: String): CacheEntity?
    @Query("DELETE FROM cache") suspend fun vaciarCache()

    @Insert suspend fun encolar(o: OpEntity): Long
    @Query("SELECT * FROM operaciones ORDER BY id") suspend fun operaciones(): List<OpEntity>
    @Query("SELECT * FROM operaciones ORDER BY id") fun operacionesFlow(): Flow<List<OpEntity>>
    @Query("DELETE FROM operaciones WHERE id = :id") suspend fun quitar(id: Long)
    @Query("UPDATE operaciones SET intentos = intentos + 1, error = :error WHERE id = :id") suspend fun fallo(id: Long, error: String)
    @Query("DELETE FROM operaciones") suspend fun vaciarOperaciones()
}

@Database(entities = [CacheEntity::class, OpEntity::class], version = 1, exportSchema = true)
abstract class AppDatabase : RoomDatabase() {
    abstract fun dao(): Dao_

    companion object {
        fun open(ctx: Context): AppDatabase = Room.databaseBuilder(ctx, AppDatabase::class.java, "masupport.db").build()
    }
}
