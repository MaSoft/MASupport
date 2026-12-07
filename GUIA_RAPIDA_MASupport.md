# MASupport en 5 minutos

Guía rápida para presentar cómo está montado. Versión del servidor: **0.19.6** · app móvil: **0.7.0** (la 0.8.0, sin compilar) · 18/10/2026.

---

## Qué es, en una frase

Un **portal de soporte informático tipo Freshdesk**, multiempresa: cada empresa de soporte tiene su dominio, su equipo, sus clientes y sus tickets, totalmente separados del resto. Incluye además la parte de **campo**: asistencias con parte firmado, kilómetros, inventario de equipos, pedidos, control horario y una **app Android** para los técnicos.

---

## Las piezas (de un vistazo)

```
  Navegador (equipo y clientes)          App Android (técnicos)
            │  HTTPS                              │  HTTPS (API /api/v1)
            ▼                                     ▼
   ┌──────────────── Caddy ────────────────┐   ← certificados HTTPS automáticos (Let's Encrypt)
   └───────────────────┬───────────────────┘
                       ▼
   ┌──────── app (FastAPI + Jinja + htmx) ─┐   ← la web y la API
   │  trabajos (proceso en segundo plano)   │   ← lee correo, plazos, avisos, informes…
   └───────┬───────────────────┬───────────┘
           ▼                   ▼
     PostgreSQL 16           Redis               ← datos / límites de intentos
     (con seguridad por filas)
```

Todo corre en **Docker** (Docker Compose) en el **VPS** (203.0.113.10). El VPS lo compartimos con MADeCa y un solo Caddy reparte por dominio.

---

## Lenguajes y tecnologías

| Parte | Con qué está hecho | Para qué |
|---|---|---|
| **Servidor** | **Python 3.12** + **FastAPI** | La aplicación web y la API del móvil |
| **Pantallas** | **HTML con plantillas Jinja2**, **htmx** y algo de **JavaScript** propio, **CSS** propio | Web rápida sin frameworks pesados; tema claro/oscuro; se adapta al móvil |
| **Base de datos** | **PostgreSQL 16** + **SQLAlchemy 2** (ORM) + **Alembic** (migraciones) | Datos, con aislamiento por empresa dentro de la propia base de datos |
| **Caché / límites** | **Redis** | Frena los ataques de fuerza bruta (límite de intentos por IP) |
| **App móvil** | **Kotlin** + **Jetpack Compose** (Android) | App de los técnicos: tickets, asistencias, parte con firma, cronómetro |
| **Despliegue** | **Docker / Docker Compose**, **Caddy**, scripts **Bash** (.sh) | Instalar, actualizar, copias de seguridad |
| **Herramientas en Windows** | Scripts **.bat** | Subir al servidor y lanzar tareas con doble clic |
| **Documentos** | **reportlab** (PDF), **openpyxl** (Excel) | Partes firmados, informes, exportaciones |
| **Pruebas** | **pytest** contra PostgreSQL real (en Docker) | 183 pruebas automáticas; se pasan todas antes de cada versión |

**Integraciones:**
- **Microsoft 365 / Graph:** buzones de correo, «Entrar con Microsoft» (Entra ID) e importación de equipos desde Intune.
- **IMAP/SMTP:** cualquier otro correo, por ejemplo el de su hosting.
- **Importación** desde Freshdesk, Zendesk, Jira, GLPI…
- **Asistente de IA** opcional (Anthropic, OpenAI o Azure), siempre como sugerencia y con anonimización.

---

## Cómo se separan las empresas (lo que más pregunta la gente)

Doble barrera:
1. **En el código:** toda consulta filtra por la empresa (`tenant_id`).
2. **En la propia base de datos:** *Row Level Security* de PostgreSQL. Aunque hubiera un fallo en el código, la base de datos no devuelve filas de otra empresa. La aplicación se conecta con un usuario sin privilegios para saltárselo.

Además, dentro de cada empresa, **cada rol ve solo lo suyo**, y se comprueba en el servidor, no solo escondiendo botones:

| Rol | Qué ve y qué hace |
|---|---|
| **Administrador** | Lo ve y lo hace todo dentro de su empresa |
| **Coordinador** | Ve todo el equipo, reparte y reasigna tickets |
| **Supervisor** | Sus grupos |
| **Técnico** | Lo asignado a él |
| **Administración** | Solo pedidos (y los kilómetros) |
| **Subcontratas** | Sus asistencias, nada más |
| **IT interino del cliente** | Consulta y notas de su empresa |
| **Clientes** | Sus solicitudes en el portal |

Por encima de todos está el **superadministrador** de la instalación, en `/plataforma`, con doble factor obligatorio. Da de alta empresas y ve recuentos, **nunca el contenido de los tickets**.

---

## Seguridad en corto

- Contraseñas con **bcrypt**, bloqueo tras 5 fallos y límite por IP.
- **Doble factor** (TOTP, con «confiar en este dispositivo»).
- Protección **CSRF** en todos los formularios, **CSP** estricta (sin scripts incrustados) y cookies seguras (`__Host-`).
- Los secretos guardados (claves de buzones, Microsoft, Intune) van **cifrados** (Fernet). Ninguna contraseña está escrita en el código.
- **Auditoría** de todo lo sensible.
- **Copias diarias cifradas** con *age* (la clave privada está fuera del servidor) y 14 días de retención.
- Revisión de seguridad hecha el 18/10/2026: aislamiento comprobado con 11 perfiles contra todos los tickets, sin fugas. Dependencias revisadas con *pip-audit*, limpias.
- Normativa revisada y citada en el código: RGPD, LOPDGDD, LSSI, eIDAS (firma del parte) y Estatuto de los Trabajadores (registro de jornada).

---

## Dónde está cada cosa

| Carpeta | Qué hay |
|---|---|
| `LAUNCHER\SCRIPTS\MASUPPORT` | **Desarrollo** (con Git). Aquí se programa. |
| `_TEMP\MASupport` | **Pruebas**: copia que se actualiza desde desarrollo. Desde aquí se sube al servidor. |
| `servidor\` | La aplicación (Python): `app\` (rutas, servicios, plantillas), `migrations\` (cambios de la base de datos), `scripts\` (demo, utilidades), `tests\` (pruebas) |
| `ANDROID\` | La app móvil (Kotlin) |
| `despliegue\` | Docker Compose, Caddy y los scripts del servidor (instalar, copias, restaurar, reiniciar demo) |
| `paquete\` / `INSTALL\` | Paquete para instalar desde cero en cualquier Linux (también sin internet) o en Windows con WSL2 |
| `docs\legal\` | Borradores legales: contrato de encargado (art. 28 RGPD), registro de actividades y privacidad |
| `manual_*.html` | Manuales: general (con IT interno en el 11.5), y por perfil de multiempresa: técnico, supervisión y coordinación (`manual_coordinacion`), Administración (`manual_administracion`), administrador y usuarios (`manual_cliente`); además, superadministrador |
| `ficha_MASupport.html` | Ficha resumen del proyecto |

---

## Los .bat (doble clic desde la carpeta de pruebas)

| Script | Qué hace |
|---|---|
| `SUBIR_AL_SERVIDOR.bat` | Empaqueta, sube al VPS y actualiza. Las migraciones de la base de datos se aplican solas. |
| `REINICIAR_DEMO.bat` | Borra y vuelve a cargar la empresa de pruebas con datos de todo tipo (hace copia antes y pide confirmar) |
| `CARGAR_DEMO.bat` | Carga la demo en una empresa existente o crea una nueva (nombre, una palabra → `palabra.masupport.es`, tipo). Copia antes; conserva las cuentas por defecto |
| `CORREO_PLATAFORMA.bat` | Configura el correo de la plataforma (invitaciones de empresas nuevas) y envía una prueba; si falla, no cambia nada |
| `CARGAR_CONOCIMIENTO.bat` | Carga la base de conocimiento inicial en una empresa |
| `CREAR_SUPERADMIN.bat` | Crea el superadministrador de la plataforma |
| `RESTAURAR_ADMIN.bat` | Devuelve el rol de administrador si una empresa se queda sin ninguno |

**Accesos:**
- Plataforma: `https://masupport.es/plataforma/login` (desde la 0.22.0). Cada empresa entra por `nombre.masupport.es` (DNS: A `masupport.es` y A `*.masupport.es` → IP del VPS) y, si quiere, por dominios suyos con un CNAME hacia masupport.es.
- Empresa de pruebas: `https://soporte.masoft.es/login`, con los usuarios `prueba1…prueba19@masoft.es`; `prueba0` es el buzón de la empresa.

---

## Cómo se trabaja (el «flujo»)

1. Se programa en **desarrollo**.
2. Se pasan las **pruebas automáticas** y se revisa en un navegador real.
3. **Commit en Git** y se sube el número de versión.
4. Se actualiza la carpeta de **pruebas**.
5. **SUBIR_AL_SERVIDOR.bat**.

Las versiones de las librerías están **fijadas** (`servidor\constraints.txt`): el servidor instala exactamente lo probado, nunca «lo último» sin probar.

---

## Lo que sabe hacer (para la demo)

- **Tickets:**
  - Entran por el portal, por correo o por teléfono.
  - Plazos (SLA), estados con motivo, tipos y categorías, copias, fusionar, escalar (también situaciones de conflicto), destacados y seguimiento.
  - Asignación por jerarquía pulsando sobre el nombre.
- **Tiempo:** cronómetros, «Mi tiempo», control horario (registro de jornada) y bolsas de horas.
- **Campo:** asistencias con parte firmado en pantalla, kilómetros e informes en PDF que siempre necesitan aprobación.
- **Gestión IT:** inventario, configuraciones con plantillas, cambios de equipo con borrado registrado y pedidos sin importes.
- **Conocimiento:** cada artículo con solución interna y solución para el cliente, que se le sugiere al escribir su solicitud.
- **Personal:** documentación al personal (nóminas, avisos) con acuse de lectura.
- **Estadísticas** por técnico y por empresa, y valoraciones de los clientes.
- **Dominio propio por empresa** con HTTPS automático, más un dominio opcional para los usuarios.

**IT interno** (tipo de empresa para el departamento de IT de una sola organización): departamentos, empleados y **sedes en toda la estructura** (0.23.0: cada ticket y equipo tiene sede, cada técnico ve solo las suyas, selector de sede en el menú lateral, inventario en árbol Sede › Departamento › Empleado, traslado de equipos); **cuentas** de los empleados importables de Microsoft 365 y **bóveda** de contraseñas cifrada en el navegador (0.24.0); **ciclo de vida** (0.25.0): etiquetas QR, actas de entrega y devolución firmadas (web y APK 0.9.0), licencias con puestos y avisos, avisos de garantía y renovación. Importa empleados, equipos y cuentas de Entra ID / Intune.
