"""0.22.0 (decisión del usuario del 20/10/2026): el alta pide un NOMBRE y la empresa nace con su dirección automática
«nombre.<base>» (masupport.es; aquí plataforma.test), verificada y funcionando sin tocar ningún DNS. Esa dirección no se
quita ni se retira; los dominios propios (soporte.suempresa.es, clientes.suempresa.es…) los añade después su administrador.
El dominio base no es de ninguna empresa. Las empresas anteriores reciben su dirección con «Dar dirección automática».
También: el diagnóstico del DNS explica los registros A mezclados y el dominio raíz (caso real de soporteejemplo.es)."""

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import AuditoriaPlataforma, Dominio, Tenant
from app.servicios.dominios import diagnostico, direccion_automatica, es_automatico, es_raiz
from tests.test_0211 import _plataforma
from tests.test_it import _entrar

BASE = "plataforma.test"  # PLATAFORMA_HOST de las pruebas (conftest)


def _alta(c, nombre, acceso):
    return c.post("/plataforma/empresas", data={"csrf": c.csrf, "nombre": nombre, "acceso": acceso, "admin_nombre": "Admin",
                                                "admin_email": f"admin@{acceso or 'x'}.es"}, follow_redirects=True)


def test_alta_por_nombre_crea_la_direccion_automatica(web, fabrica):
    c = _plataforma(web, fabrica)
    r = _alta(c, "Sistemas Tenerife", "SoporteEjemplo")
    assert "https://soporteejemplo.plataforma.test" in r.text
    with nueva_sesion() as db:
        t = db.execute(select(Tenant).where(Tenant.nombre == "Sistemas Tenerife")).scalar_one()
        d = db.execute(select(Dominio).where(Dominio.tenant_id == t.id)).scalar_one()
    assert d.host == "soporteejemplo.plataforma.test" and d.verificado and d.principal and d.tipo == "soporte"
    # Entra por ella desde el primer momento (pantalla de acceso de la empresa).
    assert web("soporteejemplo.plataforma.test").get("/login").status_code == 200
    # Nombre repetido, reservado, con punto o vacío: no.
    assert "ya es de otra empresa" in _alta(c, "Otra", "soporteejemplo").text
    assert "está reservado" in _alta(c, "Otra", "www").text
    assert "una sola palabra" in _alta(c, "Otra", "soporte.otra.es").text
    assert "una sola palabra" in _alta(c, "Otra", "").text
    with nueva_sesion() as db:
        assert db.execute(select(Tenant).where(Tenant.nombre == "Otra")).first() is None
    # La automática no se retira desde la plataforma.
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": c.csrf, "accion": "retirar_verificacion", "dominio": str(d.id)}, follow_redirects=True)
    assert "no se retira" in r.text
    with nueva_sesion() as db:
        assert db.get(Dominio, d.id).verificado


def test_la_direccion_automatica_no_se_quita_y_no_se_anaden_otras(web, fabrica):
    t = fabrica.empresa()
    with nueva_sesion() as db:
        auto = Dominio(tenant_id=t.id, host="uno.plataforma.test", verificado=True, token_verificacion="tk-auto")
        db.add(auto)
        db.commit()
        db.refresh(auto)
    a = _entrar(web, fabrica.usuario(t, "admin"), fabrica)
    pantalla = a.get("/admin/dominios").text
    assert "Automática" in pantalla and f"/admin/dominios/{auto.id}/quitar" not in pantalla
    r = a.post(f"/admin/dominios/{auto.id}/quitar", data={"csrf": a.csrf}, follow_redirects=True)
    assert "no se quita" in r.text
    # Ni el dominio base ni otra dirección suya se añaden como dominio propio.
    for host in (BASE, "otra.plataforma.test"):
        r = a.post("/admin/dominios", data={"csrf": a.csrf, "host": host, "tipo": "soporte"}, follow_redirects=True)
        assert "las da la plataforma" in r.text
    with nueva_sesion(t.id) as db:
        assert db.get(Dominio, auto.id) is not None
        assert db.execute(select(Dominio).where(Dominio.host.in_([BASE, "otra.plataforma.test"]))).first() is None
    # Un dominio propio sí.
    a.post("/admin/dominios", data={"csrf": a.csrf, "host": "soporte.unoempresa.es", "tipo": "soporte"})
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Dominio).where(Dominio.host == "soporte.unoempresa.es")).first()


def test_dar_direccion_automatica_a_una_empresa_anterior(web, fabrica):
    c = _plataforma(web, fabrica)
    t = fabrica.empresa("Antigua SL", host="soporte.antigua.es")  # creada antes de la 0.22.0, solo con su dominio
    panel = c.get("/plataforma").text
    assert "Dar dirección automática" in panel
    url = f"/plataforma/empresas/{t.id}"
    r = c.post(url, data={"csrf": c.csrf, "accion": "direccion_automatica", "acceso": "www"}, follow_redirects=True)
    assert "está reservado" in r.text
    r = c.post(url, data={"csrf": c.csrf, "accion": "direccion_automatica", "acceso": "antigua"}, follow_redirects=True)
    assert "ya entra por https://antigua.plataforma.test" in r.text
    with nueva_sesion() as db:
        doms = {d.host: d for d in db.execute(select(Dominio).where(Dominio.tenant_id == t.id)).scalars()}
        assert doms["antigua.plataforma.test"].verificado
        # Su dominio verificado sigue siendo el principal (el de los correos).
        assert doms["soporte.antigua.es"].principal and not doms["antigua.plataforma.test"].principal
        assert db.execute(select(AuditoriaPlataforma).where(AuditoriaPlataforma.accion == "direccion_automatica")).first()
    r = c.post(url, data={"csrf": c.csrf, "accion": "direccion_automatica", "acceso": "otra"}, follow_redirects=True)
    assert "ya tiene su dirección automática" in r.text


def test_cambiar_un_dominio_propio_sin_verificar(web, fabrica):
    c = _plataforma(web, fabrica)
    _alta(c, "Raíz SL", "raizsl")
    with nueva_sesion() as db:
        t = db.execute(select(Tenant).where(Tenant.nombre == "Raíz SL")).scalar_one()
        d = Dominio(tenant_id=t.id, host="raizsl.es", verificado=False, token_verificacion="tk-raiz")
        db.add(d)
        db.commit()
        db.refresh(d)
    assert "Cambiar el dominio" in c.get("/plataforma").text
    url = f"/plataforma/empresas/{t.id}"
    for host, texto in ((BASE, "es el dominio base"), ("otra.plataforma.test", "Dar dirección automática"), ("no vale", "Escribe un dominio válido")):
        r = c.post(url, data={"csrf": c.csrf, "accion": "cambiar_dominio", "dominio": str(d.id), "host": host}, follow_redirects=True)
        assert texto in r.text
    r = c.post(url, data={"csrf": c.csrf, "accion": "cambiar_dominio", "dominio": str(d.id), "host": "Soporte.RaizSL.es"}, follow_redirects=True)
    assert "raizsl.es → soporte.raizsl.es" in r.text
    with nueva_sesion() as db:
        assert db.get(Dominio, d.id).host == "soporte.raizsl.es" and not db.get(Dominio, d.id).verificado
        assert db.execute(select(AuditoriaPlataforma).where(AuditoriaPlataforma.accion == "dominio_cambiado")).first()


def _dns(tabla):
    """Consulta falsa: tabla {(nombre, tipo): [valores]}; lo que no está, «no existe»."""
    return lambda nombre, tipo, espera=10: (tabla[(nombre, tipo)], "") if (nombre, tipo) in tabla else ([], "no existe")


def test_diagnostico_explica_lo_que_falla():
    srv = "masupport.es"
    base = {(srv, "A"): ["203.0.113.10"]}
    # El caso real: el raíz con la IP de su web (Arsys) y la del servidor.
    d = diagnostico("soporteejemplo.es", "tk", srv, _dns({**base, ("soporteejemplo.es", "A"): ["198.51.100.20", "203.0.113.10"]}))
    assert not d["apunta"] and "203.0.113.10 es este servidor, pero 198.51.100.20 no" in d["mensaje"]
    assert "es un dominio raíz" in d["mensaje"] and "soporte.soporteejemplo.es" in d["mensaje"]
    d = diagnostico("soporteejemplo.es", "tk", srv, _dns({**base, ("soporteejemplo.es", "A"): ["203.0.113.10"]}))
    assert d["apunta"] and "dominio raíz" not in d["mensaje"]
    # Un CNAME hacia otro nombre que llega a la misma IP (p. ej. su dirección automática) vale.
    d = diagnostico("soporte.cliente.es", "tk", srv, _dns({**base, ("soporte.cliente.es", "CNAME"): ["cliente.masupport.es."],
                                                           ("soporte.cliente.es", "A"): ["203.0.113.10"]}))
    assert d["apunta"]
    d = diagnostico("soporte.cliente.es", "tk", srv, _dns({}))
    assert "masupport.es (el servidor) no tiene registro A" in d["mensaje"]
    assert es_raiz("empresa.es") and es_raiz("empresa.com.es") and not es_raiz("soporte.empresa.es")


def test_nombres_de_la_direccion_automatica():
    assert direccion_automatica(" Mi-Empresa ") == ("mi-empresa.plataforma.test", "")
    assert direccion_automatica("mi-empresa.plataforma.test")[0] == "mi-empresa.plataforma.test"
    for malo in ("-x", "x-", "con espacio", "eñe", "a" * 64):
        assert direccion_automatica(malo)[0] is None, malo
    assert es_automatico("x.plataforma.test") and not es_automatico(BASE) and not es_automatico("xplataforma.test")


def test_demo_reparte_sin_pasar_de_ahora():
    """Demo cargada a las 08:59 con un mensaje fijo ya a las 08:56: los cinco siguientes no pueden pasar de «ahora»."""
    from datetime import datetime, timedelta, timezone

    from scripts.demo_actividad import _repartir
    ahora = datetime(2026, 10, 20, 6, 59, tzinfo=timezone.utc)
    tope = ahora - timedelta(minutes=2)
    paso, horas = tope - timedelta(minutes=1), []
    for restantes in range(5, 0, -1):
        paso = _repartir(paso, tope, restantes)
        horas.append(paso)
    assert horas == sorted(horas) and len(set(horas)) == 5 and horas[-1] < ahora
    # Con hueco de sobra se reparten por igual hasta el cierre.
    assert _repartir(tope - timedelta(minutes=60), tope, 3) == tope - timedelta(minutes=40)


def test_alta_da_el_enlace_y_no_dice_enviada_sin_correo(web, fabrica, monkeypatch):
    """0.22.1 (caso real 20/10/2026): sin SMTP en el .env el alta decía «invitación enviada» y no llegaba nada."""
    from app.config import ajustes
    c = _plataforma(web, fabrica)
    monkeypatch.setattr(ajustes(), "smtp_host", None)
    r = _alta(c, "Sin Correo SL", "sincorreo")
    assert "https://sincorreo.plataforma.test/invitacion/" in r.text and "El correo NO se ha enviado" in r.text
    assert "invitación enviada" not in r.text
    # El enlace funciona: abre la pantalla para elegir la contraseña.
    import re
    enlace = re.search(r'value="https://sincorreo\.plataforma\.test(/invitacion/[^"]+)"', r.text).group(1)
    assert "Activa tu acceso" in web("sincorreo.plataforma.test").get(enlace).text
    monkeypatch.setattr(ajustes(), "smtp_host", "smtp.test")
    monkeypatch.setattr(ajustes(), "smtp_remitente", "no-responder@plataforma.test")
    r = _alta(c, "Con Correo SL", "concorreo")
    assert "También se le ha enviado por correo a admin@concorreo.es" in r.text


def test_probar_correo_de_la_plataforma(monkeypatch, capsys):
    """CORREO_PLATAFORMA.bat: la prueba dice si sale y, si no, por qué (y devuelve 1 para que se restaure el .env)."""
    import smtplib
    import sys

    from app.config import ajustes
    from scripts import probar_correo
    enviados = []
    monkeypatch.setattr(probar_correo, "_smtp", lambda *a: enviados.append(a))
    monkeypatch.setattr(sys, "argv", ["x", "yo@masoft.es"])
    monkeypatch.setattr(ajustes(), "smtp_host", None)
    assert probar_correo.main() == 1 and "no tiene el correo de la plataforma" in capsys.readouterr().out
    monkeypatch.setattr(ajustes(), "smtp_host", "smtp.serviciodecorreo.es")
    monkeypatch.setattr(ajustes(), "smtp_remitente", "prueba0@masoft.es")
    assert probar_correo.main() == 0 and "enviado a yo@masoft.es" in capsys.readouterr().out
    assert enviados[0][0] == "smtp.serviciodecorreo.es" and enviados[0][-1]["To"] == "yo@masoft.es"

    def falla(*a):
        raise smtplib.SMTPAuthenticationError(535, b"no")
    monkeypatch.setattr(probar_correo, "_smtp", falla)
    assert probar_correo.main() == 1 and "usuario o la contraseña" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["x", "no-es-correo"])
    assert probar_correo.main() == 1
