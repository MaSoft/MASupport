"""Dominios de cada empresa de soporte: el de SOPORTE (equipo; también clientes si no hay otro) y, opcional, uno de
USUARIOS con portada propia para los contactos (decisión del usuario, 18/10/2026).

- Por el de usuarios solo entran clientes y el IT interino; el resto del personal se redirige al de soporte, que se le
  indica en la pantalla de entrada.
- Si hay un dominio de usuarios verificado, los clientes que entran por el de soporte se redirigen al suyo.
- El IT interino entra por los dos.
- Los enlaces de los correos van al dominio de quien los recibe (``url_base(..., para=...)``).
- Un mismo nombre lo pueden SOLICITAR varias empresas, pero solo una lo tiene VERIFICADO (índice único parcial, migración
  0027): se lo queda la primera que lo verifica y las solicitudes de las demás se retiran (decisión del usuario, 18/10/2026).
  Así nadie puede bloquear el dominio de otro dándolo de alta antes sin verificarlo.
"""

from __future__ import annotations

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import ajustes
from app.modelos import Dominio, Tenant

TIPOS_DOMINIO = {"soporte": "Soporte (equipo)", "usuarios": "Usuarios (portada para los contactos)"}
# Quién usa el dominio de usuarios (el IT interino, además, el de soporte).
ROLES_DOMINIO_USUARIOS = ("cliente", "it_interino")


def tipo_actual(request: Request) -> str:
    """Tipo del dominio por el que llega la petición (lo fija contexto.tenant_actual)."""
    return getattr(request.state, "tipo_dominio", "soporte")


def _dominio(db: Session, tenant_id, tipo: str, solo_verificado: bool) -> Dominio | None:
    q = select(Dominio).where(Dominio.tenant_id == tenant_id, Dominio.tipo == tipo)
    if solo_verificado:
        q = q.where(Dominio.verificado.is_(True))
    return db.execute(q.order_by(Dominio.principal.desc(), Dominio.creado)).scalars().first()


def dominio_usuarios(db: Session, tenant: Tenant) -> Dominio | None:
    """El dominio de usuarios en uso (verificado), si la empresa tiene uno."""
    return _dominio(db, tenant.id, "usuarios", True)


def url_base(db: Session, tenant: Tenant, para: str = "soporte") -> str:
    """Dirección para los enlaces: la del dominio de soporte (principal) o, para clientes, la de usuarios si existe."""
    d = dominio_usuarios(db, tenant) if para == "usuarios" else None
    d = d or _dominio(db, tenant.id, "soporte", False)
    host = d.host if d else ajustes().plataforma_host
    return f"{ajustes().esquema_publico}://{host}"


def para_rol(rol: str) -> str:
    """A qué dominio van los enlaces de una persona según su rol."""
    return "usuarios" if rol in ROLES_DOMINIO_USUARIOS else "soporte"


def redireccion_por_dominio(request: Request, db: Session, tenant: Tenant, rol: str) -> str | None:
    """Si la persona no debe entrar por este dominio, la dirección de entrada del suyo (si no, None)."""
    tipo = tipo_actual(request)
    if tipo == "usuarios" and rol not in ROLES_DOMINIO_USUARIOS:
        return url_base(db, tenant, "soporte") + "/login?desde=usuarios"
    if tipo == "soporte" and rol == "cliente" and dominio_usuarios(db, tenant) is not None:
        return url_base(db, tenant, "usuarios") + "/login?desde=soporte"
    return None


def nombres_verificacion(host: str) -> list[str]:
    """Dónde puede ir el registro TXT de verificación. El principal es «_masupport.<dominio>»; como hay paneles de DNS que
    no admiten el guion bajo o no dejan crear registros por debajo de un nombre con CNAME (caso real con
    tecnicos.masoft.es, 18/10/2026), también vale «masupport-<dominio>» al lado (masupport-tecnicos.masoft.es). En un
    dominio raíz (empresa.es) la alternativa es «masupport.empresa.es»."""
    alternativa = f"masupport-{host}" if host.count(".") >= 2 else f"masupport.{host}"
    return [f"_masupport.{host}", alternativa]


def por_host(db: Session, host: str) -> Dominio | None:
    """El dominio que manda para ese nombre: el verificado; si nadie lo ha verificado, la solicitud más antigua (que solo
    sirve en desarrollo: en producción contexto.tenant_actual exige que esté verificado)."""
    return db.execute(select(Dominio).where(Dominio.host == host).order_by(Dominio.verificado.desc(), Dominio.creado)).scalars().first()


def verificado_por_otra(db: Session, host: str, tenant_id) -> bool:
    return db.execute(select(Dominio.id).where(Dominio.host == host, Dominio.verificado.is_(True), Dominio.tenant_id != tenant_id)).first() is not None


def quedarse(db: Session, d: Dominio) -> int:
    """Marca «d» como verificado y retira las solicitudes sin verificar del mismo nombre en otras empresas (la tabla de
    dominios no tiene RLS: se ve entera). Devuelve cuántas se retiran. Si otra empresa lo verificó antes, el índice único
    parcial hace fallar el commit (IntegrityError): quien llama lo comprueba antes con verificado_por_otra."""
    d.verificado = True
    n = db.execute(delete(Dominio).where(Dominio.host == d.host, Dominio.verificado.is_(False), Dominio.id != d.id)).rowcount
    db.flush()
    return n or 0


# Nombres que no se dan como dirección automática (servicios del propio dominio base o que confundirían).
RESERVADOS = {"www", "plataforma", "api", "admin", "administrador", "mail", "correo", "smtp", "imap", "pop", "pop3", "webmail",
              "ftp", "ns", "ns1", "ns2", "dns", "servidor", "masupport", "masoft", "soporte", "clientes", "usuarios", "static",
              "cdn", "autodiscover", "autoconfig", "demo", "test", "localhost"}


def es_automatico(host: str) -> bool:
    """¿Es una dirección automática «nombre.<base>»? La da la plataforma al dar de alta la empresa (0.22.0): queda
    verificada al momento, no se puede quitar ni retirar y la empresa siempre puede entrar por ella."""
    return host.strip().lower().rstrip(".").endswith("." + ajustes().plataforma_host)


def direccion_automatica(nombre: str) -> tuple[str | None, str]:
    """De «soporteejemplo» a «soporteejemplo.<base>». Devuelve (host, "") o (None, motivo)."""
    import re
    n = nombre.strip().lower().removesuffix("." + ajustes().plataforma_host)
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", n):
        return None, ("La dirección de acceso es una sola palabra: letras sin tildes, números y guiones "
                      "(p. ej. soporteejemplo)")
    if n in RESERVADOS:
        return None, f"«{n}» está reservado: elige otro nombre"
    return f"{n}.{ajustes().plataforma_host}", ""


def automatico_de(db: Session, tenant_id) -> Dominio | None:
    for d in db.execute(select(Dominio).where(Dominio.tenant_id == tenant_id).order_by(Dominio.creado)).scalars():
        if es_automatico(d.host):
            return d
    return None


def es_el_servidor(host: str) -> bool:
    """¿Es el nombre del propio servidor (PLATAFORMA_HOST)? Ese nombre no puede ser el dominio de una empresa: es el destino
    de los CNAME de todas (caso real 20/10/2026: soporte.masoft.es era a la vez el servidor y la entrada de Pruebas, y a
    cada empresa nueva se le pedía apuntar a la web de otra)."""
    return host.strip().lower().rstrip(".") == ajustes().plataforma_host


def es_raiz(host: str) -> bool:
    return raiz(host) == host.lower().rstrip(".")


def _consultar_dns(nombre: str, tipo: str, espera: float = 10) -> tuple[list[str], str]:
    import dns.resolver
    try:
        return [r.to_text().strip('"') if tipo != "TXT" else "".join(x.decode() for x in r.strings)
                for r in dns.resolver.resolve(nombre, tipo, lifetime=espera)], ""
    except dns.resolver.NXDOMAIN:
        return [], "no existe"
    except dns.resolver.NoAnswer:
        return [], "existe, pero sin registro " + tipo
    except Exception:  # noqa: BLE001 (sin respuesta, tiempo agotado…)
        return [], "el DNS no responde"


_IP_SERVIDOR: dict = {}


def ip_servidor() -> str:
    """IP(s) del nombre del servidor, para decir en pantalla a qué IP va un registro A. Se recuerda 10 minutos (también
    el fallo, para no esperar al DNS en cada carga); vacío si no resuelve."""
    import time
    host = ajustes().plataforma_host
    guardado = _IP_SERVIDOR.get(host)
    if guardado and time.monotonic() - guardado[0] < 600:
        return guardado[1]
    ips, _ = _consultar_dns(host, "A", espera=3)
    _IP_SERVIDOR[host] = (time.monotonic(), ", ".join(ips))
    return _IP_SERVIDOR[host][1]


def diagnostico(host: str, token: str, plataforma: str, consultar=None) -> dict:
    """Lo que se ve AHORA en el DNS público de un dominio, para decírselo al administrador al pulsar «Comprobar» (caso real
    del 18/10/2026: los registros no estaban publicados en Arsys y la pantalla solo decía «aún no se ve»).
    Devuelve {"verificado", "apunta", "cname", "txt": [(nombre, valores)], "mensaje"}. «consultar» solo para las pruebas."""
    consultar = consultar or _consultar_dns
    esperado = f"masupport-verificacion={token}"
    txt = [(nombre, *consultar(nombre, "TXT")) for nombre in nombres_verificacion(host)]
    verificado = any(esperado in valores for _, valores, _ in txt)
    cname, error_cname = consultar(host, "CNAME")
    ip_dominio, _ = consultar(host, "A")
    ip_plataforma, _ = consultar(plataforma, "A")
    apunta = (bool(ip_dominio) and set(ip_dominio) <= set(ip_plataforma)) or any(c.rstrip(".") == plataforma for c in cname)
    partes = []
    if not ip_plataforma:
        partes.append(f"{plataforma} (el servidor) no tiene registro A: créalo en el DNS de {raiz(plataforma)} con la IP del servidor")
    if not verificado:
        for nombre, valores, error in txt:
            if valores:
                partes.append(f"TXT {nombre}: tiene {', '.join(v[:60] for v in valores)}, que no es el valor pedido")
            else:
                partes.append(f"TXT {nombre}: {error}")
    if cname:
        partes.append(f"CNAME {host} → {cname[0].rstrip('.')}" + ("" if apunta else f" (debería ir a {plataforma})"))
    elif ip_dominio:
        # Caso real 20/10/2026: soporteejemplo.es con dos registros A, el de su web (Arsys) y el del servidor.
        nuestras = [ip for ip in ip_dominio if ip in ip_plataforma]
        ajenas = [ip for ip in ip_dominio if ip not in ip_plataforma]
        if not ajenas:
            partes.append(f"{host} apunta a {', '.join(ip_dominio)}, que es este servidor")
        elif nuestras:
            partes.append(f"{host} tiene varias direcciones: {', '.join(nuestras)} es este servidor, pero {', '.join(ajenas)} no "
                          f"(quítala o cada visita irá a un sitio distinto)")
        else:
            partes.append(f"{host} apunta a {', '.join(ajenas)}, que no es este servidor"
                          + (f" ({', '.join(ip_plataforma)})" if ip_plataforma else ""))
    else:
        partes.append(f"CNAME {host}: {error_cname}")
    if not apunta and es_raiz(host):
        partes.append(f"{host} es un dominio raíz: no admite CNAME y su web y su correo ya usan ese nombre; "
                      f"mejor un subdominio como soporte.{host} con un CNAME hacia {plataforma}")
    return {"verificado": verificado, "apunta": apunta, "cname": cname, "txt": txt, "mensaje": " · ".join(partes)}


# Segundos niveles «genéricos» bajo los que la raíz tiene tres etiquetas (empresa.com.es, empresa.co.uk…).
_SEGUNDO_NIVEL = {"com", "org", "net", "gob", "edu", "nom", "co", "ac", "gov"}


def raiz(host: str) -> str:
    """Dominio raíz registrado: clientes.masoft.es → masoft.es; soporte.empresa.com.es → empresa.com.es."""
    partes = host.lower().rstrip(".").split(".")
    n = 3 if len(partes) >= 3 and partes[-2] in _SEGUNDO_NIVEL else 2
    return ".".join(partes[-n:])


def raiz_ya_verificada(db: Session, tenant_id, host: str) -> bool:
    """¿Tiene ESTA empresa otro dominio verificado con la misma raíz? Entonces ya demostró que controla ese DNS y un
    subdominio nuevo se verifica solo con el CNAME, sin TXT (decisión del usuario, 18/10/2026: «que funcione», como el
    primero, con un solo registro). Otra empresa no puede aprovecharlo: necesitaría un dominio verificado en esa raíz."""
    r = raiz(host)
    return any(raiz(h) == r for (h,) in db.execute(select(Dominio.host).where(
        Dominio.tenant_id == tenant_id, Dominio.verificado.is_(True), Dominio.host != host)))
