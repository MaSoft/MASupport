"""0.27.0: la demo multiempresa contada con coherencia (scripts/demo_guiones.py; queja del usuario, 21/10/2026: «a cada paso
veo más chapuzas»). Se carga la demo y se audita lo que antes salía mal."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.bd import fijar_tenant, nueva_sesion
from app.modelos import (
    Cita, Contacto, Documento, DocumentoDestinatario, Empresa, Escalado, Fichaje, Mensaje, Pedido, PoliticaSla, Tenant, Ticket, Usuario,
)
from app.servicios.sla import festivos
from scripts import reiniciar_demo as rd

STAFF = ("admin", "coordinador", "supervisor", "tecnico", "administracion")


def test_demo_multiempresa_coherente(fabrica, monkeypatch, capsys):
    t = fabrica.empresa(nombre="Masoft Demo", host="demo-multi.test")
    fabrica.usuario(t, "admin", email="admin@masoft.es")
    monkeypatch.setattr("builtins.input", lambda _texto="": "Masoft Demo")
    rd.ejecutar(t.id, "demo-multi.test", conservar_usuarios=False)
    capsys.readouterr()
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        ten = db.get(Tenant, t.id)
        z = ZoneInfo(ten.zona_horaria or "Atlantic/Canary")
        pol = db.execute(select(PoliticaSla).where(PoliticaSla.por_defecto.is_(True))).scalars().first()
        no_lab = festivos(pol.festivos)
        laborable = lambda d: d.weekday() < 5 and d not in no_lab  # noqa: E731
        gente = {u.id: u for u in db.execute(select(Usuario)).scalars()}

        # Agenda: nada se pisa, todo en días laborables y en horario, nunca a la hora de comer; las citas azules llevan notas.
        citas = db.execute(select(Cita).order_by(Cita.usuario_id, Cita.inicio)).scalars().all()
        assert len(citas) > 20
        previa = {}
        for c in citas:
            ini, fin = c.inicio.astimezone(z), c.fin.astimezone(z)
            assert laborable(ini.date()), (c.titulo, ini)
            assert 8.25 <= ini.hour + ini.minute / 60 and fin.hour + fin.minute / 60 <= 18.0, (c.titulo, ini, fin)
            assert fin.hour + fin.minute / 60 <= 13.5 or ini.hour + ini.minute / 60 >= 14.75, ("hora de comer", c.titulo, ini)
            p = previa.get(c.usuario_id)
            assert p is None or p.fin <= c.inicio, ("solape", gente[c.usuario_id].nombre, p.titulo, c.titulo, ini)
            previa[c.usuario_id] = c
            if c.asistencia_id is None:
                assert c.notas and c.lugar, c.titulo
        assert db.execute(select(Cita).where(Cita.asistencia_id.is_(None), Cita.ticket_id.is_not(None))).first()
        assert any(c.titulo == "Reunión semanal del equipo" for c in citas)

        # El equipo solo escribe en su jornada (de 8:15 a 17:00) y nunca en festivo ni en el futuro.
        for m in db.execute(select(Mensaje).where(Mensaje.autor_usuario_id.is_not(None))).scalars():
            u = gente.get(m.autor_usuario_id)
            if u is None or u.rol not in STAFF:
                continue
            local = m.creado.astimezone(z)
            assert laborable(local.date()) and 8.2 <= local.hour + local.minute / 60 <= 17.0, (u.nombre, local, m.cuerpo[:60])
        assert not db.execute(select(Fichaje).where(Fichaje.momento > datetime.now(timezone.utc))).first()
        assert not db.execute(select(Mensaje).where(Mensaje.creado > datetime.now(timezone.utc))).first()
        for f in db.execute(select(Fichaje)).scalars():
            assert laborable(f.momento.astimezone(z).date()), ("fichaje en festivo", f.usuario_nombre, f.momento)

        # Cada ticket lo pide alguien de su empresa y lo lleva alguien del equipo.
        contactos = {c.id: c for c in db.execute(select(Contacto)).scalars()}
        tickets = db.execute(select(Ticket)).scalars().all()
        assert len(tickets) >= 50
        for tk in tickets:
            if tk.contacto_id:
                assert contactos[tk.contacto_id].empresa_id == tk.empresa_id, tk.asunto
            if tk.asignado_id:
                assert gente[tk.asignado_id].rol in ("admin", "coordinador", "supervisor", "tecnico"), tk.asunto

        # Los pedidos los aprueba alguien de esa misma empresa (o su IT).
        nombres = {}
        for c in contactos.values():
            nombres.setdefault(c.empresa_id, set()).add(c.nombre)
        for u in gente.values():
            if u.rol == "it_interino" and u.empresa_id:
                nombres.setdefault(u.empresa_id, set()).add(f"{u.nombre} (IT del cliente)")
        for p in db.execute(select(Pedido).where(Pedido.aceptado_por.is_not(None), Pedido.aceptado_por != "")).scalars():
            assert p.aceptado_por in nombres.get(p.empresa_id, set()), (p.numero, p.aceptado_por)

        # Direcciones de verdad, nóminas del mes pasado y las dos reclamaciones (una respondida y otra pendiente).
        assert not db.execute(select(Empresa).where(Empresa.direccion.like("Calle Principal%"))).first()
        nominas = db.execute(select(Documento).where(Documento.tipo == "nomina")).scalars().all()
        assert len(nominas) >= 4 and all(n.archivo_nombre.endswith(".pdf") for n in nominas)
        assert db.execute(select(DocumentoDestinatario).where(DocumentoDestinatario.respuesta == "acepto",
                                                              DocumentoDestinatario.documento_id.in_([n.id for n in nominas]))).first()
        rec = db.execute(select(Escalado).where(Escalado.tipo == "reclamacion")).scalars().all()
        assert any(e.atendido_en is None for e in rec) and any(e.atendido_en and e.respuesta for e in rec)
        # Conversaciones de guion, no frases sueltas: ningún «Hola, ya lo estamos mirando» genérico.
        assert not db.execute(select(Mensaje).where(Mensaje.cuerpo == "Hola, ya lo estamos mirando. En cuanto tengamos novedades te escribimos.")).first()
