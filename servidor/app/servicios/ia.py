"""Asistente de IA: clasificación sugerida, análisis, borrador de respuesta, resumen del hilo y artículo para la base
de conocimiento. Proveedor a elegir por cada empresa de soporte (Administración › Ajustes):

  anthropic   Claude (API de Anthropic)
  openai      ChatGPT (API de OpenAI)
  azure       Microsoft Azure OpenAI: la vía de Microsoft (los modelos de Copilot en la cuenta de Azure de la empresa)
  compatible  Cualquier API compatible con la de OpenAI (Ollama en un servidor propio, otros proveedores)

Siempre SUGIERE: nada se envía al cliente ni se cambia en el ticket sin que una persona lo acepte, y en pantalla se
indica que es una sugerencia de IA (Reglamento (UE) 2024/1689, art. 50). Antes de enviar el texto se quitan correos,
teléfonos, IBAN, contraseñas escritas y los nombres de las personas (RGPD art. 5.1.c). El proveedor es un
subencargado de la empresa de soporte (RGPD art. 28.2 y 28.4): la empresa lo activa y lo elige ella.
Cada llamada queda en «usos_ia» (límite mensual y auditoría).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import (
    ArticuloConocimiento, Contacto, Empresa, Grupo, Mensaje, Tenant, Ticket, UsoIA, Usuario,
)
from app.seguridad.cifrado import descifrar
from app.servicios import conocimiento as kb

PROVEEDORES = {
    "anthropic": "Claude (Anthropic)",
    "openai": "ChatGPT (OpenAI)",
    "azure": "Microsoft Azure OpenAI (la vía de Microsoft / Copilot)",
    "compatible": "Otro compatible con OpenAI (Ollama, servidor propio…)",
}
NOMBRE_CORTO = {"anthropic": "Claude", "openai": "ChatGPT", "azure": "Azure OpenAI", "compatible": "proveedor compatible con OpenAI"}
# Solo Claude lleva modelo por defecto; en los demás lo escribe la empresa (en Azure, el nombre de su implementación).
MODELO_POR_DEFECTO = {"anthropic": "claude-sonnet-5-5"}
AZURE_API_VERSION = "2024-10-21"
TIEMPO_MAXIMO = 60
TIPOS = ("incidencia", "peticion", "consulta", "notificacion")
PRIORIDADES = ("baja", "media", "alta", "urgente")


class ErrorIA(RuntimeError):
    """Mensaje para la persona (sin detalles internos ni la clave)."""


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def configuracion(tenant: Tenant) -> dict:
    a = tenant.ajustes or {}
    proveedor = a.get("ia_proveedor") if a.get("ia_proveedor") in PROVEEDORES else "anthropic"
    return {"activa": bool(a.get("ia_activa")), "proveedor": proveedor,
            "modelo": (a.get("ia_modelo") or MODELO_POR_DEFECTO.get(proveedor, "")).strip(),
            "endpoint": (a.get("ia_endpoint") or "").strip().rstrip("/"),
            "clave": descifrar(a.get("ia_clave_cifrada"), "ia") if a.get("ia_clave_cifrada") else "",
            # 0 = sin límite (el que fije la empresa es su control de gasto).
            "limite_mensual": int(a["ia_limite_mensual"]) if str(a.get("ia_limite_mensual", "")).isdigit() else 500,
            "clasificar_auto": bool(a.get("ia_clasificar_auto", True)),
            "anonimizar": bool(a.get("ia_anonimizar", True))}


def _falta_config(tenant: Tenant) -> str:
    c = configuracion(tenant)
    if not c["activa"]:
        return "El asistente de IA no está activado (Administración › Ajustes)."
    if c["proveedor"] != "compatible" and not c["clave"]:
        return "Falta la clave del proveedor de IA (Administración › Ajustes)."
    if not c["modelo"]:
        return "Falta el modelo de IA (Administración › Ajustes)."
    if c["proveedor"] in ("azure", "compatible") and not c["endpoint"].startswith(("https://", "http://")):
        return "Falta la dirección del servicio de IA (Administración › Ajustes)."
    return ""


# Roles que pueden llegar a usar el asistente (los que trabajan tickets). El administrador elige cuáles en Ajustes.
ROLES_IA = ("admin", "coordinador", "supervisor", "tecnico")


def puede_usar(tenant: Tenant, usuario: Usuario | None) -> bool:
    """¿Esta persona puede usar el asistente? Su excepción (Usuario.ia «si»/«no») manda sobre lo de su rol. Sin persona
    (clasificación automática de los tickets nuevos) depende solo de que esté activado."""
    if usuario is None:
        return True
    if usuario.rol not in ROLES_IA:
        return False
    if usuario.ia in ("si", "no"):
        return usuario.ia == "si"
    roles = (tenant.ajustes or {}).get("ia_roles")
    return usuario.rol in (ROLES_IA if roles is None else roles)


def falta(tenant: Tenant, usuario: Usuario | None = None) -> str:
    """Por qué no se puede usar la IA ('' si se puede); con «usuario», también si a esa persona no se le permite."""
    motivo = _falta_config(tenant)
    if not motivo and not puede_usar(tenant, usuario):
        return "No tienes permiso para usar el asistente de IA (lo decide el administrador)."
    return motivo


def disponible(tenant: Tenant, usuario: Usuario | None = None) -> bool:
    return not falta(tenant, usuario)


def usos_mes(db: Session, tenant_id) -> int:
    inicio = ahora().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return db.execute(select(func.count()).select_from(UsoIA).where(UsoIA.tenant_id == tenant_id, UsoIA.creado >= inicio,
                                                                    UsoIA.ok.is_(True))).scalar() or 0


# ------------------------------------------------------------------------------------------------- transporte

def _enviar(c: dict, sistema: str, texto: str, max_tokens: int) -> tuple[str, int, int]:
    """Llama al proveedor y devuelve (texto, tokens de entrada, tokens de salida)."""
    p = c["proveedor"]
    try:
        if p == "anthropic":
            r = httpx.post("https://api.anthropic.com/v1/messages", timeout=TIEMPO_MAXIMO,
                           headers={"x-api-key": c["clave"], "anthropic-version": "2023-06-01", "content-type": "application/json"},
                           json={"model": c["modelo"], "max_tokens": max_tokens, "system": sistema,
                                 "messages": [{"role": "user", "content": texto}]})
            _comprobar(r)
            d = r.json()
            salida = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
            uso = d.get("usage") or {}
            return salida, int(uso.get("input_tokens") or 0), int(uso.get("output_tokens") or 0)
        cuerpo = {"model": c["modelo"], "max_tokens": max_tokens,
                  "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": texto}]}
        if p == "openai":
            url, cab = "https://api.openai.com/v1/chat/completions", {"Authorization": f"Bearer {c['clave']}"}
        elif p == "azure":
            url = f"{c['endpoint']}/openai/deployments/{c['modelo']}/chat/completions?api-version={AZURE_API_VERSION}"
            cab = {"api-key": c["clave"]}
            cuerpo.pop("model")
        else:
            url = c["endpoint"] + ("" if c["endpoint"].endswith("/chat/completions") else "/chat/completions")
            cab = {"Authorization": f"Bearer {c['clave']}"} if c["clave"] else {}
        r = httpx.post(url, timeout=TIEMPO_MAXIMO, headers=cab, json=cuerpo)
        _comprobar(r)
        d = r.json()
        salida = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        uso = d.get("usage") or {}
        return salida, int(uso.get("prompt_tokens") or 0), int(uso.get("completion_tokens") or 0)
    except ErrorIA:
        raise
    except httpx.TimeoutException:
        raise ErrorIA("El proveedor de IA no ha respondido a tiempo. Prueba otra vez.") from None
    except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
        raise ErrorIA(f"No se pudo hablar con el proveedor de IA ({type(e).__name__}).") from None


def _comprobar(r: httpx.Response) -> None:
    if r.status_code in (401, 403):
        raise ErrorIA("El proveedor de IA rechaza la clave o no tiene permiso para ese modelo.")
    if r.status_code == 404:
        raise ErrorIA("El proveedor de IA no encuentra el modelo o la dirección indicados.")
    if r.status_code == 429:
        raise ErrorIA("El proveedor de IA ha limitado las peticiones (cuota o demasiadas seguidas). Prueba más tarde.")
    if r.status_code >= 400:
        raise ErrorIA(f"El proveedor de IA ha devuelto un error ({r.status_code}).")


def llamar(db: Session, tenant: Tenant, funcion: str, sistema: str, texto: str, *, usuario: Usuario | None = None,
           ticket: Ticket | None = None, max_tokens: int = 1200, solo_configuracion: bool = False) -> str:
    # La prueba de conexión (Administración › Ajustes) solo mira la configuración: el administrador puede probarla
    # aunque él no tenga permiso para usar el asistente.
    motivo = _falta_config(tenant) if solo_configuracion else falta(tenant, usuario)
    if motivo:
        raise ErrorIA(motivo)
    c = configuracion(tenant)
    if c["limite_mensual"] and usos_mes(db, tenant.id) >= c["limite_mensual"]:
        raise ErrorIA(f"Se ha llegado al límite de {c['limite_mensual']} usos de IA de este mes (Administración › Ajustes).")
    uso = UsoIA(tenant_id=tenant.id, usuario_id=usuario.id if usuario else None, ticket_id=ticket.id if ticket else None,
                funcion=funcion, proveedor=c["proveedor"], modelo=c["modelo"][:80])
    try:
        salida, ent, sal = _enviar(c, sistema, texto, max_tokens)
        uso.tokens_entrada, uso.tokens_salida = ent, sal
        return salida
    except ErrorIA as e:
        uso.ok, uso.error = False, str(e)[:300]
        raise
    finally:
        db.add(uso)
        db.flush()


def json_de(texto: str) -> dict:
    """El primer objeto JSON de la respuesta (los modelos a veces lo rodean de texto o de ```)."""
    texto = (texto or "").strip()
    m = re.search(r"\{.*\}", texto, re.S)
    if not m:
        raise ErrorIA("La IA no ha devuelto una respuesta con el formato esperado. Prueba otra vez.")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        raise ErrorIA("La IA no ha devuelto una respuesta con el formato esperado. Prueba otra vez.") from None


# ------------------------------------------------------------------------------------------------- contexto

SISTEMA = ("Eres el asistente del equipo técnico de una empresa de soporte informático en España. Respondes SIEMPRE en "
           "español de España, de forma concreta y práctica. No inventes datos del cliente ni de sus equipos: si falta "
           "información, dilo. Nunca pidas ni escribas contraseñas. Los datos personales se han sustituido por [persona], "
           "[correo] o [teléfono]: no intentes deducirlos.")


def _nombres(db: Session, ticket: Ticket, mensajes: list[Mensaje]) -> list[str]:
    nombres = [m.autor_nombre for m in mensajes if m.autor_nombre]
    if ticket.contacto_id:
        c = db.get(Contacto, ticket.contacto_id)
        if c:
            nombres.append(c.nombre)
    return nombres


def contexto_ticket(db: Session, tenant: Tenant, ticket: Ticket, *, internas: bool = True, max_mensajes: int = 30) -> str:
    c = configuracion(tenant)
    mensajes = db.execute(select(Mensaje).where(Mensaje.ticket_id == ticket.id, Mensaje.tipo != "sistema")
                          .order_by(Mensaje.creado)).scalars().all()
    if not internas:
        mensajes = [m for m in mensajes if m.tipo == "publico"]
    mensajes = mensajes[-max_mensajes:]
    limpiar = (lambda t: kb.anonimizar(t, _nombres(db, ticket, mensajes))) if c["anonimizar"] else (lambda t: t or "")
    empresa = db.get(Empresa, ticket.empresa_id) if ticket.empresa_id else None
    partes = [f"Ticket {ticket.codigo}: {limpiar(ticket.asunto)}",
              f"Estado: {ticket.estado} · prioridad: {ticket.prioridad} · tipo: {ticket.tipo} · entrada: {ticket.origen}"
              + (f" · cliente: {empresa.nombre}" if empresa and not c["anonimizar"] else "")]
    from app.modelos import Equipo, TicketEquipo
    equipos = db.execute(select(Equipo).join(TicketEquipo, TicketEquipo.equipo_id == Equipo.id).where(TicketEquipo.ticket_id == ticket.id)).scalars().all()
    if equipos:
        partes.append("Equipos del ticket: " + "; ".join(f"{e.tipo} {e.marca} {e.modelo}".strip() for e in equipos))
    partes.append("Conversación (más antigua primero):")
    for m in mensajes:
        quien = "CLIENTE" if (m.autor_contacto_id or not m.autor_usuario_id) else ("NOTA INTERNA DEL EQUIPO" if m.tipo == "interno" else "EQUIPO")
        partes.append(f"--- {quien}:\n{limpiar(m.cuerpo)[:3000]}")
    return "\n".join(partes)[:24000]


def _articulos_contexto(db: Session, ticket: Ticket) -> tuple[str, list[ArticuloConocimiento]]:
    filas = kb.parecidos(db, ticket, limite=5)
    if not filas:
        return "No hay artículos parecidos en la base de conocimiento.", []
    lineas = ["Artículos parecidos de la base de conocimiento de la empresa (úsalos si encajan; cita su número):"]
    for i, (a, _r) in enumerate(filas, 1):
        lineas.append(f"[{i}] {a.titulo}\nSíntomas: {a.sintomas[:500]}\nCausa: {a.causa[:400]}\nSolución: {a.solucion[:900]}")
    return "\n".join(lineas), [a for a, _r in filas]


# ------------------------------------------------------------------------------------------------- funciones

def clasificar(db: Session, tenant: Tenant, ticket: Ticket, usuario: Usuario | None = None) -> dict:
    grupos = db.execute(select(Grupo).where(Grupo.tenant_id == tenant.id, Grupo.activo.is_(True)).order_by(Grupo.nombre)).scalars().all()
    nombres_grupos = [g.nombre for g in grupos]
    from app.servicios import categorias as cats
    nombres_cat = [c.nombre for c in cats.lista(db, tenant)]
    pedido = (f"{contexto_ticket(db, tenant, ticket, internas=False, max_mensajes=3)}\n\n"
              "Clasifica este ticket. Devuelve SOLO un JSON con estas claves:\n"
              f'"tipo": uno de {list(TIPOS)}; "prioridad": uno de {list(PRIORIDADES)} (urgente = el cliente está parado o es un '
              'servicio crítico; alta = trabaja con dificultad; media = molestia; baja = consulta o petición sin prisa); '
              f'"grupo": uno de {nombres_grupos or ["(ninguno)"]} o ""; "categoria": una de {nombres_cat} o ""; '
              '"motivo": una frase corta que explique la prioridad.')
    d = json_de(llamar(db, tenant, "clasificar", SISTEMA, pedido, usuario=usuario, ticket=ticket, max_tokens=400))
    grupo = next((g for g in grupos if g.nombre.lower() == str(d.get("grupo", "")).strip().lower()), None)
    sugerencia = {"tipo": d.get("tipo") if d.get("tipo") in TIPOS else ticket.tipo,
                  "prioridad": d.get("prioridad") if d.get("prioridad") in PRIORIDADES else ticket.prioridad,
                  "grupo_id": str(grupo.id) if grupo else "", "grupo": grupo.nombre if grupo else "",
                  "categoria": str(d.get("categoria", ""))[:60], "motivo": str(d.get("motivo", ""))[:300],
                  "estado": "pendiente", "en": ahora().isoformat()}
    ticket.ia = {**(ticket.ia or {}), "clasificacion": sugerencia}
    return sugerencia


def analizar(db: Session, tenant: Tenant, ticket: Ticket, usuario: Usuario) -> dict:
    articulos_txt, articulos = _articulos_contexto(db, ticket)
    pedido = (f"{contexto_ticket(db, tenant, ticket)}\n\n{articulos_txt}\n\n"
              "Analiza el ticket para el técnico. Devuelve SOLO un JSON con: "
              '"resumen" (2-3 frases), "causa_probable" (texto), "pasos" (lista de pasos concretos, en orden), '
              '"preguntas" (lista de datos que faltan y conviene pedir al cliente; vacía si no falta nada), '
              '"riesgos" (texto corto: algo que no hacer o que vigilar; "" si nada), '
              '"articulos" (lista de los números de artículo que encajan, p. ej. [1, 3]).')
    d = json_de(llamar(db, tenant, "analizar", SISTEMA, pedido, usuario=usuario, ticket=ticket, max_tokens=1500))
    utiles = []
    for n in d.get("articulos") or []:
        try:
            utiles.append(articulos[int(n) - 1])
        except (ValueError, IndexError, TypeError):
            continue
    return {"resumen": str(d.get("resumen", "")), "causa_probable": str(d.get("causa_probable", "")),
            "pasos": [str(x) for x in (d.get("pasos") or [])][:15], "preguntas": [str(x) for x in (d.get("preguntas") or [])][:10],
            "riesgos": str(d.get("riesgos", "")), "articulos": utiles}


def borrador(db: Session, tenant: Tenant, ticket: Ticket, usuario: Usuario, indicaciones: str = "") -> str:
    articulos_txt, _ = _articulos_contexto(db, ticket)
    pedido = (f"{contexto_ticket(db, tenant, ticket)}\n\n{articulos_txt}\n\n"
              f"Redacta la próxima respuesta del equipo al cliente, de parte de {usuario.nombre.split()[0]}, del equipo de "
              f"{tenant.nombre}. Trato de usted, cordial y breve; pasos numerados si hay que hacer algo. No prometas plazos ni "
              "cosas que no consten. No incluyas notas internas. "
              + (f"Indicaciones del técnico: {indicaciones[:500]}. " if indicaciones.strip() else "")
              + 'Devuelve SOLO un JSON: {"respuesta": "texto de la respuesta"}.')
    d = json_de(llamar(db, tenant, "borrador", SISTEMA, pedido, usuario=usuario, ticket=ticket, max_tokens=1200))
    return str(d.get("respuesta", "")).strip()


def resumen(db: Session, tenant: Tenant, ticket: Ticket, usuario: Usuario) -> str:
    pedido = (f"{contexto_ticket(db, tenant, ticket)}\n\nResume el ticket para un técnico que lo coge ahora: qué pide el cliente, "
              'qué se ha hecho, en qué punto está y qué falta. Máximo 8 líneas. Devuelve SOLO un JSON: {"resumen": "..."}.')
    d = json_de(llamar(db, tenant, "resumen", SISTEMA, pedido, usuario=usuario, ticket=ticket, max_tokens=700))
    return str(d.get("resumen", "")).strip()


def resumen_cierre(db: Session, tenant: Tenant, ticket: Ticket, usuario: Usuario) -> str:
    """Texto para el cliente al resolver: qué pasaba y qué se ha hecho (lo revisa el técnico antes de enviarlo)."""
    pedido = (f"{contexto_ticket(db, tenant, ticket)}\n\nEl ticket se va a dar por resuelto. Redacta para el CLIENTE un resumen "
              f"breve (3 a 8 líneas) de qué pasaba y qué se ha hecho para solucionarlo, de parte de {usuario.nombre.split()[0]}, del "
              f"equipo de {tenant.nombre}. Trato de usted, claro y sin tecnicismos innecesarios. Puedes usar las notas internas "
              "para saber qué se hizo, pero no copies comentarios internos ni opiniones del equipo, ni contraseñas o datos "
              "sensibles. No añadas el tiempo dedicado (se añade aparte). Devuelve SOLO un JSON: {\"resumen\": \"...\"}.")
    d = json_de(llamar(db, tenant, "resumen_cierre", SISTEMA, pedido, usuario=usuario, ticket=ticket, max_tokens=700))
    return str(d.get("resumen", "")).strip()


def nota_fusion(db: Session, tenant: Tenant, principal: Ticket, otros: list[Ticket], usuario: Usuario) -> str:
    """Nota interna para el ticket principal al fusionar: lo relevante de los tickets que se le unen (la revisa la persona)."""
    contexto = "\n\n".join(f"=== Ticket que se fusiona {o.codigo} ===\n{contexto_ticket(db, tenant, o)}" for o in otros[:5])
    pedido = (f"=== Ticket principal {principal.codigo} ===\n{contexto_ticket(db, tenant, principal)}\n\n{contexto}\n\n"
              "Estos tickets se van a fusionar en el principal. Redacta para el EQUIPO una nota interna breve (4 a 10 líneas) con lo "
              "relevante de los tickets que se fusionan y no esté ya en el principal: síntomas, datos, pruebas hechas y acuerdos con "
              "el cliente. Sin contraseñas ni datos sensibles. Devuelve SOLO un JSON: {\"nota\": \"...\"}.")
    d = json_de(llamar(db, tenant, "nota_fusion", SISTEMA, pedido, usuario=usuario, ticket=principal, max_tokens=900))
    return str(d.get("nota", "")).strip()


def proponer_articulo(db: Session, tenant: Tenant, ticket: Ticket, usuario: Usuario) -> ArticuloConocimiento:
    """Borrador de artículo a partir de un ticket resuelto. Si ya hay uno que trata lo mismo, la IA propone completarlo
    (se crea igualmente un borrador nuevo que lo indica: el técnico decide si lo fusiona)."""
    articulos_txt, articulos = _articulos_contexto(db, ticket)
    pedido = (f"{contexto_ticket(db, tenant, ticket)}\n\n{articulos_txt}\n\n"
              "Con este ticket ya resuelto, redacta un artículo para la base de conocimiento del equipo, GENÉRICO (sin "
              "nombres, empresas ni datos del cliente), que sirva la próxima vez que pase. Devuelve SOLO un JSON con: "
              '"titulo" (problema en una línea, como lo diría un usuario), "sintomas", "causa", "solucion" (pasos numerados), '
              '"categoria" (1-3 palabras), "etiquetas" (separadas por comas), "ambito" (programas o equipos afectados), '
              '"igual_que" (número del artículo parecido si trata EXACTAMENTE el mismo problema, o 0).')
    d = json_de(llamar(db, tenant, "articulo", SISTEMA, pedido, usuario=usuario, ticket=ticket, max_tokens=1800))
    igual = None
    try:
        n = int(d.get("igual_que") or 0)
        igual = articulos[n - 1] if n > 0 else None
    except (ValueError, IndexError, TypeError):
        igual = None
    nota = f"\n\n(Sugerido por IA: trata lo mismo que «{igual.titulo}». Valora completar aquel artículo en vez de publicar este.)" if igual else ""
    a = ArticuloConocimiento(tenant_id=tenant.id, titulo=str(d.get("titulo") or ticket.asunto)[:200], sintomas=str(d.get("sintomas", ""))[:4000],
                             causa=str(d.get("causa", ""))[:4000], solucion=(str(d.get("solucion", "")) + nota)[:6000],
                             categoria=str(d.get("categoria", ""))[:60], etiquetas=str(d.get("etiquetas", ""))[:300],
                             ambito=str(d.get("ambito", ""))[:200], estado="borrador", publico=False, origen="ia",
                             ticket_origen_id=ticket.id, creado_por_id=usuario.id)
    db.add(a)
    db.flush()
    kb.marcar_resultado(db, ticket, a, "sirvio", usuario)
    return a


def probar(db: Session, tenant: Tenant, usuario: Usuario) -> str:
    d = json_de(llamar(db, tenant, "prueba", SISTEMA, 'Responde SOLO con este JSON: {"ok": true, "mensaje": "Conexión correcta"}',
                       usuario=usuario, max_tokens=60, solo_configuracion=True))
    return str(d.get("mensaje") or "Conexión correcta")
