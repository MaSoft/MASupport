"""Mi tiempo y Tiempo del equipo por día, semana, mes y fechas elegidas."""

from datetime import date, datetime, time, timedelta

from app.bd import nueva_sesion
from app.modelos import RegistroTiempo, Tenant, Ticket
from app.servicios import tickets as svc
from app.servicios import tiempo
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def test_vistas_de_periodo(web, fabrica):
    t = fabrica.empresa()
    tec = fabrica.usuario(t, "tecnico", nombre="Técnica")
    coord = fabrica.usuario(t, "coordinador")
    lunes = date(2026, 9, 7)  # semana del 7 al 13 de septiembre de 2026
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        tk = svc.crear_ticket(db, ten, asunto="Servidor lento", cuerpo="x", origen="telefono", avisar_cliente=False)
        z = tiempo.zona(ten)
        # 30 min el lunes, 45 el miércoles, 60 el 30 de septiembre y 20 el 1 de octubre
        for d, m in ((lunes, 30), (lunes + timedelta(days=2), 45), (date(2026, 9, 30), 60), (date(2026, 10, 1), 20)):
            ini = datetime.combine(d, time(10), z)
            db.add(RegistroTiempo(tenant_id=t.id, ticket_id=tk.id, usuario_id=tec.id, inicio=ini, fin=ini + timedelta(minutes=m), minutos=m))
        db.commit()
    c = _entrar(web, tec, fabrica)
    r = _ok(c, "/tiempo?vista=semana&dia=2026-09-09")
    assert "Semana del 07/09 al 13/09/2026" in r.text and "1 h 15 min" in r.text and "Por día" in r.text
    r = _ok(c, "/tiempo?vista=mes&dia=2026-09-15")
    assert "Septiembre de 2026" in r.text and "2 h 15 min" in r.text
    assert 'href="/tiempo?vista=mes&amp;dia=2026-08-01"' in r.text and 'href="/tiempo?vista=mes&amp;dia=2026-10-01"' in r.text
    r = _ok(c, "/tiempo?vista=fechas&desde=2026-09-30&hasta=2026-10-01")
    assert "Del 30/09/2026 al 01/10/2026" in r.text and "1 h 20 min" in r.text
    # Fechas al revés y periodos larguísimos no rompen nada (como mucho un año, agrupado por meses)
    r = _ok(c, "/tiempo?vista=fechas&desde=2027-12-31&hasta=2026-01-01")
    assert "Por mes" in r.text
    _ok(c, "/tiempo?vista=rara&dia=no-es-fecha")
    g = _entrar(web, coord, fabrica)
    r = _ok(g, "/tiempo/equipo?vista=mes&dia=2026-09-01")
    assert "Técnica" in r.text and "2 h 15 min" in r.text
    _ok(g, "/tiempo/equipo?vista=fechas&desde=2026-09-01&hasta=2026-10-31")
    with nueva_sesion(t.id) as db:
        assert db.query(Ticket).count() == 1
