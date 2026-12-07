plugins {
    alias(libs.plugins.android.application) apply false
    alias(libs.plugins.kotlin.compose) apply false
    alias(libs.plugins.kotlin.serialization) apply false
    alias(libs.plugins.ksp) apply false
}

// Salida de compilación FUERA de OneDrive (igual que MASyncMov, MANote y MAVault): OneDrive marca carpetas de app/build como solo
// lectura o marcadores de nube a mitad de compilación. Misma unidad (KSP falla con "different roots" en otro disco):
// <unidad>\Temp\GradleBuild\MASUPPORT_APK\<módulo>. Se puede cambiar con la variable de entorno MASUPPORT_BUILD_DIR.
val outRoot: File? = System.getenv("MASUPPORT_BUILD_DIR")?.let(::File)
    ?: rootDir.toPath().root?.resolve("Temp")?.resolve("GradleBuild")?.resolve("MASUPPORT_APK")?.toFile()
if (outRoot != null && rootDir.absolutePath.contains("OneDrive", ignoreCase = true)) {
    allprojects { layout.buildDirectory.set(File(outRoot, if (this == rootProject) "_root" else name)) }
}
