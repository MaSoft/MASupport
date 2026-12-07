FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /app
# Versiones fijadas (constraints.txt): la imagen instala exactamente lo probado, no lo último publicado.
COPY requirements.txt constraints.txt .
RUN pip install -r requirements.txt -c constraints.txt

COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts
COPY alembic.ini .

# Paquete de instalación (INSTALL): producción limpia, sin la demostración (va aparte, en INSTALL_DEMO).
# docker build --load --build-arg SIN_DEMO=1 ...   El VPS de Masoft construye sin la opción y conserva la demo.
ARG SIN_DEMO=0
RUN if [ "$SIN_DEMO" = "1" ]; then rm -f scripts/demo*.py scripts/cargar_demo.py scripts/reiniciar_demo.py; fi

# Sin privilegios: el proceso no puede tocar el sistema del contenedor.
RUN useradd -m -u 1000 masupport && mkdir -p /app/almacen && chown -R masupport:masupport /app
USER masupport

EXPOSE 8000
# --proxy-headers: la IP real la da Caddy (el único que llega a este puerto, que no se publica fuera).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips", "*"]
