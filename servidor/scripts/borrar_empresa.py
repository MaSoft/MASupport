"""Borrar una empresa con todos sus datos: python -m scripts.borrar_empresa   (en el VPS: BORRAR_EMPRESA.bat → despliegue/borrar_empresa.sh)

Lista las empresas, enseña qué datos tiene la elegida y pide escribir su nombre. Si tiene registro de jornada, antes de
borrar lo guarda en un archivo aparte (/app/almacen/conservados/, solo legible por la aplicación): la empresa tiene que
conservarlo 4 años (Estatuto de los Trabajadores, art. 34.9) y pedirlo si lo necesita. La copia cifrada de toda la base
la hace antes despliegue/borrar_empresa.sh. Necesita la conexión del propietario de las tablas (servicio «migrar»): la
aplicación no puede borrar fichajes ni avisos de conflicto.
"""

from __future__ import annotations

import csv
import os
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.bd import nueva_sesion
from app.config import ajustes
from app.modelos import AuditoriaPlataforma, CorreccionFichaje, Dominio, Fichaje, Tenant
from app.servicios import borrado_empresa
from app.vocabulario import TIPOS_EMPRESA


def preguntar(texto: str) -> str:
    try:
        return input(texto).strip()
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelado: no se ha borrado nada")


def guardar_jornada(s: Session, t: Tenant) -> Path | None:
    """Fichajes y correcciones de la empresa en un CSV aparte (obligación de conservarlos 4 años)."""
    fichajes = s.execute(select(Fichaje).where(Fichaje.tenant_id == t.id).order_by(Fichaje.usuario_nombre, Fichaje.momento)).scalars().all()
    if not fichajes:
        return None
    correcciones = s.execute(select(CorreccionFichaje).where(CorreccionFichaje.tenant_id == t.id)).scalars().all()
    carpeta = Path(ajustes().almacen_ruta) / "conservados"
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"jornada_{t.slug}_{datetime.now():%Y%m%d_%H%M}.csv"
    with destino.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Persona", "Tipo", "Momento (UTC)", "Registrado (UTC)", "Origen", "Motivo", "Anula a", "Huella", "Anterior"])
        for x in fichajes:
            w.writerow([x.usuario_nombre, x.tipo, x.momento.isoformat(), x.registrado.isoformat(), x.origen, x.motivo, x.anula_id or "",
                        x.huella, x.anterior])
        if correcciones:
            w.writerow([])
            w.writerow(["Corrección", "Acción", "Tipo", "Momento (UTC)", "Motivo", "Estado", "Respuesta", "Solicitada (UTC)"])
            for c in correcciones:
                w.writerow([str(c.id), c.accion, c.tipo, c.momento.isoformat() if c.momento else "", c.motivo, c.estado, c.respuesta,
                            c.creado.isoformat()])
    os.chmod(destino, 0o600)
    return destino


def _sesion(con, t: Tenant) -> Session:
    """Sesión sobre la conexión del propietario con la empresa fijada (la seguridad por filas también se le aplica)."""
    s = Session(bind=con)
    s.info["tenant_id"] = t.id
    return s


def main() -> None:
    print("\n=== MASupport · borrar una empresa con todos sus datos ===\n")
    with nueva_sesion() as db:
        lista = db.execute(select(Tenant).order_by(Tenant.nombre)).scalars().all()
        hosts = {t.id: [d.host for d in db.execute(select(Dominio).where(Dominio.tenant_id == t.id)).scalars()] for t in lista}
        for t in lista:
            db.expunge(t)
    for i, t in enumerate(lista, start=1):
        print(f"  {i}) {t.nombre} · {TIPOS_EMPRESA.get(t.tipo, t.tipo)} · {', '.join(hosts[t.id]) or 'sin dominio'}")
    eleccion = preguntar("\n¿Qué empresa? (número, vacío para salir): ")
    if not eleccion.isdigit() or not 1 <= int(eleccion) <= len(lista):
        sys.exit("No se ha borrado nada")
    t = lista[int(eleccion) - 1]
    url = ajustes().database_url_migraciones
    if not url:
        sys.exit("Falta DATABASE_URL_MIGRACIONES: ejecútalo en el servicio «migrar» (despliegue/borrar_empresa.sh)")
    motor = create_engine(url, future=True)
    try:
        with motor.begin() as con:
            tiene = borrado_empresa.contenido(_sesion(con, t), t.id)
        print(f"\nEmpresa: {t.nombre} ({', '.join(hosts[t.id]) or 'sin dominio'})")
        print("Tiene: " + (", ".join(f"{n} {k}" for k, n in tiene.items()) or "ningún dato (solo configuración y cuentas)"))
        print("Se BORRA TODO: datos, cuentas, configuración, dominios y archivos. No se puede deshacer (solo con la copia cifrada).")
        if preguntar(f"Escribe el nombre de la empresa («{t.nombre}») para borrarla: ") != t.nombre:
            sys.exit("No coincide: cancelado, no se ha borrado nada")
        with motor.begin() as con:
            s = _sesion(con, t)
            jornada = guardar_jornada(s, t)
            filas = borrado_empresa.borrar_filas(s, t.id)
            s.add(AuditoriaPlataforma(superadmin_id=None, accion="empresa_borrada_por_consola", ip=None,
                                      detalle={"empresa": t.nombre, "dominios": hosts[t.id], "filas": filas, "contenido": tiene,
                                               "jornada_guardada": str(jornada) if jornada else ""}))
            s.flush()
    finally:
        motor.dispose()
    borrado_empresa.borrar_archivos(t.id)
    print(f"\nEmpresa «{t.nombre}» borrada ({filas} filas).")
    if jornada:
        print(f"Registro de jornada guardado en {jornada} (dentro del contenedor, volumen del almacén): la empresa tiene que "
              "conservarlo 4 años. Descárgalo y entrégaselo, o guárdalo tú en su nombre.")


if __name__ == "__main__":
    main()
