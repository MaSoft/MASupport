# MASupport

**Software libre y gratuito desarrollado por [Masoft.es](https://masoft.es)** · Licencia [MIT](LICENSE) · Versión 0.27.3

Plataforma web de **soporte informático multiempresa**: tickets, coordinación del equipo, agenda,
asistencias con parte firmado, control del tiempo, pedidos de material, inventario, base de
conocimiento, estadísticas y un portal para los clientes, con app Android para los técnicos.

Pensada para empresas que dan soporte informático a otras empresas (modo **multiempresa**) y para
departamentos de IT de una sola organización (modo **IT interno**, con sedes, cuentas, bóveda de
contraseñas y ciclo de vida de los equipos).

Vídeo, capturas y manuales: **https://masoft.es/masupport.html**

## Qué hace

- **Tickets** por portal, correo (Microsoft 365 o IMAP/SMTP) y teléfono, con plazos (SLA) en horario
  laboral y festivos, estados con motivo, categorías, personas en copia, fusionar, seguir y escalar.
- **Coordinación**: cola sin asignar, carga de cada técnico, escalados y reclamaciones a la vista.
- **Tiempo**: cronómetro por ticket, «Mi tiempo» del día, bolsas de horas y tiempo facturable a Excel.
- **Agenda** personal y del equipo, con citas que se arrastran de un día o de un técnico a otro.
- **Asistencias** presenciales o remotas con kilómetros, materiales y **firma del cliente en pantalla**
  (el parte firmado queda protegido con su huella). Subcontratas con su propio acceso.
- **Pedidos de material**, **inventario** de cada cliente con plantillas de configuración, y
  **base de conocimiento** que se sugiere sola en los tickets parecidos y al cliente.
- **Estadísticas e informes** en PDF, **control horario**, **documentación al personal** con acuse.
- **Portal del cliente** con su marca: abrir y seguir solicitudes, aprobar presupuestos, ver sus equipos.
- Entrada con **Microsoft (Entra ID)**, equipos de **Intune**, importación desde Freshdesk, Zendesk,
  Jira, GLPI y otros, y exportación de todo a Excel, CSV o JSON.
- **Asistente de IA opcional** (solo sugiere; anonimiza los datos personales).

## Seguridad

- Aislamiento entre empresas en dos capas: en el código y en **PostgreSQL con Row Level Security**
  forzada; la aplicación se conecta con un usuario sin privilegio para saltárselo.
- Contraseñas con bcrypt, bloqueo tras 5 intentos, doble factor con códigos de recuperación,
  protección CSRF, política de contenidos estricta, secretos cifrados y auditoría de solo añadir.
- Copias de seguridad diarias cifradas, con la clave fuera del servidor.

## Estructura

| Carpeta | Contenido |
|---|---|
| `servidor/` | Aplicación FastAPI (Python 3.12) con plantillas Jinja2, migraciones Alembic, scripts y pruebas |
| `ANDROID/` | App Android de los técnicos (Kotlin) |
| `paquete/` | Instalador para cualquier Linux (`masupport.sh`) e instalación en Windows con WSL2 |
| `paquete_demo/` | Añadido para cargar la demostración con datos ficticios |
| `despliegue/` | Docker Compose, Caddy y scripts de un despliegue en VPS |
| `docs/legal/` | Plantillas de encargo del tratamiento, registro de actividades y acuerdos |
| `herramientas/` | Generador de la presentación y utilidades |

Manuales en la raíz: `manual_MASupport.html` (completo) y los de cada perfil (técnico,
coordinación, administrador, administración, cliente y superadministrador). Ficha técnica:
`ficha_MASupport.html`.

## Puesta en marcha

Necesita un equipo Linux x86_64 (físico, virtual o VPS) con 4 GB de memoria y 20 GB libres, y un
dominio apuntando a él. Docker, PostgreSQL y Redis se instalan solos.

```bash
cd paquete
./construir_paquete.sh            # monta masupport-<versión>.tar.gz
tar xzf masupport-<versión>.tar.gz
cd masupport-<versión>
sudo ./masupport.sh instalar      # pregunta dominio, certificados y superadministrador
```

En Windows: `paquete/INSTALAR_EN_WINDOWS.bat` (WSL2). La guía completa está en
`paquete/GUIA_INSTALACION_MASupport.html`; la demostración con datos ficticios, en `paquete_demo/`.

Desarrollo y pruebas (necesitan PostgreSQL real):

```bash
cd servidor
pip install -r requirements.txt -r requirements-dev.txt
alembic upgrade head
pytest
```

## Licencia

MIT: se puede usar, copiar, modificar y distribuir libremente, también con fines comerciales,
conservando el aviso de copyright. Se ofrece **tal cual, sin garantías ni soporte**; su uso es
responsabilidad de quien lo utiliza. Lea el aviso legal de https://masoft.es/legal.html.
