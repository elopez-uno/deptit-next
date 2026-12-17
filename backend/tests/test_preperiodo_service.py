"""Preperíodo: reglas de negocio sobre la base real ``deptit_next_dev`` (sin escrituras persistentes).

Mismo patrón que los tests diferenciales (``periodos_support``): conexión propia con la transacción implícita que
NUNCA se confirma, cada operación del servicio dentro de un SAVEPOINT y ROLLBACK al final.  Sesión real del
``AuthService`` sobre el ``FakeRepo`` de ``conftest`` (usuario 3: usuario_departamento, institución 1 / depto. 1).

Los casos se eligen de forma dinámica a partir de los datos (se omiten con ``skip`` si la base no los tiene) para
no depender de ids concretos.
"""

import re
import unicodedata
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import psycopg
import pytest

import audit
import db
from auth import core
from auth.service import LoginResult
from comisiones.lecturas import Lector
from comisiones.repository import ComisionesRepository
from preperiodo.repository import PreperiodoRepository
from preperiodo.service import PreperiodoError, PreperiodoService, _valores_agregados

PREPERIODO_DIR = Path(__file__).resolve().parents[1] / "preperiodo"
INST, DEPT, USUARIO_DEPARTAMENTO = 1, 1, 3
BASE = {"turno": "mañana", "sede": "Campus Virtual", "modalidad": "Presencial", "observaciones": ""}
# UTF-8 leido como cp1252/latin-1 (A-tilde, A-circunflejo, caracter de reemplazo, "a-circunflejo + euro").
# Se arma con chr() para que este archivo no contenga esos caracteres.
MOJIBAKE = re.compile("[" + chr(0xC3) + chr(0xC2) + chr(0xFFFD) + "]|" + chr(0xE2) + chr(0x20AC))


# ----------------------------------------------------------------------------------------------- fixtures
class FakeAuditStore:
    def __init__(self):
        self.events = []

    def append_separate(self, event):
        self.events.append(event.validate())


@contextmanager
def savepoint(conn):
    with conn.transaction():
        yield conn


@pytest.fixture
def db_conn():
    settings = db.load_settings()
    db.check_config(settings)
    conn = psycopg.connect(settings["database_url"], connect_timeout=5, application_name="deptit_next_tests")
    try:
        db.verify_identity(conn)  # abre la transaccion del test (implicita, nunca se confirma)
        yield conn
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture
def record(service, repo):
    row = repo.user_by_id(USUARIO_DEPARTAMENTO)[0]
    outcome = core.commercial_outcome(row)
    token = service.start_session(LoginResult(core.derive_session_user(row, outcome),
                                              core.new_metadata(row, outcome, now=service.clock()), ""))
    return service.validate(token)


@pytest.fixture
def pp(service, db_conn):
    return PreperiodoService(None, service, FakeAuditStore(), transaction=lambda: savepoint(db_conn))


@pytest.fixture
def copia(pp, record, db_conn):
    """Preperíodo creado (dentro de la transacción revertida) desde el mismo cuatrimestre del año anterior: primer
    período real con comisiones cuyo objetivo (año + 1) esté libre."""
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT p.anio, p.semestre FROM public.periodos p "
            "WHERE p.institucion_id = %s AND p.departamento_id = %s AND p.anio IS NOT NULL AND p.semestre IS NOT NULL "
            "AND EXISTS (SELECT 1 FROM public.comisiones c WHERE c.periodo_id = p.id) "
            "ORDER BY p.anio DESC, p.semestre DESC", (INST, DEPT))
        candidatos = cur.fetchall()
    for anio, semestre in candidatos:
        try:
            creado = pp.create(record, anio_objetivo=int(anio) + 1, semestre_objetivo=int(semestre),
                               modo_inicio="mismo_cuatrimestre_anterior", observaciones="test (revertido)")
        except PreperiodoError as exc:
            if exc.code in ("PREPERIODO_EXISTS", "PREVIOUS_PERIOD_NOT_FOUND"):
                continue
            raise
        if creado["comisiones"] and creado["oferta"]:
            return creado
    pytest.skip("deptit_next_dev no tiene un período base con comisiones y objetivo libre")


# ----------------------------------------------------------------------------------------------- helpers
def _norm(text):
    text = unicodedata.normalize("NFD", str(text or ""))
    return " ".join("".join(ch for ch in text if unicodedata.category(ch) != "Mn").casefold().split())


def _grupo_oficial(lector, materia_id):
    """Grupo conceptual según la unificación OFICIAL de Comisiones (oráculo independiente del servicio)."""
    if materia_id is None:
        return frozenset()
    info = lector.materia_comision(int(materia_id)) or {}
    ids = {int(x) for x in str(info.get("materia_ids") or "").split(",") if x.strip().isdigit()}
    return frozenset(ids or {int(materia_id)})


def _linea(detalle, linea_id):
    return next(r for r in detalle["oferta"] if r["id"] == linea_id)


def _crear(pp, record, pid, materia_id, nombre, adicionales=(), opcion=None):
    return pp.create_planned_commission(record, pid, dict(
        BASE, materia_id=materia_id, adicionales=list(adicionales), opcion_curricular_id=opcion,
        nombre_comision=nombre))["comision"]


def _codigo(fn):
    try:
        fn()
    except PreperiodoError as exc:
        return exc.code
    return "SIN_ERROR"


# ----------------------------------------------------------------------------------------------- estáticos
def test_modulo_sin_mojibake():
    for path in PREPERIODO_DIR.glob("*.py"):
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), path.name
        assert not MOJIBAKE.search(raw.decode("utf-8")), path.name


def test_writers_preperiodo_registrados_fuera_del_subconjunto_certificado():
    nombres = {"preperiodo.crear", "preperiodo.oferta.actualizar", "preperiodo.comision.crear",
               "preperiodo.comision.actualizar", "preperiodo.comision.eliminar"}
    assert nombres == set(audit.NEXT_WRITER_NAMES)
    assert not (audit.NEXT_WRITER_NAMES & audit.WRITER_NAMES)  # WRITER_NAMES = solo catalogo certificado (B12H)
    assert all(audit.is_registered_writer(n) for n in nombres)
    assert not audit.is_registered_writer("preperiodo.inexistente")


# ----------------------------------------------------------------------------------------------- base real
def test_filtros_escuela_y_carrera_por_pertenencia(pp, record):
    todo = pp.buscar_materias(record, 1, {})
    for opciones in (todo["escuelas"], todo["carreras"], todo["cuatrimestres"]):
        assert all(" / " not in o for o in opciones)
        assert len(opciones) == len(set(opciones))
    for campo, cantidad in (("escuela", "cantidad_escuelas"), ("carrera", "cantidad_carreras")):
        compartida = next((m for m in todo["materias"] if (m.get(cantidad) or 0) > 1), None)
        if compartida is None:
            continue
        valor = _valores_agregados(compartida[campo])[-1]
        filtrado = pp.buscar_materias(record, 1, {campo: valor})
        assert any(m["materia_id"] == compartida["materia_id"] for m in filtrado["materias"])
        assert all(valor in _valores_agregados(m[campo]) for m in filtrado["materias"])


def test_copia_canonicaliza_materia_y_conserva_vinculos(pp, record, copia, db_conn):
    disponibles = {m["materia_id"] for m in pp.buscar_materias(record, 1, {})["materias"]}
    repo = PreperiodoRepository(db_conn, INST, DEPT)
    for c in copia["comisiones"]:
        if c["materia_id"] is not None:
            assert c["materia_id"] in disponibles, c["comision_origen_id"]
        origen = repo.source_comision_materias(c["comision_origen_id"])
        if origen:
            esperado = {int(v["materia_id"]) for v in origen}
        else:  # vinculo de respaldo con la materia ORIGINAL de la comision fuente
            with db_conn.cursor() as cur:
                cur.execute("SELECT materia_id FROM public.comisiones WHERE id = %s", (c["comision_origen_id"],))
                esperado = {cur.fetchone()[0]}
        assert {v["materia_id"] for v in c["materias"]} == esperado, c["comision_origen_id"]


def test_edicion_no_academica_preserva_vinculos(pp, record, copia):
    pid = copia["preperiodo"]["id"]
    c = next(x for x in copia["comisiones"] if x["materias"])
    datos = {"recomponer": False, "materia_id": c["materia_id"], "opcion_curricular_id": c["opcion_curricular_id"],
             "adicionales": [], "nombre_comision": c["nombre_comision"], "turno": "noche",
             "sede": "Campus Virtual", "modalidad": "Virtual", "observaciones": "test"}
    r = pp.update_planned_commission(record, pid, c["id"], datos)["comision"]
    assert [v["id"] for v in r["materias"]] == [v["id"] for v in c["materias"]]  # mismas filas: no se reinsertan
    assert (r["turno"], r["sede"], r["modalidad"], r["materia_id"]) == ("noche", "Campus Virtual", "Virtual",
                                                                         c["materia_id"])
    assert _codigo(lambda: pp.update_planned_commission(record, pid, c["id"], dict(
        datos, materia_id=(c["materia_id"] or 0) + 1))) == "COMPOSITION_CHANGE_REQUIRES_RECOMPOSE"
    assert _codigo(lambda: pp.update_planned_commission(record, pid, c["id"], dict(
        datos, adicionales=[1]))) == "COMPOSITION_CHANGE_REQUIRES_RECOMPOSE"


def test_duplicados_conceptuales(pp, record, copia):
    pid = copia["preperiodo"]["id"]
    disponibles = {m["materia_id"]: m for m in pp.buscar_materias(record, 1, {})["materias"]}

    def conceptos(c):
        return {(_norm(v["codigo_snapshot"]), _norm(v["asignatura_snapshot"])) for v in c["materias"]}

    def manual_igual_a(c):
        return pp.create_planned_commission(record, pid, {
            "materia_id": c["materia_id"], "adicionales": [], "opcion_curricular_id": None,
            "nombre_comision": c["nombre_comision"], "turno": c["turno"] or "", "sede": c["sede"] or "",
            "modalidad": c["modalidad"] or "", "observaciones": ""})

    candidatas = [c for c in copia["comisiones"] if c["opcion_curricular_id"] is None
                  and c["materia_id"] in disponibles and c["materias"]
                  and "optativa" not in _norm(c["asignatura_principal"])
                  and "electiva" not in _norm(c["asignatura_principal"])]
    simple = next((c for c in candidatas if conceptos(c) == {
        (_norm(c["codigo_principal"]), _norm(c["asignatura_principal"]))}), None)
    if simple is not None:  # manual equivalente a una COPIADA de una sola materia (ids/vinculos distintos)
        assert _codigo(lambda: manual_igual_a(simple)) == "PLANNED_COMMISSION_EXISTS"
    multi = next((c for c in candidatas if len(conceptos(c)) > 1), None)
    if multi is not None:  # un multicódigo copiado NO es duplicado de la comisión normal de su principal
        assert _codigo(lambda: manual_igual_a(multi)) == "SIN_ERROR"

    normales = [m for m in disponibles.values() if "optativa" not in _norm(m["asignatura"])
                and "electiva" not in _norm(m["asignatura"])]
    a = normales[0]
    b = next(m for m in normales[1:] if _norm(m["codigo"]) != _norm(a["codigo"]))
    _crear(pp, record, pid, a["materia_id"], "TEST-N")
    assert _codigo(lambda: _crear(pp, record, pid, a["materia_id"], "TEST-N")) == "PLANNED_COMMISSION_EXISTS"
    _crear(pp, record, pid, a["materia_id"], "TEST-M", adicionales=[b["materia_id"]])
    assert _codigo(lambda: _crear(pp, record, pid, b["materia_id"], "TEST-M",
                                  adicionales=[a["materia_id"]])) == "PLANNED_COMMISSION_EXISTS"


def test_planificadas_derivadas_por_grupo_conceptual(pp, record, copia, db_conn):
    pid = copia["preperiodo"]["id"]
    oficial = Lector(ComisionesRepository(db_conn, INST, DEPT), date.today())

    def verificar(detalle):
        grupos = [(_grupo_oficial(oficial, r["materia_id"]), _norm(r["materia_especifica"])) for r in detalle["oferta"]]
        for r, (g, esp) in zip(detalle["oferta"], grupos):
            esperado = sum(1 for c in detalle["comisiones"]
                           if c["materia_id"] in g and _norm(c["materia_especifica"]) == esp)
            assert r["comisiones_planificadas"] == esperado, r["id"]
            assert r["lineas_misma_materia"] == grupos.count((g, esp)), r["id"]

    detalle = pp.detail(record, pid)
    verificar(detalle)

    # Mismo código + nombre en grupos conceptuales distintos (p. ej. TSO por carrera): no se suman entre sí.
    por_nombre = {}
    for r in detalle["oferta"]:
        por_nombre.setdefault((_norm(r["codigo"]), _norm(r["asignatura"]), _norm(r["materia_especifica"])), []).append(r)
    par = next((v for v in por_nombre.values() if len(v) > 1 and len({
        _grupo_oficial(oficial, r["materia_id"]) for r in v}) == len(v)), None)
    if par is not None:
        l1, l2 = par[0], par[1]
        antes = {l1["id"]: l1["comisiones_planificadas"], l2["id"]: l2["comisiones_planificadas"]}
        c = _crear(pp, record, pid, l1["materia_id"], "TEST-GRUPO")
        d = pp.detail(record, pid)
        assert _linea(d, l1["id"])["comisiones_planificadas"] == antes[l1["id"]] + 1
        assert _linea(d, l2["id"])["comisiones_planificadas"] == antes[l2["id"]]
        pp.delete_planned_commission(record, pid, c["id"])
        d = pp.detail(record, pid)
        assert {i: _linea(d, i)["comisiones_planificadas"] for i in antes} == antes

    # Guardar oferta no edita planificadas; sugeridas y alumnos/comision salen del conteo real.
    fila = max(detalle["oferta"], key=lambda r: r["comisiones_planificadas"])
    uo = pp.update_offer(record, fila["id"], matricula_estimada=90, capacidad_comision=50, ofertar=True,
                         observaciones="")
    nueva = _linea(uo, fila["id"])
    assert nueva["comisiones_sugeridas"] == 2
    assert nueva["comisiones_planificadas"] == fila["comisiones_planificadas"]
    assert nueva["alumnos_por_comision"] == (round(90 / fila["comisiones_planificadas"], 1)
                                             if fila["comisiones_planificadas"] else None)
    verificar(pp.detail(record, pid))
