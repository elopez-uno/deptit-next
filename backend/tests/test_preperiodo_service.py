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
def hoy(db_conn):
    """Fecha de referencia de la vigencia real: hoy, acotado al período actual del departamento (los tests no
    dependen del día en que se ejecutan)."""
    with db_conn.cursor() as cur:
        cur.execute("SELECT fecha_inicio, fecha_fin FROM public.periodos WHERE institucion_id=%s AND departamento_id=%s "
                    "ORDER BY anio DESC, semestre DESC, id DESC LIMIT 1", (INST, DEPT))
        fila = cur.fetchone()
    dia = date.today()
    if fila and fila[0] and fila[1]:
        dia = min(max(dia, date.fromisoformat(str(fila[0])[:10])), date.fromisoformat(str(fila[1])[:10]))
    return dia


@pytest.fixture
def pp(service, db_conn, hoy):
    return PreperiodoService(None, service, FakeAuditStore(), transaction=lambda: savepoint(db_conn),
                             today=lambda: hoy)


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
               "preperiodo.comision.actualizar", "preperiodo.comision.eliminar", "preperiodo.planta.generar",
               "preperiodo.planta.alta", "preperiodo.planta.quitar", "preperiodo.planta.reincorporar",
               "preperiodo.planta.designacion.actualizar", "preperiodo.planta.preliminar.crear",
               "preperiodo.planta.preliminar.actualizar", "preperiodo.planta.preliminar.vincular",
               "preperiodo.docencia.generar", "preperiodo.docencia.asignar", "preperiodo.docencia.quitar",
               "preperiodo.docencia.restaurar", "preperiodo.docencia.rol", "preperiodo.docencia.horario.crear",
               "preperiodo.docencia.horario.actualizar", "preperiodo.docencia.horario.eliminar",
               "preperiodo.proyecto_estimado.crear", "preperiodo.proyecto_estimado.actualizar",
               "preperiodo.proyecto_estimado.descartar", "preperiodo.proyecto_estimado.restaurar",
               "preperiodo.proyecto_estimado.participante.asignar",
               "preperiodo.proyecto_estimado.participante.horas",
               "preperiodo.proyecto_estimado.participante.quitar",
               "preperiodo.proyecto_estimado.participante.restaurar", "preperiodo.proyecto_estimado.no_aprobar",
               "preperiodo.proyecto_estimado.reabrir", "preperiodo.proyecto_estimado.vincular_oficial",
               "preperiodo.proyecto_estimado.formalizar", "preperiodo.proyecto_estimado.formalizar_iniciar",
               "preperiodo.proyecto_estimado.formalizar_cancelar"}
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


# ----------------------------------------------------------------------------------------------- planta (Bloque 1)
from datetime import date as _date  # noqa: E402

from psycopg.rows import dict_row  # noqa: E402

from designaciones.rules import HORAS_POR_DEDICACION, horas_segun_dedicacion, vigente_al_cierre_v269  # noqa: E402,E501
from docentes.rules import clave_cuil  # noqa: E402
from periodos.repository import PeriodosRepository  # noqa: E402
from preperiodo.service import (  # noqa: E402
    MSG_PRESTAMO_PROPIO_LOCAL, cambio_designacion, designacion_planta, designacion_vigente, movimiento_planta,
)


def _ultimo_periodo(db_conn):
    return PeriodosRepository(db_conn, INST, DEPT).last_period()


def _objetivo_libre(db_conn, base):
    """Primer (año, semestre) posterior al período actual sin Preperíodo activo."""
    with db_conn.cursor() as cur:
        for k in range(1, 30):
            anio = int(base["anio"]) + k
            cur.execute("SELECT 1 FROM public.preperiodos WHERE institucion_id=%s AND departamento_id=%s "
                        "AND anio_objetivo=%s AND semestre_objetivo=%s AND activo", (INST, DEPT, anio, base["semestre"]))
            if cur.fetchone() is None:
                return anio, int(base["semestre"])
    pytest.skip("no hay un período objetivo libre")


def _oraculo_activas(db_conn, periodo_id, dia):
    """Designaciones REALMENTE VIGENTES por CUIL en ``dia``: consulta independiente del repositorio del módulo +
    regla oficial de Designaciones (estado Activa del período en curso + ``vigente_al_cierre_v269``)."""
    with db_conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM public.designaciones WHERE institucion_id=%s AND departamento_id=%s "
                    "AND periodo_id=%s AND COALESCE(TRIM(cuil),'')<>''", (INST, DEPT, periodo_id))
        out = {}
        for r in cur.fetchall():
            if str(r["estado"] or "").strip().upper() != "ACTIVA" or not vigente_al_cierre_v269(r, dia):
                continue
            out.setdefault(clave_cuil(r["cuil"]), []).append(
                (int(r["id"]), float(r["horas"] or 0), int(r["funcion_no_docente"] or 0)))
        return out


@pytest.fixture
def con_planta(pp, record, db_conn):
    base = _ultimo_periodo(db_conn)
    if base is None:
        pytest.skip("el departamento no tiene períodos")
    anio, semestre = _objetivo_libre(db_conn, base)
    creado = pp.create(record, anio_objetivo=anio, semestre_objetivo=semestre, modo_inicio="vacio",
                       observaciones="test planta (revertido)")
    return creado, base


def test_movimiento_planta_derivado():
    assert movimiento_planta("base", True) == "renovacion"
    assert movimiento_planta("base", False) == "baja"
    assert movimiento_planta("alta", True) == "alta"
    assert movimiento_planta("alta", False) == "alta_descartada"
    with pytest.raises(ValueError):
        movimiento_planta("otro", True)


def test_designacion_planta_valores_efectivos_y_vencimiento():
    inicio = _date(2027, 1, 1)
    conc = {"id": 1, "origen": "base", "designacion_id": 9, "cargo": "Adjunto", "dedicacion": "Simple", "horas": 10,
            "tipo_designacion": "Concursado", "fecha_desde": "2020-03-01", "fecha_hasta": "2026-12-31"}
    d = designacion_planta(conc, inicio)
    assert d["vence_antes_objetivo"] and not d["cambio_proyectado"] and d["horas"] == 10.0
    # La fecha de finalización efectiva manda sobre fecha_hasta (fin real v269).
    assert not designacion_planta(dict(conc, fecha_finalizacion_efectiva="2027-06-30"), inicio)["vence_antes_objetivo"]
    # Interinos: la cascada los renueva si estaban vigentes al cierre; no se marcan.
    assert not designacion_planta(dict(conc, tipo_designacion="Interino"), inicio)["vence_antes_objetivo"]
    # Cambio proyectado (D6): el valor efectivo es COALESCE(proyectado, foto).
    p = designacion_planta(dict(conc, dedicacion_proyectada="Parcial", horas_proyectadas=20), inicio)
    assert p["dedicacion"] == "Parcial" and p["horas"] == 20.0 and p["cambio_proyectado"] and p["cargo"] == "Adjunto"


def test_planta_base_congela_designaciones_vigentes(pp, record, db_conn, con_planta, hoy):
    creado, base = con_planta
    pid = creado["preperiodo"]["id"]
    assert creado["planta_base"]["generada"] is True
    assert creado["planta_base"]["periodo"]["id"] == base["id"]
    assert creado["preperiodo"]["periodo_base_planta_id"] == base["id"]

    planta = pp.planta(record, pid)
    oraculo = _oraculo_activas(db_conn, int(base["id"]), hoy)
    docentes = {d["cuil_clave"]: d for d in planta["docentes"]}

    # Universo: exactamente los CUIL con designación activa del período actual (la base maestra NO entra).
    assert set(docentes) == set(oraculo)
    assert planta["generada"] and planta["periodo_base"]["id"] == base["id"]
    for k, filas in oraculo.items():
        d = docentes[k]
        assert {x["designacion_id"] for x in d["designaciones"]} == {f[0] for f in filas}
        assert d["horas_docencia"] == round(sum(f[1] for f in filas if not f[2]), 2)
        assert d["solo_funcion_no_docente"] == all(f[2] for f in filas)
        assert d["origen"] == "base" and d["en_planta"] and d["movimiento"] == "renovacion"

    # Oráculo de Comisiones: docentes propios con designación DOCENTE activa (v234).
    lector = Lector(ComisionesRepository(db_conn, INST, DEPT), date.today())
    v234 = lector._docentes_propios_v234(int(base["id"]))
    claves_v234 = {clave_cuil(c) for c in v234["cuil"]} if not v234.empty else set()
    con_docencia = {k for k, d in docentes.items() if not d["solo_funcion_no_docente"]}
    assert con_docencia == claves_v234
    for _, r in v234.iterrows():
        assert docentes[clave_cuil(r["cuil"])]["horas_docencia"] == round(float(r["horas_designadas"]), 2)

    r = planta["resumen"]
    assert r["base"] == r["renovaciones"] == r["proyectada"] == len(oraculo)
    assert r["bajas"] == r["altas"] == r["altas_descartadas"] == 0
    assert planta["periodo_objetivo"]["fecha_inicio"].endswith(("-01-01", "-08-01"))
    assert planta["diferencias_vigente"]["nuevos"] == []
    assert planta["diferencias_vigente"]["sin_designacion_activa"] == []
    assert planta["permisos"]["puede_generar"] is False


def test_planta_base_es_foto_congelada(pp, record, db_conn, con_planta):
    creado, base = con_planta
    pid = creado["preperiodo"]["id"]
    antes = pp.planta(record, pid)
    if not antes["docentes"]:
        pytest.skip("planta base vacía")
    d0 = next(d for d in antes["docentes"] if not d["solo_funcion_no_docente"])
    desig = next(x for x in d0["designaciones"] if not x["funcion_no_docente"])

    with db_conn.cursor() as cur:  # transacción del test: se revierte al final
        # Cambio en la designación real: la foto no cambia.
        cur.execute("UPDATE public.designaciones SET horas = COALESCE(horas,0) + 7 WHERE id = %s",
                    (desig["designacion_id"],))
        # Todas las designaciones activas del docente se finalizan: pasa a "sin designación vigente".
        cur.execute("UPDATE public.designaciones SET estado='Finalizada' WHERE periodo_id=%s AND "
                    "regexp_replace(cuil,'[^0-9]','','g')=%s AND institucion_id=%s AND departamento_id=%s",
                    (base["id"], d0["cuil_clave"], INST, DEPT))
        # Docente con designación activa nueva, fuera de la base.
        cur.execute("SELECT cuil FROM public.docentes WHERE institucion_id=%s AND departamento_id=%s "
                    "AND regexp_replace(cuil,'[^0-9]','','g') <> ALL(%s) AND length(regexp_replace(cuil,'[^0-9]','','g'))=11 "
                    "LIMIT 1", (INST, DEPT, [d["cuil_clave"] for d in antes["docentes"]]))
        fila = cur.fetchone()
        if fila:
            cur.execute("INSERT INTO public.designaciones (institucion_id, departamento_id, periodo_id, cuil, cargo, "
                        "dedicacion, horas, tipo_designacion, estado) VALUES (%s,%s,%s,%s,'JTP','Simple',10,"
                        "'Interino','Activa')", (INST, DEPT, base["id"], fila[0]))

    despues = pp.planta(record, pid)
    d1 = next(d for d in despues["docentes"] if d["id"] == d0["id"])
    assert d1["designaciones"] == d0["designaciones"] and d1["horas_docencia"] == d0["horas_docencia"]
    assert despues["resumen"] == antes["resumen"]
    dif = despues["diferencias_vigente"]
    assert d0["id"] in {x["id"] for x in dif["sin_designacion_activa"]}
    if fila:
        assert clave_cuil(fila[0]) in {clave_cuil(x["cuil"]) for x in dif["nuevos"]}
    codigos = {a["codigo"] for a in despues["advertencias"]}
    assert "BASE_SIN_DESIGNACION_VIGENTE" in codigos


def test_generar_planta_explicita_unica_y_solo_borrador(pp, record, db_conn, con_planta, hoy):
    creado, base = con_planta
    pid = creado["preperiodo"]["id"]
    # Ya generada al crear: una segunda generación se rechaza.
    assert _codigo(lambda: pp.generar_planta(record, pid)) == "PLANTA_ALREADY_GENERATED"

    # Preperíodo sin planta (como los creados antes de este bloque): se genera una sola vez.
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM public.preperiodo_planta WHERE preperiodo_id=%s", (pid,))
        cur.execute("UPDATE public.preperiodos SET periodo_base_planta_id=NULL, planta_generada_en=NULL WHERE id=%s",
                    (pid,))
    vacia = pp.planta(record, pid)
    assert not vacia["generada"] and vacia["docentes"] == [] and vacia["permisos"]["puede_generar"]
    assert "PLANTA_NO_GENERADA" in {a["codigo"] for a in vacia["advertencias"]}

    res = pp.generar_planta(record, pid)
    assert res["planta_base"]["periodo"]["id"] == base["id"]
    assert len(pp.planta(record, pid)["docentes"]) == res["planta_base"]["docentes"] == len(
        _oraculo_activas(db_conn, int(base["id"]), hoy))
    assert _codigo(lambda: pp.generar_planta(record, pid)) == "PLANTA_ALREADY_GENERATED"

    # Fuera de borrador no se genera.
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM public.preperiodo_planta WHERE preperiodo_id=%s", (pid,))
        cur.execute("UPDATE public.preperiodos SET periodo_base_planta_id=NULL, planta_generada_en=NULL, "
                    "estado='cancelado' WHERE id=%s", (pid,))
    assert _codigo(lambda: pp.generar_planta(record, pid)) == "PREPERIODO_NOT_EDITABLE"
    assert pp.planta(record, pid)["permisos"]["puede_generar"] is False


def test_planta_restricciones_de_integridad(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    docentes = pp.planta(record, pid)["docentes"]
    if not docentes:
        pytest.skip("planta base vacía")
    k = docentes[0]["cuil_clave"]
    casos = [
        # Mismo docente dos veces / alguien de la base cargado como Alta.
        ("INSERT INTO public.preperiodo_planta (preperiodo_id, cuil, cuil_clave, origen, tipo_alta) "
         "VALUES (%s, %s, %s, 'alta', 'existente')", (pid, k, k), psycopg.errors.UniqueViolation),
        # Base sin CUIL / alta sin tipo / tipo de alta en una fila de base.
        ("INSERT INTO public.preperiodo_planta (preperiodo_id, origen) VALUES (%s, 'base')", (pid,),
         psycopg.errors.CheckViolation),
        ("INSERT INTO public.preperiodo_planta (preperiodo_id, cuil_clave, origen) VALUES (%s, '1', 'alta')", (pid,),
         psycopg.errors.CheckViolation),
        ("INSERT INTO public.preperiodo_planta (preperiodo_id, cuil_clave, origen, tipo_alta) "
         "VALUES (%s, '2', 'base', 'nuevo')", (pid,), psycopg.errors.CheckViolation),
        # Planta marcada como generada sin período base.
        ("UPDATE public.preperiodos SET periodo_base_planta_id = NULL WHERE id = %s", (pid,),
         psycopg.errors.CheckViolation),
    ]
    for sql, params, error in casos:
        with pytest.raises(error):
            with savepoint(db_conn), db_conn.cursor() as cur:
                cur.execute(sql, params)


def test_horas_snapshot_coinciden_con_dedicacion(db_conn):
    """La foto guarda ``horas`` (criterio de capacidad v184 / plantel). v234 usa ``horas_segun_dedicacion``: este test
    detecta si los datos llegaran a divergir."""
    with db_conn.cursor() as cur:
        cur.execute("SELECT dedicacion, horas FROM public.designaciones WHERE UPPER(TRIM(COALESCE(estado,'')))='ACTIVA'")
        filas = cur.fetchall()
    distintas = [(d, h) for d, h in filas if float(horas_segun_dedicacion(d, h)) != float(h or 0)]
    assert distintas == []


# ----------------------------------------------------------------------------------------------- planta (Bloque 2)
def test_designacion_vigente_reglas_oficiales():
    dia = _date(2026, 10, 1)
    base = {"estado": "Activa", "fecha_desde": "2026-08-01", "fecha_hasta": "2026-12-31"}
    assert designacion_vigente(base, dia, False)
    # Finalización efectiva anterior: ya no está vigente aunque figure Activa.
    assert not designacion_vigente(dict(base, fecha_finalizacion_efectiva="2026-09-30"), dia, False)
    # Todavía no comenzó.
    assert not designacion_vigente(dict(base, fecha_desde="2026-10-02"), dia, False)
    # fecha_hasta vencida pero prórroga prevista: el fin real es la prevista (v269).
    assert designacion_vigente(dict(base, fecha_hasta="2026-09-01", fecha_hasta_prevista="2027-03-31"), dia, False)
    # Suspendida (licencia): no vigente, en período abierto o histórico.
    assert not designacion_vigente(dict(base, estado="Suspendida"), dia, False)
    assert not designacion_vigente(dict(base, estado="Suspendida"), dia, True)
    # Período en curso: una Finalizada es una baja real aunque no tenga fecha efectiva.
    assert not designacion_vigente(dict(base, estado="Finalizada"), dia, False)
    # Período histórico: Finalizada sin fecha efectiva puede ser el cierre técnico; deciden las fechas.
    assert designacion_vigente(dict(base, estado="Finalizada"), dia, True)


def test_planta_base_solo_designaciones_realmente_vigentes(pp, record, db_conn, hoy):
    base = _ultimo_periodo(db_conn)
    if base is None:
        pytest.skip("el departamento no tiene períodos")
    with db_conn.cursor() as cur:
        # Docentes con UNA sola designación (vigente y docente) en el período actual.
        cur.execute("SELECT min(id) FROM public.designaciones WHERE institucion_id=%s AND departamento_id=%s "
                    "AND periodo_id=%s AND estado='Activa' AND COALESCE(funcion_no_docente,0)=0 "
                    "GROUP BY regexp_replace(cuil,'[^0-9]','','g') HAVING count(*)=1 ORDER BY 1 LIMIT 3",
                    (INST, DEPT, base["id"]))
        ids = [r[0] for r in cur.fetchall()]
        if len(ids) < 3:
            pytest.skip("faltan docentes con una sola designación")
        ayer, luego = hoy.fromordinal(hoy.toordinal() - 1), hoy.fromordinal(hoy.toordinal() + 10)
        cur.execute("UPDATE public.designaciones SET fecha_finalizacion_efectiva=%s WHERE id=%s", (ayer.isoformat(), ids[0]))
        cur.execute("UPDATE public.designaciones SET fecha_desde=%s WHERE id=%s", (luego.isoformat(), ids[1]))
        cur.execute("UPDATE public.designaciones SET fecha_hasta=%s, fecha_hasta_prevista=%s, "
                    "fecha_finalizacion_efectiva=NULL WHERE id=%s", (ayer.isoformat(), luego.isoformat(), ids[2]))
    anio, semestre = _objetivo_libre(db_conn, base)
    creado = pp.create(record, anio_objetivo=anio, semestre_objetivo=semestre, modo_inicio="vacio", observaciones="")
    planta = pp.planta(record, creado["preperiodo"]["id"])
    ids_base = {x["designacion_id"] for d in planta["docentes"] for x in d["designaciones"]}
    assert ids[0] not in ids_base  # finalización efectiva anterior a hoy
    assert ids[1] not in ids_base  # todavía no comenzó
    assert ids[2] in ids_base      # vencida en fecha_hasta, prorrogada por la prevista
    assert {d["cuil_clave"] for d in planta["docentes"]} == set(_oraculo_activas(db_conn, int(base["id"]), hoy))


def _filas(planta):
    return {d["id"]: d for d in planta["docentes"]}


def _clave_local_sin_planta(db_conn, planta):
    """Docente con ficha PROPIA y Activa en el departamento, fuera de la planta (sin designación vigente)."""
    with db_conn.cursor() as cur:
        cur.execute("SELECT regexp_replace(cuil,'[^0-9]','','g') FROM public.docentes WHERE institucion_id=%s "
                    "AND departamento_id=%s AND COALESCE(tipo_docente,'Propio')='Propio' AND COALESCE(estado,'Activo')"
                    "='Activo' AND length(regexp_replace(cuil,'[^0-9]','','g'))=11 "
                    "AND regexp_replace(cuil,'[^0-9]','','g') <> ALL(%s) ORDER BY id",
                    (INST, DEPT, [d["cuil_clave"] for d in planta["docentes"]]))
        fila = cur.fetchone()
    return fila[0] if fila else None


def _clave_prestable(db_conn, base, planta):
    """Docente con designación docente Activa en OTRO departamento (período equivalente), ficha Activa allí y sin
    ficha en el departamento actual."""
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT regexp_replace(d.cuil,'[^0-9]','','g') AS k, d.departamento_id FROM public.designaciones d "
            "JOIN public.periodos p ON p.id=d.periodo_id AND p.departamento_id=d.departamento_id "
            "JOIN public.docentes f ON f.institucion_id=d.institucion_id AND f.departamento_id=d.departamento_id "
            " AND regexp_replace(f.cuil,'[^0-9]','','g')=regexp_replace(d.cuil,'[^0-9]','','g') "
            " AND COALESCE(f.estado,'Activo')='Activo' "
            "WHERE d.institucion_id=%s AND d.departamento_id<>%s AND p.anio=%s AND p.semestre=%s "
            "AND d.estado='Activa' AND COALESCE(d.funcion_no_docente,0)=0 "
            "AND NOT EXISTS (SELECT 1 FROM public.docentes l WHERE l.institucion_id=%s AND l.departamento_id=%s "
            " AND regexp_replace(l.cuil,'[^0-9]','','g')=regexp_replace(d.cuil,'[^0-9]','','g')) "
            "AND regexp_replace(d.cuil,'[^0-9]','','g') <> ALL(%s) ORDER BY 1 LIMIT 1",
            (INST, DEPT, base["anio"], base["semestre"], INST, DEPT, [d["cuil_clave"] for d in planta["docentes"]]))
        return cur.fetchone()


def _candidato(pp, record, pid, clave):
    res = pp.candidatos_planta(record, pid, clave)
    return next(c for c in res["candidatos"] if c["cuil_clave"] == clave)


def test_baja_y_restitucion_de_la_base(pp, record, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    antes = pp.planta(record, pid)
    d = next((x for x in antes["docentes"] if x["horas_docencia"] > 0), None)
    if d is None:
        pytest.skip("planta base vacía")

    assert pp.quitar_de_planta(record, pid, d["id"])["movimiento"] == "baja"
    p1 = pp.planta(record, pid)
    d1 = _filas(p1)[d["id"]]
    assert d1["movimiento"] == "baja" and not d1["en_planta"] and d1["designaciones"] == d["designaciones"]
    r0, r1 = antes["resumen"], p1["resumen"]
    assert (r1["base"], r1["bajas"], r1["renovaciones"], r1["proyectada"]) == (
        r0["base"], 1, r0["renovaciones"] - 1, r0["proyectada"] - 1)
    assert r1["horas_docencia_proyectada"] == round(r0["horas_docencia_proyectada"] - d["horas_docencia"], 2)
    assert r1["horas_docencia_base"] == r0["horas_docencia_base"]
    assert _codigo(lambda: pp.quitar_de_planta(record, pid, d["id"])) == "PLANTA_SIN_CAMBIO"

    # Restitución: la MISMA fila vuelve a Renovación.
    assert pp.reincorporar_a_planta(record, pid, d["id"])["movimiento"] == "renovacion"
    p2 = pp.planta(record, pid)
    assert _filas(p2)[d["id"]]["movimiento"] == "renovacion" and p2["resumen"] == r0
    assert len(p2["docentes"]) == len(antes["docentes"])
    assert _codigo(lambda: pp.reincorporar_a_planta(record, pid, d["id"])) == "PLANTA_SIN_CAMBIO"
    assert _codigo(lambda: pp.quitar_de_planta(record, pid, 999999999)) == "PLANTA_NOT_FOUND"


def test_alta_existente_descarte_y_restauracion(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    antes = pp.planta(record, pid)
    clave = _clave_local_sin_planta(db_conn, antes)
    if clave is None:
        pytest.skip("no hay docentes propios fuera de la planta")

    c = _candidato(pp, record, pid, clave)
    assert c["existente"]["puede"] and c["en_planta"] is None
    # Ficha propia local: la regla institucional de préstamo lo rechaza.
    assert not c["prestamo"]["puede"] and c["prestamo"]["motivo"] == MSG_PRESTAMO_PROPIO_LOCAL
    assert _codigo(lambda: pp.alta_planta(record, pid, {"cuil": clave, "modalidad": "prestamo"})) == \
        "PRESTAMO_NOT_ALLOWED"

    alta = {"cuil": clave, "modalidad": "existente", "cargo": "JTP", "dedicacion": "Parcial",
            "tipo_designacion": "Interino"}
    assert _codigo(lambda: pp.alta_planta(record, pid, dict(alta, dedicacion="Media"))) == "INVALID_DESIGNACION"
    assert _codigo(lambda: pp.alta_planta(record, pid, dict(alta, modalidad="renovacion"))) == "INVALID_MODALIDAD"
    fid = pp.alta_planta(record, pid, alta)["planta_id"]

    p1 = pp.planta(record, pid)
    d1 = _filas(p1)[fid]
    assert (d1["origen"], d1["tipo_alta"], d1["movimiento"], d1["en_planta"]) == ("alta", "existente", "alta", True)
    assert [(x["origen"], x["cargo"], x["dedicacion"], x["horas"], x["cambio_proyectado"]) for x in d1["designaciones"]] \
        == [("estimada", "JTP", "Parcial", float(HORAS_POR_DEDICACION["Parcial"]), False)]
    assert p1["resumen"]["altas"] == 1 and p1["resumen"]["proyectada"] == antes["resumen"]["proyectada"] + 1
    assert _candidato(pp, record, pid, clave)["en_planta"] == {"planta_id": fid, "movimiento": "alta"}

    # Duplicados: misma Alta, o alguien de la base cargado como Alta.
    assert _codigo(lambda: pp.alta_planta(record, pid, alta)) == "ALREADY_IN_PLANTA"
    base_clave = antes["docentes"][0]["cuil_clave"]
    assert _codigo(lambda: pp.alta_planta(record, pid, dict(alta, cuil=base_clave))) == "BASE_DOCENTE"

    # Descartar: la fila se conserva como "Alta descartada" y no integra la planta.
    assert pp.quitar_de_planta(record, pid, fid)["movimiento"] == "alta_descartada"
    p2 = pp.planta(record, pid)
    assert _filas(p2)[fid]["movimiento"] == "alta_descartada"
    assert (p2["resumen"]["altas"], p2["resumen"]["altas_descartadas"]) == (0, 1)
    assert p2["resumen"]["proyectada"] == antes["resumen"]["proyectada"]
    assert p2["resumen"]["horas_docencia_proyectada"] == antes["resumen"]["horas_docencia_proyectada"]
    assert _codigo(lambda: pp.alta_planta(record, pid, alta)) == "ALTA_DESCARTADA"

    # Restaurar: MISMA identidad (misma fila), vuelve a Alta.
    assert pp.reincorporar_a_planta(record, pid, fid)["movimiento"] == "alta"
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_planta WHERE preperiodo_id=%s AND cuil_clave=%s", (pid, clave))
        assert cur.fetchone()[0] == 1


def test_alta_en_prestamo_reglas_institucionales(pp, record, db_conn, con_planta):
    creado, base = con_planta
    pid = creado["preperiodo"]["id"]
    antes = pp.planta(record, pid)
    fila = _clave_prestable(db_conn, base, antes)
    if fila is None:
        pytest.skip("no hay docentes prestables desde otro departamento")
    clave, dep_origen = fila

    c = _candidato(pp, record, pid, clave)
    assert c["prestamo"]["puede"], c["prestamo"]
    assert dep_origen in {o["id"] for o in c["prestamo"]["origenes"]}
    assert all(not f["local"] for f in c["fichas"])  # sin ficha local: se crearía al materializar
    assert c["advertencias"]

    with db_conn.cursor() as cur:
        cur.execute("SELECT id FROM public.departamentos WHERE institucion_id=%s AND id <> ALL(%s) ORDER BY id LIMIT 1",
                    (INST, [o["id"] for o in c["prestamo"]["origenes"]]))
        otro = cur.fetchone()[0]
    assert _codigo(lambda: pp.alta_planta(record, pid, {"cuil": clave, "modalidad": "prestamo",
                                                        "origen_prestamo_id": otro})) == "ORIGEN_NOT_ALLOWED"
    fid = pp.alta_planta(record, pid, {"cuil": clave, "modalidad": "prestamo",
                                       "origen_prestamo_id": dep_origen})["planta_id"]
    d = _filas(pp.planta(record, pid))[fid]
    assert (d["tipo_alta"], d["movimiento"], d["designaciones"]) == ("prestamo", "alta", [])
    assert d["departamento_origen"] == next(o["nombre"] for o in c["prestamo"]["origenes"] if o["id"] == dep_origen)

    # Restaurar un préstamo revalida la regla con los datos de hoy.
    pp.quitar_de_planta(record, pid, fid)
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.docentes SET estado='Licencia' WHERE institucion_id=%s AND departamento_id=%s "
                    "AND regexp_replace(cuil,'[^0-9]','','g')=%s", (INST, dep_origen, clave))
    assert _codigo(lambda: pp.reincorporar_a_planta(record, pid, fid)) in ("PRESTAMO_NOT_ALLOWED", "ORIGEN_NOT_ALLOWED")


def test_cambio_proyectado_de_designacion(pp, record, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    antes = pp.planta(record, pid)
    d = next((x for x in antes["docentes"]
              if any(not y["funcion_no_docente"] and y["dedicacion"] in HORAS_POR_DEDICACION for y in x["designaciones"])),
             None)
    if d is None:
        pytest.skip("sin designaciones con dedicación de catálogo")
    desig = next(y for y in d["designaciones"] if not y["funcion_no_docente"] and y["dedicacion"] in HORAS_POR_DEDICACION)
    nueva = next(k for k in HORAS_POR_DEDICACION if k != desig["dedicacion"])

    pp.actualizar_designacion_planta(record, pid, desig["id"], {"dedicacion": nueva})
    p1 = pp.planta(record, pid)
    d1 = _filas(p1)[d["id"]]
    x1 = next(y for y in d1["designaciones"] if y["id"] == desig["id"])
    assert d1["movimiento"] == "renovacion"  # sigue siendo Renovación: no hay cuarto movimiento
    assert (x1["dedicacion"], x1["horas"], x1["cambio_proyectado"]) == (nueva, float(HORAS_POR_DEDICACION[nueva]), True)
    assert (x1["cargo"], x1["tipo_designacion"]) == (desig["cargo"], desig["tipo_designacion"])
    assert x1["foto"]["dedicacion"] == desig["dedicacion"] and x1["foto"]["horas"] == desig["horas"]
    delta = HORAS_POR_DEDICACION[nueva] - desig["horas"]
    assert d1["horas_docencia"] == round(d["horas_docencia"] + delta, 2)
    assert p1["resumen"]["horas_docencia_proyectada"] == round(antes["resumen"]["horas_docencia_proyectada"] + delta, 2)
    assert p1["resumen"]["horas_docencia_base"] == antes["resumen"]["horas_docencia_base"]  # la base es la foto
    assert d1["horas_docencia_foto"] == d["horas_docencia_foto"]

    # Valores iguales a la foto (o vacíos) = sin cambio: nada redundante queda guardado.
    pp.actualizar_designacion_planta(record, pid, desig["id"], {"dedicacion": desig["dedicacion"],
                                                                 "cargo": desig["cargo"]})
    x2 = next(y for y in _filas(pp.planta(record, pid))[d["id"]]["designaciones"] if y["id"] == desig["id"])
    assert x2 == desig
    assert _codigo(lambda: pp.actualizar_designacion_planta(record, pid, desig["id"], {"dedicacion": "Media"})) == \
        "INVALID_DESIGNACION"

    # Fuera de la planta (Baja) no se proyectan cambios.
    pp.quitar_de_planta(record, pid, d["id"])
    assert _codigo(lambda: pp.actualizar_designacion_planta(record, pid, desig["id"], {"dedicacion": nueva})) == \
        "DOCENTE_FUERA_DE_PLANTA"


def test_cambio_designacion_puro():
    foto = {"cargo": "Ayudante de primera", "dedicacion": "Simple", "horas": 10, "tipo_designacion": "Interino"}
    # Cargo equivalente al canónico de la foto: sin cambio.
    assert cambio_designacion(foto, "Ayudante 1ra", "", "") == {
        "cargo": None, "dedicacion": None, "tipo_designacion": None, "horas": None}
    c = cambio_designacion(foto, "JTP", "Exclusiva", "Interino")
    assert c == {"cargo": "JTP", "dedicacion": "Exclusiva", "tipo_designacion": None, "horas": 40.0}


def test_movimientos_requieren_planta_generada_y_borrador(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    d = pp.planta(record, pid)["docentes"]
    if not d:
        pytest.skip("planta base vacía")
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodos SET estado='cancelado' WHERE id=%s", (pid,))
    assert _codigo(lambda: pp.quitar_de_planta(record, pid, d[0]["id"])) == "PREPERIODO_NOT_EDITABLE"
    assert pp.planta(record, pid)["permisos"]["puede_editar"] is False
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodos SET estado='borrador', planta_generada_en=NULL, "
                    "periodo_base_planta_id=NULL WHERE id=%s", (pid,))
        cur.execute("DELETE FROM public.preperiodo_planta WHERE preperiodo_id=%s", (pid,))
    assert _codigo(lambda: pp.alta_planta(record, pid, {"cuil": d[0]["cuil"], "modalidad": "prestamo"})) == \
        "PLANTA_NOT_GENERATED"


def test_planta_movimientos_restricciones_db(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    docentes = pp.planta(record, pid)["docentes"]
    if not docentes:
        pytest.skip("planta base vacía")
    casos = [
        # Departamento de origen solo en Altas en préstamo.
        ("UPDATE public.preperiodo_planta SET departamento_origen_id=%s WHERE id=%s", (DEPT, docentes[0]["id"])),
        # Designación estimada sin sus valores.
        ("INSERT INTO public.preperiodo_planta_designaciones (planta_id, origen) VALUES (%s, 'estimada')",
         (docentes[0]["id"],)),
    ]
    for sql, params in casos:
        with pytest.raises(psycopg.errors.CheckViolation):
            with savepoint(db_conn), db_conn.cursor() as cur:
                cur.execute(sql, params)


def test_candidatos_busqueda_minima_y_por_cuil(pp, record, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    assert pp.candidatos_planta(record, pid, "ab")["candidatos"] == []
    d = pp.planta(record, pid)["docentes"]
    if not d:
        pytest.skip("planta base vacía")
    # Búsqueda por dígitos de CUIL aunque se guarde con guiones; los de la base se informan con su movimiento.
    c = _candidato(pp, record, pid, d[0]["cuil_clave"])
    assert c["en_planta"] == {"planta_id": d[0]["id"], "movimiento": "renovacion"}


# ----------------------------------------------------------------------------------------------- planta (Bloque 3)
from preperiodo.service import MSG_EMAIL_VACIO, MSG_HOMONIMO, nombre_similar  # noqa: E402

PRELIMINAR = {"apellido": "Zzpruebaapellido", "nombres": "Zzprueba Nombre", "email": "zz@test.local",
              "observaciones": "", "cargo": "Adjunto", "dedicacion": "Parcial", "tipo_designacion": "Interino"}


def _cuiles_libres(db_conn, n):
    """CUIL de 11 dígitos que NO existen en la base maestra de la institución (formato con guiones)."""
    with db_conn.cursor() as cur:
        cur.execute("SELECT regexp_replace(cuil,'[^0-9]','','g') FROM public.docentes WHERE institucion_id=%s", (INST,))
        usados = {r[0] for r in cur.fetchall()}
    out, base = [], 99000000
    while len(out) < n:
        base += 1
        k = f"20{base}7"
        if k not in usados:
            out.append(f"{k[:2]}-{k[2:10]}-{k[10]}")
    return out


def _auditoria(db_conn, operacion):
    with db_conn.cursor() as cur:
        cur.execute("SELECT outcome, entity_id FROM public.b12h_audit_log WHERE operation=%s ORDER BY audit_id",
                    (operacion,))
        return cur.fetchall()


def _crear_pre(pp, record, pid, cuil, **extra):
    return pp.crear_preliminar(record, pid, dict(PRELIMINAR, cuil=cuil, **extra))


def test_nombre_similar_puro():
    assert nombre_similar("Pérez", "Juan Carlos", "PEREZ, Juan Carlos")
    assert nombre_similar("Pérez", "Juan", "Juan Pérez")
    assert nombre_similar("Perez", "Juan Carlos", "Pérez, Juan")      # mismo apellido + primer nombre
    assert not nombre_similar("Perez", "Juan", "Gómez, Juan")
    assert not nombre_similar("", "Juan", "Juan")


def test_preliminar_creacion_valida(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    antes = pp.planta(record, pid)
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.docentes")
        docentes_antes = cur.fetchone()[0]
    cuil = _cuiles_libres(db_conn, 1)[0]

    res = _crear_pre(pp, record, pid, cuil, email="")
    assert res["movimiento"] == "alta" and res["advertencias"] == [MSG_EMAIL_VACIO]
    p1 = pp.planta(record, pid)
    d = _filas(p1)[res["planta_id"]]
    assert (d["identidad"], d["tipo_alta"], d["movimiento"], d["en_planta"]) == ("preliminar", "nuevo", "alta", True)
    assert d["cuil"] == cuil and d["cuil_clave"] == clave_cuil(cuil)
    assert d["nombre"] == f"{PRELIMINAR['apellido']}, {PRELIMINAR['nombres']}"
    assert d["preliminar"]["id"] == res["preliminar_id"] and not d["preliminar"]["vinculado"]
    # Horas derivadas de la dedicación (regla oficial), nunca escritas por el usuario.
    assert [(x["origen"], x["dedicacion"], x["horas"]) for x in d["designaciones"]] == [
        ("estimada", "Parcial", float(HORAS_POR_DEDICACION["Parcial"]))]
    assert d["horas_docencia"] == float(HORAS_POR_DEDICACION["Parcial"])
    assert d["avisos"] == [MSG_EMAIL_VACIO] and not d["cuil_en_base_maestra"]
    assert (p1["resumen"]["altas"], p1["resumen"]["preliminares"]) == (1, 1)
    assert p1["resumen"]["proyectada"] == antes["resumen"]["proyectada"] + 1
    # No se crea ninguna ficha oficial.
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.docentes")
        assert cur.fetchone()[0] == docentes_antes
    assert _auditoria(db_conn, "preperiodo.planta.preliminar.crear")[-1] == ("SUCCESS", clave_cuil(cuil))


def test_preliminar_cuil_obligatorio_invalido_y_datos_minimos(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    cuil = _cuiles_libres(db_conn, 1)[0]
    assert _codigo(lambda: _crear_pre(pp, record, pid, "")) == "INVALID_CUIL"
    assert _codigo(lambda: _crear_pre(pp, record, pid, "20-1234-5")) == "INVALID_CUIL"
    assert _codigo(lambda: _crear_pre(pp, record, pid, "20-1234567A-9")) == "INVALID_CUIL"
    assert _codigo(lambda: _crear_pre(pp, record, pid, cuil, apellido=" ")) == "NOMBRE_REQUIRED"
    assert _codigo(lambda: _crear_pre(pp, record, pid, cuil, nombres="")) == "NOMBRE_REQUIRED"
    assert _codigo(lambda: _crear_pre(pp, record, pid, cuil, email="sin-arroba")) == "INVALID_EMAIL"
    for campo in ("cargo", "dedicacion", "tipo_designacion"):
        assert _codigo(lambda: _crear_pre(pp, record, pid, cuil, **{campo: ""})) == "INVALID_DESIGNACION"
    assert pp.planta(record, pid)["resumen"]["preliminares"] == 0  # nada quedó escrito


def test_preliminar_cuil_duplicado_bloqueado(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    planta = pp.planta(record, pid)
    if not planta["docentes"]:
        pytest.skip("planta base vacía")
    # En la base maestra institucional (cualquier departamento): usar "Agregar docente existente".
    with db_conn.cursor() as cur:
        cur.execute("SELECT cuil FROM public.docentes WHERE institucion_id=%s AND departamento_id<>%s "
                    "AND length(regexp_replace(cuil,'[^0-9]','','g'))=11 LIMIT 1", (INST, DEPT))
        otro_depto = cur.fetchone()[0]
    assert _codigo(lambda: _crear_pre(pp, record, pid, otro_depto)) == "CUIL_EN_BASE_MAESTRA"
    # En la planta (docente de la base): también existe en la base maestra.
    assert _codigo(lambda: _crear_pre(pp, record, pid, planta["docentes"][0]["cuil"])) in (
        "CUIL_EN_BASE_MAESTRA", "BASE_DOCENTE")
    # Entre preliminares, con otro formato del mismo CUIL.
    cuil = _cuiles_libres(db_conn, 1)[0]
    _crear_pre(pp, record, pid, cuil)
    assert _codigo(lambda: _crear_pre(pp, record, pid, cuil.replace("-", ""))) == "PRELIMINAR_DUPLICADO"
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_docentes_preliminares WHERE preperiodo_id=%s", (pid,))
        assert cur.fetchone()[0] == 1


def test_preliminar_homonimo_advierte_pero_permite(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    with db_conn.cursor() as cur:
        cur.execute("SELECT apellido, nombres FROM public.docentes WHERE institucion_id=%s "
                    "AND COALESCE(TRIM(apellido),'')<>'' AND COALESCE(TRIM(nombres),'')<>'' LIMIT 1", (INST,))
        fila = cur.fetchone()
    if fila is None:
        pytest.skip("sin fichas con apellido y nombres")
    c1, c2 = _cuiles_libres(db_conn, 2)
    v = pp.verificar_preliminar(record, pid, dict(PRELIMINAR, cuil=c1, apellido=fila[0], nombres=fila[1]))
    assert v["valido"] and MSG_HOMONIMO in v["advertencias"] and v["horas"] == float(HORAS_POR_DEDICACION["Parcial"])
    assert any(h["origen"] == "base_maestra" for h in v["homonimos"])
    res = _crear_pre(pp, record, pid, c1, apellido=fila[0], nombres=fila[1])
    assert MSG_HOMONIMO in res["advertencias"]
    # Mismo nombre que otro preliminar, otro CUIL: advierte, no fusiona.
    res2 = _crear_pre(pp, record, pid, c2, apellido=fila[0], nombres=fila[1])
    assert any(h["origen"] == "preliminar" for h in res2["homonimos"])
    assert res2["planta_id"] != res["planta_id"]
    p = pp.planta(record, pid)
    assert MSG_HOMONIMO in _filas(p)[res2["planta_id"]]["avisos"]
    assert "PRELIMINAR_HOMONIMOS" in {a["codigo"] for a in p["advertencias"]}


def test_preliminar_verificar_no_escribe(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    cuil = _cuiles_libres(db_conn, 1)[0]
    assert pp.verificar_preliminar(record, pid, dict(PRELIMINAR, cuil="123"))["bloqueo"]["codigo"] == "INVALID_CUIL"
    assert pp.verificar_preliminar(record, pid, dict(PRELIMINAR, cuil=cuil))["valido"]
    assert pp.planta(record, pid)["resumen"]["preliminares"] == 0


def test_preliminar_edicion(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    c1, c2, c3 = _cuiles_libres(db_conn, 3)
    a = _crear_pre(pp, record, pid, c1)
    _crear_pre(pp, record, pid, c2)
    fid = a["planta_id"]

    # Nombre + dedicación: las horas se vuelven a derivar.
    pp.actualizar_preliminar(record, pid, fid, dict(PRELIMINAR, cuil=c1, apellido="Zzotro", dedicacion="Exclusiva"))
    d = _filas(pp.planta(record, pid))[fid]
    assert d["nombre"].startswith("Zzotro, ") and d["preliminar"]["apellido"] == "Zzotro"
    assert [(x["dedicacion"], x["horas"]) for x in d["designaciones"]] == [
        ("Exclusiva", float(HORAS_POR_DEDICACION["Exclusiva"]))]

    # CUIL válido nuevo: la fila de planta lo toma (misma fila, mismo preliminar).
    pp.actualizar_preliminar(record, pid, fid, dict(PRELIMINAR, cuil=c3))
    d = _filas(pp.planta(record, pid))[fid]
    assert (d["cuil"], d["cuil_clave"], d["preliminar"]["id"]) == (c3, clave_cuil(c3), a["preliminar_id"])

    # CUIL duplicado (otro preliminar) o de la base maestra: bloqueado, sin cambios.
    assert _codigo(lambda: pp.actualizar_preliminar(record, pid, fid, dict(PRELIMINAR, cuil=c2))) == \
        "PRELIMINAR_DUPLICADO"
    with db_conn.cursor() as cur:
        cur.execute("SELECT cuil FROM public.docentes WHERE institucion_id=%s AND "
                    "length(regexp_replace(cuil,'[^0-9]','','g'))=11 LIMIT 1", (INST,))
        real = cur.fetchone()[0]
    assert _codigo(lambda: pp.actualizar_preliminar(record, pid, fid, dict(PRELIMINAR, cuil=real))) == \
        "CUIL_EN_BASE_MAESTRA"
    assert _filas(pp.planta(record, pid))[fid]["cuil"] == c3
    # Solo preliminares se editan así.
    base = next(x for x in pp.planta(record, pid)["docentes"] if x["origen"] == "base")
    assert _codigo(lambda: pp.actualizar_preliminar(record, pid, base["id"], dict(PRELIMINAR, cuil=c1))) == \
        "NO_ES_PRELIMINAR"
    assert _auditoria(db_conn, "preperiodo.planta.preliminar.actualizar")


def test_preliminar_descarte_y_restauracion(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    antes = pp.planta(record, pid)
    c1 = _cuiles_libres(db_conn, 1)[0]
    res = _crear_pre(pp, record, pid, c1)
    fid = res["planta_id"]

    assert pp.quitar_de_planta(record, pid, fid)["movimiento"] == "alta_descartada"
    p = pp.planta(record, pid)
    d = _filas(p)[fid]
    assert d["movimiento"] == "alta_descartada" and d["preliminar"]["apellido"] == PRELIMINAR["apellido"]
    assert (p["resumen"]["altas"], p["resumen"]["preliminares"], p["resumen"]["altas_descartadas"]) == (0, 0, 1)
    assert p["resumen"]["horas_docencia_proyectada"] == antes["resumen"]["horas_docencia_proyectada"]
    # Un preliminar descartado se restaura; no se crea otro con el mismo CUIL.
    assert _codigo(lambda: _crear_pre(pp, record, pid, c1)) == "ALTA_DESCARTADA"
    # Datos editables aun descartado (se conservan y corrigen).
    pp.actualizar_preliminar(record, pid, fid, dict(PRELIMINAR, cuil=c1, nombres="Zzcorregido"))
    assert pp.reincorporar_a_planta(record, pid, fid)["movimiento"] == "alta"
    d = _filas(pp.planta(record, pid))[fid]
    assert d["en_planta"] and d["preliminar"]["nombres"] == "Zzcorregido" and d["designaciones"]


def test_preliminar_restaurar_bloqueado_si_el_cuil_paso_a_existir_y_vinculo(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    c1, c2 = _cuiles_libres(db_conn, 2)
    res = _crear_pre(pp, record, pid, c1)
    fid, prid = res["planta_id"], res["preliminar_id"]

    # Vincular exige que el CUIL ya exista en la base maestra.
    assert _codigo(lambda: pp.vincular_preliminar(record, pid, fid)) == "CUIL_NO_INSTITUCIONAL"

    pp.quitar_de_planta(record, pid, fid)
    # Mientras estuvo descartado aparece un docente REAL con el mismo CUIL (en otro departamento).
    with db_conn.cursor() as cur:
        cur.execute("SELECT id FROM public.departamentos WHERE institucion_id=%s AND id<>%s ORDER BY id LIMIT 1",
                    (INST, DEPT))
        otro = cur.fetchone()[0]
        cur.execute("INSERT INTO public.docentes (institucion_id, departamento_id, cuil, apellido, nombres, estado, "
                    "tipo_docente) VALUES (%s,%s,%s,'Zzreal','Persona','Activo','Propio')", (INST, otro, c1))
    p = pp.planta(record, pid)
    assert _filas(p)[fid]["cuil_en_base_maestra"]
    assert "PRELIMINAR_CUIL_INSTITUCIONAL" in {a["codigo"] for a in p["advertencias"]}
    assert _codigo(lambda: pp.reincorporar_a_planta(record, pid, fid)) == "PRELIMINAR_CUIL_INSTITUCIONAL"
    # Tampoco puede cargarse como Alta existente: ya es un preliminar (descartado) de esta planta.
    assert _codigo(lambda: pp.alta_planta(record, pid, {"cuil": c1, "modalidad": "existente", "cargo": "JTP",
                                                        "dedicacion": "Simple", "tipo_designacion": "Interino"})) \
        == "ALTA_DESCARTADA"

    # Vincular: MISMA fila (planta_id), mismo preliminar de origen, designación estimada conservada.
    designaciones_antes = _filas(p)[fid]["designaciones"]
    v = pp.vincular_preliminar(record, pid, fid)
    assert (v["planta_id"], v["preliminar_id"], v["identidad"]) == (fid, prid, "institucional")
    d = _filas(pp.planta(record, pid))[fid]
    assert (d["identidad"], d["tipo_alta"], d["nombre"]) == ("institucional", "existente", "Zzreal, Persona")
    assert d["preliminar"]["vinculado"] and d["preliminar"]["id"] == prid
    assert d["designaciones"] == designaciones_antes
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_planta WHERE preperiodo_id=%s AND cuil_clave=%s",
                    (pid, clave_cuil(c1)))
        assert cur.fetchone()[0] == 1
    # Ya vinculado: se restaura como docente existente y no se edita ni se vuelve a vincular como preliminar.
    assert pp.reincorporar_a_planta(record, pid, fid)["movimiento"] == "alta"
    assert _codigo(lambda: pp.vincular_preliminar(record, pid, fid)) == "NO_ES_PRELIMINAR"
    assert _codigo(lambda: pp.actualizar_preliminar(record, pid, fid, dict(PRELIMINAR, cuil=c2))) == "NO_ES_PRELIMINAR"
    assert _auditoria(db_conn, "preperiodo.planta.preliminar.vincular")[-1] == ("SUCCESS", str(fid))


def test_preliminar_operaciones_requieren_borrador(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    c1, c2 = _cuiles_libres(db_conn, 2)
    fid = _crear_pre(pp, record, pid, c1)["planta_id"]
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodos SET estado='cancelado' WHERE id=%s", (pid,))
    assert _codigo(lambda: _crear_pre(pp, record, pid, c2)) == "PREPERIODO_NOT_EDITABLE"
    assert _codigo(lambda: pp.actualizar_preliminar(record, pid, fid, dict(PRELIMINAR, cuil=c1))) == \
        "PREPERIODO_NOT_EDITABLE"
    assert _codigo(lambda: pp.vincular_preliminar(record, pid, fid)) == "PREPERIODO_NOT_EDITABLE"
    assert _codigo(lambda: pp.quitar_de_planta(record, pid, fid)) == "PREPERIODO_NOT_EDITABLE"


def test_preliminar_restricciones_db(pp, record, db_conn, con_planta):
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    c1, c2 = _cuiles_libres(db_conn, 2)
    res = _crear_pre(pp, record, pid, c1)
    fid, prid = res["planta_id"], res["preliminar_id"]
    k1, k2 = clave_cuil(c1), clave_cuil(c2)
    base_id = next(d["id"] for d in pp.planta(record, pid)["docentes"] if d["origen"] == "base")
    casos = [
        # CUIL obligatorio de 11 dígitos; apellido y nombres obligatorios.
        ("INSERT INTO public.preperiodo_docentes_preliminares (preperiodo_id, apellido, nombres, cuil, cuil_clave) "
         "VALUES (%s,'A','B','','')", (pid,), psycopg.errors.CheckViolation),
        ("INSERT INTO public.preperiodo_docentes_preliminares (preperiodo_id, apellido, nombres, cuil, cuil_clave) "
         "VALUES (%s,' ','B',%s,%s)", (pid, c2, k2), psycopg.errors.CheckViolation),
        # CUIL duplicado entre preliminares.
        ("INSERT INTO public.preperiodo_docentes_preliminares (preperiodo_id, apellido, nombres, cuil, cuil_clave) "
         "VALUES (%s,'A','B',%s,%s)", (pid, c1, k1), psycopg.errors.UniqueViolation),
        # Alta 'nuevo' sin preliminar.
        ("INSERT INTO public.preperiodo_planta (preperiodo_id, cuil, cuil_clave, origen, tipo_alta) "
         "VALUES (%s,%s,%s,'alta','nuevo')", (pid, c2, k2), psycopg.errors.CheckViolation),
        # Un preliminar no puede colgar de una fila de base ni de un préstamo.
        ("UPDATE public.preperiodo_planta SET preliminar_id=%s WHERE id=%s", (prid, base_id),
         psycopg.errors.CheckViolation),
        # La fila de planta no puede tener otro CUIL que su preliminar (FK compuesta).
        ("UPDATE public.preperiodo_planta SET cuil_clave=%s WHERE id=%s", (k2, fid),
         psycopg.errors.ForeignKeyViolation),
        # No se borra un preliminar con fila de planta.
        ("DELETE FROM public.preperiodo_docentes_preliminares WHERE id=%s", (prid,),
         psycopg.errors.ForeignKeyViolation),
    ]
    for sql, params, error in casos:
        with pytest.raises(error):
            with savepoint(db_conn), db_conn.cursor() as cur:
                cur.execute(sql, params)
    # Borrar el Preperíodo arrastra planta y preliminares (la FK NO ACTION permite la cascada).
    with savepoint(db_conn), db_conn.cursor() as cur:
        cur.execute("DELETE FROM public.preperiodos WHERE id=%s", (pid,))
        cur.execute("SELECT count(*) FROM public.preperiodo_docentes_preliminares WHERE preperiodo_id=%s", (pid,))
        assert cur.fetchone()[0] == 0
    # (la transacción del test se revierte completa al final)


def test_preliminar_fallo_revierte_todo(pp, record, db_conn, con_planta, monkeypatch):
    """Transaccionalidad: si falla la escritura de la designación estimada, no queda ni el preliminar ni su fila."""
    creado, _ = con_planta
    pid = creado["preperiodo"]["id"]
    c1 = _cuiles_libres(db_conn, 1)[0]

    def explota(self, *a, **k):
        raise RuntimeError("falla simulada")

    monkeypatch.setattr(PreperiodoRepository, "insert_planta_designacion_estimada", explota)
    assert _codigo(lambda: _crear_pre(pp, record, pid, c1)) == "DB_WRITE"
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_docentes_preliminares WHERE preperiodo_id=%s", (pid,))
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM public.preperiodo_planta WHERE preperiodo_id=%s AND cuil_clave=%s",
                    (pid, clave_cuil(c1)))
        assert cur.fetchone()[0] == 0
    ultimo = pp.audit_store.events[-1]
    assert (ultimo.operation, ultimo.outcome) == ("preperiodo.planta.preliminar.crear", "FAILED")


# ----------------------------------------------------------------------------------------------- docencia (Bloque 4)
from preperiodo.service import (  # noqa: E402
    FUENTE_CARGA_SEMANAL, FUENTE_HORARIO_COMISION, FUENTE_HORARIO_PERSONALIZADO, carga_semanal_comision,
    estado_asignacion, horas_asignacion, normalizar_franja, resolver_equivalente, rol_asignacion,
    roles_desde_cargos, superposiciones_locales,
)


def _fuente(id_, identidad, nombre="C1", opcion=None, turno="Mañana", sede="Sede", modalidad="Presencial"):
    return {"id": id_, "identidad": identidad, "nombre_comision": nombre, "opcion_curricular_id": opcion,
            "turno": turno, "sede": sede, "modalidad": modalidad}


def test_resolver_equivalente_puro():
    ident = frozenset({"MAT-1"})
    plan = {"nombre_comision": " c1 ", "opcion_curricular_id": None, "turno": "Mañana", "sede": "Sede",
            "modalidad": "Presencial"}
    # Único candidato con la misma identidad académica + opción + nombre.
    assert resolver_equivalente(plan, ident, [_fuente(1, ident), _fuente(2, frozenset({"MAT-2"}))]) == \
        {"metodo": "conceptual", "comision_historica_id": 1, "candidatos": 1}
    # Ninguno: nombre aislado o identidad aislada no alcanzan.
    assert resolver_equivalente(plan, ident, [_fuente(1, frozenset({"MAT-2"})), _fuente(2, ident, "C2")]) == \
        {"metodo": "ninguna", "comision_historica_id": None, "candidatos": 0}
    # La opción curricular (OE) forma parte de la identidad.
    assert resolver_equivalente(plan, ident, [_fuente(1, ident, opcion=7)])["metodo"] == "ninguna"
    # Varios: turno/sede/modalidad solo desempatan; empate -> ambigua (no se elige).
    assert resolver_equivalente(plan, ident, [_fuente(1, ident, turno="Noche"), _fuente(2, ident)]) == \
        {"metodo": "conceptual", "comision_historica_id": 2, "candidatos": 2}
    assert resolver_equivalente(plan, ident, [_fuente(1, ident), _fuente(2, ident)]) == \
        {"metodo": "ambigua", "comision_historica_id": None, "candidatos": 2}


def test_franjas_rol_horas_y_superposicion_puros():
    assert normalizar_franja(" Miércoles ", "08:00", "10:30") == {
        "dia": "Miércoles", "hora_inicio": "08:00", "hora_fin": "10:30", "horas": 2.5}
    # Igual que Comisiones (``_opcion(dia, DIAS_SEMANA)``): el día debe ser exactamente uno del catálogo.
    # Regla oficial (``calcular_horas_desde_texto`` / ``agregar_horario``): fin < inicio cruza la medianoche y es
    # válida; solo la franja de cero horas se rechaza.
    assert normalizar_franja("Lunes", "22:00", "01:30") == {
        "dia": "Lunes", "hora_inicio": "22:00", "hora_fin": "01:30", "horas": 3.5}
    assert normalizar_franja("Viernes", "10:00", "09:00")["horas"] == 23.0
    for dia, hi, hf in (("miercoles", "08:00", "10:00"), ("Feriado", "08:00", "10:00"), ("Lunes", "10:00", "10:00"),
                        ("Lunes", "8", "10:00")):
        with pytest.raises(PreperiodoError) as e:
            normalizar_franja(dia, hi, hf)
        assert e.value.code == "INVALID_HORARIO"

    assert roles_desde_cargos(["Ayudante de primera", "Profesor Titular", "Titular"]) == ["Titular", "Ayudante 1ra"]
    assert rol_asignacion(["JTP"], "Titular")["rol"] == "JTP"                       # único: automático
    assert rol_asignacion(["Titular", "JTP"], None) == {"rol": "Titular", "modo": "jerarquia",
                                                         "opciones": ["Titular", "JTP"]}
    assert rol_asignacion(["Titular", "JTP"], "JTP")["modo"] == "elegido"
    assert rol_asignacion([], None)["modo"] == "sin_rol" and rol_asignacion([], "JTP")["rol"] == "JTP"

    general = [{"dia": "Lunes", "hora_inicio": "08:00", "hora_fin": "12:00"}]
    propio = [{"dia": "Lunes", "hora_inicio": "08:00", "hora_fin": "10:00"},
              {"dia": "Lunes", "hora_inicio": "09:00", "hora_fin": "11:00"}]  # se superponen: horas únicas
    assert horas_asignacion(propio, general, 6) == {"horas": 3.0, "fuente": FUENTE_HORARIO_PERSONALIZADO}
    assert horas_asignacion([], general, 6) == {"horas": 4.0, "fuente": FUENTE_HORARIO_COMISION}
    assert horas_asignacion([], [], 6) == {"horas": 6.0, "fuente": FUENTE_CARGA_SEMANAL}
    assert horas_asignacion([], [], None)["fuente"] == "sin_dato"

    assert carga_semanal_comision({"materia_id": 2, "materias": [
        {"materia_id": 1, "carga_semanal_snapshot": "4"}, {"materia_id": 2, "carga_semanal_snapshot": "6"}]}, {}) == 6
    assert carga_semanal_comision({"materia_id": 2, "materias": []}, {2: 5}) == 5

    assert estado_asignacion(False, True) == "activa"
    assert estado_asignacion(False, False) == "inactiva_fuera_de_planta"
    assert estado_asignacion(True, True) == "quitada"

    sup = superposiciones_locales({7: [
        {"comision_id": 1, "dia": "Lunes", "hora_inicio": "08:00", "hora_fin": "10:00"},
        {"comision_id": 2, "dia": "Lunes", "hora_inicio": "09:30", "hora_fin": "11:00"},
        {"comision_id": 3, "dia": "Lunes", "hora_inicio": "10:00", "hora_fin": "12:00"},  # contigua con 1: no
    ]})
    assert [(s["comision_a"], s["comision_b"]) for s in sup] == [(1, 2), (2, 3)]
    # Franjas que cruzan la medianoche (``intervalos_solapan`` oficial).
    sup = superposiciones_locales({7: [
        {"comision_id": 1, "dia": "Lunes", "hora_inicio": "22:00", "hora_fin": "01:00"},
        {"comision_id": 2, "dia": "Lunes", "hora_inicio": "23:00", "hora_fin": "23:30"},
        {"comision_id": 3, "dia": "Lunes", "hora_inicio": "20:00", "hora_fin": "22:00"},  # contigua: no
    ]})
    assert [(s["comision_a"], s["comision_b"]) for s in sup] == [(1, 2)]
    # Horas únicas de un personalizado que cruza la medianoche.
    assert horas_asignacion([{"dia": "Lunes", "hora_inicio": "23:00", "hora_fin": "01:00"}], general, 6) == \
        {"horas": 2.0, "fuente": FUENTE_HORARIO_PERSONALIZADO}


def _doc(pp, record, pid):
    return pp.docencia(record, pid)


def _comision_con(docencia, cond):
    return next((c for c in docencia["comisiones"] if cond(c)), None)


def _horarios_reales(db_conn, comision_id):
    with db_conn.cursor() as cur:
        cur.execute("SELECT id, dia, hora_inicio, hora_fin, horas FROM public.horarios_comision WHERE comision_id=%s "
                    "ORDER BY id", (comision_id,))
        return cur.fetchall()


def test_referencia_por_origen_copia_horarios_y_docentes(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    assert copia["docencia_generada"]["referencias"] == len(copia["comisiones"])
    d = _doc(pp, record, pid)
    planta = {x["cuil_clave"]: x for x in pp.planta(record, pid)["docentes"]}
    lector = Lector(ComisionesRepository(db_conn, INST, DEPT), date.today())
    origen = {c["id"]: c["comision_origen_id"] for c in copia["comisiones"]}

    for c in d["comisiones"]:
        hid = origen[c["id"]]
        assert c["referencia"]["metodo"] == "origen" and c["referencia"]["comision_historica"]["id"] == hid
        # Horarios históricos copiados como estimados (también los que cruzan la medianoche; solo se omiten los de
        # cero horas, que Comisiones tampoco acepta).
        reales = {(dia, hi, hf) for _, dia, hi, hf, _ in _horarios_reales(db_conn, hid) if hf != hi}
        assert {(h["dia"], h["hora_inicio"], h["hora_fin"]) for h in c["horarios"]} == reales
        assert all(h["origen"] == "historico" for h in c["horarios"])
        # Docentes históricos (lectura certificada): en planta -> asignación histórica activa; si no, no disponible.
        df = lector.asignaciones_comision(hid)
        historicos = {clave_cuil(r["cuil"]) for _, r in df.iterrows()
                      if str(r.get("estado") or "Activa").strip().casefold() == "activa"} if not df.empty else set()
        assert {clave_cuil(h["cuil"]) for h in c["historicos"]} == historicos
        for k in historicos:
            fila = planta.get(k)
            asig = next((a for a in c["asignaciones"] if fila and a["planta_id"] == fila["id"]), None)
            if fila and fila["en_planta"]:
                assert asig and asig["origen"] == "historico" and asig["estado"] == "activa"
            else:
                assert asig is None
                assert next(h for h in c["historicos"] if clave_cuil(h["cuil"]) == k)["situacion"] == "no_disponible"
        assert c["cobertura"]["docentes_activos"] == sum(a["estado"] == "activa" for a in c["asignaciones"])
        assert c["cobertura"]["cubierta"] == (c["cobertura"]["docentes_activos"] > 0)

    # Trazabilidad: el correlation_id de la referencia es el de la operación auditada que la generó.
    with db_conn.cursor() as cur:
        cur.execute("SELECT DISTINCT r.correlation_id FROM public.preperiodo_comision_referencias r "
                    "JOIN public.preperiodo_comisiones pc ON pc.id=r.preperiodo_comision_id WHERE pc.preperiodo_id=%s",
                    (pid,))
        corr = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT operation, outcome FROM public.b12h_audit_log WHERE correlation_id=%s", (corr[0],))
        assert len(corr) == 1 and cur.fetchall() == [("preperiodo.crear", "SUCCESS")]


def test_horario_estimado_editable_sin_tocar_historico(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    c = _comision_con(_doc(pp, record, pid), lambda x: x["horarios"] and x["asignaciones"])
    if c is None:
        pytest.skip("sin comisiones con horario y docentes")
    h = c["horarios"][0]
    hist_id = next(r for r in pp.docencia(record, pid)["comisiones"] if r["id"] == c["id"])["referencia"][
        "comision_historica"]["id"]
    antes = _horarios_reales(db_conn, hist_id)

    pp.actualizar_horario(record, pid, {"horario_id": h["id"], "dia": "Sábado", "hora_inicio": "07:00",
                                        "hora_fin": "08:30"})
    c2 = next(x for x in _doc(pp, record, pid)["comisiones"] if x["id"] == c["id"])
    h2 = next(x for x in c2["horarios"] if x["id"] == h["id"])
    assert (h2["dia"], h2["hora_inicio"], h2["hora_fin"], h2["horas"], h2["origen"]) == (
        "Sábado", "07:00", "08:30", 1.5, "manual")
    assert _horarios_reales(db_conn, hist_id) == antes  # el período histórico no se toca

    assert _codigo(lambda: pp.crear_horario(record, pid, {"preperiodo_comision_id": c["id"], "dia": "Sábado",
                                                          "hora_inicio": "07:00", "hora_fin": "08:30"})) == \
        "HORARIO_DUPLICADO"
    assert _codigo(lambda: pp.crear_horario(record, pid, {"preperiodo_comision_id": c["id"], "dia": "Lunes",
                                                          "hora_inicio": "10:00", "hora_fin": "10:00"})) == \
        "INVALID_HORARIO"
    # Cruza la medianoche: válida, como en Comisiones (comisión y personalizado).
    noche = pp.crear_horario(record, pid, {"preperiodo_comision_id": c["id"], "dia": "Viernes",
                                           "hora_inicio": "22:00", "hora_fin": "01:00"})
    hn = next(x for x in next(y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])["horarios"]
              if x["id"] == noche["horario_id"])
    assert (hn["hora_inicio"], hn["hora_fin"], hn["horas"]) == ("22:00", "01:00", 3.0)
    pers = pp.crear_horario(record, pid, {"asignacion_id": c["asignaciones"][0]["id"], "dia": "Viernes",
                                          "hora_inicio": "23:00", "hora_fin": "00:30"})
    ax = next(x for x in next(y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])["asignaciones"]
              if x["id"] == c["asignaciones"][0]["id"])
    assert (ax["horas_fuente"], ax["horas_derivadas"]) == ("horario_personalizado", 1.5)
    pp.eliminar_horario(record, pid, {"horario_id": pers["horario_id"], "personalizado": True})
    pp.eliminar_horario(record, pid, {"horario_id": noche["horario_id"]})
    nuevo = pp.crear_horario(record, pid, {"preperiodo_comision_id": c["id"], "dia": "Domingo",
                                           "hora_inicio": "09:00", "hora_fin": "10:00"})
    pp.eliminar_horario(record, pid, {"horario_id": nuevo["horario_id"]})
    assert _codigo(lambda: pp.eliminar_horario(record, pid, {"horario_id": nuevo["horario_id"]})) == "HORARIO_NOT_FOUND"
    assert _auditoria(db_conn, "preperiodo.docencia.horario.actualizar")[-1][0] == "SUCCESS"


def test_generacion_idempotente_y_no_pisa_cambios(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]

    def conteos():
        with db_conn.cursor() as cur:
            out = []
            for t in ("preperiodo_horarios h JOIN public.preperiodo_comisiones pc ON pc.id=h.preperiodo_comision_id",
                      "preperiodo_asignaciones pc", "preperiodo_referencia_docentes h JOIN public.preperiodo_comisiones "
                      "pc ON pc.id=h.preperiodo_comision_id"):
                cur.execute(f"SELECT count(*) FROM public.{t} WHERE pc.preperiodo_id=%s", (pid,))
                out.append(cur.fetchone()[0])
            return out

    base = conteos()
    r = pp.generar_docencia(record, pid)
    assert (r["horarios"], r["asignaciones"], r["referencias"]) == (0, 0, 0) and conteos() == base

    c = _comision_con(_doc(pp, record, pid), lambda x: x["horarios"] and x["asignaciones"])
    if c is None:
        pytest.skip("sin comisiones con horario y docentes")
    for h in c["horarios"]:
        pp.eliminar_horario(record, pid, {"horario_id": h["id"]})
    a = c["asignaciones"][0]
    pp.quitar_asignacion(record, pid, a["id"])
    pp.generar_docencia(record, pid)
    c2 = next(x for x in _doc(pp, record, pid)["comisiones"] if x["id"] == c["id"])
    assert c2["horarios"] == []  # no se reimportan: el usuario los eliminó
    assert next(x for x in c2["asignaciones"] if x["id"] == a["id"])["estado"] == "quitada"
    assert len(c2["asignaciones"]) == len(c["asignaciones"])


def _crear_comision_como(pp, record, db_conn, pid, hist, nombre=None):
    """Comisión manual con la misma materia (y nombre) que una comisión histórica."""
    return pp.create_planned_commission(record, pid, dict(
        BASE, materia_id=int(hist["materia_id"]), adicionales=[], opcion_curricular_id=None,
        nombre_comision=nombre or hist["nombre_comision"], turno=hist["turno"] or BASE["turno"],
        sede=hist["sede"] or BASE["sede"], modalidad=hist["modalidad"] or BASE["modalidad"]))["comision"]


@pytest.fixture
def vacio_con_historia(pp, record, db_conn):
    """Preperíodo en blanco cuyo mismo cuatrimestre del año anterior tiene comisiones simples (una materia, sin
    opción) con horarios."""
    base = _ultimo_periodo(db_conn)
    with db_conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT c.id, c.materia_id, c.nombre_comision, c.turno, c.sede, c.modalidad FROM public.comisiones c "
                    "WHERE c.periodo_id=%s AND c.opcion_curricular_id IS NULL AND c.materia_id IS NOT NULL "
                    "AND (SELECT count(*) FROM public.comision_materias cm WHERE cm.comision_id=c.id) <= 1 "
                    "AND EXISTS (SELECT 1 FROM public.horarios_comision h WHERE h.comision_id=c.id) "
                    "AND (SELECT count(*) FROM public.comisiones o WHERE o.periodo_id=c.periodo_id "
                    "     AND o.materia_id=c.materia_id AND o.nombre_comision=c.nombre_comision)=1 "
                    "ORDER BY c.id LIMIT 5", (base["id"],))
        historicas = cur.fetchall()
    if not historicas:
        pytest.skip("sin comisiones históricas simples")
    with db_conn.cursor() as cur:
        cur.execute("SELECT 1 FROM public.preperiodos WHERE institucion_id=%s AND departamento_id=%s AND activo "
                    "AND anio_objetivo=%s AND semestre_objetivo=%s", (INST, DEPT, base["anio"] + 1, base["semestre"]))
        if cur.fetchone():
            pytest.skip("objetivo ocupado")
    creado = pp.create(record, anio_objetivo=int(base["anio"]) + 1, semestre_objetivo=int(base["semestre"]),
                       modo_inicio="vacio", observaciones="")
    return creado["preperiodo"]["id"], historicas


def test_equivalencia_conceptual_cero_y_ambigua(pp, record, db_conn, vacio_con_historia):
    pid, historicas = vacio_con_historia
    hist = historicas[0]
    try:
        c = _crear_comision_como(pp, record, db_conn, pid, hist)
    except PreperiodoError as exc:
        pytest.skip(f"no se pudo planificar la comisión de prueba: {exc.code}")
    v = next(x for x in _doc(pp, record, pid)["comisiones"] if x["id"] == c["id"])
    assert (v["referencia"]["metodo"], v["referencia"]["comision_historica"]["id"]) == ("conceptual", hist["id"])
    assert {(h["dia"], h["hora_inicio"]) for h in v["horarios"]} == {
        (dia, hi) for _, dia, hi, hf, _ in _horarios_reales(db_conn, hist["id"]) if hf != hi}

    # Cero candidatos: mismo código, otro nombre de comisión -> sin antecedente, sin horarios inventados.
    c0 = _crear_comision_como(pp, record, db_conn, pid, hist, nombre="ZZ-SIN-ANTECEDENTE")
    v0 = next(x for x in _doc(pp, record, pid)["comisiones"] if x["id"] == c0["id"])
    assert v0["referencia"]["metodo"] == "ninguna" and v0["horarios"] == [] and v0["historicos"] == []
    assert "Comisión sin horario estimado." in v0["avisos"]

    # Ambigua: dos comisiones históricas indistinguibles (misma identidad, nombre, turno, sede y modalidad).
    h2 = historicas[1] if len(historicas) > 1 else None
    if h2 is None:
        return
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.comisiones (institucion_id, departamento_id, periodo_id, materia_id, "
                    "nombre_comision, turno, sede, modalidad, estado) SELECT institucion_id, departamento_id, "
                    "periodo_id, materia_id, nombre_comision, turno, sede, modalidad, 'Activa' FROM public.comisiones "
                    "WHERE id=%s", (h2["id"],))
    try:
        ca = _crear_comision_como(pp, record, db_conn, pid, h2)
    except PreperiodoError as exc:
        pytest.skip(f"no se pudo planificar la comisión ambigua: {exc.code}")
    va = next(x for x in _doc(pp, record, pid)["comisiones"] if x["id"] == ca["id"])
    assert va["referencia"]["metodo"] == "ambigua" and va["referencia"]["candidatos"] == 2
    assert va["horarios"] == [] and va["asignaciones"] == []
    assert any("más de una comisión histórica" in a for a in va["avisos"])


def _asignable(planta, cond=lambda d: True):
    return next((d for d in planta["docentes"] if d["en_planta"] and cond(d)), None)


def test_asignacion_manual_preliminar_prestado_y_bloqueos(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    planta = pp.planta(record, pid)
    c = _doc(pp, record, pid)["comisiones"][0]
    asignados = {a["planta_id"] for a in c["asignaciones"]}

    # Preliminar asignable.
    fid_pre = _crear_pre(pp, record, pid, _cuiles_libres(db_conn, 1)[0])["planta_id"]
    aid = pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"], "planta_id": fid_pre})["asignacion_id"]
    a = next(x for x in next(y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])["asignaciones"]
             if x["id"] == aid)
    assert (a["estado"], a["origen"], a["identidad"], a["rol"], a["rol_modo"]) == (
        "activa", "manual", "preliminar", "Adjunto", "unico")
    assert _codigo(lambda: pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"],
                                                            "planta_id": fid_pre})) == "ASIGNACION_DUPLICADA"

    # Prestado asignable: rol desde su designación vigente del departamento de origen.
    fila = _clave_prestable(db_conn, _ultimo_periodo(db_conn), planta)
    if fila is not None:
        fid_pr = pp.alta_planta(record, pid, {"cuil": fila[0], "modalidad": "prestamo",
                                              "origen_prestamo_id": fila[1]})["planta_id"]
        pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"], "planta_id": fid_pr, "rol": ""})
        ap = next(x for x in next(y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])[
            "asignaciones"] if x["planta_id"] == fid_pr)
        assert ap["estado"] == "activa" and ap["tipo_alta"] == "prestamo" and ap["rol"]

    # Baja / Alta descartada / comisión inexistente: bloqueados.
    otro = _asignable(planta, lambda d: d["origen"] == "base" and d["id"] not in asignados)
    pp.quitar_de_planta(record, pid, otro["id"])
    assert _codigo(lambda: pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"],
                                                            "planta_id": otro["id"]})) == "DOCENTE_FUERA_DE_PLANTA"
    pp.quitar_de_planta(record, pid, fid_pre)
    c2 = _doc(pp, record, pid)["comisiones"][1]
    assert _codigo(lambda: pp.asignar_docente(record, pid, {"preperiodo_comision_id": c2["id"],
                                                            "planta_id": fid_pre})) == "DOCENTE_FUERA_DE_PLANTA"
    assert _codigo(lambda: pp.asignar_docente(record, pid, {"preperiodo_comision_id": 999999999,
                                                            "planta_id": otro["id"]})) == \
        "PLANNED_COMMISSION_NOT_FOUND"
    assert _auditoria(db_conn, "preperiodo.docencia.asignar")[-1][0] == "SUCCESS"


def test_baja_restitucion_quitar_restaurar_y_cobertura(pp, record, copia):
    pid = copia["preperiodo"]["id"]
    d0 = _doc(pp, record, pid)
    c = _comision_con(d0, lambda x: x["cobertura"]["docentes_activos"] == 1 and x["horarios"])
    if c is None:
        pytest.skip("sin comisión con un único docente")
    a = next(x for x in c["asignaciones"] if x["estado"] == "activa")

    def vista():
        return next(x for x in _doc(pp, record, pid)["comisiones"] if x["id"] == c["id"])

    # Baja: la asignación se conserva inactiva, no cubre ni suma horas.
    pp.quitar_de_planta(record, pid, a["planta_id"])
    v = vista()
    ax = next(x for x in v["asignaciones"] if x["id"] == a["id"])
    assert ax["estado"] == "inactiva_fuera_de_planta" and ax["horas"] == 0 and ax["horas_derivadas"] > 0
    assert v["cobertura"] == {"cubierta": False, "docentes_activos": 0,
                              "historicos_no_disponibles": v["cobertura"]["historicos_no_disponibles"]}
    assert "Comisión sin docentes proyectados." in v["avisos"]
    assert _codigo(lambda: pp.restaurar_asignacion(record, pid, a["id"])) == "ASIGNACION_SIN_CAMBIO"

    # Restitución: se reactiva sola (misma fila).
    pp.reincorporar_a_planta(record, pid, a["planta_id"])
    assert next(x for x in vista()["asignaciones"] if x["id"] == a["id"])["estado"] == "activa"

    # Quitada manualmente: una Baja + Restitución NO la reactiva.
    pp.quitar_asignacion(record, pid, a["id"])
    assert vista()["cobertura"]["cubierta"] is False
    pp.quitar_de_planta(record, pid, a["planta_id"])
    assert _codigo(lambda: pp.restaurar_asignacion(record, pid, a["id"])) == "DOCENTE_FUERA_DE_PLANTA"
    pp.reincorporar_a_planta(record, pid, a["planta_id"])
    assert next(x for x in vista()["asignaciones"] if x["id"] == a["id"])["estado"] == "quitada"
    assert _codigo(lambda: pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"],
                                                            "planta_id": a["planta_id"]})) == "ASIGNACION_QUITADA"
    # Restauración explícita: misma fila, vuelve a cubrir.
    pp.restaurar_asignacion(record, pid, a["id"])
    v = vista()
    assert next(x for x in v["asignaciones"] if x["id"] == a["id"])["estado"] == "activa"
    assert v["cobertura"]["cubierta"] and len(v["asignaciones"]) == len(c["asignaciones"])


def test_rol_derivado_y_eleccion(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    d = _doc(pp, record, pid)
    planta = {x["id"]: x for x in pp.planta(record, pid)["docentes"]}
    unico = next((a for c in d["comisiones"] for a in c["asignaciones"]
                  if len(roles_desde_cargos(planta[a["planta_id"]]["cargos"])) == 1), None)
    if unico:
        assert unico["rol"] == roles_desde_cargos(planta[unico["planta_id"]]["cargos"])[0]
        assert unico["rol_modo"] == "unico"
        assert _codigo(lambda: pp.rol_asignacion_docente(record, pid, unico["id"], "JTP")) == "ROL_DERIVADO"
    # Docente con varios cargos: por defecto el de mayor jerarquía; se puede elegir uno de los suyos.
    with db_conn.cursor() as cur:
        cur.execute("SELECT pd.planta_id FROM public.preperiodo_planta_designaciones pd JOIN public.preperiodo_planta "
                    "pl ON pl.id=pd.planta_id WHERE pl.preperiodo_id=%s AND NOT pd.funcion_no_docente "
                    "GROUP BY pd.planta_id HAVING count(DISTINCT pd.cargo) > 1 LIMIT 1", (pid,))
        fila = cur.fetchone()
    if fila is None:
        return
    roles = roles_desde_cargos(planta[fila[0]]["cargos"])
    if len(roles) < 2:
        return
    c = next(x for x in d["comisiones"] if all(a["planta_id"] != fila[0] for a in x["asignaciones"]))
    aid = pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"], "planta_id": fila[0]})["asignacion_id"]
    a = next(x for x in next(y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])["asignaciones"]
             if x["id"] == aid)
    assert (a["rol"], a["rol_modo"]) == (roles[0], "jerarquia")
    pp.rol_asignacion_docente(record, pid, aid, roles[1])
    a = next(x for x in next(y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])["asignaciones"]
             if x["id"] == aid)
    assert (a["rol"], a["rol_modo"]) == (roles[1], "elegido")
    assert _codigo(lambda: pp.rol_asignacion_docente(record, pid, aid, "Rector")) == "INVALID_ROL"


def test_horas_personalizado_general_fallback_y_superposicion(pp, record, copia):
    pid = copia["preperiodo"]["id"]
    d = _doc(pp, record, pid)
    c = _comision_con(d, lambda x: x["horarios"] and any(a["estado"] == "activa" for a in x["asignaciones"]))
    if c is None:
        pytest.skip("sin comisión con horario y docente activo")
    a = next(x for x in c["asignaciones"] if x["estado"] == "activa")
    assert a["horas_fuente"] == "horario_comision" and a["horas"] > 0

    def asig():
        return next(x for x in next(y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])[
            "asignaciones"] if x["id"] == a["id"])

    # Personalizado: manda sobre el general.
    pp.crear_horario(record, pid, {"asignacion_id": a["id"], "dia": "Domingo", "hora_inicio": "08:00",
                                   "hora_fin": "09:30"})
    x = asig()
    assert (x["horas_fuente"], x["horas"]) == ("horario_personalizado", 1.5)
    hp = x["horarios_personalizados"][0]["id"]
    pp.eliminar_horario(record, pid, {"horario_id": hp, "personalizado": True})

    # Sin horario estimado: fallback académico explícito.
    for h in c["horarios"]:
        pp.eliminar_horario(record, pid, {"horario_id": h["id"]})
    v = next(y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])
    x = next(y for y in v["asignaciones"] if y["id"] == a["id"])
    if v["carga_semanal"]:
        assert (x["horas_fuente"], x["horas"]) == ("carga_semanal", v["carga_semanal"])
        assert any("carga semanal" in m for m in v["avisos"])
    assert "Comisión sin horario estimado." in v["avisos"]

    # Superposición local del mismo docente entre dos comisiones (advertencia, no bloqueo).
    otra = next(y for y in d["comisiones"] if y["id"] != c["id"] and all(
        z["planta_id"] != a["planta_id"] for z in y["asignaciones"]))
    pp.asignar_docente(record, pid, {"preperiodo_comision_id": otra["id"], "planta_id": a["planta_id"]})
    pp.crear_horario(record, pid, {"preperiodo_comision_id": c["id"], "dia": "Sábado", "hora_inicio": "08:00",
                                   "hora_fin": "10:00"})
    pp.crear_horario(record, pid, {"preperiodo_comision_id": otra["id"], "dia": "Sábado", "hora_inicio": "09:00",
                                   "hora_fin": "11:00"})
    sup = _doc(pp, record, pid)["superposiciones"]
    assert any(s["planta_id"] == a["planta_id"] and {s["comision_a"], s["comision_b"]} == {c["id"], otra["id"]}
               for s in sup)


def test_docencia_restricciones_db(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    d = _doc(pp, record, pid)
    c = _comision_con(d, lambda x: x["asignaciones"])
    if c is None:
        pytest.skip("sin asignaciones")
    a = c["asignaciones"][0]
    with db_conn.cursor() as cur:
        cur.execute("SELECT id FROM public.preperiodos WHERE id<>%s LIMIT 1", (pid,))
        otro_pp = cur.fetchone()
    casos = [
        ("INSERT INTO public.preperiodo_asignaciones (preperiodo_id, preperiodo_comision_id, planta_id, origen) "
         "VALUES (%s,%s,%s,'manual')", (pid, c["id"], a["planta_id"]), psycopg.errors.UniqueViolation),
        ("INSERT INTO public.preperiodo_horarios (preperiodo_comision_id, dia, hora_inicio, hora_fin, horas, origen) "
         "VALUES (%s,'Lunes','10:00','10:00',1,'manual')", (c["id"],), psycopg.errors.CheckViolation),
        ("INSERT INTO public.preperiodo_horarios_asignacion (asignacion_id, dia, hora_inicio, hora_fin, horas, origen) "
         "VALUES (%s,'Lunes','10:00','10:00',1,'manual')", (a["id"],), psycopg.errors.CheckViolation),
        ("INSERT INTO public.preperiodo_referencia_historial (preperiodo_comision_id, motivo, metodo) "
         "VALUES (%s,'otro','ninguna')", (c["id"],), psycopg.errors.CheckViolation),
        ("INSERT INTO public.preperiodo_horarios (preperiodo_comision_id, dia, hora_inicio, hora_fin, horas, origen) "
         "VALUES (%s,'Feriado','08:00','09:00',1,'manual')", (c["id"],), psycopg.errors.CheckViolation),
        ("UPDATE public.preperiodo_asignaciones SET quitada=true WHERE id=%s", (a["id"],),
         psycopg.errors.CheckViolation),
        ("UPDATE public.preperiodo_comision_referencias SET metodo='ninguna' WHERE preperiodo_comision_id=%s "
         "AND comision_historica_id IS NOT NULL", (c["id"],), psycopg.errors.CheckViolation),
    ]
    if otro_pp:
        # Comisión y docente de Preperíodos distintos (FK compuestas).
        casos.append(("UPDATE public.preperiodo_asignaciones SET preperiodo_id=%s WHERE id=%s", (otro_pp[0], a["id"]),
                      psycopg.errors.ForeignKeyViolation))
    for sql, params, error in casos:
        with pytest.raises(error):
            with savepoint(db_conn), db_conn.cursor() as cur:
                cur.execute(sql, params)
    # Una franja que cruza la medianoche es válida también en la base.
    with savepoint(db_conn), db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.preperiodo_horarios (preperiodo_comision_id, dia, hora_inicio, hora_fin, "
                    "horas, origen) VALUES (%s,'Domingo','23:00','01:00',2,'manual')", (c["id"],))


def test_docencia_borrador_y_rollback(pp, record, db_conn, copia, monkeypatch):
    pid = copia["preperiodo"]["id"]
    d = _doc(pp, record, pid)
    c = d["comisiones"][0]
    libre = next(x for x in pp.planta(record, pid)["docentes"]
                 if x["en_planta"] and all(a["planta_id"] != x["id"] for a in c["asignaciones"]))

    def explota(self, *a, **k):
        raise RuntimeError("falla simulada")

    with monkeypatch.context() as m:
        m.setattr(PreperiodoRepository, "insert_asignacion", explota)
        assert _codigo(lambda: pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"],
                                                                "planta_id": libre["id"]})) == "DB_WRITE"
    assert pp.audit_store.events[-1].outcome == "FAILED"
    assert all(a["planta_id"] != libre["id"] for a in next(
        y for y in _doc(pp, record, pid)["comisiones"] if y["id"] == c["id"])["asignaciones"])

    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodos SET estado='cancelado' WHERE id=%s", (pid,))
    assert _codigo(lambda: pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"],
                                                            "planta_id": libre["id"]})) == "PREPERIODO_NOT_EDITABLE"
    assert _codigo(lambda: pp.crear_horario(record, pid, {"preperiodo_comision_id": c["id"], "dia": "Lunes",
                                                          "hora_inicio": "07:00", "hora_fin": "08:00"})) == \
        "PREPERIODO_NOT_EDITABLE"
    assert _codigo(lambda: pp.generar_docencia(record, pid)) == "PREPERIODO_NOT_EDITABLE"
    assert _doc(pp, record, pid)["permisos"]["puede_editar"] is False


# ------------------------------------------------------- correcciones al Bloque 4 (A: regeneración, B: académico, C)
def _vista(pp, record, pid, cid):
    return next(x for x in _doc(pp, record, pid)["comisiones"] if x["id"] == cid)


def test_regeneracion_automatica_al_entrar_a_planta(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    d = _doc(pp, record, pid)
    c = _comision_con(d, lambda x: any(a["origen"] == "historico" and a["estado"] == "activa"
                                       for a in x["asignaciones"]))
    if c is None:
        pytest.skip("sin propuestas históricas activas")
    a = next(x for x in c["asignaciones"] if x["origen"] == "historico" and x["estado"] == "activa")
    fid = a["planta_id"]

    def pares():
        return [x for x in _vista(pp, record, pid, c["id"])["asignaciones"] if x["planta_id"] == fid]

    # Docente cuyo par nunca existió (p. ej. estaba de Baja cuando se generó el antecedente): al restituirlo la
    # propuesta histórica se crea SOLA, sin "Generar referencias históricas faltantes".
    pp.quitar_de_planta(record, pid, fid)
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM public.preperiodo_asignaciones WHERE planta_id=%s", (fid,))
    r = pp.reincorporar_a_planta(record, pid, fid)
    assert r["asignaciones_propuestas"] >= 1
    [nueva] = pares()
    assert (nueva["origen"], nueva["estado"]) == ("historico", "activa")
    assert pp.generar_docencia(record, pid)["asignaciones"] == 0  # la herramienta de reparación no tiene nada que hacer

    # Baja: la relación se conserva inactiva; restitución: se reactiva la MISMA fila (sin duplicar).
    pp.quitar_de_planta(record, pid, fid)
    assert [x["estado"] for x in pares()] == ["inactiva_fuera_de_planta"]
    assert pp.reincorporar_a_planta(record, pid, fid)["asignaciones_propuestas"] == 0
    assert [(x["id"], x["estado"]) for x in pares()] == [(nueva["id"], "activa")]

    # Quitada manualmente: sigue quitada aunque el docente salga y vuelva a la planta.
    pp.quitar_asignacion(record, pid, nueva["id"])
    pp.quitar_de_planta(record, pid, fid)
    assert pp.reincorporar_a_planta(record, pid, fid)["asignaciones_propuestas"] == 0
    assert [(x["id"], x["estado"]) for x in pares()] == [(nueva["id"], "quitada")]

    # El Alta estimada de un docente histórico fuera de planta se cubre de forma determinista en
    # test_alta_estimada_de_docente_historico_determinista.


def test_cambio_academico_recalcula_antecedente(pp, record, db_conn, vacio_con_historia):
    pid, historicas = vacio_con_historia
    h1 = historicas[0]
    h2 = next((h for h in historicas[1:] if h["materia_id"] != h1["materia_id"]), None)
    if h2 is None:
        pytest.skip("sin dos comisiones históricas de materias distintas")
    try:
        c = _crear_comision_como(pp, record, db_conn, pid, h1)
    except PreperiodoError as exc:
        pytest.skip(f"no se pudo planificar la comisión de prueba: {exc.code}")
    cid = c["id"]
    v = _vista(pp, record, pid, cid)
    assert (v["referencia"]["metodo"], v["referencia"]["comision_historica"]["id"]) == ("conceptual", h1["id"])
    reales_h1 = _horarios_reales(db_conn, h1["id"])
    datos = dict(BASE, materia_id=c["materia_id"], adicionales=[], opcion_curricular_id=None,
                 nombre_comision=h1["nombre_comision"], turno=h1["turno"] or BASE["turno"],
                 sede=h1["sede"] or BASE["sede"], modalidad=h1["modalidad"] or BASE["modalidad"])

    # Cambios NO académicos (observaciones, sede, modalidad, turno, nombre) no invalidan un antecedente válido.
    pp.update_planned_commission(record, pid, cid, dict(datos, recomponer=False, turno="noche", sede="Otra sede",
                                                        modalidad="Virtual", observaciones="cambio"))
    r = pp.update_planned_commission(record, pid, cid, dict(datos, nombre_comision="OTRO NOMBRE"))
    assert r["antecedente"]["recalculada"] is False
    v = _vista(pp, record, pid, cid)
    assert v["referencia"]["comision_historica"]["id"] == h1["id"] and v["referencia"]["anteriores"] == []

    # Decisiones del usuario antes del cambio académico: un horario editado y una asignación quitada.
    editado = None
    if v["horarios"]:
        editado = v["horarios"][0]["id"]
        pp.actualizar_horario(record, pid, {"horario_id": editado, "dia": "Domingo", "hora_inicio": "07:00",
                                            "hora_fin": "08:00"})
    quitada = v["asignaciones"][0]["id"] if v["asignaciones"] else None
    if quitada:
        pp.quitar_asignacion(record, pid, quitada)

    # Cambio académico (otra materia) -> se invalida y recalcula el antecedente.
    r = pp.update_planned_commission(record, pid, cid, dict(
        datos, materia_id=int(h2["materia_id"]), nombre_comision=h2["nombre_comision"]))
    assert r["antecedente"]["recalculada"] is True
    v2 = _vista(pp, record, pid, cid)
    assert (v2["referencia"]["metodo"], v2["referencia"]["comision_historica"]["id"]) == ("conceptual", h2["id"])
    [anterior] = v2["referencia"]["anteriores"]
    assert anterior["comision_historica"]["id"] == h1["id"] and anterior["motivo"] == "cambio_academico"
    if editado:
        # El horario editado se conserva; los copiados de h1 se retiran y los de h2 no se mezclan.
        assert [(h["id"], h["origen"]) for h in v2["horarios"]] == [(editado, "manual")]
    else:
        assert {(h["dia"], h["hora_inicio"]) for h in v2["horarios"]} == {
            (dia, hi) for _, dia, hi, hf, _ in _horarios_reales(db_conn, h2["id"]) if hf != hi}
    if quitada:
        assert next(x for x in v2["asignaciones"] if x["id"] == quitada)["estado"] == "quitada"
    claves_h2 = {clave_cuil(h["cuil"]) for h in v2["historicos"]}
    for x in v2["asignaciones"]:
        if x["origen"] == "historico" and x["id"] != quitada:
            assert clave_cuil(x["cuil"]) in claves_h2  # solo propuestas del antecedente vigente

    # Trazabilidad en la base: antecedente anterior con la foto de sus docentes y la operación que lo reemplazó.
    with db_conn.cursor() as cur:
        cur.execute("SELECT metodo, comision_historica_id, jsonb_array_length(docentes), correlation_id "
                    "FROM public.preperiodo_referencia_historial WHERE preperiodo_comision_id=%s", (cid,))
        [(metodo, hid, n_doc, corr)] = cur.fetchall()
        cur.execute("SELECT operation, outcome FROM public.b12h_audit_log WHERE correlation_id=%s", (corr,))
        assert cur.fetchall() == [("preperiodo.comision.actualizar", "SUCCESS")]
    assert (metodo, hid, n_doc) == ("conceptual", h1["id"], len(v["historicos"]))
    assert _horarios_reales(db_conn, h1["id"]) == reales_h1  # el período histórico no se toca

    # Nueva composición sin antecedente: queda explícitamente "ninguna", sin inventar coincidencia.
    r = pp.update_planned_commission(record, pid, cid, dict(datos, nombre_comision="ZZ-SIN-ANTECEDENTE"))
    v3 = _vista(pp, record, pid, cid)
    assert r["antecedente"]["metodo"] == "ninguna"
    assert (v3["referencia"]["metodo"], v3["referencia"]["comision_historica"]) == ("ninguna", None)
    assert len(v3["referencia"]["anteriores"]) == 2 and v3["historicos"] == []
    assert all(x["origen"] == "manual" or x["id"] == quitada for x in v3["asignaciones"])


def test_horarios_historicos_que_cruzan_medianoche_se_copian(pp, record, db_conn, vacio_con_historia):
    pid, historicas = vacio_con_historia
    h1 = historicas[0]
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.horarios_comision (institucion_id, departamento_id, comision_id, dia, "
                    "hora_inicio, hora_fin, horas) VALUES (%s,%s,%s,'Domingo','23:00','01:30',2.5) RETURNING id",
                    (INST, DEPT, h1["id"]))
        hid_noche = cur.fetchone()[0]
    try:
        c = _crear_comision_como(pp, record, db_conn, pid, h1)
    except PreperiodoError as exc:
        pytest.skip(f"no se pudo planificar la comisión de prueba: {exc.code}")
    v = _vista(pp, record, pid, c["id"])
    noche = next(h for h in v["horarios"] if h["dia"] == "Domingo" and h["hora_inicio"] == "23:00")
    assert (noche["hora_fin"], noche["horas"], noche["origen"]) == ("01:30", 2.5, "historico")
    with db_conn.cursor() as cur:
        cur.execute("SELECT horario_origen_id FROM public.preperiodo_horarios WHERE id=%s", (noche["id"],))
        assert cur.fetchone()[0] == hid_noche


def test_alta_estimada_de_docente_historico_determinista(pp, record, db_conn, vacio_con_historia):
    """Caso construido explícitamente (sin depender del dataset): docente con ficha propia Activa, SIN designación
    (fuera de la planta base) y con una asignación Activa en la comisión histórica equivalente."""
    pid, historicas = vacio_con_historia
    h1 = historicas[0]
    [cuil] = _cuiles_libres(db_conn, 1)
    clave = clave_cuil(cuil)
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.docentes (institucion_id, departamento_id, cuil, nombre, apellido, nombres, "
                    "estado, tipo_docente) VALUES (%s,%s,%s,'Zzhistorico, Docente','Zzhistorico','Docente','Activo',"
                    "'Propio')", (INST, DEPT, cuil))
        cur.execute("INSERT INTO public.asignaciones_docentes_comision (institucion_id, departamento_id, comision_id, "
                    "cuil, rol, horas_asignadas, estado) VALUES (%s,%s,%s,%s,'JTP',4,'Activa') RETURNING id",
                    (INST, DEPT, h1["id"], cuil))
        asig_real = cur.fetchone()[0]
    c = _crear_comision_como(pp, record, db_conn, pid, h1)

    # 1. Existe la referencia histórica al docente y NO está en la planta proyectada.
    v = _vista(pp, record, pid, c["id"])
    assert (v["referencia"]["metodo"], v["referencia"]["comision_historica"]["id"]) == ("conceptual", h1["id"])
    [hist] = [h for h in v["historicos"] if clave_cuil(h["cuil"]) == clave]
    assert hist["situacion"] == "no_disponible" and hist["movimiento"] is None
    assert all(d["cuil_clave"] != clave for d in pp.planta(record, pid)["docentes"])
    assert all(clave_cuil(a["cuil"]) != clave for a in v["asignaciones"])
    assert _candidato(pp, record, pid, clave)["existente"]["puede"] is True

    # 2. Alta estimada válida -> 3. propuesta automática, sin "Generar referencias históricas faltantes".
    generar_antes = len(_auditoria(db_conn, "preperiodo.docencia.generar"))
    alta = pp.alta_planta(record, pid, {"cuil": cuil, "modalidad": "existente", "cargo": "JTP",
                                        "dedicacion": "Parcial", "tipo_designacion": "Interino"})
    assert alta["movimiento"] == "alta" and alta["asignaciones_propuestas"] == 1
    assert len(_auditoria(db_conn, "preperiodo.docencia.generar")) == generar_antes  # no se ejecutó la reparación
    fid = alta["planta_id"]

    def pares():
        return [x for x in _vista(pp, record, pid, c["id"])["asignaciones"] if x["planta_id"] == fid]

    # 4. Activa, histórica y con procedencia en la asignación real.
    [a] = pares()
    assert (a["origen"], a["estado"], a["cuil"]) == ("historico", "activa", cuil)
    with db_conn.cursor() as cur:
        cur.execute("SELECT asignacion_origen_id FROM public.preperiodo_asignaciones WHERE id=%s", (a["id"],))
        assert cur.fetchone()[0] == asig_real
    assert next(h for h in _vista(pp, record, pid, c["id"])["historicos"]
                if clave_cuil(h["cuil"]) == clave)["situacion"] == "activa"

    # 5. No se duplica al repetir / regenerar.
    assert pp.generar_docencia(record, pid)["asignaciones"] == 0
    assert _codigo(lambda: pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"],
                                                            "planta_id": fid})) == "ASIGNACION_DUPLICADA"
    assert [x["id"] for x in pares()] == [a["id"]]

    # 6. Quitada manualmente: salir (Alta descartada) y volver a entrar NO la restaura.
    pp.quitar_asignacion(record, pid, a["id"])
    assert pp.quitar_de_planta(record, pid, fid)["movimiento"] == "alta_descartada"
    r = pp.reincorporar_a_planta(record, pid, fid)
    assert r["movimiento"] == "alta" and r["asignaciones_propuestas"] == 0
    assert pp.generar_docencia(record, pid)["asignaciones"] == 0
    assert [(x["id"], x["estado"]) for x in pares()] == [(a["id"], "quitada")]


# ------------------------------------------------------------------------------- Bloque 5: carga y capacidad
from types import SimpleNamespace  # noqa: E402

import pandas as pd  # noqa: E402

from comisiones import proyectos as Proyectos  # noqa: E402
from comisiones import rules as CR  # noqa: E402
from preperiodo.carga import (  # noqa: E402
    balance, capacidad_proyectada, carga_docente, horas_no_lectivas_comision_v151,
)


def _desig(id_, cargo="JTP", dedicacion="Parcial", horas=20, nd=False, origen="base", fuente="foto", **extra):
    return {**dict(id=id_, origen=origen, fuente=fuente, departamento_id=DEPT, cargo=cargo, dedicacion=dedicacion,
                   tipo_designacion="Interino", horas=horas, funcion_no_docente=nd, fecha_desde="2020-03-01",
                   fecha_fin_real="", cambio_proyectado=fuente == "proyectada"), **extra}


def test_no_lectivas_identicas_a_la_regla_certificada_v151():
    """Diferencial: la regla por comisión del Preperíodo da EXACTAMENTE lo mismo que la función certificada
    ``_horas_no_lectivas_v151`` (que lee porcentaje y conteo de la base) con los mismos datos."""
    casos = [  # (porcentaje, [(comision, docentes_activos, franjas)])
        (20, [(1, 1, [("Lunes", "08:00", "12:00")]), (2, 2, [("Martes", "08:00", "10:30")])]),
        (50, [(1, 3, [("Lunes", "08:00", "10:00"), ("Lunes", "09:00", "11:00")])]),
        (33.3, [(1, 1, [("Viernes", "22:00", "01:30")]), (2, 0, [("Jueves", "18:00", "19:45")])]),
        (0, [(1, 2, [("Lunes", "08:00", "12:00")])]),
        (200, [(1, 1, [("Lunes", "08:00", "09:10")])]),
    ]
    for pct, comisiones in casos:
        filas = [{"comision_id": cid, "departamento_id": DEPT, "dia": d, "hora_inicio": hi, "hora_fin": hf}
                 for cid, _, fr in comisiones for d, hi, hf in fr]
        conteos = {cid: n for cid, n, _ in comisiones}

        class Repo:
            def read_raw(self, sql, params):
                if sql is Proyectos.PORCENTAJES_SQL:
                    return pd.DataFrame([{"departamento_id": DEPT, "porcentaje": pct}])
                assert "COUNT(DISTINCT" in sql
                return pd.DataFrame([{"comision_id": c, "docentes": n} for c, n in conteos.items() if n])

        u = SimpleNamespace(inst=INST, dep=DEPT, read=lambda fn: fn(Repo()))
        certificado = Proyectos._horas_no_lectivas_v151(u, "20-1-1", 1, pd.DataFrame(filas))
        propio = round(sum(
            horas_no_lectivas_comision_v151(
                CR.calcular_horas_unicas_desde_horarios_df(pd.DataFrame(
                    [f for f in filas if f["comision_id"] == cid])), pct, n)["horas_no_lectivas"]
            for cid, n, _ in comisiones), 2)
        assert propio == certificado, (pct, comisiones)
    # Mitad del porcentaje con 2+ docentes activos; 0 o 1 -> porcentaje completo.
    assert horas_no_lectivas_comision_v151(4, 20, 1) == {"porcentaje_aplicado": 20, "horas_no_lectivas": 0.8}
    assert horas_no_lectivas_comision_v151(4, 20, 2)["horas_no_lectivas"] == 0.4
    assert horas_no_lectivas_comision_v151(4, 20, 0)["horas_no_lectivas"] == 0.8


def test_capacidad_regla_institucional_puro():
    # Renovación con la foto.
    assert capacidad_proyectada([_desig(1)])["horas"] == 20
    # Cambio proyectado de dedicación: cuenta el valor proyectado, solo en la designación afectada.
    cap = capacidad_proyectada([_desig(1, dedicacion="Exclusiva", horas=40, fuente="proyectada"), _desig(2, "Adjunto",
                                                                                                    "Simple", 10)])
    assert cap["horas"] == 50 and [d["aporta"] for d in cap["designaciones"]] == [True, True]
    # Alta propia / preliminar: designación estimada.
    assert capacidad_proyectada([_desig(1, origen="estimada", fuente="estimada", fecha_desde="")])["horas"] == 20
    # Préstamo: designación vigente del departamento de origen.
    cap = capacidad_proyectada([_desig(7, origen="prestamo", fuente="departamento_origen", departamento="Otro",
                                       departamento_id=DEPT + 1)])
    assert cap["horas"] == 20 and cap["designaciones"][0]["fuente"] == "departamento_origen"
    # Función no docente: se muestra en el desglose pero no aporta.
    cap = capacidad_proyectada([_desig(1), _desig(2, "Titular", "Simple", 10, nd=True)])
    assert cap["horas"] == 20
    assert [(d["aporta"], d["motivo"]) for d in cap["designaciones"]] == [(True, "docente"),
                                                                          (False, "funcion_no_docente")]
    # Sin doble conteo: designación idéntica (regla v265).
    cap = capacidad_proyectada([_desig(1), _desig(2)])
    assert cap["horas"] == 20 and cap["designaciones"][1]["motivo"] == "duplicada"
    # No derivable: cargo fuera de catálogo o sin horas.
    cap = capacidad_proyectada([_desig(1, cargo="Rector"), _desig(2, "Adjunto", "Rara", 0)])
    assert cap["horas"] == 0 and [d["motivo"] for d in cap["designaciones"]] == ["cargo_no_valido", "sin_horas"]
    assert capacidad_proyectada([]) == {"horas": 0.0, "designaciones": []}


def test_balance_e_indicadores_puros():
    assert balance(20, 0) == {"saldo": 20, "disponible": 20, "exceso": 0.0, "utilizacion": 0.0,
                              "estado": "sin_carga", "estado_etiqueta": "Sin carga"}
    b = balance(20, 12.5)
    assert (b["estado"], b["disponible"], b["exceso"], b["utilizacion"]) == ("con_disponibilidad", 7.5, 0.0, 62.5)
    b = balance(20, 20.0)
    assert (b["estado"], b["disponible"], b["exceso"], b["utilizacion"]) == ("capacidad_completa", 0, 0.0, 100.0)
    b = balance(20, 26)
    assert (b["estado"], b["disponible"], b["exceso"], b["utilizacion"]) == ("sobrecarga", 0.0, 6, 130.0)
    assert b["estado_etiqueta"] == "Sobrecarga proyectada"
    # Capacidad 0: sin división; con carga es sobrecarga, sin carga es "Sin carga".
    b = balance(0, 4)
    assert (b["estado"], b["exceso"], b["utilizacion"]) == ("sobrecarga", 4, None)
    assert balance(0, 0)["estado"] == "sin_carga" and balance(0, 0)["utilizacion"] is None


def test_carga_docente_formula_y_componentes_puro():
    doc = {"id": 9, "nombre": "X", "en_planta": True, "movimiento": "renovacion",
           "designaciones_capacidad": [_desig(1)]}
    asig = [
        {"comision_id": 1, "asignacion_id": 11, "horas": 4, "horas_fuente": "horario_comision", "docentes_activos": 1},
        {"comision_id": 2, "asignacion_id": 12, "horas": 6, "horas_fuente": "carga_semanal", "docentes_activos": 2},
    ]
    r = carga_docente(doc, asig, 20)
    # Docencia = 10 frente + (4*20% + 6*10%) = 10 + 1.4
    assert (r["docencia"]["frente_comision"], r["docencia"]["no_lectivas"], r["docencia"]["total"]) == (10, 1.4, 11.4)
    # Computable = Docencia + Investigación (vigente 0 + estimada 0) + Extensión (0 + 0); actividades especiales fuera.
    assert r["carga_computable"] == 11.4
    assert r["investigacion"]["estado"] == r["extension"]["estado"] == "incorporado"
    assert r["investigacion"]["horas"] == r["extension"]["horas"] == 0.0
    assert r["investigacion"]["estimada"]["horas"] == r["extension"]["estimada"]["horas"] == 0.0
    assert r["actividades_especiales"]["computa"] is False
    assert r["institucional"]["carga_otros_departamentos"] is None  # Bloque 8
    assert (r["saldo"], r["disponible"], r["utilizacion"], r["estado"]) == (8.6, 8.6, 57.0, "con_disponibilidad")
    assert [a["codigo"] for a in r["advertencias"]] == ["CARGA_SEMANAL"]
    # Sobrecarga y capacidad 0 advierten (no bloquean).
    r = carga_docente(dict(doc, designaciones_capacidad=[_desig(1, horas=10, dedicacion="Simple")]),
                      asig + [dict(asig[0], comision_id=3, asignacion_id=13)], 0)
    assert r["estado"] == "sobrecarga" and r["exceso"] == 4 and "SOBRECARGA" in {a["codigo"] for a in r["advertencias"]}
    r = carga_docente(dict(doc, designaciones_capacidad=[_desig(1, nd=True)]), [], 20)
    assert r["estado"] == "sin_carga" and {"SIN_CARGA", "SIN_CAPACIDAD"} <= {a["codigo"] for a in r["advertencias"]}


def _pct_departamento(db_conn, dep, pct):
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.config_productividad_departamento (institucion_id, departamento_id, "
                    "porcentaje_horas_no_lectivas, fecha_actualizacion) VALUES (%s,%s,%s,now()) "
                    "ON CONFLICT (institucion_id, departamento_id) DO UPDATE SET "
                    "porcentaje_horas_no_lectivas=EXCLUDED.porcentaje_horas_no_lectivas", (INST, dep, pct))


def _carga_de(pp, record, pid, fid):
    return next((d for d in pp.carga(record, pid)["docentes"] if d["planta_id"] == fid), None)


def test_carga_derivada_reacciona_a_docencia(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    _pct_departamento(db_conn, DEPT, 20)
    _pct_departamento(db_conn, DEPT + 1, 80)  # otro departamento: no debe usarse
    d = _doc(pp, record, pid)
    c = _comision_con(d, lambda x: x["cobertura"]["docentes_activos"] == 1 and x["horarios"])
    assert c is not None, "el fixture copia debe tener una comisión con un único docente y horario"
    a = next(x for x in c["asignaciones"] if x["estado"] == "activa")
    fid = a["planta_id"]

    def esperado(vista_doc):
        """Docencia esperada desde la vista de Docencia (misma derivación del Bloque 4): frente a comisión en
        horas ÚNICAS (regla certificada) de las franjas efectivas + horas sin horario aparte."""
        franjas, sin_horario, nl = [], 0.0, 0.0
        for com in vista_doc["comisiones"]:
            for x in com["asignaciones"]:
                if x["planta_id"] == fid and x["estado"] == "activa":
                    if x["horas_fuente"] == "horario_personalizado":
                        franjas += x["horarios_personalizados"]
                    elif x["horas_fuente"] == "horario_comision":
                        franjas += com["horarios"]
                    else:
                        sin_horario += x["horas"]
                    n = com["cobertura"]["docentes_activos"]
                    nl += round(x["horas"] * (20 if n <= 1 else 10) / 100, 2)
        unicas = float(CR.calcular_horas_unicas_desde_horarios_df(pd.DataFrame(
            [{k: f[k] for k in ("dia", "hora_inicio", "hora_fin")} for f in franjas])) or 0) if franjas else 0.0
        return round(unicas + sin_horario, 2), round(nl, 2)

    r = pp.carga(record, pid)
    assert r["resumen"]["porcentaje_no_lectivas"] == 20
    k = _carga_de(pp, record, pid, fid)
    assert (k["docencia"]["frente_comision"], k["docencia"]["no_lectivas"]) == esperado(d)
    assert k["carga_computable"] == round(k["docencia"]["total"], 2)
    linea = next(x for x in k["docencia"]["comisiones"] if x["comision_id"] == c["id"])
    assert (linea["docentes_activos"], linea["porcentaje_aplicado"], linea["fuente"]) == (1, 20, "horario_comision")

    # Asignar un 2.º docente: la no lectiva de la comisión pasa a la mitad para ambos (sin "recalcular").
    otro = next(x for x in pp.planta(record, pid)["docentes"]
                if x["en_planta"] and x["id"] != fid and all(y["planta_id"] != x["id"] for y in c["asignaciones"]))
    aid2 = pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"], "planta_id": otro["id"],
                                            "rol": "JTP"})["asignacion_id"]
    k2 = _carga_de(pp, record, pid, fid)
    l2 = next(x for x in k2["docencia"]["comisiones"] if x["comision_id"] == c["id"])
    assert (l2["docentes_activos"], l2["porcentaje_aplicado"]) == (2, 10)
    assert l2["no_lectivas"] == round(linea["horas"] * 10 / 100, 2)
    assert next(x for x in _carga_de(pp, record, pid, otro["id"])["docencia"]["comisiones"]
                if x["comision_id"] == c["id"])["porcentaje_aplicado"] == 10

    # Quitar / restaurar la 2.ª asignación: vuelve a porcentaje completo / mitad.
    pp.quitar_asignacion(record, pid, aid2)
    assert next(x for x in _carga_de(pp, record, pid, fid)["docencia"]["comisiones"]
                if x["comision_id"] == c["id"])["porcentaje_aplicado"] == 20
    assert all(x["comision_id"] != c["id"] for x in _carga_de(pp, record, pid, otro["id"])["docencia"]["comisiones"])
    pp.restaurar_asignacion(record, pid, aid2)
    assert next(x for x in _carga_de(pp, record, pid, fid)["docencia"]["comisiones"]
                if x["comision_id"] == c["id"])["porcentaje_aplicado"] == 10

    # Baja del 2.º: no figura ni suma, y el 1.º vuelve al porcentaje completo; restitución: mitad otra vez.
    pp.quitar_de_planta(record, pid, otro["id"])
    assert _carga_de(pp, record, pid, otro["id"]) is None
    assert next(x for x in _carga_de(pp, record, pid, fid)["docencia"]["comisiones"]
                if x["comision_id"] == c["id"])["porcentaje_aplicado"] == 20
    pp.reincorporar_a_planta(record, pid, otro["id"])
    assert next(x for x in _carga_de(pp, record, pid, fid)["docencia"]["comisiones"]
                if x["comision_id"] == c["id"])["porcentaje_aplicado"] == 10
    pp.quitar_asignacion(record, pid, aid2)

    # Horario personalizado: manda sobre el de la comisión.
    hp = pp.crear_horario(record, pid, {"asignacion_id": a["id"], "dia": "Domingo", "hora_inicio": "08:00",
                                        "hora_fin": "09:30"})["horario_id"]
    l3 = next(x for x in _carga_de(pp, record, pid, fid)["docencia"]["comisiones"] if x["comision_id"] == c["id"])
    assert (l3["horas"], l3["fuente"], l3["no_lectivas"]) == (1.5, "horario_personalizado", 0.3)
    pp.eliminar_horario(record, pid, {"horario_id": hp, "personalizado": True})

    # Sin horario: fallback por carga semanal (advertencia) o 0 si no hay dato.
    for h in c["horarios"]:
        pp.eliminar_horario(record, pid, {"horario_id": h["id"]})
    v = _vista(pp, record, pid, c["id"])
    k4 = _carga_de(pp, record, pid, fid)
    l4 = next(x for x in k4["docencia"]["comisiones"] if x["comision_id"] == c["id"])
    if v["carga_semanal"]:
        assert (l4["horas"], l4["fuente"]) == (v["carga_semanal"], "carga_semanal")
        assert "CARGA_SEMANAL" in {x["codigo"] for x in k4["advertencias"]}
    else:
        assert (l4["horas"], l4["fuente"]) == (0.0, "sin_dato")

    # Quitada manualmente: no suma.
    pp.quitar_asignacion(record, pid, a["id"])
    assert all(x["comision_id"] != c["id"] for x in _carga_de(pp, record, pid, fid)["docencia"]["comisiones"])


def test_carga_capacidad_por_tipo_de_docente(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    planta = pp.planta(record, pid)

    # Renovación con la foto: capacidad = suma de designaciones docentes (función no docente excluida).
    ren = next(x for x in planta["docentes"] if x["movimiento"] == "renovacion"
               and any(not y["funcion_no_docente"] and y["dedicacion"] in HORAS_POR_DEDICACION
                       for y in x["designaciones"]))
    k = _carga_de(pp, record, pid, ren["id"])
    assert k["movimiento"] == "renovacion"
    assert k["capacidad"]["horas"] == round(sum(
        x["horas"] for x in k["capacidad"]["designaciones"] if x["aporta"]), 2)
    assert all(not x["aporta"] for x in k["capacidad"]["designaciones"] if x["funcion_no_docente"])
    assert {x["fuente"] for x in k["capacidad"]["designaciones"]} == {"foto"}

    # Cambio proyectado de dedicación: la capacidad usa el valor proyectado solo en esa designación.
    desig = next(y for y in ren["designaciones"]
                 if not y["funcion_no_docente"] and y["dedicacion"] in HORAS_POR_DEDICACION)
    nueva = next(n for n in HORAS_POR_DEDICACION if n != desig["dedicacion"])
    pp.actualizar_designacion_planta(record, pid, desig["id"], {"dedicacion": nueva})
    k2 = _carga_de(pp, record, pid, ren["id"])
    x2 = next(x for x in k2["capacidad"]["designaciones"] if x["id"] == desig["id"])
    assert (x2["horas"], x2["fuente"], x2["cambio_proyectado"]) == (float(HORAS_POR_DEDICACION[nueva]), "proyectada",
                                                                    True)
    if x2["aporta"]:
        assert k2["capacidad"]["horas"] == round(
            k["capacidad"]["horas"] + HORAS_POR_DEDICACION[nueva] - desig["horas"], 2)
    assert k2["docencia"] == k["docencia"]  # la docencia no cambia por la capacidad

    # Varias designaciones: cada una evaluada, sumadas sin doble conteo.
    varias = next((x for x in planta["docentes"] if x["en_planta"] and sum(
        not y["funcion_no_docente"] for y in x["designaciones"]) > 1), None)
    if varias is not None:
        kv = _carga_de(pp, record, pid, varias["id"])
        assert len(kv["capacidad"]["designaciones"]) == len(varias["designaciones"])
        assert kv["capacidad"]["horas"] == round(sum(
            x["horas"] for x in kv["capacidad"]["designaciones"] if x["aporta"]), 2)

    # Preliminar: designación estimada, horas derivadas de la dedicación.
    pre = _crear_pre(pp, record, pid, _cuiles_libres(db_conn, 1)[0])["planta_id"]
    kp = _carga_de(pp, record, pid, pre)
    assert kp["identidad"] == "preliminar" and kp["capacidad"]["horas"] == HORAS_POR_DEDICACION["Parcial"]
    assert [x["fuente"] for x in kp["capacidad"]["designaciones"]] == ["estimada"]
    assert kp["estado"] == "sin_carga" and "SIN_CARGA" in {a["codigo"] for a in kp["advertencias"]}

    # Alta propia (docente existente construido para el test): designación estimada.
    [cuil] = _cuiles_libres(db_conn, 2)[1:]
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.docentes (institucion_id, departamento_id, cuil, nombre, apellido, nombres, "
                    "estado, tipo_docente) VALUES (%s,%s,%s,'Zzalta, Docente','Zzalta','Docente','Activo','Propio')",
                    (INST, DEPT, cuil))
    fa = pp.alta_planta(record, pid, {"cuil": cuil, "modalidad": "existente", "cargo": "Adjunto",
                                      "dedicacion": "Exclusiva", "tipo_designacion": "Interino"})["planta_id"]
    ka = _carga_de(pp, record, pid, fa)
    assert (ka["movimiento"], ka["capacidad"]["horas"]) == ("alta", float(HORAS_POR_DEDICACION["Exclusiva"]))

    # Asignación activa suma; Alta descartada no figura ni suma.
    com = _doc(pp, record, pid)["comisiones"][0]
    pp.asignar_docente(record, pid, {"preperiodo_comision_id": com["id"], "planta_id": fa})
    assert _carga_de(pp, record, pid, fa)["docencia"]["frente_comision"] > 0 or not (
        com["horarios"] or com["carga_semanal"])
    pp.quitar_de_planta(record, pid, fa)
    assert _carga_de(pp, record, pid, fa) is None

    # Préstamo: capacidad desde la designación vigente del departamento de origen (sin designación local).
    fila = _clave_prestable(db_conn, _ultimo_periodo(db_conn), planta)
    assert fila is not None, "deptit_next_dev tiene docentes prestables (test_alta_en_prestamo los usa)"
    fpr = pp.alta_planta(record, pid, {"cuil": fila[0], "modalidad": "prestamo",
                                       "origen_prestamo_id": fila[1]})["planta_id"]
    kpr = _carga_de(pp, record, pid, fpr)
    assert kpr["tipo_alta"] == "prestamo" and kpr["capacidad"]["designaciones"]
    assert {x["fuente"] for x in kpr["capacidad"]["designaciones"]} == {"departamento_origen"}
    assert kpr["capacidad"]["horas"] > 0
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_planta_designaciones WHERE planta_id=%s", (fpr,))
        assert cur.fetchone()[0] == 0


def test_carga_sin_persistencia_aislamiento_y_permisos(pp, record, db_conn, copia, monkeypatch):
    pid = copia["preperiodo"]["id"]

    # No se guardan totales: la lectura no escribe y el esquema no tiene columnas de carga/capacidad.
    def conteos():
        with db_conn.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' "
                        "AND table_name LIKE 'preperiodo%%' ORDER BY 1")
            tablas = [r[0] for r in cur.fetchall()]
            out = {}
            for t in tablas:
                cur.execute(f"SELECT count(*) FROM public.{t}")
                out[t] = cur.fetchone()[0]
            return out
    antes = conteos()
    eventos = len(pp.audit_store.events)
    pp.carga(record, pid)
    assert conteos() == antes and len(pp.audit_store.events) == eventos
    with db_conn.cursor() as cur:
        cur.execute("SELECT table_name||'.'||column_name FROM information_schema.columns WHERE table_schema='public' "
                    "AND table_name LIKE 'preperiodo%%' AND column_name ~ '(carga|capacidad|utiliz|disponib|exceso|"
                    "no_lectiv|computable|saldo)'")
        # Solo los datos académicos previos (capacidad de la comisión, carga de la materia), no totales docentes.
        assert {r[0] for r in cur.fetchall()} == {"preperiodo_oferta.capacidad_comision",
                                                  "preperiodo_comision_materias.carga_semanal_snapshot",
                                                  "preperiodo_comision_materias.carga_total_snapshot"}

    # Aislamiento por Preperíodo: otro Preperíodo (en blanco) no ve las asignaciones de éste.
    base = _ultimo_periodo(db_conn)
    anio, semestre = _objetivo_libre(db_conn, base)
    otro = pp.create(record, anio_objetivo=anio, semestre_objetivo=semestre, modo_inicio="vacio",
                     observaciones="aislamiento (revertido)")["preperiodo"]["id"]
    r_otro = pp.carga(record, otro)
    assert r_otro["preperiodo_id"] == otro and r_otro["resumen"]["frente_comision"] == 0
    assert pp.carga(record, pid)["resumen"]["frente_comision"] > 0

    # Aislamiento por departamento: un Preperíodo de otro departamento no existe para esta sesión.
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.preperiodos (institucion_id, departamento_id, anio_objetivo, "
                    "semestre_objetivo, observaciones) VALUES (%s,%s,2099,1,'otro depto (revertido)') RETURNING id",
                    (INST, DEPT + 1))
        ajeno = cur.fetchone()[0]
    assert _codigo(lambda: pp.carga(record, ajeno)) == "PREPERIODO_NOT_FOUND"
    assert _codigo(lambda: pp.carga(record, "x")) == "INVALID_PREPERIODO"

    # Permisos: sin permiso de lectura, DENIED.
    monkeypatch.setattr(PreperiodoService, "_decision",
                        lambda self, record, action: SimpleNamespace(allowed=False))
    assert _codigo(lambda: pp.carga(record, pid)) == "DENIED"


def test_cambio_academico_a_antecedente_ambiguo_y_solo_observaciones(pp, record, db_conn, vacio_con_historia):
    pid, historicas = vacio_con_historia
    h1 = historicas[0]
    h2 = next((h for h in historicas[1:] if h["materia_id"] != h1["materia_id"]), None)
    assert h2 is not None, "vacio_con_historia debe aportar dos comisiones históricas de materias distintas"
    c = _crear_comision_como(pp, record, db_conn, pid, h1)
    cid = c["id"]
    datos = dict(BASE, materia_id=c["materia_id"], adicionales=[], opcion_curricular_id=None,
                 nombre_comision=h1["nombre_comision"], turno=h1["turno"] or BASE["turno"],
                 sede=h1["sede"] or BASE["sede"], modalidad=h1["modalidad"] or BASE["modalidad"])
    v0 = _vista(pp, record, pid, cid)
    assert v0["referencia"]["comision_historica"]["id"] == h1["id"]

    # Solo observaciones (por ambas vías de edición): no recalcula ni toca horarios.
    pp.update_planned_commission(record, pid, cid, dict(datos, recomponer=False, observaciones="solo obs"))
    r = pp.update_planned_commission(record, pid, cid, dict(datos, observaciones="otra obs"))
    v1 = _vista(pp, record, pid, cid)
    assert r["antecedente"]["recalculada"] is False and v1["referencia"]["anteriores"] == []
    assert v1["referencia"]["comision_historica"]["id"] == h1["id"] and v1["horarios"] == v0["horarios"]

    # Cambio académico hacia una composición con DOS antecedentes indistinguibles: queda "ambigua", sin elegir.
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.comisiones (institucion_id, departamento_id, periodo_id, materia_id, "
                    "nombre_comision, turno, sede, modalidad, estado) SELECT institucion_id, departamento_id, "
                    "periodo_id, materia_id, nombre_comision, turno, sede, modalidad, 'Activa' FROM public.comisiones "
                    "WHERE id=%s", (h2["id"],))
    r = pp.update_planned_commission(record, pid, cid, dict(
        datos, materia_id=int(h2["materia_id"]), nombre_comision=h2["nombre_comision"],
        turno=h2["turno"] or BASE["turno"], sede=h2["sede"] or BASE["sede"],
        modalidad=h2["modalidad"] or BASE["modalidad"]))
    v2 = _vista(pp, record, pid, cid)
    assert r["antecedente"] == dict(r["antecedente"], recalculada=True, metodo="ambigua")
    assert (v2["referencia"]["metodo"], v2["referencia"]["candidatos"], v2["referencia"]["comision_historica"]) == (
        "ambigua", 2, None)
    assert v2["historicos"] == [] and v2["horarios"] == []  # se retiraron los copiados de h1; nada inventado
    assert [a["comision_historica"]["id"] for a in v2["referencia"]["anteriores"]] == [h1["id"]]
    assert all(x["origen"] == "manual" for x in v2["asignaciones"])


# ---------------------------------------------------------------------------------------------------------------------
# Bloque 5 (corrección): frente a comisión en horas ÚNICAS entre las comisiones del docente
# ---------------------------------------------------------------------------------------------------------------------
from datetime import timedelta  # noqa: E402

from preperiodo import proyectos_vigentes as PV  # noqa: E402
from preperiodo.carga import armar_carga, horas_unicas  # noqa: E402
from preperiodo.service import fechas_periodo_objetivo  # noqa: E402


def _f(dia, hi, hf):
    return {"dia": dia, "hora_inicio": hi, "hora_fin": hf}


def _asig_h(cid, horas, franjas, fuente="horario_comision", activos=1):
    return {"comision_id": cid, "asignacion_id": 100 + cid, "horas": horas, "horas_fuente": fuente,
            "franjas": franjas, "docentes_activos": activos}


def test_frente_comision_horas_unicas_puro():
    doc = {"id": 9, "nombre": "X", "en_planta": True, "movimiento": "renovacion",
           "designaciones_capacidad": [_desig(1)]}  # capacidad 20

    # Superposición parcial: 08-12 y 10-14 el mismo día = 6 hs únicas (no 8); se sigue advirtiendo.
    r = carga_docente(doc, [_asig_h(1, 4, [_f("Lunes", "08:00", "12:00")]),
                            _asig_h(2, 4, [_f("Lunes", "10:00", "14:00")])], 20, superpuesto=True)
    d = r["docencia"]
    assert (d["frente_comision"], d["suma_por_comision"], d["horas_superpuestas"]) == (6, 8, 2)
    # No lectivas SIN cambios (v151 por comisión sobre sus propias horas): 4*20% + 4*20%.
    assert d["no_lectivas"] == 1.6 and [c["no_lectivas"] for c in d["comisiones"]] == [0.8, 0.8]
    # Carga, saldo, utilización y estado usan el total corregido.
    assert (r["carga_computable"], r["saldo"], r["utilizacion"], r["estado"]) == (7.6, 12.4, 38.0,
                                                                                   "con_disponibilidad")
    aviso = next(a for a in r["advertencias"] if a["codigo"] == "SUPERPOSICION")
    assert "horas únicas" in aviso["mensaje"]

    # Franjas contiguas no se superponen.
    r = carga_docente(doc, [_asig_h(1, 2, [_f("Lunes", "08:00", "10:00")]),
                            _asig_h(2, 2, [_f("Lunes", "10:00", "12:00")])], 20)
    assert (r["docencia"]["frente_comision"], r["docencia"]["horas_superpuestas"]) == (4, 0)
    assert "SUPERPOSICION" not in {a["codigo"] for a in r["advertencias"]}

    # Cruce de medianoche (regla oficial: fin <= inicio suma 24 h): 22-02 y 23-01 = 4 hs únicas.
    r = carga_docente(doc, [_asig_h(1, 4, [_f("Viernes", "22:00", "02:00")]),
                            _asig_h(2, 2, [_f("Viernes", "23:00", "01:00")])], 0)
    assert (r["docencia"]["frente_comision"], r["docencia"]["horas_superpuestas"]) == (4, 2)

    # Fallback por carga semanal: sin franjas inventadas, se suma aparte (sin deduplicar) y advierte.
    r = carga_docente(doc, [_asig_h(1, 4, [_f("Lunes", "08:00", "12:00")]),
                            _asig_h(2, 4, [_f("Lunes", "10:00", "14:00")]),
                            _asig_h(3, 3, [], fuente="carga_semanal")], 0)
    d = r["docencia"]
    assert (d["frente_comision"], d["horas_con_horario_unicas"], d["horas_sin_horario"]) == (9, 6, 3)
    assert "CARGA_SEMANAL" in {a["codigo"] for a in r["advertencias"]}

    # Igual a la regla certificada.
    franjas = [_f("Lunes", "08:00", "12:00"), _f("Lunes", "10:00", "14:00"), _f("Martes", "22:00", "01:00")]
    assert horas_unicas(franjas) == CR.calcular_horas_unicas_desde_horarios_df(pd.DataFrame(franjas)) == 9


def test_armar_carga_franjas_efectivas_personalizado_manda():
    """El horario personalizado manda sobre el general al armar las franjas de horas únicas."""
    doc = {"id": 5, "nombre": "Y", "en_planta": True, "movimiento": "renovacion",
           "designaciones_capacidad": [_desig(1)]}

    def com(cid, horarios, asignacion):
        return {"id": cid, "nombre_comision": f"C{cid}", "materias": [], "horarios": horarios,
                "cobertura": {"docentes_activos": 1}, "asignaciones": [asignacion]}

    general = [_f("Lunes", "08:00", "12:00")]
    a1 = {"id": 1, "planta_id": 5, "estado": "activa", "rol": "JTP", "horas": 4,
          "horas_fuente": "horario_comision", "horarios_personalizados": []}
    # Comisión 2: horario general superpuesto, pero el docente tiene uno personalizado el martes.
    a2 = {"id": 2, "planta_id": 5, "estado": "activa", "rol": "JTP", "horas": 2,
          "horas_fuente": "horario_personalizado", "horarios_personalizados": [_f("Martes", "08:00", "10:00")]}
    filas, resumen = armar_carga({5: doc}, [com(1, general, a1), com(2, general, a2)], [], 0)
    d = filas[0]["docencia"]
    assert (d["frente_comision"], d["horas_superpuestas"]) == (6, 0)
    assert resumen["frente_comision"] == 6
    # Si usara el general, se superpondría: 4 hs únicas sobre 8.
    a2_general = dict(a2, horas=4, horas_fuente="horario_comision")
    filas, _ = armar_carga({5: doc}, [com(1, general, a1), com(2, general, a2_general)], [], 0)
    assert (filas[0]["docencia"]["frente_comision"], filas[0]["docencia"]["horas_superpuestas"]) == (4, 4)


# ---------------------------------------------------------------------------------------------------------------------
# Bloque 6: Investigación y Extensión vigentes
# ---------------------------------------------------------------------------------------------------------------------
def _part(id_, cuil, proyecto_id, inicio, fin, horas=5, rol="Integrante", estado="Activo", **extra):
    return {"id": id_, "cuil": cuil, "cuil_clave": re.sub(r"\D", "", cuil), "docente": f"D{id_}",
            "proyecto_id": proyecto_id, "rol": rol, "horas_asignadas": horas, "estado_proyecto": estado,
            "fecha_inicio": inicio, "fecha_fin": fin, "periodo_proyecto": "", "anio_llamado": None,
            "nombre_proyecto": f"P{proyecto_id}", "codigo_proyecto": f"COD{proyecto_id}", **extra}


def test_vigencia_proyectos_regla_certificada_puro():
    destino = PV.periodo_destino(2027, _date(2027, 3, 1), _date(2027, 7, 31))
    casos = {  # proyecto_id: (inicio, fin, vigente)
        1: ("2026-01-01", "2028-12-31", True),    # abarca todo el período
        2: ("2027-05-01", "2029-12-31", True),    # comienza dentro
        3: ("2025-01-01", "2027-04-30", True),    # termina dentro
        4: ("2025-01-01", "2027-02-28", False),   # termina antes
        5: ("2027-08-01", "2029-12-31", False),   # comienza después
        6: ("2025-01-01", "2027-03-01", True),    # límite exacto: termina el día de inicio
        7: ("2027-07-31", "2029-12-31", True),    # límite exacto: comienza el día de fin
        8: ("01/03/2026", "31/12/2027", True),    # fechas argentinas (fecha_proyecto)
    }
    parts = [_part(pid, f"20-0000000{pid}-1", pid, i, f) for pid, (i, f, _) in casos.items()]
    parts.append(_part(9, "20-00000009-1", 9, "2026-01-01", "2028-12-31", estado="Suspendido"))
    renovadas, dup = PV.renovar_participaciones(parts, destino)
    assert {p["proyecto_id"] for p in renovadas} == {pid for pid, (_, _, v) in casos.items() if v}
    assert dup == 0
    # Idéntico a ``proyecto_vigente_en_periodo`` de Investigación (y Extensión reexporta la misma función).
    from extension import rules as XR
    from investigacion import rules as IR
    assert XR.proyecto_vigente_en_periodo is IR.proyecto_vigente_en_periodo
    # Sin fechas completas: regla legacy por año (periodo_ejecucion / anio_llamado).
    legado = _part(10, "20-00000010-1", 10, None, None, periodo_proyecto="2026-2027")
    assert [p["id"] for p in PV.renovar_participaciones([legado], destino)[0]] == [10]
    assert PV.renovar_participaciones([dict(legado, periodo_proyecto="2024-2025")], destino)[0] == []

    # No repetición técnica como en la renovación certificada: (cuil, proyecto, rol); otro rol suma.
    a = _part(20, "20-11111111-1", 1, "2026-01-01", "2028-12-31", horas=4, rol="Director")
    renovadas, dup = PV.renovar_participaciones(
        [a, dict(a, id=21, rol=" director "), dict(a, id=22, rol="Codirector")], destino)
    assert [p["id"] for p in renovadas] == [20, 22] and dup == 1


def test_proyectar_participantes_y_planta_puro():
    destino = PV.periodo_destino(2027, _date(2027, 3, 1), _date(2027, 7, 31))
    planta = {"20111111111": {"id": 1, "en_planta": True, "movimiento": "renovacion"},
              "20222222222": {"id": 2, "en_planta": False, "movimiento": "baja"}}
    oficiales = [
        {"id": 1, "nombre_proyecto": "Vigente", "codigo_proyecto": "A1", "estado": "Activo",
         "fecha_inicio": "2026-01-01", "fecha_fin": "2028-12-31", "departamento_creador": "Dep"},
        {"id": 2, "nombre_proyecto": "Sin participantes", "codigo_proyecto": "A2", "estado": "Activo",
         "fecha_inicio": "2026-01-01", "fecha_fin": "2028-12-31"},
        {"id": 3, "nombre_proyecto": "Vencido", "codigo_proyecto": "A3", "estado": "Activo",
         "fecha_inicio": "2020-01-01", "fecha_fin": "2021-12-31"},
    ]
    parts = [
        _part(1, "20-11111111-1", 1, "2026-01-01", "2028-12-31", horas=6, rol="Director"),  # en planta (CUIL con guiones)
        _part(2, "20-22222222-2", 1, "2026-01-01", "2028-12-31", horas=4),                  # dado de baja
        _part(3, "20-33333333-3", 1, "2026-01-01", "2028-12-31", horas=8),                  # no figura
        _part(4, "20-11111111-1", 3, "2020-01-01", "2021-12-31", horas=9),                  # proyecto no vigente
        dict(_part(5, "20-11111111-1", 1, "2026-01-01", "2028-12-31", horas=6, rol="Director"),
             docente="Otro nombre"),                                                         # duplicado técnico
    ]
    lista, por_docente, resumen = PV.proyectar("investigacion", oficiales, parts, destino, planta,
                                               {1: "Res. 1/2026"}, _date(2027, 3, 1))
    assert [p["id"] for p in lista] == [2, 1]  # orden por nombre; el vencido no aparece
    p1 = next(p for p in lista if p["id"] == 1)
    sit = {x["participacion_id"]: (x["situacion"], x["computa"]) for x in p1["participantes"]}
    assert sit == {1: ("en_planta", True), 2: ("fuera_de_planta", False), 3: ("no_en_planta", False)}
    assert (p1["horas_total"], p1["horas_computables"], p1["resoluciones"]) == (18, 6, "Res. 1/2026")
    assert any("no integran la planta" in a for a in p1["advertencias"])
    assert por_docente == {1: [{"tipo": "investigacion", "proyecto_id": 1, "participacion_id": 1, "codigo": "A1",
                                "nombre": "Vigente", "rol": "Director", "horas": 6.0}]}
    assert resumen == {"proyectos": 2, "participaciones": 3, "fuera_de_planta": 2, "horas_computables": 6.0,
                       "duplicadas_descartadas": 1}
    # Un docente en varios proyectos suma legítimamente en el componente.
    from preperiodo.carga import componente_proyectos
    c = componente_proyectos([{"horas": 6}, {"horas": 2.5}])
    assert (c["horas"], c["vigente"]["horas"], c["estimada"]["horas"]) == (8.5, 8.5, 0)


_CODIGOS = iter(range(1, 10_000))


def _proyecto(db_conn, tipo, inicio, fin, estado="Activo", dep=DEPT, codigo=None):
    codigo = f"{codigo or 'T'}-PP6-{next(_CODIGOS)}"  # código único institucional
    tabla = "proyectos_investigacion" if tipo == "investigacion" else "proyectos_extension"
    with db_conn.cursor() as cur:
        cur.execute(f"INSERT INTO public.{tabla} (institucion_id, departamento_id, nombre_proyecto, codigo_proyecto, "
                    "estado, fecha_inicio, fecha_fin) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                    (INST, dep, f"Proyecto test {tipo} {codigo} (revertido)", codigo, estado, inicio, fin))
        return cur.fetchone()[0]


def _participa(db_conn, tipo, proyecto_id, periodo_id, cuil, horas, rol="Integrante", dep=DEPT, estado="Activa"):
    tabla = "investigacion_docente" if tipo == "investigacion" else "extension_docente"
    with db_conn.cursor() as cur:
        cur.execute(f"INSERT INTO public.{tabla} (institucion_id, departamento_id, proyecto_id, periodo_id, cuil, "
                    "rol, horas_asignadas, estado_asignacion) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                    (INST, dep, proyecto_id, periodo_id, cuil, rol, horas, estado))
        return cur.fetchone()[0]


def _anterior_oraculo(db_conn, anio, semestre):
    """Oráculo independiente: período del departamento con (anio, semestre) inmediatamente anterior al objetivo
    (desempate por id, como ``get_periodo_anterior_cronologico``), calculado en Python."""
    with db_conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT id, nombre, anio, semestre FROM public.periodos WHERE institucion_id=%s "
                    "AND departamento_id=%s AND anio IS NOT NULL AND semestre IS NOT NULL", (INST, DEPT))
        filas = [r for r in cur.fetchall() if (r["anio"], r["semestre"]) < (int(anio), int(semestre))]
    return max(filas, key=lambda r: (r["anio"], r["semestre"], r["id"])) if filas else None


def _con_guiones(k):
    return f"{k[:2]}-{k[2:10]}-{k[10]}"


def _items(carga_doc, tipo, proyecto_id):
    return [x for x in carga_doc[tipo]["vigente"]["detalle"] if x["proyecto_id"] == proyecto_id]


def test_proyectos_vigentes_integrados_en_carga(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    pre = copia["preperiodo"]
    ini, fin = fechas_periodo_objetivo(pre["anio_objetivo"], pre["semestre_objetivo"])
    base = _anterior_oraculo(db_conn, pre["anio_objetivo"], pre["semestre_objetivo"])
    en = [d for d in pp.planta(record, pid)["docentes"] if d["en_planta"] and len(d["cuil_clave"]) == 11]
    if len(en) < 2:
        pytest.skip("la planta proyectada necesita dos docentes con CUIL")
    a, b = en[0], en[1]
    libre = _cuiles_libres(db_conn, 1)[0]

    pi = _proyecto(db_conn, "investigacion", ini - timedelta(days=365), fin + timedelta(days=365))
    pi_viejo = _proyecto(db_conn, "investigacion", ini - timedelta(days=700), ini - timedelta(days=1))
    pe = _proyecto(db_conn, "extension", ini + timedelta(days=10), fin + timedelta(days=30))
    pi_sin = _proyecto(db_conn, "investigacion", ini, fin, codigo="T-sin")  # del departamento, sin participantes
    pi_ajeno = _proyecto(db_conn, "investigacion", ini, fin, dep=DEPT + 1, codigo="T-ajeno")
    p_a = _participa(db_conn, "investigacion", pi, base["id"], _con_guiones(a["cuil_clave"]), 6, "Director")
    _participa(db_conn, "investigacion", pi, base["id"], _con_guiones(a["cuil_clave"]), 6, "Director")  # duplicada
    _participa(db_conn, "investigacion", pi, base["id"], a["cuil_clave"], 7, estado="Baja")             # de baja
    _participa(db_conn, "investigacion", pi_viejo, base["id"], a["cuil_clave"], 5)                     # no vigente
    _participa(db_conn, "investigacion", pi, base["id"], a["cuil_clave"], 9, dep=DEPT + 1)             # otro depto
    _participa(db_conn, "extension", pe, base["id"], a["cuil_clave"], 3)
    _participa(db_conn, "investigacion", pi, base["id"], b["cuil_clave"], 4)
    _participa(db_conn, "investigacion", pi, base["id"], libre, 8)

    # Pestaña Investigación: solo vigentes, clasificados por tabla institucional (no por texto).
    inv = pp.proyectos_vigentes(record, pid, "investigacion")
    ids = {p["id"] for p in inv["proyectos"]}
    assert {pi, pi_sin} <= ids and not ids & {pi_viejo, pe, pi_ajeno}
    assert inv["periodo_origen"]["id"] == base["id"]
    assert inv["periodo_objetivo"] == {"anio": int(pre["anio_objetivo"]), "fecha_inicio": ini.isoformat(),
                                       "fecha_fin": fin.isoformat()}
    p = next(x for x in inv["proyectos"] if x["id"] == pi)
    sit = {x["cuil"]: (x["situacion"], x["computa"], x["horas"]) for x in p["participantes"]}
    assert sit == {_con_guiones(a["cuil_clave"]): ("en_planta", True, 6.0),
                   b["cuil_clave"]: ("en_planta", True, 4.0),
                   libre: ("no_en_planta", False, 8.0)}
    assert p["horas_computables"] == 10 and p["advertencias"]
    assert next(x for x in inv["proyectos"] if x["id"] == pi_sin)["participantes"] == []
    ext = pp.proyectos_vigentes(record, pid, "extension")
    assert pe in {x["id"] for x in ext["proyectos"]} and pi not in {x["id"] for x in ext["proyectos"]}

    # Carga: Investigación y Extensión vigentes integran el total del docente; sin doble conteo.
    k = _carga_de(pp, record, pid, a["id"])
    assert [x["horas"] for x in _items(k, "investigacion", pi)] == [6.0]
    assert [x["horas"] for x in _items(k, "extension", pe)] == [3.0]
    assert _items(k, "investigacion", pi_viejo) == []
    assert k["carga_computable"] == round(k["docencia"]["total"] + k["investigacion"]["horas"]
                                          + k["extension"]["horas"], 2)
    assert k["saldo"] == round(k["capacidad"]["horas"] - k["carga_computable"], 2)
    r = pp.carga(record, pid)
    assert r["componentes"]["investigacion"] == r["componentes"]["estimados"] == "incorporado"
    assert r["resumen"]["investigacion"] == round(sum(d["investigacion"]["horas"] for d in r["docentes"]), 2)

    # Reacciona sola a cambios de horas de la participación oficial.
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.investigacion_docente SET horas_asignadas = 9 WHERE id = %s", (p_a,))
    k2 = _carga_de(pp, record, pid, a["id"])
    assert [x["horas"] for x in _items(k2, "investigacion", pi)] == [9.0]
    assert k2["carga_computable"] == round(k["carga_computable"] + 3, 2)

    # Baja de b: queda "No disponible en la planta proyectada" y no computa; restitución: vuelve a computar.
    pp.quitar_de_planta(record, pid, b["id"])
    p = next(x for x in pp.proyectos_vigentes(record, pid, "investigacion")["proyectos"] if x["id"] == pi)
    assert next(x for x in p["participantes"] if x["cuil"] == b["cuil_clave"])["situacion"] == "fuera_de_planta"
    assert _carga_de(pp, record, pid, b["id"]) is None
    pp.reincorporar_a_planta(record, pid, b["id"])
    assert [x["horas"] for x in _items(_carga_de(pp, record, pid, b["id"]), "investigacion", pi)] == [4.0]

    # Ingreso posterior a la planta (preliminar con ese CUIL): sus horas se suman solas.
    _crear_pre(pp, record, pid, libre)
    nuevo = next(d for d in pp.planta(record, pid)["docentes"] if d["cuil_clave"] == re.sub(r"\D", "", libre))
    assert [x["horas"] for x in _items(_carga_de(pp, record, pid, nuevo["id"]), "investigacion", pi)] == [8.0]

    # Cambio de vigencia o de estado del proyecto oficial: deja de aparecer y de computar.
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.proyectos_investigacion SET fecha_fin = %s WHERE id = %s",
                    (ini - timedelta(days=1), pi))
    assert pi not in {x["id"] for x in pp.proyectos_vigentes(record, pid, "investigacion")["proyectos"]}
    assert _items(_carga_de(pp, record, pid, a["id"]), "investigacion", pi) == []
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.proyectos_investigacion SET fecha_fin = %s, estado = 'Suspendido' WHERE id = %s",
                    (fin + timedelta(days=365), pi))
    assert pi not in {x["id"] for x in pp.proyectos_vigentes(record, pid, "investigacion")["proyectos"]}


_OFICIALES_B6 = ("proyectos_investigacion", "proyectos_extension", "investigacion_docente", "extension_docente",
                 "public.proyectos_investigacion", "public.proyectos_extension")


def test_proyectos_vigentes_solo_lectura_aislamiento_y_permisos(pp, record, db_conn, copia, monkeypatch):
    pid = copia["preperiodo"]["id"]

    def conteos():
        with db_conn.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND "
                        "(table_name LIKE 'preperiodo%%' OR table_name IN ('proyectos_investigacion', "
                        "'proyectos_extension', 'investigacion_docente', 'extension_docente')) ORDER BY 1")
            out = {}
            for (t,) in cur.fetchall():
                cur.execute(f"SELECT count(*) FROM public.{t}")
                out[t] = cur.fetchone()[0]
            return out

    antes, eventos = conteos(), len(pp.audit_store.events)
    pp.proyectos_vigentes(record, pid, "investigacion")
    pp.proyectos_vigentes(record, pid, "extension")
    pp.carga(record, pid)
    assert conteos() == antes and len(pp.audit_store.events) == eventos
    # No se copian proyectos oficiales: las únicas tablas de proyectos del Preperíodo son las de proyectos
    # ESTIMADOS (Bloque 7). Sus únicas FK hacia tablas oficiales son el VÍNCULO de resolución del Bloque 9
    # (estimado -> proyecto oficial de su tipo, ON DELETE SET NULL); nunca hacia asignaciones oficiales.
    assert {t for t in antes if t.startswith("preperiodo") and ("proyect" in t or "investig" in t
                                                                or "extens" in t)} == \
        {"preperiodo_proyectos_estimados", "preperiodo_proyecto_participantes"}
    with db_conn.cursor() as cur:
        cur.execute("SELECT conrelid::regclass::text, confrelid::regclass::text, confdeltype FROM pg_constraint "
                    "WHERE contype='f' AND conrelid = ANY(ARRAY['public.preperiodo_proyectos_estimados'::regclass, "
                    "'public.preperiodo_proyecto_participantes'::regclass])")
        hacia_oficiales = {r for r in cur.fetchall() if r[1] in set(_OFICIALES_B6)}
        assert {(r[0], r[1].replace("public.", ""), r[2]) for r in hacia_oficiales} == {
            ("preperiodo_proyectos_estimados", "proyectos_investigacion", "n"),
            ("preperiodo_proyectos_estimados", "proyectos_extension", "n")}

    assert _codigo(lambda: pp.proyectos_vigentes(record, pid, "otro")) == "INVALID_TIPO_PROYECTO"
    assert _codigo(lambda: pp.proyectos_vigentes(record, "x", "investigacion")) == "INVALID_PREPERIODO"
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.preperiodos (institucion_id, departamento_id, anio_objetivo, "
                    "semestre_objetivo, observaciones) VALUES (%s,%s,2099,1,'otro depto (revertido)') RETURNING id",
                    (INST, DEPT + 1))
        ajeno = cur.fetchone()[0]
    assert _codigo(lambda: pp.proyectos_vigentes(record, ajeno, "investigacion")) == "PREPERIODO_NOT_FOUND"
    monkeypatch.setattr(PreperiodoService, "_decision",
                        lambda self, record, action: SimpleNamespace(allowed=False))
    assert _codigo(lambda: pp.proyectos_vigentes(record, pid, "extension")) == "DENIED"


# ---------------------------------------------------------------------------------------------------------------------
# Bloque 6 (corrección): período origen estable respecto del objetivo
# ---------------------------------------------------------------------------------------------------------------------
def _periodo(db_conn, anio, semestre):
    ini, fin = fechas_periodo_objetivo(anio, semestre)
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.periodos (institucion_id, departamento_id, nombre, anio, semestre, "
                    "fecha_inicio, fecha_fin, estado) VALUES (%s,%s,%s,%s,%s,%s,%s,'Cerrado') RETURNING id",
                    (INST, DEPT, f"{anio}-{semestre} (test revertido)", anio, semestre, ini, fin))
        return cur.fetchone()[0]


def test_periodo_origen_estable_respecto_del_objetivo(pp, record, db_conn):
    base = _ultimo_periodo(db_conn)
    if base is None:
        pytest.skip("el departamento no tiene períodos")
    anio = int(base["anio"]) + 3
    with db_conn.cursor() as cur:
        while True:
            cur.execute("SELECT 1 FROM public.preperiodos WHERE institucion_id=%s AND departamento_id=%s "
                        "AND anio_objetivo=%s AND semestre_objetivo=1 AND activo", (INST, DEPT, anio))
            if cur.fetchone() is None:
                break
            anio += 1
    pid = pp.create(record, anio_objetivo=anio, semestre_objetivo=1, modo_inicio="vacio",
                    observaciones="origen estable (revertido)")["preperiodo"]["id"]
    ini, fin = fechas_periodo_objetivo(anio, 1)

    # Sin períodos más cercanos, el anterior es el último existente (todos son anteriores al objetivo).
    r = pp.proyectos_vigentes(record, pid, "investigacion")
    assert r["periodo_origen"]["id"] == _anterior_oraculo(db_conn, anio, 1)["id"] == base["id"]

    # Anterior inmediato (año-1, 2.º) y posteriores al objetivo (año, 2.º) y (año+1, 1.º).
    anterior = _periodo(db_conn, anio - 1, 2)
    posterior = _periodo(db_conn, anio, 2)
    pi = _proyecto(db_conn, "investigacion", ini - timedelta(days=400), fin + timedelta(days=800))
    pe = _proyecto(db_conn, "extension", ini - timedelta(days=400), fin + timedelta(days=800))
    c_ant, c_post = _cuiles_libres(db_conn, 2)
    for tipo, proyecto in (("investigacion", pi), ("extension", pe)):
        _participa(db_conn, tipo, proyecto, anterior, c_ant, 3)
        _participa(db_conn, tipo, proyecto, posterior, c_post, 5)

    def fuente(tipo, proyecto):
        res = pp.proyectos_vigentes(record, pid, tipo)
        p = next(x for x in res["proyectos"] if x["id"] == proyecto)
        return res["periodo_origen"]["id"], {x["cuil"] for x in p["participantes"]}, res["aviso_origen"]

    # Investigación y Extensión usan el mismo criterio: el anterior, nunca el posterior.
    for tipo, proyecto in (("investigacion", pi), ("extension", pe)):
        assert fuente(tipo, proyecto) == (anterior, {c_ant}, None)
    assert pp.carga(record, pid)["periodo_origen_proyectos"]["id"] == anterior

    # Crear después un período más nuevo cambia el "último período", pero NO la fuente del mismo Preperíodo.
    nuevo = _periodo(db_conn, anio + 1, 1)
    assert _ultimo_periodo(db_conn)["id"] == nuevo
    _participa(db_conn, "investigacion", pi, nuevo, c_post, 7)
    for tipo, proyecto in (("investigacion", pi), ("extension", pe)):
        assert fuente(tipo, proyecto) == (anterior, {c_ant}, None)


def test_periodo_origen_inexistente_no_inventa_participaciones(pp, record, db_conn):
    with db_conn.cursor() as cur:
        cur.execute("SELECT min(anio) FROM public.periodos WHERE institucion_id=%s AND departamento_id=%s",
                    (INST, DEPT))
        minimo = cur.fetchone()[0]
        if minimo is not None and minimo <= 2000:
            pytest.skip("hay períodos anteriores a 2000")
        cur.execute("SELECT 1 FROM public.preperiodos WHERE institucion_id=%s AND departamento_id=%s "
                    "AND anio_objetivo=2000 AND semestre_objetivo=1 AND activo", (INST, DEPT))
        if cur.fetchone() is not None:
            pytest.skip("ya existe un Preperíodo 2000-1")
        cur.execute("INSERT INTO public.preperiodos (institucion_id, departamento_id, anio_objetivo, "
                    "semestre_objetivo, observaciones) VALUES (%s,%s,2000,1,'sin anterior (revertido)') RETURNING id",
                    (INST, DEPT))
        pid = cur.fetchone()[0]
    for tipo in ("investigacion", "extension"):
        r = pp.proyectos_vigentes(record, pid, tipo)
        assert r["periodo_origen"] is None and "No existe un período institucional anterior" in r["aviso_origen"]
        assert all(p["participantes"] == [] for p in r["proyectos"])
        assert r["resumen"]["participaciones"] == 0


# ---------------------------------------------------------------------------------------------------------------------
# Bloque 7: proyectos estimados de Investigación y Extensión
# ---------------------------------------------------------------------------------------------------------------------
from preperiodo import proyectos_estimados as PE  # noqa: E402

_OFICIALES = ("proyectos_investigacion", "proyectos_extension", "investigacion_docente", "extension_docente")
_ESTIMADOS = ("preperiodo_proyectos_estimados", "preperiodo_proyecto_participantes")


def _conteo(db_conn, tablas):
    with db_conn.cursor() as cur:
        out = {}
        for t in tablas:
            cur.execute(f"SELECT count(*) FROM public.{t}")
            out[t] = cur.fetchone()[0]
        return out


def _estimados(pp, record, pid, tipo):
    return pp.proyectos_estimados(record, pid, tipo)


def _proy_est(pp, record, pid, prid, tipo="investigacion"):
    return next(p for p in _estimados(pp, record, pid, tipo)["proyectos"] if p["id"] == prid)


def _part_est(pp, record, pid, prid, fid, tipo="investigacion"):
    return next(x for x in _proy_est(pp, record, pid, prid, tipo)["participantes"] if x["planta_id"] == fid)


def test_proyectos_estimados_puro():
    proyectos = [{"id": 1, "tipo": "investigacion", "nombre": "A", "observaciones": "", "descartado": False},
                 {"id": 2, "tipo": "investigacion", "nombre": "B", "observaciones": "", "descartado": True},
                 {"id": 3, "tipo": "investigacion", "nombre": "C", "observaciones": "", "descartado": False},
                 {"id": 4, "tipo": "extension", "nombre": "D", "observaciones": "", "descartado": False}]

    def part(id_, prid, fid, horas, quitada=False, en_planta=True, tipo="investigacion"):
        return {"id": id_, "proyecto_estimado_id": prid, "planta_id": fid, "horas_estimadas": horas,
                "quitada": quitada, "en_planta": en_planta, "tipo": tipo, "nombre_snapshot": f"D{fid}",
                "cuil": "", "movimiento": "renovacion" if en_planta else "baja", "tipo_alta": None}
    parts = [part(1, 1, 10, 3), part(2, 1, 11, 4, quitada=True), part(3, 1, 12, 5, en_planta=False),
             part(4, 2, 10, 6), part(5, 4, 10, 2, tipo="extension")]
    lista, por_docente, resumen = PE.armar("investigacion", proyectos, parts)
    estados = {x["participante_id"]: (x["estado"], x["computa"]) for p in lista for x in p["participantes"]}
    assert estados == {1: ("activa", True), 2: ("quitada", False), 3: ("fuera_de_planta", False),
                       4: ("activa", False)}  # proyecto descartado: no computa
    assert por_docente == {10: [{"tipo": "investigacion", "proyecto_estimado_id": 1, "participante_id": 1,
                                 "nombre": "A", "horas": 3.0, "horas_oficiales": None,
                                 "resolucion": "pendiente"}]}
    assert next(p for p in lista if p["id"] == 3)["advertencias"] == [PE.AVISO_SIN_DOCENTES]
    assert resumen == {"proyectos": 2, "descartados": 1, "participaciones_activas": 1, "horas_computables": 3.0,
                       "resoluciones": {"pendiente": 3, "aprobado": 0, "no_aprobado": 0}, "vinculos_rotos": 0,
                       "formalizaciones_en_curso": 0}
    assert [p["id"] for p in PE.armar("extension", proyectos, parts)[0]] == [4]
    # Horas: número finito > 0 con 2 decimales; SIN tope (la regla certificada solo bloquea negativas).
    assert [PE.normalizar_horas(v) for v in (0, -1, "abc", None, True, "2,5", 100, 0.004, 0.005, 150.456,
                                             float("inf"), float("nan"), "1e400", 1e300)] == \
        [None, None, None, None, None, 2.5, 100.0, None, 0.01, 150.46, None, None, None, 1e300]
    # Componente: vigente + estimada.
    from preperiodo.carga import componente_proyectos
    c = componente_proyectos([{"horas": 6}], [{"horas": 2.5}, {"horas": 1}])
    assert (c["horas"], c["vigente"]["horas"], c["estimada"]["horas"]) == (9.5, 6, 3.5)


def test_proyecto_estimado_crud_descarte_aislamiento_y_auditoria(pp, record, db_conn, copia, monkeypatch):
    pid = copia["preperiodo"]["id"]
    oficiales = _conteo(db_conn, _OFICIALES)

    assert _codigo(lambda: pp.crear_proyecto_estimado(record, pid, {"tipo": "investigacion", "nombre": "  "})) == \
        "INVALID_NOMBRE_PROYECTO"
    assert _codigo(lambda: pp.crear_proyecto_estimado(record, pid, {"tipo": "otro", "nombre": "X"})) == \
        "INVALID_TIPO_PROYECTO"
    assert _codigo(lambda: pp.crear_proyecto_estimado(record, pid, {"tipo": "extension",
                                                                    "nombre": "x" * 301})) == "INVALID_NOMBRE_PROYECTO"
    inv = pp.crear_proyecto_estimado(record, pid, {"tipo": "investigacion", "nombre": " Inv  estimada ",
                                                   "observaciones": "nota"})["proyecto_estimado_id"]
    ext = pp.crear_proyecto_estimado(record, pid, {"tipo": "extension", "nombre": "Ext estimada"})[
        "proyecto_estimado_id"]

    # Separados por tipo (pestaña) y de los oficiales; sin participantes: advertencia, no bloqueo.
    li = _estimados(pp, record, pid, "investigacion")
    assert li["editable"] and [p["id"] for p in li["proyectos"]] == [inv]
    p = li["proyectos"][0]
    assert (p["nombre"], p["observaciones"], p["descartado"]) == ("Inv estimada", "nota", False)
    assert p["advertencias"] == ["Proyecto estimado sin docentes asignados"]
    assert [p["id"] for p in _estimados(pp, record, pid, "extension")["proyectos"]] == [ext]
    assert inv not in {x["id"] for x in pp.proyectos_vigentes(record, pid, "investigacion")["proyectos"]}

    pp.actualizar_proyecto_estimado(record, pid, {"proyecto_estimado_id": inv, "nombre": "Inv editada",
                                                  "observaciones": ""})
    assert _proy_est(pp, record, pid, inv)["nombre"] == "Inv editada"

    # Descartar no borra; mientras está descartado no se edita; restaurar recupera el MISMO proyecto.
    pp.descartar_proyecto_estimado(record, pid, inv)
    assert _proy_est(pp, record, pid, inv)["descartado"] is True
    assert _codigo(lambda: pp.actualizar_proyecto_estimado(record, pid, {"proyecto_estimado_id": inv,
                                                                         "nombre": "X"})) == \
        "PROYECTO_ESTIMADO_DESCARTADO"
    assert _codigo(lambda: pp.descartar_proyecto_estimado(record, pid, inv)) == "PROYECTO_ESTIMADO_SIN_CAMBIO"
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_proyectos_estimados WHERE id=%s", (inv,))
        assert cur.fetchone()[0] == 1
    assert pp.restaurar_proyecto_estimado(record, pid, inv)["proyecto_estimado_id"] == inv
    assert _proy_est(pp, record, pid, inv)["descartado"] is False

    # Auditoría (writers NEXT) y ninguna escritura en tablas oficiales.
    for op in ("crear", "actualizar", "descartar", "restaurar"):
        assert _auditoria(db_conn, f"preperiodo.proyecto_estimado.{op}")[-1][0] == "SUCCESS"
    assert audit.is_registered_writer("preperiodo.proyecto_estimado.crear")
    assert "preperiodo.proyecto_estimado.crear" not in audit.WRITER_NAMES
    assert _conteo(db_conn, _OFICIALES) == oficiales

    # Aislamiento: otro Preperíodo no lo ve ni lo puede tocar; otro departamento no existe.
    base = _ultimo_periodo(db_conn)
    anio, semestre = _objetivo_libre(db_conn, base)
    otro = pp.create(record, anio_objetivo=anio, semestre_objetivo=semestre, modo_inicio="vacio",
                     observaciones="aislamiento (revertido)")["preperiodo"]["id"]
    assert _estimados(pp, record, otro, "investigacion")["proyectos"] == []
    assert _codigo(lambda: pp.descartar_proyecto_estimado(record, otro, inv)) == "PROYECTO_ESTIMADO_NOT_FOUND"
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.preperiodos (institucion_id, departamento_id, anio_objetivo, "
                    "semestre_objetivo, observaciones) VALUES (%s,%s,2099,1,'otro depto (revertido)') RETURNING id",
                    (INST, DEPT + 1))
        ajeno = cur.fetchone()[0]
    assert _codigo(lambda: _estimados(pp, record, ajeno, "investigacion")) == "PREPERIODO_NOT_FOUND"
    assert _codigo(lambda: pp.crear_proyecto_estimado(record, ajeno, {"tipo": "investigacion",
                                                                      "nombre": "X"})) == "PREPERIODO_NOT_FOUND"
    # Un proyecto de otro Preperíodo no puede recibir participantes de esta planta (FK compuesta).
    fid = next(d["id"] for d in pp.planta(record, pid)["docentes"] if d["en_planta"])
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with savepoint(db_conn), db_conn.cursor() as cur:
            cur.execute("INSERT INTO public.preperiodo_proyecto_participantes (preperiodo_id, proyecto_estimado_id, "
                        "planta_id, horas_estimadas) VALUES (%s,%s,%s,2)", (otro, inv, fid))
    with pytest.raises(psycopg.errors.CheckViolation):
        with savepoint(db_conn), db_conn.cursor() as cur:
            cur.execute("INSERT INTO public.preperiodo_proyecto_participantes (preperiodo_id, proyecto_estimado_id, "
                        "planta_id, horas_estimadas) VALUES (%s,%s,%s,0)", (pid, inv, fid))
    for invalido in ("NaN", "Infinity"):
        with pytest.raises(psycopg.errors.CheckViolation):
            with savepoint(db_conn), db_conn.cursor() as cur:
                cur.execute("INSERT INTO public.preperiodo_proyecto_participantes (preperiodo_id, "
                            "proyecto_estimado_id, planta_id, horas_estimadas) VALUES (%s,%s,%s,%s::numeric)",
                            (pid, inv, fid, invalido))

    # Preperíodo no editable: lectura sí, escrituras no.
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodos SET estado='cancelado' WHERE id=%s", (pid,))
    assert _estimados(pp, record, pid, "investigacion")["editable"] is False
    for fn in (lambda: pp.crear_proyecto_estimado(record, pid, {"tipo": "investigacion", "nombre": "X"}),
               lambda: pp.actualizar_proyecto_estimado(record, pid, {"proyecto_estimado_id": inv, "nombre": "X"}),
               lambda: pp.descartar_proyecto_estimado(record, pid, inv)):
        assert _codigo(fn) == "PREPERIODO_NOT_EDITABLE"

    # Permisos.
    monkeypatch.setattr(PreperiodoService, "_decision",
                        lambda self, record, action: SimpleNamespace(allowed=False, code="DENY_TEST", reason="test"))
    assert _codigo(lambda: _estimados(pp, record, pid, "investigacion")) == "DENIED"
    assert _codigo(lambda: pp.restaurar_proyecto_estimado(record, pid, inv)) == "DENIED"


def test_participantes_estimados_planta_baja_restitucion_y_quitada(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    planta = pp.planta(record, pid)
    ren = [d for d in planta["docentes"] if d["en_planta"] and d["movimiento"] == "renovacion"]
    if len(ren) < 2:
        pytest.skip("la planta necesita dos renovaciones")
    r, r2 = ren[0], ren[1]
    oficiales = _conteo(db_conn, _OFICIALES)
    prid = pp.crear_proyecto_estimado(record, pid, {"tipo": "investigacion", "nombre": "P"})["proyecto_estimado_id"]
    otro = pp.crear_proyecto_estimado(record, pid, {"tipo": "investigacion", "nombre": "Q"})["proyecto_estimado_id"]

    def asignar(fid, horas, proyecto=prid):
        return pp.asignar_participante_estimado(record, pid, {"proyecto_estimado_id": proyecto, "planta_id": fid,
                                                              "horas_estimadas": horas})

    # Horas obligatorias, > 0 y dentro del rango institucional.
    for h in (None, 0, -2, "abc", "NaN", "inf"):
        assert _codigo(lambda: asignar(r["id"], h)) == "INVALID_HORAS_ESTIMADAS"
    paid = asignar(r["id"], 4)["participante_id"]
    assert _codigo(lambda: asignar(r["id"], 2)) == "PARTICIPANTE_DUPLICADO"
    asignar(r["id"], 3, proyecto=otro)  # otro proyecto: legítimo
    pp.horas_participante_estimado(record, pid, {"participante_id": paid, "horas_estimadas": "7,5"})
    assert _part_est(pp, record, pid, prid, r["id"])["horas_estimadas"] == 7.5
    # Más de 100 hs: la regla institucional real (validar_horas_v187) no tiene tope -> se guarda; la sobrecarga
    # solo se advierte en Carga.
    pp.horas_participante_estimado(record, pid, {"participante_id": paid, "horas_estimadas": 140.256})
    assert _part_est(pp, record, pid, prid, r["id"])["horas_estimadas"] == 140.26
    k = _carga_de(pp, record, pid, r["id"])
    assert k["estado"] == "sobrecarga" and "SOBRECARGA" in {a["codigo"] for a in k["advertencias"]}
    pp.horas_participante_estimado(record, pid, {"participante_id": paid, "horas_estimadas": 7.5})

    # Preliminar (por planta_id) y, si los datos lo permiten, Alta existente y Préstamo.
    libre = _cuiles_libres(db_conn, 1)[0]
    fid_pre = _crear_pre(pp, record, pid, libre)["planta_id"]
    asignar(fid_pre, 2)
    altas = {}
    clave = _clave_local_sin_planta(db_conn, planta)
    if clave:
        altas["existente"] = pp.alta_planta(record, pid, {"cuil": clave, "modalidad": "existente", "cargo": "JTP",
                                                          "dedicacion": "Parcial",
                                                          "tipo_designacion": "Interino"})["planta_id"]
    prestable = _clave_prestable(db_conn, _ultimo_periodo(db_conn), planta)
    if prestable:
        altas["prestamo"] = pp.alta_planta(record, pid, {"cuil": prestable[0], "modalidad": "prestamo",
                                                         "origen_prestamo_id": prestable[1]})["planta_id"]
    for fid in altas.values():
        asignar(fid, 1)
    activos = {x["planta_id"]: x for x in _proy_est(pp, record, pid, prid)["participantes"]}
    assert all(activos[f]["estado"] == "activa" and activos[f]["computa"] for f in [r["id"], fid_pre, *altas.values()])
    assert activos[fid_pre]["tipo_alta"] == "nuevo"
    if "prestamo" in altas:
        assert activos[altas["prestamo"]]["tipo_alta"] == "prestamo"

    # Quitar: conserva la fila; reasignar indica restaurar; restaurar usa la MISMA fila.
    pp.quitar_participante_estimado(record, pid, paid)
    assert _part_est(pp, record, pid, prid, r["id"])["estado"] == "quitada"
    assert _codigo(lambda: asignar(r["id"], 2)) == "PARTICIPANTE_QUITADO"
    assert _codigo(lambda: pp.quitar_participante_estimado(record, pid, paid)) == "PARTICIPANTE_SIN_CAMBIO"
    pp.restaurar_participante_estimado(record, pid, paid)
    x = _part_est(pp, record, pid, prid, r["id"])
    assert (x["participante_id"], x["estado"], x["horas_estimadas"]) == (paid, "activa", 7.5)

    # Baja: la participación queda inactiva (sin borrarse); no se puede asignar a otro proyecto; restitución la
    # reactiva sola.
    pp.quitar_de_planta(record, pid, r["id"])
    x = _part_est(pp, record, pid, prid, r["id"])
    assert (x["participante_id"], x["estado"], x["computa"]) == (paid, "fuera_de_planta", False)
    tercero = pp.crear_proyecto_estimado(record, pid, {"tipo": "investigacion", "nombre": "R"})[
        "proyecto_estimado_id"]
    assert _codigo(lambda: asignar(r["id"], 1, proyecto=tercero)) == "DOCENTE_FUERA_DE_PLANTA"
    pp.reincorporar_a_planta(record, pid, r["id"])
    assert _part_est(pp, record, pid, prid, r["id"])["estado"] == "activa"

    # Quitada manualmente: salir y volver a la planta NO la reactiva; restaurar fuera de planta no se permite.
    p2 = asignar(r2["id"], 2)["participante_id"]
    pp.quitar_participante_estimado(record, pid, p2)
    pp.quitar_de_planta(record, pid, r2["id"])
    assert _codigo(lambda: pp.restaurar_participante_estimado(record, pid, p2)) == "DOCENTE_FUERA_DE_PLANTA"
    pp.reincorporar_a_planta(record, pid, r2["id"])
    assert _part_est(pp, record, pid, prid, r2["id"])["estado"] == "quitada"

    # Alta descartada: inactiva, no computa.
    if "existente" in altas:
        pp.quitar_de_planta(record, pid, altas["existente"])
        x = _part_est(pp, record, pid, prid, altas["existente"])
        assert (x["estado"], x["movimiento"], x["computa"]) == ("fuera_de_planta", "alta_descartada", False)
        assert altas["existente"] not in {d["planta_id"] for d in _estimados(pp, record, pid, "investigacion")[
            "candidatos"]}

    # Preliminar vinculado a un docente institucional: misma relación, horas y estado.
    antes = _part_est(pp, record, pid, prid, fid_pre)
    with db_conn.cursor() as cur:
        cur.execute("SELECT id FROM public.departamentos WHERE institucion_id=%s AND id<>%s ORDER BY id LIMIT 1",
                    (INST, DEPT))
        dep_otro = cur.fetchone()[0]
        cur.execute("INSERT INTO public.docentes (institucion_id, departamento_id, cuil, apellido, nombres, estado, "
                    "tipo_docente) VALUES (%s,%s,%s,'Zzreal','Persona','Activo','Propio')", (INST, dep_otro, libre))
    pp.vincular_preliminar(record, pid, fid_pre)
    despues = _part_est(pp, record, pid, prid, fid_pre)
    assert (despues["participante_id"], despues["horas_estimadas"], despues["estado"]) == \
        (antes["participante_id"], antes["horas_estimadas"], "activa")
    assert despues["tipo_alta"] == "existente" and despues["nombre"] == "Zzreal, Persona"

    # Proyecto descartado: participantes conservados, ninguno computa; no se agregan participantes.
    pp.descartar_proyecto_estimado(record, pid, prid)
    assert not any(x["computa"] for x in _proy_est(pp, record, pid, prid)["participantes"])
    assert _codigo(lambda: asignar(r2["id"], 1)) == "PROYECTO_ESTIMADO_DESCARTADO"
    pp.restaurar_proyecto_estimado(record, pid, prid)

    for op in ("asignar", "horas", "quitar", "restaurar"):
        assert _auditoria(db_conn, f"preperiodo.proyecto_estimado.participante.{op}")[-1][0] == "SUCCESS"
    assert _conteo(db_conn, _OFICIALES) == oficiales


def test_carga_con_proyectos_estimados(pp, record, db_conn, copia):
    pid = copia["preperiodo"]["id"]
    ren = [d for d in pp.planta(record, pid)["docentes"] if d["en_planta"] and d["movimiento"] == "renovacion"]
    r = ren[0]
    k0 = _carga_de(pp, record, pid, r["id"])

    def crear(tipo, nombre):
        return pp.crear_proyecto_estimado(record, pid, {"tipo": tipo, "nombre": nombre})["proyecto_estimado_id"]

    def asignar(proyecto, horas, fid=r["id"]):
        return pp.asignar_participante_estimado(record, pid, {"proyecto_estimado_id": proyecto, "planta_id": fid,
                                                              "horas_estimadas": horas})["participante_id"]

    p1, p2, p3 = crear("investigacion", "I1"), crear("investigacion", "I2"), crear("extension", "E1")
    a1 = asignar(p1, 3)
    asignar(p2, 2)
    asignar(p3, 4)
    conteo = _conteo(db_conn, _ESTIMADOS)

    def estado():
        k = _carga_de(pp, record, pid, r["id"])
        return k, k["investigacion"]["estimada"]["horas"], k["extension"]["estimada"]["horas"]

    k, ie, ee = estado()
    # Varias participaciones legítimas suman; vigente + estimada; sin no lectivas sobre proyectos.
    assert (ie, ee) == (5, 4)
    assert {x["proyecto_estimado_id"] for x in k["investigacion"]["estimada"]["detalle"]} == {p1, p2}
    assert k["investigacion"]["horas"] == round(k["investigacion"]["vigente"]["horas"] + 5, 2)
    assert k["extension"]["horas"] == round(k["extension"]["vigente"]["horas"] + 4, 2)
    assert k["docencia"] == k0["docencia"]
    assert k["carga_computable"] == round(k0["carga_computable"] + 9, 2)
    assert k["carga_computable"] == round(k["docencia"]["total"] + k["investigacion"]["horas"]
                                          + k["extension"]["horas"], 2)
    assert k["saldo"] == round(k["capacidad"]["horas"] - k["carga_computable"], 2)
    assert k["actividades_especiales"]["computa"] is False
    assert pp.carga(record, pid)["componentes"]["estimados"] == "incorporado"

    # Descartado / quitado / fuera de planta no suman; restaurar vuelve a sumar (sin recalcular).
    pp.descartar_proyecto_estimado(record, pid, p2)
    assert estado()[1:] == (3, 4)
    pp.restaurar_proyecto_estimado(record, pid, p2)
    pp.quitar_participante_estimado(record, pid, a1)
    assert estado()[1:] == (2, 4)
    pp.restaurar_participante_estimado(record, pid, a1)
    pp.quitar_de_planta(record, pid, r["id"])
    assert _carga_de(pp, record, pid, r["id"]) is None
    assert pp.carga(record, pid)["resumen"]["investigacion"] == round(
        sum(d["investigacion"]["horas"] for d in pp.carga(record, pid)["docentes"]), 2)
    pp.reincorporar_a_planta(record, pid, r["id"])
    assert estado()[1:] == (5, 4)

    # Sobrecarga: se permite guardar, la carga se actualiza y advierte (no bloquea).
    extra = []
    while _carga_de(pp, record, pid, r["id"])["estado"] != "sobrecarga" and len(extra) < 4:
        extra.append(asignar(crear("extension", f"Grande {len(extra)}"), 100))
    k = _carga_de(pp, record, pid, r["id"])
    assert k["estado"] == "sobrecarga" and k["exceso"] > 0 and "SOBRECARGA" in {a["codigo"] for a in k["advertencias"]}

    # Leer la carga no escribe ni persiste totales; no hay acción de recálculo/sincronización.
    antes = _conteo(db_conn, _ESTIMADOS)
    pp.carga(record, pid)
    pp.proyectos_estimados(record, pid, "extension")
    assert _conteo(db_conn, _ESTIMADOS) == antes
    assert antes["preperiodo_proyecto_participantes"] == conteo["preperiodo_proyecto_participantes"] + len(extra)
    with db_conn.cursor() as cur:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
                    "AND table_name = ANY(%s)", (list(_ESTIMADOS),))
        columnas = {c[0] for c in cur.fetchall()}
    assert not {c for c in columnas if re.search(r"carga|capacidad|saldo|utiliz|exceso|total|computable", c)}
    from preperiodo.routes import router
    rutas = {getattr(x, "path", "") for x in router.routes}
    assert {"/proyectos-estimados", "/proyectos-estimados/crear", "/proyectos-estimados/participante/asignar"} <= {
        p.split("/preperiodo", 1)[-1] for p in rutas}
    assert not [p for p in rutas if re.search(r"recalcul|sincroniz|actualizar-carga", p)]


# ----------------------------------------------------------------------------------------------- Bloque 8
from preperiodo import institucional as INSTITUCIONAL  # noqa: E402
from preperiodo.service import Scope  # noqa: E402

DEPT_B = 9  # departamento con docentes compartidos con DEPT y comisiones reales


def _pp_fila(id_, dep, estado="borrador", activo=True):
    return {"id": id_, "departamento_id": dep, "departamento": f"D{dep}", "anio_objetivo": 2030,
            "semestre_objetivo": 1, "estado": estado, "activo": activo, "planta_generada_en": None}


def test_preperiodos_relevantes_puro():
    filas = [_pp_fila(1, 1), _pp_fila(2, 2), _pp_fila(3, 3, "cancelado"), _pp_fila(4, 4, activo=False),
             _pp_fila(5, 5, "aprobado"), _pp_fila(6, 6, "listo_aprobacion"), _pp_fila(7, 7), _pp_fila(8, 7)]
    r = INSTITUCIONAL.preperiodos_relevantes(filas, excluir_id=1, excluir_departamento=1)
    # Se excluye el propio, los cancelados y los inactivos; se agrupa por departamento sin elegir.
    assert set(r) == {2, 5, 6, 7}
    assert not r[2]["ambigua"] and [x["id"] for x in r[2]["preperiodos"]] == [2]
    assert r[7]["ambigua"] and [x["id"] for x in r[7]["preperiodos"]] == [7, 8]
    # Otro Preperíodo del MISMO departamento nunca es "otro departamento".
    assert INSTITUCIONAL.preperiodos_relevantes([_pp_fila(9, 1)], excluir_id=1, excluir_departamento=1) == {}


def _franja(dep, dia, hi, hf, local=False, comision="C"):
    return {"dia": dia, "hora_inicio": hi, "hora_fin": hf, "comision": comision, "materias": "M",
            "departamento_id": dep, "departamento": f"D{dep}", "local": local, "preperiodo_id": dep * 10}


def test_conflictos_interdepartamentales_regla_oficial_puro():
    f = [_franja(1, "Lunes", "08:00", "10:00", True, "L1"), _franja(1, "Lunes", "09:00", "11:00", True, "L2"),
         _franja(9, "Lunes", "09:30", "10:30", comision="O1"), _franja(9, "Lunes", "10:00", "12:00", comision="O2"),
         _franja(9, "Martes", "08:00", "10:00"), _franja(2, "Miércoles", "23:00", "01:00"),
         _franja(1, "Miércoles", "23:30", "23:45", True, "L3")]
    c = INSTITUCIONAL.conflictos_interdepartamentales(f)
    pares = {(x["a"]["comision"], x["b"]["comision"]) for x in c}
    # Mismo departamento: no es interdepartamental. Contiguas (10:00 = 10:00): no se superponen.
    assert ("L1", "L2") not in pares and ("L1", "O2") not in pares
    assert {("L1", "O1"), ("L2", "O1"), ("L2", "O2"), ("L3", "C")} == pares
    assert all(x["involucra_local"] and x["a"]["local"] for x in c)
    assert all(x["dia"] == CR.normalizar_dia_v95(x["dia"]) for x in c)
    # Entre dos departamentos ajenos se informa pero no involucra al local.
    otros = INSTITUCIONAL.conflictos_interdepartamentales(
        [_franja(2, "Jueves", "08:00", "10:00"), _franja(9, "Jueves", "09:00", "11:00")])
    assert len(otros) == 1 and not otros[0]["involucra_local"]


def _comp(vig=(), est=()):
    return {"horas": round(sum(h for _, h in vig) + sum(h for _, h in est), 2),
            "vigente": {"detalle": [{"tipo": "investigacion", "participacion_id": i, "horas": h} for i, h in vig]},
            "estimada": {"detalle": [{"tipo": "investigacion", "participante_id": i, "horas": h} for i, h in est]}}


def _local(franjas=(), sin_horario=0.0, no_lectivas=0.0, cap=20.0, inv=None, ext=None):
    frente = round(horas_unicas(list(franjas)) + sin_horario, 2)
    return {"docencia": {"comisiones": [{"comision": "L", "materias": "M", "franjas": list(franjas)}],
                         "horas_sin_horario": sin_horario, "no_lectivas": no_lectivas, "frente_comision": frente,
                         "total": round(frente + no_lectivas, 2)},
            "capacidad": {"horas": cap}, "carga_computable": round(frente + no_lectivas, 2),
            "investigacion": inv or _comp(), "extension": ext or _comp()}


def _aporte(dep, fuente="preperiodo", designaciones=(), franjas=(), sin_horario=0.0, no_lectivas=0.0, inv=None,
            ext=None, incompleta=False, docencia=True):
    frente = round(horas_unicas(list(franjas)) + sin_horario, 2)
    return {"departamento_id": dep, "departamento": f"D{dep}", "fuente": fuente,
            "preperiodo": {"id": dep * 10, "anio": 2030, "semestre": 1, "estado": "borrador"}
            if fuente == "preperiodo" else None,
            "presencia": "en_planta", "incompleta": incompleta, "motivos": ["incompleto"] if incompleta else [],
            "designaciones": list(designaciones),
            "docencia": {"comisiones": [{"comision": "O", "materias": "M", "franjas": list(franjas)}],
                         "horas_sin_horario": sin_horario, "no_lectivas": no_lectivas, "frente_comision": frente,
                         "total": round(frente + no_lectivas, 2)} if docencia else None,
            "investigacion": inv, "extension": ext}


def test_consolidar_docente_capacidad_carga_y_horas_unicas_puro():
    dl = {"id": 1, "nombre": "D1"}
    local = _local([_f("Lunes", "08:00", "12:00")], sin_horario=2, no_lectivas=1, inv=_comp([(100, 5)], [(1, 3)]))
    # El mismo id en dos fuentes (planta local vs designación oficial de otro departamento) no se confunde.
    propias = [_desig(7, horas=20)]
    otra = _aporte(9, designaciones=[_desig(7, cargo="Adjunto", horas=10, departamento="D9", departamento_id=9),
                                     _desig(8, cargo="Adjunto", horas=10, departamento="D9", departamento_id=9)],
                   franjas=[_f("Lunes", "10:00", "14:00")], sin_horario=1.5, no_lectivas=2,
                   inv=_comp([(100, 5), (200, 4)], [(1, 6)]))
    r = INSTITUCIONAL.consolidar_docente(local, propias, dl, 10, [otra])
    # Capacidad: local + otro departamento; v265 sanea DENTRO del departamento (id 8 duplica a id 7 en D9),
    # nunca entre departamentos distintos aunque cargo/horas coincidieran.
    assert r["capacidad"]["horas"] == 30.0
    assert [(x["id"], x["departamento"], x["aporta"]) for x in r["capacidad"]["designaciones"]] == [
        (7, "D1", True), (7, "D9", True), (8, "D9", False)]
    # Frente: horas únicas entre departamentos (08-14 = 6) + fallback de cada uno aparte (2 + 1.5).
    assert r["docencia"]["frente_comision"] == 9.5
    assert r["docencia"]["suma_por_departamento"] == 11.5 and r["docencia"]["horas_superpuestas"] == 2.0
    assert r["docencia"]["no_lectivas"] == 3.0 and r["docencia"]["total"] == 12.5
    # Investigación: la participación oficial 100 aparece en ambas fuentes y cuenta una vez; la estimada 1 de
    # cada Preperíodo es distinta (otro Preperíodo) y suma.
    assert r["investigacion"] == {"horas": 18.0, "vigente": 9.0, "estimada": 9.0}
    assert r["carga"] == 30.5 and r["estado"] == "sobrecarga" and r["exceso"] == 0.5
    assert {"CARGA_EN_OTROS_DEPARTAMENTOS", "SOBRECARGA_INSTITUCIONAL",
            "CONFLICTO_HORARIO_INTERDEPARTAMENTAL"} <= set(r["indicadores"])
    assert r["carga_local"] == local["carga_computable"] and r["capacidad_local"] == 20.0
    assert r["carga_otros_proyectada"] == otra["docencia"]["total"] + 15 and r["carga_otros_referencia"] == 0

    # Sin otros departamentos: institucional = local.
    solo = INSTITUCIONAL.consolidar_docente(local, propias, dl, 10, [])
    assert solo["carga"] == local["carga_computable"] + 8 and solo["capacidad"]["horas"] == 20
    assert "SIN_OTROS_DEPARTAMENTOS" in solo["indicadores"] and not solo["conflictos"]

    # Referencia oficial: sin docencia proyectada (no es 0 definitivo: incompleta) y separada de lo proyectado.
    ref = _aporte(3, fuente="referencia_oficial", designaciones=[
        _desig(50, horas=10, departamento="D3", fuente="referencia_oficial", origen="oficial")],
        inv=_comp([(300, 4)]), incompleta=True, docencia=False)
    r2 = INSTITUCIONAL.consolidar_docente(local, propias, dl, 10, [ref])
    assert r2["capacidad"]["horas"] == 30 and r2["carga_otros_referencia"] == 4 and r2["carga_otros_proyectada"] == 0
    assert r2["incompleta"] and "PROYECCION_INSTITUCIONAL_INCOMPLETA" in r2["indicadores"]
    # La referencia oficial se muestra pero NO suma a la carga institucional proyectada.
    assert r2["carga"] == r2["carga_proyectada"] == solo["carga"]
    assert r2["investigacion"] == solo["investigacion"]
    assert {k: r2["referencia_oficial"][k] for k in ("investigacion", "extension", "horas")} == {
        "investigacion": 4.0, "extension": 0.0, "horas": 4.0}
    assert {"REFERENCIA_OFICIAL_NO_INCLUIDA", "CAPACIDAD_CON_REFERENCIA_OFICIAL"} <= set(r2["indicadores"])
    assert not r2["capacidad_plenamente_proyectada"] and solo["capacidad_plenamente_proyectada"]
    assert [a["incluido_en_proyectada"] for a in r2["otros_departamentos"]] == [False]
    assert any("no incluidas en la carga institucional proyectada" in a for a in r2["advertencias"])
    # La misma persona con Preperíodo en ese departamento: suma al proyectado.
    con_pp = INSTITUCIONAL.consolidar_docente(local, propias, dl, 10, [dict(ref, fuente="preperiodo", designaciones=[
        _desig(50, horas=10, departamento="D3")], incompleta=False)])
    assert con_pp["carga"] == solo["carga"] + 4 and con_pp["referencia_oficial"]["horas"] == 0
    assert con_pp["otros_departamentos"][0]["incluido_en_proyectada"] and con_pp["capacidad_plenamente_proyectada"]
    assert "REFERENCIA_OFICIAL_NO_INCLUIDA" not in con_pp["indicadores"]
    assert r2["estado"] == "con_disponibilidad" and "CAPACIDAD_INSTITUCIONAL_DISPONIBLE" in r2["indicadores"]
    amb = INSTITUCIONAL.consolidar_docente(local, propias, dl, 10, [dict(ref, fuente="ambigua")])
    assert "FUENTE_AMBIGUA" in amb["indicadores"]


def _como_departamento(monkeypatch, dep):
    def scope(self, record):
        return Scope(institution_id=INST, department_id=dep, institution={"id": INST},
                     department={"id": dep, "nombre": ""})
    monkeypatch.setattr(PreperiodoService, "scope", scope)


def _filas_carga(pp, record, pid):
    return {d["planta_id"]: d for d in pp.carga(record, pid)["docentes"]}


@pytest.fixture
def dos_departamentos(pp, record, db_conn, copia, monkeypatch):
    """Preperíodo de DEPT (``copia``) + Preperíodo REAL de DEPT_B para el MISMO objetivo, creado con el mismo
    servicio (planta y docencia generadas por las reglas del módulo), todo dentro de la transacción revertida."""
    pid = copia["preperiodo"]["id"]
    with db_conn.cursor() as cur:
        cur.execute("SELECT anio_objetivo, semestre_objetivo FROM public.preperiodos WHERE id=%s", (pid,))
        anio, semestre = cur.fetchone()
    with monkeypatch.context() as m:
        _como_departamento(m, DEPT_B)
        try:
            otro = pp.create(record, anio_objetivo=anio, semestre_objetivo=semestre,
                             modo_inicio="mismo_cuatrimestre_anterior", observaciones="otro depto (revertido)")
        except PreperiodoError as exc:
            pytest.skip(f"no se pudo crear el Preperíodo de otro departamento: {exc.code}")
        pid_b = otro["preperiodo"]["id"]
        planta_b = {d["cuil_clave"]: d for d in pp.planta(record, pid_b)["docentes"] if d["en_planta"]}
    planta_a = {d["cuil_clave"]: d for d in pp.planta(record, pid)["docentes"] if d["en_planta"]}
    comunes = sorted(set(planta_a) & set(planta_b))
    if not comunes:
        pytest.skip("no hay docentes en la planta de ambos departamentos")
    return SimpleNamespace(pid=pid, pid_b=pid_b, anio=anio, semestre=semestre, comunes=comunes,
                           planta_a=planta_a, planta_b=planta_b)


def test_consolidacion_con_preperiodo_de_otro_departamento(pp, record, db_conn, dos_departamentos, monkeypatch):
    x = dos_departamentos
    with monkeypatch.context() as m:
        _como_departamento(m, DEPT_B)
        filas_b = _filas_carga(pp, record, x.pid_b)  # vista LOCAL de B (oráculo: su propio motor)
    filas = _filas_carga(pp, record, x.pid)
    r = pp.carga(record, x.pid)
    assert r["componentes"]["institucional"] == "incorporado"
    assert [o["departamento_id"] for o in r["otros_preperiodos"]] == [DEPT_B]
    assert r["otros_preperiodos"][0]["preperiodos"][0]["id"] == x.pid_b

    for clave in x.comunes:
        a, b = filas[x.planta_a[clave]["id"]], filas_b[x.planta_b[clave]["id"]]
        i = a["institucional"]
        ap = next(o for o in i["otros_departamentos"] if o["departamento_id"] == DEPT_B)
        assert ap["fuente"] == "preperiodo" and ap["preperiodo"]["id"] == x.pid_b
        # Carga de B = su motor local (Docencia frente + no lectivas, I/E vigente + estimada).
        assert ap["docencia"]["total"] == b["docencia"]["total"]
        assert ap["docencia"]["no_lectivas"] == b["docencia"]["no_lectivas"]
        assert ap["investigacion"]["horas"] == b["investigacion"]["horas"]
        assert set(ap) <= {"departamento_id", "departamento", "fuente", "preperiodo", "presencia", "incompleta",
                           "motivos", "designaciones", "docencia", "investigacion", "extension", "movimiento",
                           "tipo_alta", "total", "incluido_en_proyectada"}
        assert {k for c in ap["docencia"]["comisiones"] for k in c} <= {"comision", "materias", "horas", "fuente",
                                                                          "franjas"}
        # Capacidad institucional = designaciones propias de A + propias de B (sin las de origen de un préstamo),
        # saneadas con la regla certificada; la oficial de B NO se suma encima de la proyectada.
        propias = [dict(d, departamento=n) for f, n in ((a, "A"), (b, "B"))
                   for d in f["capacidad"]["designaciones"] if d["fuente"] != "departamento_origen"]
        assert i["capacidad"]["horas"] == capacidad_proyectada(propias)["horas"]
        assert not [d for d in i["capacidad"]["designaciones"] if d["fuente"] == "referencia_oficial"
                    and d["departamento_id"] == DEPT_B]
        # Frente institucional: horas únicas de las franjas de ambos + horas sin horario de cada uno.
        franjas = [fr for f in (a, b) for c in f["docencia"]["comisiones"] for fr in c["franjas"]]
        sin_h = a["docencia"]["horas_sin_horario"] + b["docencia"]["horas_sin_horario"]
        assert i["docencia"]["frente_comision"] == round(horas_unicas(franjas) + sin_h, 2)
        assert i["carga"] == round(i["docencia"]["total"] + i["investigacion"]["horas"] + i["extension"]["horas"], 2)
        # La vista local no cambia por la capa institucional.
        assert (a["carga_computable"], a["capacidad"]["horas"]) == (i["carga_local"], i["capacidad_local"])


def test_consolidacion_reactiva_solo_lectura_y_sin_recursion(pp, record, db_conn, dos_departamentos, monkeypatch):
    x = dos_departamentos
    clave = x.comunes[0]
    fid, fid_b = x.planta_a[clave]["id"], x.planta_b[clave]["id"]
    antes = _filas_carga(pp, record, x.pid)[fid]

    # Sin recursión: una consolidación por lectura; el motor local se usa para A y para B, nunca la capa
    # institucional desde otro Preperíodo.
    llamadas = {"local": [], "inst": 0}
    local_orig, inst_orig = PreperiodoService._carga_local, PreperiodoService._consolidacion_institucional

    def local_spy(self, conn, scope, repo, pid):
        llamadas["local"].append((scope.department_id, pid))
        return local_orig(self, conn, scope, repo, pid)

    def inst_spy(self, *a, **k):
        llamadas["inst"] += 1
        assert llamadas["inst"] == 1, "la capa institucional no debe reingresar"
        return inst_orig(self, *a, **k)
    with monkeypatch.context() as m:
        m.setattr(PreperiodoService, "_carga_local", local_spy)
        m.setattr(PreperiodoService, "_consolidacion_institucional", inst_spy)
        pp.carga(record, x.pid)
    assert llamadas == {"local": [(DEPT, x.pid), (DEPT_B, x.pid_b)], "inst": 1}

    # Solo lectura: ni esta lectura ni la de B escriben (tablas preperiodo* y oficiales) ni auditan.
    def conteos():
        with db_conn.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' "
                        "AND (table_name LIKE 'preperiodo%%' OR table_name IN ('designaciones','comisiones',"
                        "'investigacion_docente','extension_docente')) ORDER BY 1")
            out = {}
            for (t,) in cur.fetchall():
                cur.execute(f"SELECT count(*), md5(string_agg(t::text, '|' ORDER BY t::text)) FROM public.{t} t")
                out[t] = cur.fetchone()
            return out
    c0, ev = conteos(), len(pp.audit_store.events)
    pp.carga(record, x.pid)
    assert conteos() == c0 and len(pp.audit_store.events) == ev

    # Automatismo: un proyecto estimado de B con este docente cambia la carga institucional de A al leer,
    # sin botones ni recálculo, y la carga LOCAL de A no cambia.
    with monkeypatch.context() as m:
        _como_departamento(m, DEPT_B)
        prid = pp.crear_proyecto_estimado(record, x.pid_b, {"tipo": "investigacion", "nombre": "Est B (revertido)"})
        prid = prid.get("proyecto_estimado_id") or prid.get("id")
        pp.asignar_participante_estimado(record, x.pid_b, {"proyecto_estimado_id": prid, "planta_id": fid_b,
                                                           "horas_estimadas": 7.25})
    despues = _filas_carga(pp, record, x.pid)[fid]
    assert despues["carga_computable"] == antes["carga_computable"]
    assert despues["institucional"]["investigacion"]["estimada"] == round(
        antes["institucional"]["investigacion"]["estimada"] + 7.25, 2)
    assert despues["institucional"]["carga"] == round(antes["institucional"]["carga"] + 7.25, 2)

    # B cancelado o con otro objetivo: deja de ser relevante (referencia oficial si corresponde, nunca su
    # proyección).
    for sql in ("UPDATE public.preperiodos SET estado='cancelado' WHERE id=%s",
                "UPDATE public.preperiodos SET estado='borrador', anio_objetivo=anio_objetivo+40 WHERE id=%s"):
        with db_conn.cursor() as cur:
            cur.execute(sql, (x.pid_b,))
        r = pp.carga(record, x.pid)
        assert r["otros_preperiodos"] == []
        k = next(d for d in r["docentes"] if d["planta_id"] == fid)["institucional"]
        assert all(o["fuente"] == "referencia_oficial" and o["docencia"] is None
                   and not o["incluido_en_proyectada"] for o in k["otros_departamentos"])
        assert k["carga_local"] == antes["carga_computable"]
        # Sin otros Preperíodos relevantes la carga institucional proyectada es la local (la referencia, aparte).
        assert k["carga"] == despues["carga_computable"]


def test_consolidacion_sin_preperiodo_usa_referencia_oficial(pp, record, db_conn, copia):
    """Departamento sin Preperíodo relevante: capacidad con las designaciones oficiales vigentes del período
    equivalente (sin docencia proyectada: 'Sin proyección disponible'), proyectos vigentes por la renovación
    certificada, separada de lo proyectado y marcada incompleta."""
    pid = copia["preperiodo"]["id"]
    r = pp.carga(record, pid)
    claves = {d["id"]: d["cuil_clave"] for d in pp.planta(record, pid)["docentes"]}
    refs = [(d, o) for d in r["docentes"] for o in d["institucional"]["otros_departamentos"]]
    if not refs:
        pytest.skip("ningún docente de la planta tiene presencia oficial en otros departamentos")
    for d, o in refs:
        i = d["institucional"]
        assert o["fuente"] == "referencia_oficial" and o["docencia"] is None and o["incompleta"]
        assert any(INSTITUCIONAL.SIN_PROYECCION in m for m in o["motivos"])
        assert all(x["fuente"] == "referencia_oficial" for x in o["designaciones"])
        assert "PROYECCION_INSTITUCIONAL_INCOMPLETA" in i["indicadores"]
        assert i["carga_otros_proyectada"] == 0
        # Identidad por CUIL: cada designación oficial del aporte es de ESA persona y de ese departamento.
        with db_conn.cursor() as cur:
            for x in o["designaciones"]:
                cur.execute("SELECT regexp_replace(cuil,'[^0-9]','','g'), departamento_id FROM public.designaciones "
                            "WHERE id=%s", (x["id"],))
                assert cur.fetchone() == (claves[d["planta_id"]], o["departamento_id"])


def test_consolidacion_permisos_y_sin_persistencia(pp, record, db_conn, copia, monkeypatch):
    pid = copia["preperiodo"]["id"]
    # No hay ruta ni método para leer la carga de otro departamento por id: su Preperíodo no existe para esta
    # sesión, y la lectura institucional solo se dispara desde un Preperíodo propio.
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.preperiodos (institucion_id, departamento_id, anio_objetivo, "
                    "semestre_objetivo, observaciones) VALUES (%s,%s,2098,1,'ajeno (revertido)') RETURNING id",
                    (INST, DEPT_B))
        ajeno = cur.fetchone()[0]
    assert _codigo(lambda: pp.carga(record, ajeno)) == "PREPERIODO_NOT_FOUND"
    from preperiodo.routes import router
    rutas = {getattr(x, "path", "") for x in router.routes}
    assert not [p for p in rutas if re.search(r"institucional|consolid|sincroniz|recalcul|conflicto", p)]
    # Sin persistencia: ninguna tabla/columna nueva de carga institucional, saldo, conflictos ni copias.
    with db_conn.cursor() as cur:
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' "
                    "AND table_name ~ '(institucional|consolid|conflicto)'")
        assert cur.fetchall() == []
        cur.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema='public' "
                    "AND table_name LIKE 'preperiodo%%' AND column_name ~ '(institucional|otros_dep|conflicto)'")
        assert cur.fetchone()[0] == 0
    # Sin permiso de lectura: DENIED también para la capa institucional.
    monkeypatch.setattr(PreperiodoService, "_decision", lambda self, record, action: SimpleNamespace(allowed=False))
    assert _codigo(lambda: pp.carga(record, pid)) == "DENIED"


def test_capa_institucional_separada_del_motor_local():
    """Arquitectura: el módulo institucional no lee la base ni importa el servicio; el motor local no conoce la
    capa institucional (sin ciclo)."""
    fuente_inst = (PREPERIODO_DIR / "institucional.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import)\s+(\.service|\.repository|db\b|psycopg)", fuente_inst, re.M)
    fuente_carga = (PREPERIODO_DIR / "carga.py").read_text(encoding="utf-8")
    assert "institucional" not in re.findall(r"^\s*(?:from|import)\s+(\S+)", fuente_carga, re.M)
    servicio = (PREPERIODO_DIR / "service.py").read_text(encoding="utf-8")
    cuerpo = servicio.split("def _carga_local", 1)[1].split("\n    def ", 1)[0]
    assert "_consolidacion_institucional" not in cuerpo


def test_referencia_oficial_fuera_del_total_y_transicion_a_preperiodo(pp, record, db_conn, dos_departamentos):
    """Investigación oficial vigente del docente en DEPT_B: sin Preperíodo relevante en B es REFERENCIA OFICIAL
    (visible, no suma a la carga institucional proyectada); con el Preperíodo de B relevante, la misma
    participación entra por la PROYECCIÓN de B (su motor local) y suma, sin aparecer dos veces."""
    x = dos_departamentos
    clave = x.comunes[0]
    fid = x.planta_a[clave]["id"]
    with db_conn.cursor() as cur:
        cur.execute("SELECT id FROM public.periodos WHERE institucion_id=%s AND departamento_id=%s AND "
                    "(anio < %s OR (anio = %s AND semestre < %s)) ORDER BY anio DESC, semestre DESC, id DESC LIMIT 1",
                    (INST, DEPT_B, x.anio, x.anio, x.semestre))
        origen_b = cur.fetchone()
    if origen_b is None:
        pytest.skip("DEPT_B no tiene período de origen")
    inicio, fin = fechas_periodo_objetivo(x.anio, x.semestre)
    prid = _proyecto(db_conn, "investigacion", inicio - timedelta(days=400), fin + timedelta(days=400), dep=DEPT_B)
    part = _participa(db_conn, "investigacion", prid, origen_b[0], x.planta_b[clave]["cuil"], 6.5, dep=DEPT_B)

    def leer():
        k = _filas_carga(pp, record, x.pid)[fid]
        i = k["institucional"]
        ap = next(o for o in i["otros_departamentos"] if o["departamento_id"] == DEPT_B)
        ids = [p["participacion_id"] for p in ap["investigacion"]["vigente"]["detalle"]] if ap["investigacion"] else []
        return k, i, ap, ids

    # 1) B sin Preperíodo relevante (cancelado): referencia oficial, fuera del total proyectado.
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodos SET estado='cancelado' WHERE id=%s", (x.pid_b,))
    k, i, ap, ids = leer()
    assert ap["fuente"] == "referencia_oficial" and not ap["incluido_en_proyectada"] and part in ids
    assert ap["docencia"] is None and i["referencia_oficial"]["investigacion"] >= 6.5
    assert i["carga"] == i["carga_proyectada"] == k["carga_computable"]  # solo la carga local
    assert {"REFERENCIA_OFICIAL_NO_INCLUIDA", "PROYECCION_INSTITUCIONAL_INCOMPLETA"} <= set(i["indicadores"])
    assert i["investigacion"]["vigente"] == k["investigacion"]["vigente"]["horas"]

    # 2) B vuelve a ser relevante: la fuente pasa a su proyección automáticamente y suma.
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodos SET estado='borrador' WHERE id=%s", (x.pid_b,))
    k2, i2, ap2, ids2 = leer()
    assert ap2["fuente"] == "preperiodo" and ap2["incluido_en_proyectada"] and part in ids2
    assert i2["referencia_oficial"]["horas"] == 0
    assert i2["investigacion"]["vigente"] == round(k2["investigacion"]["vigente"]["horas"] + sum(
        p["horas"] for p in ap2["investigacion"]["vigente"]["detalle"]), 2)
    assert i2["carga"] == round(i2["docencia"]["total"] + i2["investigacion"]["horas"] + i2["extension"]["horas"], 2)
    assert i2["carga"] > k2["carga_computable"]


# ----------------------------------------------------------------------------------------------- Bloque 9
_NEXT_B9 = ("no_aprobar", "reabrir", "vincular_oficial", "formalizar", "formalizar_iniciar", "formalizar_cancelar")


def _formal(prid, tipo="investigacion", **extra):
    return dict({"proyecto_estimado_id": prid, "tipo": tipo, "nombre": "Proyecto formalizado (revertido)",
                 "codigo": f"F-PP9-{next(_CODIGOS)}", "instituto": "", "anio_llamado": 2026,
                 "fecha_inicio": "2026-03-01", "fecha_fin": "2028-12-31", "estado": "Activo",
                 "observaciones": ""}, **extra)


def _carga_inv_estimada(pp, record, pid, fid):
    return _carga_de(pp, record, pid, fid)["investigacion"]["estimada"]["horas"]


@pytest.fixture
def estimado_con_participante(pp, record, copia):
    pid = copia["preperiodo"]["id"]
    fid = next(d["id"] for d in pp.planta(record, pid)["docentes"] if d["en_planta"])
    prid = pp.crear_proyecto_estimado(record, pid, {"tipo": "investigacion", "nombre": "Inv B9"})[
        "proyecto_estimado_id"]
    pp.asignar_participante_estimado(record, pid, {"proyecto_estimado_id": prid, "planta_id": fid,
                                                   "horas_estimadas": 6.5})
    return SimpleNamespace(pid=pid, fid=fid, prid=prid)


def test_resolucion_estado_puro():
    base = {"id": 1, "tipo": "investigacion", "resolucion": "pendiente", "descartado": False}
    r = PE.estado_resolucion(base, None, [], None)
    assert (r["estado"], r["vinculo_integro"], r["participantes_estado"], r["inconsistencias"]) == (
        "pendiente", None, None, [])
    ap = dict(base, resolucion="aprobado", resolucion_modo="vinculado", vinculo_proyecto_id=9,
              proyecto_investigacion_id=9)
    r = PE.estado_resolucion(ap, {"id": 9}, [], None)
    assert r["vinculo_integro"] and r["participantes_estado"] == PE.PARTICIPANTES_SIN_PERIODO
    assert PE.estado_resolucion(ap, {"id": 9}, [], {"id": 3})["participantes_estado"] == PE.PARTICIPANTES_PERIODO_EXISTE
    roto = PE.estado_resolucion(dict(ap, proyecto_investigacion_id=None), None, [], None)
    assert roto["vinculo_integro"] is False and "Vínculo roto" in roto["inconsistencias"][0]
    activo = {"quitada": False, "en_planta": True}
    assert PE.computa(activo, False, "pendiente") and PE.computa(activo, False, "aprobado")
    assert not PE.computa(activo, False, "no_aprobado") and not PE.computa(activo, True, "pendiente")


def test_resolucion_no_aprobado_reapertura_y_carga(pp, record, db_conn, estimado_con_participante):
    x = estimado_con_participante
    oficiales = _conteo(db_conn, _OFICIALES)
    p = _proy_est(pp, record, x.pid, x.prid)
    assert p["resolucion"]["estado"] == "pendiente" and p["resolucion"]["proyecto_oficial"] is None
    base = _carga_inv_estimada(pp, record, x.pid, x.fid)
    assert base >= 6.5  # pendiente + activo computa

    pp.no_aprobar_proyecto_estimado(record, x.pid, x.prid)
    p = _proy_est(pp, record, x.pid, x.prid)
    assert p["resolucion"]["estado"] == "no_aprobado" and p["resolucion"]["resuelto_en"]
    # Se conserva todo (participante, horas) pero deja de computar, sin recalcular nada.
    part = p["participantes"][0]
    assert (part["planta_id"], part["horas_estimadas"], part["computa"]) == (x.fid, 6.5, False)
    assert _carga_inv_estimada(pp, record, x.pid, x.fid) == round(base - 6.5, 2)
    assert _codigo(lambda: pp.no_aprobar_proyecto_estimado(record, x.pid, x.prid)) == "RESOLUCION_NO_PENDIENTE"
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, {"proyecto_estimado_id": x.prid,
                                                                        "proyecto_oficial_id": 1})) == \
        "RESOLUCION_NO_PENDIENTE"

    # Reapertura explícita: vuelve a pendiente y a computar.
    pp.reabrir_resolucion_estimado(record, x.pid, x.prid)
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["estado"] == "pendiente"
    assert _carga_inv_estimada(pp, record, x.pid, x.fid) == base
    assert _codigo(lambda: pp.reabrir_resolucion_estimado(record, x.pid, x.prid)) == "RESOLUCION_SIN_CAMBIO"

    # Descartado (planificación) != no aprobado; un descartado puede resolverse como no aprobado, pero no aprobarse.
    pp.descartar_proyecto_estimado(record, x.pid, x.prid)
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["estado"] == "pendiente"
    assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == \
        "PROYECTO_ESTIMADO_DESCARTADO"
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, {"proyecto_estimado_id": x.prid,
                                                                        "proyecto_oficial_id": 1})) == \
        "PROYECTO_ESTIMADO_DESCARTADO"
    pp.no_aprobar_proyecto_estimado(record, x.pid, x.prid)
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["estado"] == "no_aprobado"
    for op in ("no_aprobar", "reabrir"):
        assert _auditoria(db_conn, f"preperiodo.proyecto_estimado.{op}")[-1] == ("SUCCESS", str(x.prid))
    assert _conteo(db_conn, _OFICIALES) == oficiales
    # Sin totales persistidos: la resolución no agrega columnas de carga.
    with db_conn.cursor() as cur:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name="
                    "'preperiodo_proyectos_estimados' AND column_name ~ '(horas|carga|total)'")
        assert cur.fetchall() == []


def test_vincular_proyecto_oficial_existente(pp, record, db_conn, estimado_con_participante):
    x = estimado_con_participante
    inicio, fin = date(2026, 1, 1), date(2029, 12, 31)
    inv = _proyecto(db_conn, "investigacion", inicio, fin, codigo="BUSCAR9")
    ext = pp.crear_proyecto_estimado(record, x.pid, {"tipo": "extension", "nombre": "Ext B9"})[
        "proyecto_estimado_id"]
    with db_conn.cursor() as cur:
        cur.execute("SELECT COALESCE(max(id),0)+1000 FROM public.proyectos_investigacion")
        inexistente = cur.fetchone()[0]
        # Proyecto de OTRA institución con el mismo código buscado.
        cur.execute("INSERT INTO public.proyectos_investigacion (institucion_id, departamento_id, nombre_proyecto, "
                    "codigo_proyecto, estado, fecha_inicio, fecha_fin) VALUES (2, NULL, 'Ajeno BUSCAR9 (revertido)', "
                    "'BUSCAR9-AJENO', 'Activo', %s, %s) RETURNING id", (inicio, fin))
        ajeno = cur.fetchone()[0]
    oficiales = _conteo(db_conn, _OFICIALES)

    # Búsqueda explícita: mismo tipo e institución, nunca otra institución; texto mínimo.
    assert _codigo(lambda: pp.buscar_proyectos_oficiales(record, x.pid, "investigacion", "B")) == "BUSQUEDA_CORTA"
    res = pp.buscar_proyectos_oficiales(record, x.pid, "investigacion", "BUSCAR9")["resultados"]
    assert inv in {r["id"] for r in res} and ajeno not in {r["id"] for r in res}
    assert all(set(r) >= {"codigo", "nombre", "fecha_inicio", "fecha_fin", "estado", "departamento_creador"}
               for r in res)
    assert inv not in {r["id"] for r in pp.buscar_proyectos_oficiales(record, x.pid, "extension", "BUSCAR9")[
        "resultados"]}

    vinc = {"proyecto_estimado_id": x.prid}
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, dict(vinc, proyecto_oficial_id=ajeno))) == \
        "PROYECTO_OFICIAL_NOT_FOUND"
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, dict(
        vinc, proyecto_oficial_id=inexistente))) == "PROYECTO_OFICIAL_NOT_FOUND"
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, dict(vinc, proyecto_oficial_id="x"))) == \
        "INVALID_PROYECTO_OFICIAL"
    # Un proyecto de Investigación no vincula un estimado de Extensión (se busca en la tabla del tipo).
    with db_conn.cursor() as cur:
        cur.execute("SELECT COALESCE(max(id),0)+1000 FROM public.proyectos_extension")
        sin_ext = cur.fetchone()[0]
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, {
        "proyecto_estimado_id": ext, "proyecto_oficial_id": max(inv, sin_ext) + 5000})) == \
        "PROYECTO_OFICIAL_NOT_FOUND"

    r = pp.vincular_proyecto_oficial(record, x.pid, dict(vinc, proyecto_oficial_id=inv))
    assert (r["modo"], r["proyecto_oficial_id"]) == ("vinculado", inv)
    p = _proy_est(pp, record, x.pid, x.prid)
    assert p["resolucion"]["proyecto_oficial"]["id"] == inv and p["resolucion"]["vinculo_integro"]
    assert p["resolucion"]["participantes_estado"] == PE.PARTICIPANTES_SIN_PERIODO
    # Idempotencia: repetir no vincula de nuevo ni cambia nada; otro estimado no toma el mismo oficial.
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, dict(vinc, proyecto_oficial_id=inv))) == \
        "RESOLUCION_FORMALIZADA"
    otro = pp.crear_proyecto_estimado(record, x.pid, {"tipo": "investigacion", "nombre": "Otro"})[
        "proyecto_estimado_id"]
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, {"proyecto_estimado_id": otro,
                                                                        "proyecto_oficial_id": inv})) == \
        "PROYECTO_OFICIAL_YA_VINCULADO"
    # Aprobado no se deshace livianamente ni se descarta; sigue computando la planificación.
    assert _codigo(lambda: pp.no_aprobar_proyecto_estimado(record, x.pid, x.prid)) == "RESOLUCION_FORMALIZADA"
    assert _codigo(lambda: pp.reabrir_resolucion_estimado(record, x.pid, x.prid)) == "RESOLUCION_FORMALIZADA"
    assert _codigo(lambda: pp.descartar_proyecto_estimado(record, x.pid, x.prid)) == "RESOLUCION_FORMALIZADA"
    assert p["participantes"][0]["computa"] and p["participantes"][0]["horas_estimadas"] == 6.5
    assert _conteo(db_conn, _OFICIALES) == oficiales  # vincular no escribe tablas oficiales
    assert _auditoria(db_conn, "preperiodo.proyecto_estimado.vincular_oficial")[-1] == ("SUCCESS", str(x.prid))

    # Proyecto oficial modificado: se lee el dato actual. Eliminado: vínculo roto visible (no id silencioso).
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.proyectos_investigacion SET nombre_proyecto='Renombrado (revertido)' WHERE id=%s",
                    (inv,))
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["proyecto_oficial"]["nombre"] == "Renombrado (revertido)"
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM public.proyectos_investigacion WHERE id=%s", (inv,))
    p = _proy_est(pp, record, x.pid, x.prid)["resolucion"]
    assert p["vinculo_integro"] is False and p["vinculo_proyecto_id"] == inv and p["proyecto_oficial"] is None
    assert _estimados(pp, record, x.pid, "investigacion")["resumen"]["vinculos_rotos"] == 1

    # Integridad en la base: un estimado de Investigación no puede apuntar a Extensión; aprobado exige vínculo.
    for sql in ("UPDATE public.preperiodo_proyectos_estimados SET proyecto_extension_id=%s WHERE id=%s",
                "UPDATE public.preperiodo_proyectos_estimados SET vinculo_proyecto_id=NULL WHERE id=%s"):
        with pytest.raises(psycopg.errors.CheckViolation), db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(sql, (inv, x.prid) if sql.count("%s") == 2 else (x.prid,))


def _doc_departamento(db_conn):
    with db_conn.cursor() as cur:
        cur.execute("SELECT id FROM public.documentos_respaldo WHERE institucion_id=%s AND departamento_id=%s "
                    "ORDER BY id LIMIT 1", (INST, DEPT))
        doc = cur.fetchone()
    if doc is None:
        pytest.skip("el departamento no tiene actos en el repositorio de respaldos")
    return doc[0]


def _links_acto(db_conn, doc, oid, tipo="investigacion"):
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.documentos_respaldo_proyectos WHERE documento_id=%s AND "
                    "proyecto_tipo=%s AND proyecto_id=%s", (doc, tipo, oid))
        return cur.fetchone()[0]


def _oficial_por_codigo(db_conn, codigo, tabla="proyectos_investigacion"):
    with db_conn.cursor() as cur:
        cur.execute(f"SELECT id FROM public.{tabla} WHERE codigo_proyecto=%s", (codigo,))
        return [r[0] for r in cur.fetchall()]


def _eventos(pp):
    return [(e.operation, e.outcome) for e in pp.audit_store.events]


def test_formalizar_no_atomico_por_servicio_oficial_y_reintentable(pp, record, db_conn, estimado_con_participante,
                                                                    monkeypatch):
    """D6: el alta oficial confirma su propio COMMIT. Si el vínculo del estimado falla, el proyecto oficial queda
    creado y la formalización queda PENDIENTE DE VINCULACIÓN (explícita, reintentable, sin duplicar)."""
    x = estimado_con_participante
    doc = _doc_departamento(db_conn)
    asignaciones = _conteo(db_conn, ("investigacion_docente", "extension_docente", "periodos"))
    proyectos = _conteo(db_conn, ("proyectos_investigacion", "proyectos_extension"))
    carga_antes = _carga_inv_estimada(pp, record, x.pid, x.fid)

    # Pre-validación con los mismos helpers/mensajes del alta oficial: no se registra intento ni se escribe nada.
    for malo in ({"anio_llamado": None}, {"fecha_inicio": "x"}, {"fecha_fin": "2020-01-01"}, {"estado": "Otro"},
                 {"nombre": "  "}):
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid, **malo))) == \
            "FORMALIZACION_INVALIDA"
    assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid, documento_id=10**9))) == \
        "INVALID_DOCUMENTO"
    # Un proyecto oficial con la misma identidad (regla de duplicado oficial) no se crea otra vez: se pide vincular.
    existente = _proyecto(db_conn, "investigacion", date(2026, 1, 1), date(2027, 1, 1), codigo="DUP9")
    with db_conn.cursor() as cur:
        cur.execute("SELECT codigo_proyecto FROM public.proyectos_investigacion WHERE id=%s", (existente,))
        cod = cur.fetchone()[0]
    proyectos["proyectos_investigacion"] += 1
    assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid, codigo=cod))) == \
        "PROYECTO_OFICIAL_EXISTENTE"
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["formalizacion_pendiente"] is None
    assert _conteo(db_conn, ("proyectos_investigacion", "proyectos_extension")) == proyectos

    # Falla el paso 3 (vínculo del estimado) después del alta oficial y del acto: NO se finge atomicidad.
    datos = _formal(x.prid, documento_id=doc, instituto="Instituto Externo (revertido)")

    def falla(*a, **k):
        raise RuntimeError("falla simulada")
    with monkeypatch.context() as m:
        m.setattr(PreperiodoRepository, "set_resolucion", falla)
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, datos)) == \
            "FORMALIZACION_PENDIENTE_VINCULACION"
    (oid,) = _oficial_por_codigo(db_conn, datos["codigo"])
    proyectos["proyectos_investigacion"] += 1
    assert _conteo(db_conn, ("proyectos_investigacion", "proyectos_extension")) == proyectos
    assert _links_acto(db_conn, doc, oid) == 1
    # Auditoría normal de cada writer: oficiales con su SUCCESS en transacción; Preperíodo iniciar OK, vínculo FAILED.
    assert _auditoria(db_conn, "guardar_proyecto_investigacion")[-1][0] == "SUCCESS"
    assert _auditoria(db_conn, "_vincular_proyectos_documento_v261")[-1][0] == "SUCCESS"
    assert _auditoria(db_conn, "preperiodo.proyecto_estimado.formalizar_iniciar")[-1] == ("SUCCESS", str(x.prid))
    assert _eventos(pp)[-1] == ("preperiodo.proyecto_estimado.formalizar", "FAILED")
    p = _proy_est(pp, record, x.pid, x.prid)
    f = p["resolucion"]["formalizacion_pendiente"]
    assert p["resolucion"]["estado"] == "pendiente"
    assert (f["estado"], f["proyecto_oficial"]["id"], f["datos"]["codigo"]) == (
        PE.FORMALIZACION_PENDIENTE_VINCULACION, oid, datos["codigo"])
    assert _estimados(pp, record, x.pid, "investigacion")["resumen"]["formalizaciones_en_curso"] == 1
    assert _carga_inv_estimada(pp, record, x.pid, x.fid) == carga_antes  # pendiente: sigue computando

    # Con formalización en curso no se puede descartar, no aprobar, vincular otro, formalizar de nuevo ni cancelar.
    assert _codigo(lambda: pp.descartar_proyecto_estimado(record, x.pid, x.prid)) == "FORMALIZACION_EN_CURSO"
    assert _codigo(lambda: pp.no_aprobar_proyecto_estimado(record, x.pid, x.prid)) == "FORMALIZACION_EN_CURSO"
    assert _codigo(lambda: pp.vincular_proyecto_oficial(record, x.pid, {
        "proyecto_estimado_id": x.prid, "proyecto_oficial_id": existente})) == "FORMALIZACION_EN_CURSO"
    assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == \
        "FORMALIZACION_EN_CURSO"
    assert _codigo(lambda: pp.cancelar_formalizacion(record, x.pid, x.prid)) == \
        "FORMALIZACION_CON_PROYECTO_OFICIAL"

    # Reintento: reconoce el proyecto oficial (no crea otro, no repite el acto) y completa el vínculo.
    altas = len(_auditoria(db_conn, "guardar_proyecto_investigacion"))
    r = pp.reintentar_formalizacion(record, x.pid, x.prid)
    assert (r["modo"], r["proyecto_oficial_id"]) == ("formalizado", oid)
    assert _conteo(db_conn, ("proyectos_investigacion", "proyectos_extension")) == proyectos
    assert len(_auditoria(db_conn, "guardar_proyecto_investigacion")) == altas
    assert _links_acto(db_conn, doc, oid) == 1
    assert _auditoria(db_conn, "preperiodo.proyecto_estimado.formalizar")[-1] == ("SUCCESS", str(x.prid))
    with db_conn.cursor() as cur:
        cur.execute("SELECT nombre_proyecto, codigo_proyecto, fecha_inicio, fecha_fin, anio_llamado, estado, "
                    "departamento_id, institucion_id, periodo_ejecucion FROM public.proyectos_investigacion "
                    "WHERE id=%s", (oid,))
        fila = cur.fetchone()
    assert fila[:8] == (datos["nombre"], datos["codigo"], date(2026, 3, 1), date(2028, 12, 31), 2026, "Activo",
                        DEPT, INST)
    assert fila[8]  # periodo_ejecucion derivado por la regla oficial (invariante del writer)
    p = _proy_est(pp, record, x.pid, x.prid)
    res = p["resolucion"]
    assert (res["estado"], res["modo"], res["proyecto_oficial"]["id"], res["vinculo_integro"],
            res["formalizacion_pendiente"]) == ("aprobado", "formalizado", oid, True, None)
    assert [a["id"] for a in res["actos"]] == [doc]
    # Sin período real: ni períodos ni participaciones oficiales; la planificación se conserva y computa.
    assert _conteo(db_conn, ("investigacion_docente", "extension_docente", "periodos")) == asignaciones
    assert res["participantes_estado"] == PE.PARTICIPANTES_SIN_PERIODO
    assert (p["participantes"][0]["planta_id"], p["participantes"][0]["horas_estimadas"]) == (x.fid, 6.5)
    assert p["participantes"][0]["computa"]
    assert _carga_inv_estimada(pp, record, x.pid, x.fid) == carga_antes

    # Idempotencia final: formalizar o reintentar otra vez no crea nada.
    assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == \
        "RESOLUCION_FORMALIZADA"
    assert _codigo(lambda: pp.reintentar_formalizacion(record, x.pid, x.prid)) == "RESOLUCION_FORMALIZADA"
    assert _conteo(db_conn, ("proyectos_investigacion", "proyectos_extension")) == proyectos


def test_formalizacion_fallos_por_paso(pp, record, db_conn, estimado_con_participante, monkeypatch):
    """Comportamiento real ante el fallo de cada paso (sin compensaciones sobre datos oficiales)."""
    from investigacion import escrituras as EI
    x = estimado_con_participante
    doc = _doc_departamento(db_conn)
    proyectos = _conteo(db_conn, ("proyectos_investigacion",))

    def falla(*a, **k):
        raise RuntimeError("falla simulada")

    def intento():
        return _proy_est(pp, record, x.pid, x.prid)["resolucion"]["formalizacion_pendiente"]

    # a) Falla la auditoría del Preperíodo al registrar el intento: nada se escribe, el oficial no se ejecuta.
    insert_real = audit.insert_on

    def audit_falla(nombre):
        def f(conn, event):
            if event.operation == nombre:
                raise RuntimeError("audit caído")
            return insert_real(conn, event)
        return f
    with monkeypatch.context() as m:
        m.setattr(audit, "insert_on", audit_falla("preperiodo.proyecto_estimado.formalizar_iniciar"))
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == "DB_WRITE"
    assert intento() is None and _conteo(db_conn, ("proyectos_investigacion",)) == proyectos

    # b) Falla el alta oficial (writer certificado): FAILED del propio writer oficial; sin proyecto creado, el
    #    intento se limpia (verificado contra el catálogo) y nada queda.
    with monkeypatch.context() as m:
        m.setattr(EI, "guardar_proyecto_investigacion", falla)
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == \
            "FORMALIZACION_FALLIDA"
    assert ("guardar_proyecto_investigacion", "FAILED") in _eventos(pp)
    assert intento() is None and _conteo(db_conn, ("proyectos_investigacion",)) == proyectos
    assert _auditoria(db_conn, "preperiodo.proyecto_estimado.formalizar_cancelar")[-1] == ("SUCCESS", str(x.prid))

    # c) Falla la auditoría en transacción del writer oficial: su COMMIT se revierte (garantía oficial), FAILED
    #    oficial, sin proyecto: el intento se limpia.
    with monkeypatch.context() as m:
        m.setattr(audit, "insert_on", audit_falla("guardar_proyecto_investigacion"))
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == \
            "FORMALIZACION_FALLIDA"
    assert intento() is None and _conteo(db_conn, ("proyectos_investigacion",)) == proyectos

    # d) Falla el vínculo del acto (segundo writer oficial) después del alta: el proyecto oficial queda (COMMIT
    #    propio, D6); la formalización queda pendiente de vinculación.
    datos = _formal(x.prid, documento_id=doc)
    with monkeypatch.context() as m:
        m.setattr(EI, "vincular_proyectos_documento_v261", falla)
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, datos)) == \
            "FORMALIZACION_PENDIENTE_VINCULACION"
    (oid,) = _oficial_por_codigo(db_conn, datos["codigo"])
    assert ("_vincular_proyectos_documento_v261", "FAILED") in _eventos(pp)
    assert _links_acto(db_conn, doc, oid) == 0
    assert intento()["estado"] == PE.FORMALIZACION_PENDIENTE_VINCULACION

    # e) Reintento con falla de la auditoría del Preperíodo en el vínculo: el acto ya quedó vinculado por el
    #    servicio oficial; el vínculo del estimado se revierte y sigue pendiente.
    with monkeypatch.context() as m:
        m.setattr(audit, "insert_on", audit_falla("preperiodo.proyecto_estimado.formalizar"))
        assert _codigo(lambda: pp.reintentar_formalizacion(record, x.pid, x.prid)) == \
            "FORMALIZACION_PENDIENTE_VINCULACION"
    assert _links_acto(db_conn, doc, oid) == 1
    assert intento()["estado"] == PE.FORMALIZACION_PENDIENTE_VINCULACION
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["estado"] == "pendiente"

    # f) Reintento final: un solo proyecto, un solo vínculo de acto, aprobado.
    assert pp.reintentar_formalizacion(record, x.pid, x.prid)["proyecto_oficial_id"] == oid
    assert _oficial_por_codigo(db_conn, datos["codigo"]) == [oid]
    assert _links_acto(db_conn, doc, oid) == 1
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["estado"] == "aprobado"
    assert _conteo(db_conn, ("proyectos_investigacion",))["proyectos_investigacion"] == \
        proyectos["proyectos_investigacion"] + 1


def test_formalizacion_interrumpida_sin_proyecto_oficial(pp, record, db_conn, copia, monkeypatch):
    """Interrupción entre el intento y el alta (p. ej. caída del proceso): estado 'iniciada sin proyecto oficial',
    cancelable o reintentable."""
    pid = copia["preperiodo"]["id"]
    prid = pp.crear_proyecto_estimado(record, pid, {"tipo": "extension", "nombre": "Ext interrumpida"})[
        "proyecto_estimado_id"]
    proyectos = _conteo(db_conn, ("proyectos_extension",))

    def corte(self, record, pid, prid):
        raise RuntimeError("proceso interrumpido")
    with monkeypatch.context() as m:
        m.setattr(PreperiodoService, "_completar_formalizacion", corte)
        with pytest.raises(RuntimeError):
            pp.formalizar_proyecto_estimado(record, pid, _formal(prid, "extension"))
    f = _proy_est(pp, record, pid, prid, "extension")["resolucion"]["formalizacion_pendiente"]
    assert (f["estado"], f["proyecto_oficial"]) == (PE.FORMALIZACION_INICIADA, None)
    assert _codigo(lambda: pp.descartar_proyecto_estimado(record, pid, prid)) == "FORMALIZACION_EN_CURSO"
    pp.cancelar_formalizacion(record, pid, prid)
    assert _proy_est(pp, record, pid, prid, "extension")["resolucion"]["formalizacion_pendiente"] is None
    assert _codigo(lambda: pp.cancelar_formalizacion(record, pid, prid)) == "FORMALIZACION_SIN_CURSO"
    assert _codigo(lambda: pp.reintentar_formalizacion(record, pid, prid)) == "FORMALIZACION_SIN_CURSO"
    assert _conteo(db_conn, ("proyectos_extension",)) == proyectos

    datos = _formal(prid, "extension")
    with monkeypatch.context() as m:
        m.setattr(PreperiodoService, "_completar_formalizacion", corte)
        with pytest.raises(RuntimeError):
            pp.formalizar_proyecto_estimado(record, pid, datos)
    r = pp.reintentar_formalizacion(record, pid, prid)
    assert _oficial_por_codigo(db_conn, datos["codigo"], "proyectos_extension") == [r["proyecto_oficial_id"]]
    assert _auditoria(db_conn, "guardar_proyecto_extension")[-1][0] == "SUCCESS"
    # El CHECK de la base también impide un intento sobre un proyecto descartado o resuelto.
    with db_conn.cursor() as cur:
        with pytest.raises(psycopg.errors.CheckViolation):
            with db_conn.transaction():
                cur.execute("UPDATE public.preperiodo_proyectos_estimados SET formalizacion_pendiente='{}'::jsonb "
                            "WHERE id=%s", (prid,))


def test_formalizacion_permisos_oficiales_y_del_preperiodo(pp, record, db_conn, estimado_con_participante,
                                                          monkeypatch):
    x = estimado_con_participante
    proyectos = _conteo(db_conn, ("proyectos_investigacion",))
    real = PreperiodoService._decision

    # Puede planificar (Preperíodo) pero no crear proyectos oficiales: DENIED_OFICIAL, queda pendiente.
    def sin_oficial(self, record, action):
        if action.domain in ("investigacion", "extension") and action.operation != "read":
            return SimpleNamespace(allowed=False, code="DENY_TEST", reason="test")
        return real(self, record, action)
    with monkeypatch.context() as m:
        m.setattr(PreperiodoService, "_decision", sin_oficial)
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == "DENIED_OFICIAL"
        f = _estimados(pp, record, x.pid, "investigacion")["formalizacion"]
        assert f["puede_crear_oficial"] is False and f["puede_vincular"] is True
        pp.no_aprobar_proyecto_estimado(record, x.pid, x.prid)  # planificar sigue permitido
        pp.reabrir_resolucion_estimado(record, x.pid, x.prid)
    # DENIED de la operación del Preperíodo (el writer oficial no llegó a ejecutarse: no se fabrica su evento).
    assert ("preperiodo.proyecto_estimado.formalizar_iniciar", "DENIED") in _eventos(pp)
    assert not [e for e in pp.audit_store.events if e.operation == "guardar_proyecto_investigacion"]
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["formalizacion_pendiente"] is None
    assert _conteo(db_conn, ("proyectos_investigacion",)) == proyectos
    assert _proy_est(pp, record, x.pid, x.prid)["resolucion"]["estado"] == "pendiente"

    # Sin permiso del Preperíodo: DENIED antes de cualquier escritura oficial.
    with monkeypatch.context() as m:
        m.setattr(PreperiodoService, "_decision",
                  lambda self, record, action: SimpleNamespace(allowed=action.domain != "preperiodo",
                                                               code="DENY_TEST", reason="test"))
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == "DENIED"
        assert _codigo(lambda: pp.no_aprobar_proyecto_estimado(record, x.pid, x.prid)) == "DENIED"
    assert _conteo(db_conn, ("proyectos_investigacion",)) == proyectos

    # Aislamiento: otro departamento / Preperíodo no editable.
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.preperiodos (institucion_id, departamento_id, anio_objetivo, "
                    "semestre_objetivo, observaciones) VALUES (%s,%s,2097,1,'ajeno (revertido)') RETURNING id",
                    (INST, DEPT + 1))
        ajeno = cur.fetchone()[0]
    assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, ajeno, _formal(x.prid))) == \
        "PREPERIODO_NOT_FOUND"
    assert _codigo(lambda: pp.buscar_proyectos_oficiales(record, ajeno, "investigacion", "abc")) == \
        "PREPERIODO_NOT_FOUND"
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodos SET estado='listo_aprobacion' WHERE id=%s", (x.pid,))
    assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, _formal(x.prid))) == \
        "PREPERIODO_NOT_EDITABLE"
    assert _codigo(lambda: pp.no_aprobar_proyecto_estimado(record, x.pid, x.prid)) == "PREPERIODO_NOT_EDITABLE"
    assert _conteo(db_conn, ("proyectos_investigacion",)) == proyectos


def test_formalizado_con_periodo_real_y_preliminar(pp, record, db_conn, copia):
    """Período objetivo real existente: no se vuelca nada automáticamente; las horas oficiales (si alguien las
    cargó en el módulo oficial) se muestran junto a las planificadas sin reemplazarlas. Un preliminar participa por
    planta_id y su vínculo posterior no rompe la planificación."""
    pid = copia["preperiodo"]["id"]
    with db_conn.cursor() as cur:
        cur.execute("SELECT anio_objetivo, semestre_objetivo FROM public.preperiodos WHERE id=%s", (pid,))
        anio, semestre = cur.fetchone()
    (c1,) = _cuiles_libres(db_conn, 1)
    fid = _crear_pre(pp, record, pid, c1)["planta_id"]
    prid = pp.crear_proyecto_estimado(record, pid, {"tipo": "extension", "nombre": "Ext preliminar"})[
        "proyecto_estimado_id"]
    pp.asignar_participante_estimado(record, pid, {"proyecto_estimado_id": prid, "planta_id": fid,
                                                   "horas_estimadas": 4})
    oid = pp.formalizar_proyecto_estimado(record, pid, _formal(prid, "extension"))["proyecto_oficial_id"]
    asignaciones = _conteo(db_conn, ("extension_docente",))
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.periodos (institucion_id, departamento_id, nombre, anio, semestre, estado) "
                    "VALUES (%s,%s,%s,%s,%s,'Abierto') RETURNING id", (INST, DEPT, f"{anio}-{semestre}", anio,
                                                                       semestre))
        periodo = cur.fetchone()[0]
    p = _proy_est(pp, record, pid, prid, "extension")
    assert p["resolucion"]["participantes_estado"] == PE.PARTICIPANTES_PERIODO_EXISTE
    assert p["resolucion"]["periodo_real"]["id"] == periodo
    assert _conteo(db_conn, ("extension_docente",)) == asignaciones  # nada se materializa solo
    assert p["participantes"][0]["horas_oficiales"] is None

    # El preliminar pasa a existir y se vincula: misma fila de planta, misma participación y horas.
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.docentes (institucion_id, departamento_id, cuil, apellido, nombres, estado, "
                    "tipo_docente) VALUES (%s,%s,%s,'Zzreal','B9','Activo','Propio')", (INST, DEPT, c1))
    pp.vincular_preliminar(record, pid, fid)
    # Carga oficial hecha en el módulo oficial (simulada): se muestra "Oficial", la Carga sigue lo planificado.
    _participa(db_conn, "extension", oid, periodo, c1, 3)
    p = _proy_est(pp, record, pid, prid, "extension")
    part = p["participantes"][0]
    assert (part["planta_id"], part["horas_estimadas"], part["horas_oficiales"], part["computa"]) == (fid, 4, 3, True)
    k = _carga_de(pp, record, pid, fid)
    item = next(i for i in k["extension"]["estimada"]["detalle"] if i["proyecto_estimado_id"] == prid)
    assert (item["horas"], item["horas_oficiales"]) == (4, 3)


def test_bloque9_arquitectura_rutas_y_writers():
    for op in _NEXT_B9:
        nombre = f"preperiodo.proyecto_estimado.{op}"
        assert audit.is_registered_writer(nombre) and nombre not in audit.WRITER_NAMES
    from preperiodo.routes import router
    rutas = {p.split("/preperiodo", 1)[-1] for p in (getattr(x, "path", "") for x in router.routes)}
    assert {"/proyectos-estimados/no-aprobar", "/proyectos-estimados/reabrir", "/proyectos-estimados/vincular",
            "/proyectos-estimados/formalizar", "/proyectos-estimados/oficiales/buscar",
            "/proyectos-estimados/formalizar/reintentar", "/proyectos-estimados/formalizar/cancelar"} <= rutas
    assert not [p for p in rutas if re.search(r"materializ|periodo-real|crear-periodo|volcar", p)]
    fuente = (PREPERIODO_DIR / "service.py").read_text(encoding="utf-8")
    completar = fuente.split("def _completar_formalizacion", 1)[1].split("\n    def ", 1)[0]
    acto = fuente.split("def _vincular_acto_oficial", 1)[1].split("\n    def ", 1)[0]
    # D6: los writers oficiales corren por la API pública del SERVICIO oficial (su _op, B10, B12I, COMMITs y
    # auditoría propios); el Preperíodo no construye Unidades oficiales ni los envuelve en su transacción.
    assert ".guardar_proyecto(record" in completar and ".vincular_acto(record" in acto
    seccion = fuente.split("formalización (Bloque 9, no atómica: D6)", 1)[1].split("def asignar_participante_estimado", 1)[0]
    assert not re.search(r"\.Unidad\(|conn\.transaction\(\)|savepoint", seccion, re.I)
    assert "from investigacion import escrituras" not in fuente and "from extension import escrituras" not in fuente
    assert not re.search(r"INSERT INTO\s+public\.(proyectos_|investigacion_docente|extension_docente|periodos)",
                         fuente, re.I)


# ----------------------------------------------------------------------------------------------- Bloque 10
from docentes import identidad as IDENTIDAD  # noqa: E402
from docentes.repository import DocentesRepository  # noqa: E402
from preperiodo import validaciones as VALIDACIONES  # noqa: E402


def _ficha_docente(db_conn, clave, dep=DEPT):
    with db_conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM public.docentes WHERE institucion_id=%s AND departamento_id=%s "
                    "AND regexp_replace(cuil,'[^0-9]','','g')=%s ORDER BY id LIMIT 1", (INST, dep, clave))
        return cur.fetchone()


def _corregir_cuil(db_conn, viejo, nuevo, dep=DEPT):
    """Corrección institucional de CUIL por el writer certificado v168 (``actualizar_docente``), en un savepoint
    (si falla, se revierte completa como en la transacción del writer)."""
    f = _ficha_docente(db_conn, re.sub(r"[^0-9]", "", viejo), dep)
    with db_conn.transaction():
        return IDENTIDAD.actualizar_docente(
            DocentesRepository(db_conn, INST, dep), viejo, nuevo, f["apellido"], f["nombres"], f.get("legajo"),
            f.get("titulo"), f.get("titulo_posgrado"), f.get("email"), f.get("telefono"),
            f.get("ref_legajo_fisico"), f.get("estado") or "Activo", f.get("tipo_docente") or "Propio",
            f.get("observaciones") or "", antiguedad_anios=f.get("antiguedad_anios"),
            nivel_posgrado_salarial=f.get("nivel_posgrado_salarial") or "")


def _insert_docente(db_conn, cuil, apellido="Zzcuil", nombres="B10", dep=DEPT):
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.docentes (institucion_id, departamento_id, cuil, apellido, nombres, nombre, "
                    "estado, tipo_docente) VALUES (%s,%s,%s,%s,%s,%s,'Activo','Propio')",
                    (INST, dep, cuil, apellido, nombres, f"{apellido}, {nombres}"))


def _fila_planta(db_conn, fid):
    with db_conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT id, preperiodo_id, cuil, cuil_clave, tipo_alta, preliminar_id, en_planta "
                    "FROM public.preperiodo_planta WHERE id=%s", (fid,))
        return cur.fetchone()


def _preliminar(db_conn, prel_id):
    with db_conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT cuil, cuil_clave FROM public.preperiodo_docentes_preliminares WHERE id=%s", (prel_id,))
        return cur.fetchone()


def _por_planta(db_conn, tabla, fid):
    with db_conn.cursor() as cur:
        cur.execute(f"SELECT id FROM public.{tabla} WHERE planta_id=%s ORDER BY id", (fid,))
        return [r[0] for r in cur.fetchall()]


def _referencias_clave(db_conn, pid, clave):
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_referencia_docentes rd JOIN public.preperiodo_comisiones c "
                    "ON c.id=rd.preperiodo_comision_id WHERE c.preperiodo_id=%s AND rd.cuil_clave=%s", (pid, clave))
        return cur.fetchone()[0]


def test_correccion_cuil_institucional_propaga_a_preperiodo(pp, record, db_conn, copia):
    """TABLAS_CUIL_V168 (deuda cerrada): la corrección institucional de CUIL acompaña a la planta (por la identidad
    institucional), a los preliminares ya vinculados y a los docentes de la comisión histórica; las relaciones
    por planta_id quedan intactas; un preliminar independiente no cambia; aislamiento por institución."""
    pid = copia["preperiodo"]["id"]
    with db_conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT pl.id, pl.cuil, pl.cuil_clave FROM public.preperiodo_planta pl WHERE pl.preperiodo_id=%s "
            "AND pl.origen='base' AND pl.en_planta AND pl.cuil_clave ~ '^[0-9]{11}$' "
            "AND EXISTS (SELECT 1 FROM public.preperiodo_asignaciones a WHERE a.planta_id=pl.id AND NOT a.quitada) "
            "AND EXISTS (SELECT 1 FROM public.preperiodo_referencia_docentes rd JOIN public.preperiodo_comisiones c "
            "            ON c.id=rd.preperiodo_comision_id WHERE c.preperiodo_id=pl.preperiodo_id "
            "            AND rd.cuil_clave=pl.cuil_clave) "
            "AND NOT EXISTS (SELECT 1 FROM public.prestamos_docentes p "
            "                WHERE regexp_replace(p.cuil,'[^0-9]','','g')=pl.cuil_clave) "
            "AND EXISTS (SELECT 1 FROM public.docentes d WHERE d.institucion_id=%s AND d.departamento_id=%s "
            "            AND regexp_replace(d.cuil,'[^0-9]','','g')=pl.cuil_clave) "
            "AND (SELECT count(DISTINCT d.departamento_id) FROM public.docentes d WHERE d.institucion_id=%s "
            "     AND regexp_replace(d.cuil,'[^0-9]','','g')=pl.cuil_clave) = 1 "
            "ORDER BY pl.id LIMIT 1", (pid, INST, DEPT, INST))
        base = cur.fetchone()
    assert base is not None, "el fixture copia debe tener un docente de la base con asignación y referencia"
    fid, viejo, clave_o = base["id"], base["cuil"], base["cuil_clave"]
    nuevo, c_pre, c_link, c_link2, c_indep, c_indep2 = _cuiles_libres(db_conn, 6)
    clave_n = re.sub(r"[^0-9]", "", nuevo)

    # Relaciones por planta_id: asignaciones, proyecto estimado con participante.
    prid = pp.crear_proyecto_estimado(record, pid, {"tipo": "investigacion", "nombre": "B10 CUIL"})[
        "proyecto_estimado_id"]
    pp.asignar_participante_estimado(record, pid, {"proyecto_estimado_id": prid, "planta_id": fid,
                                                   "horas_estimadas": 3})
    asignaciones = _por_planta(db_conn, "preperiodo_asignaciones", fid)
    participantes = _por_planta(db_conn, "preperiodo_proyecto_participantes", fid)
    designaciones = _por_planta(db_conn, "preperiodo_planta_designaciones", fid)
    referencias = _referencias_clave(db_conn, pid, clave_o)
    # Preliminar independiente (no vinculado) y preliminar ya vinculado.
    f_pre = _crear_pre(pp, record, pid, c_pre)["planta_id"]
    f_link = _crear_pre(pp, record, pid, c_link, apellido="Zzvinculado")["planta_id"]
    _insert_docente(db_conn, c_link, "Zzvinculado")
    pp.vincular_preliminar(record, pid, f_link)
    assert _fila_planta(db_conn, f_link)["tipo_alta"] == "existente"
    # Otra institución con el mismo CUIL: no se toca.
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.preperiodos (institucion_id, departamento_id, anio_objetivo, semestre_objetivo, "
                    "observaciones) VALUES (2, 5, 2096, 1, 'otra institucion (revertido)') RETURNING id")
        ajeno = cur.fetchone()[0]
        cur.execute("INSERT INTO public.preperiodo_planta (preperiodo_id, cuil, cuil_clave, origen, tipo_alta) "
                    "VALUES (%s,%s,%s,'alta','existente') RETURNING id", (ajeno, viejo, clave_o))
        f_ajeno = cur.fetchone()[0]

    # 1) Corrección del docente de la base: acompaña su fila de planta y sus referencias históricas.
    res = _corregir_cuil(db_conn, viejo, nuevo)
    detalle = res["preperiodo"]["por_tabla"]
    assert detalle["preperiodo_planta"]["actualizados"] == 1
    assert detalle["preperiodo_referencia_docentes"]["actualizados"] == referencias
    assert res["remanentes"] == 0
    fila = _fila_planta(db_conn, fid)
    assert (fila["cuil"], fila["cuil_clave"], fila["en_planta"]) == (nuevo, clave_n, True)
    assert _por_planta(db_conn, "preperiodo_asignaciones", fid) == asignaciones
    assert _por_planta(db_conn, "preperiodo_proyecto_participantes", fid) == participantes
    assert _por_planta(db_conn, "preperiodo_planta_designaciones", fid) == designaciones
    assert (_referencias_clave(db_conn, pid, clave_o), _referencias_clave(db_conn, pid, clave_n)) == (0, referencias)
    assert _fila_planta(db_conn, f_ajeno)["cuil_clave"] == clave_o        # otra institución intacta
    assert _fila_planta(db_conn, f_pre)["cuil"] == c_pre                   # preliminar independiente intacto
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_planta WHERE preperiodo_id=%s AND cuil_clave=%s",
                    (pid, clave_n))
        assert cur.fetchone()[0] == 1                                       # sin duplicados
    # Las lecturas derivadas siguen el cambio sin sincronizar nada.
    k = _carga_de(pp, record, pid, fid)
    assert k["cuil"] == nuevo and any(c["comision_id"] for c in k["docencia"]["comisiones"])
    assert _proy_est(pp, record, pid, prid)["participantes"][0]["computa"]

    # 2) Preliminar ya vinculado: el preliminar y (por la FK en cascada) su fila de planta acompañan.
    prel = _fila_planta(db_conn, f_link)["preliminar_id"]
    _corregir_cuil(db_conn, c_link, c_link2)
    assert _preliminar(db_conn, prel)["cuil"] == c_link2
    fl = _fila_planta(db_conn, f_link)
    assert (fl["id"], fl["cuil"], fl["cuil_clave"]) == (f_link, c_link2, re.sub(r"[^0-9]", "", c_link2))

    # 3) Preliminar NO vinculado con el mismo CUIL que una ficha que se corrige: no cambia.
    f_indep = _crear_pre(pp, record, pid, c_indep, apellido="Zzindependiente")["planta_id"]
    _insert_docente(db_conn, c_indep, "Zzotrapersona")
    r3 = _corregir_cuil(db_conn, c_indep, c_indep2)
    assert r3["preperiodo"]["actualizados"] == 0
    fi = _fila_planta(db_conn, f_indep)
    assert (fi["cuil"], fi["tipo_alta"]) == (c_indep, "nuevo")
    assert _preliminar(db_conn, fi["preliminar_id"])["cuil"] == c_indep

    # 4) El CUIL destino ya está en la planta (preliminar independiente): no se fusionan personas; todo revierte.
    with pytest.raises(IDENTIDAD.IdentidadError):
        _corregir_cuil(db_conn, nuevo, c_pre)
    assert _fila_planta(db_conn, fid)["cuil"] == nuevo
    assert _ficha_docente(db_conn, clave_n) is not None


def test_formalizacion_carrera_duplicado_recuperable(pp, record, db_conn, estimado_con_participante, monkeypatch):
    """Carrera: entre el intento registrado y el alta oficial aparece un proyecto con la misma identidad
    certificada. El writer oficial lo detecta (no crea otro); el intento queda pendiente; el reintento lo reconoce
    por la MISMA regla y vincula una sola vez."""
    x = estimado_con_participante
    datos = _formal(x.prid)
    servicio = pp._servicio_oficial("investigacion")
    guardar_real = type(servicio).guardar_proyecto
    externo = {}

    def carrera(self, record_, data):
        with db_conn.cursor() as cur:  # otra persona crea el proyecto con el mismo código, justo antes del alta
            cur.execute("INSERT INTO public.proyectos_investigacion (institucion_id, departamento_id, nombre_proyecto, "
                        "codigo_proyecto, estado, fecha_inicio, fecha_fin) VALUES (%s,%s,'Externo (revertido)',%s,"
                        "'Activo','2026-03-01','2028-12-31') RETURNING id", (INST, DEPT + 1, datos["codigo"]))
            externo["id"] = cur.fetchone()[0]
        return guardar_real(self, record_, data)
    with monkeypatch.context() as m:
        m.setattr(type(servicio), "guardar_proyecto", carrera)
        assert _codigo(lambda: pp.formalizar_proyecto_estimado(record, x.pid, datos)) == \
            "FORMALIZACION_PENDIENTE_VINCULACION"
    assert _oficial_por_codigo(db_conn, datos["codigo"]) == [externo["id"]]   # no se creó un segundo proyecto
    p = _proy_est(pp, record, x.pid, x.prid)
    f = p["resolucion"]["formalizacion_pendiente"]
    assert p["resolucion"]["estado"] == "pendiente"
    assert (f["estado"], f["proyecto_oficial"]["id"]) == (PE.FORMALIZACION_PENDIENTE_VINCULACION, externo["id"])
    assert _codigo(lambda: pp.cancelar_formalizacion(record, x.pid, x.prid)) == \
        "FORMALIZACION_CON_PROYECTO_OFICIAL"
    r = pp.reintentar_formalizacion(record, x.pid, x.prid)
    assert r["proyecto_oficial_id"] == externo["id"]
    assert _oficial_por_codigo(db_conn, datos["codigo"]) == [externo["id"]]
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.preperiodo_proyectos_estimados WHERE proyecto_investigacion_id=%s",
                    (externo["id"],))
        assert cur.fetchone()[0] == 1
    res = _proy_est(pp, record, x.pid, x.prid)["resolucion"]
    assert (res["estado"], res["vinculo_proyecto_id"], res["formalizacion_pendiente"]) == (
        "aprobado", externo["id"], None)


def test_validaciones_consolidar_puro():
    vacio = VALIDACIONES.consolidar([], [], [], {}, {}, {}, {})
    assert (vacio["estado"], vacio["tecnicamente_integro"], vacio["bloqueos"], vacio["advertencias"]) == (
        "integro", True, [], [])
    res_pend = {"estado": "pendiente", "vinculo_integro": None, "inconsistencias": [], "formalizacion_pendiente": None}
    planta = [{"id": 1, "en_planta": True, "origen": "base"}, {"id": 2, "en_planta": True, "origen": "alta",
                                                                 "tipo_alta": "nuevo", "nombre_snapshot": "P"},
              {"id": 3, "en_planta": False, "origen": "base"}]
    comisiones = [{"id": 10, "nombre_comision": "A", "cobertura": {"cubierta": False}},
                  {"id": 11, "nombre_comision": "B", "cobertura": {"cubierta": True}}]
    filas = [{"planta_id": 1, "nombre": "X", "estado": "sobrecarga",
              "advertencias": [{"codigo": "SUPERPOSICION"}, {"codigo": "CARGA_SEMANAL"}]},
             {"planta_id": 2, "nombre": "P", "estado": "sin_carga", "advertencias": []}]
    inst = {1: {"estado": "sobrecarga", "indicadores": ["CONFLICTO_HORARIO_INTERDEPARTAMENTAL",
                                                         "PROYECCION_INSTITUCIONAL_INCOMPLETA",
                                                         "REFERENCIA_OFICIAL_NO_INCLUIDA"],
                "otros_departamentos": [{"departamento_id": 7, "departamento": "Otro", "fuente": "referencia_oficial"}]}}
    vig = {"investigacion": {"proyectos": [{"nombre": "V", "participantes": [{"nombre": "Z", "computa": False}]}]}}
    est = {"investigacion": {"proyectos": [
        {"id": 5, "tipo": "investigacion", "nombre": "E", "descartado": False, "participantes": [],
         "resolucion": res_pend}]}}
    r = VALIDACIONES.consolidar(planta, comisiones, filas, inst, vig, est, {})
    assert r["estado"] == "con_advertencias" and not r["bloqueos"]
    assert {a["codigo"] for a in r["advertencias"]} == {
        "COMISION_SIN_COBERTURA", "DOCENTE_SIN_CARGA", "SOBRECARGA_LOCAL", "SUPERPOSICION_LOCAL",
        "CARGA_SEMANAL_SIN_HORARIO", "SOBRECARGA_INSTITUCIONAL", "SUPERPOSICION_INTERDEPARTAMENTAL",
        "PROYECCION_INSTITUCIONAL_INCOMPLETA", "REFERENCIA_OFICIAL_NO_PROYECTADA", "DEPARTAMENTO_SIN_PREPERIODO",
        "PROYECTO_ESTIMADO_SIN_PARTICIPANTES", "PARTICIPANTE_VIGENTE_FUERA_DE_PLANTA", "RESOLUCION_PENDIENTE",
        "PRELIMINAR_NO_VINCULADO"}
    assert r["informacion"]["planta"] == {"en_planta": 2, "renovaciones": 1, "altas": 1, "bajas": 1,
                                          "preliminares": 1}
    # Bloqueos: solo inconsistencias estructurales.
    roto = dict(res_pend, estado="aprobado", vinculo_integro=False, vinculo_proyecto_id=9,
                inconsistencias=["Vínculo roto: ...", "Proyecto aprobado marcado como descartado."])
    form = dict(res_pend, formalizacion_pendiente={"estado": PE.FORMALIZACION_INICIADA})
    est2 = {"extension": {"proyectos": [
        {"id": 6, "tipo": "extension", "nombre": "R", "descartado": True, "participantes": [1], "resolucion": roto},
        {"id": 7, "tipo": "extension", "nombre": "F", "descartado": False, "participantes": [1], "resolucion": form}]}}
    r2 = VALIDACIONES.consolidar([], [], [], {}, {}, est2, {"ficha_inexistente": [{"planta_id": 1}],
                                                            "asignacion_cruzada": [{"asignacion_id": 2}]})
    assert r2["estado"] == "con_bloqueos" and r2["tecnicamente_integro"] is False
    assert [b["codigo"] for b in r2["bloqueos"]] == [
        "FICHA_INSTITUCIONAL_INEXISTENTE", "RELACION_IMPOSIBLE", "VINCULO_OFICIAL_ROTO", "FORMALIZACION_PENDIENTE",
        "RESOLUCION_INCONSISTENTE"]
    assert r2["resumen"]["proyectos"]["bloqueos"] == 3 and r2["resumen"]["planta"]["bloqueos"] == 1


def test_validaciones_integradas_solo_lectura(pp, record, db_conn, copia, monkeypatch):
    pid = copia["preperiodo"]["id"]
    antes = _conteo(db_conn, ("preperiodo_planta", "preperiodo_asignaciones", "preperiodo_proyectos_estimados",
                              "b12h_audit_log"))
    v = pp.validaciones(record, pid)
    assert set(v) >= {"estado", "tecnicamente_integro", "bloqueos", "advertencias", "informacion", "resumen"}
    # Base real: el único bloqueo posible es un CUIL inválido que ya viene de la ficha oficial (dato de origen).
    for b in v["bloqueos"]:
        assert b["codigo"] == "IDENTIDAD_INVALIDA"
        for x in b["detalle"]:
            assert len(_fila_planta(db_conn, x["planta_id"])["cuil_clave"] or "") != 11
    assert _conteo(db_conn, ("preperiodo_planta", "preperiodo_asignaciones", "preperiodo_proyectos_estimados",
                             "b12h_audit_log")) == antes   # nada se persiste
    assert not pp.audit_store.events
    # Las mismas cifras que las vistas de cada módulo (sin reglas propias).
    d = pp.docencia(record, pid)
    sin_cob = sum(1 for c in d["comisiones"] if not c["cobertura"]["cubierta"])
    assert v["informacion"]["docencia"] == {"comisiones": len(d["comisiones"]), "sin_cobertura": sin_cob}
    # Bloqueo estructural: un CUIL de la planta deja de existir en la base maestra (dato inconsistente).
    fila = next(f for f in pp.planta(record, pid)["docentes"] if f["en_planta"] and f["origen"] == "base")
    with db_conn.cursor() as cur:
        cur.execute("UPDATE public.preperiodo_planta SET cuil_clave='20000000001', cuil='20-00000000-1' WHERE id=%s",
                    (fila["id"],))
    v2 = pp.validaciones(record, pid)
    assert v2["estado"] == "con_bloqueos" and not v2["tecnicamente_integro"]
    b = next(x for x in v2["bloqueos"] if x["codigo"] == "FICHA_INSTITUCIONAL_INEXISTENTE")
    assert [x["planta_id"] for x in b["detalle"]] == [fila["id"]]
    # Permisos y aislamiento: lectura del Preperíodo requerida; otro departamento no se ve.
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO public.preperiodos (institucion_id, departamento_id, anio_objetivo, semestre_objetivo, "
                    "observaciones) VALUES (%s,%s,2097,2,'ajeno (revertido)') RETURNING id", (INST, DEPT + 1))
        ajeno = cur.fetchone()[0]
    assert _codigo(lambda: pp.validaciones(record, ajeno)) == "PREPERIODO_NOT_FOUND"
    assert _codigo(lambda: pp.validaciones(record, "x")) == "INVALID_PREPERIODO"
    monkeypatch.setattr(PreperiodoService, "_decision",
                        lambda self, record, action: SimpleNamespace(allowed=False, code="DENY_TEST", reason="t"))
    assert _codigo(lambda: pp.validaciones(record, pid)) == "DENIED"


def test_flujo_integral_planta_docencia_carga_proyectos_validaciones(pp, record, db_conn, copia):
    """Recorrido completo: cada cambio se refleja en Carga, Proyectos, consolidación y Validaciones sin
    sincronizar, recalcular, regenerar ni persistir totales."""
    pid = copia["preperiodo"]["id"]
    pre = copia["preperiodo"]
    ini, fin = fechas_periodo_objetivo(pre["anio_objetivo"], pre["semestre_objetivo"])
    origen = _anterior_oraculo(db_conn, pre["anio_objetivo"], pre["semestre_objetivo"])
    v0 = pp.validaciones(record, pid)
    assert v0["planta_generada"]
    bloqueos_base = v0["bloqueos"]  # datos de origen (p. ej. CUIL inválido en la ficha oficial)

    # Planta: Baja de un docente de la base -> deja de estar en Carga y sube la cuenta de bajas.
    docentes = [d for d in pp.planta(record, pid)["docentes"] if d["en_planta"] and d["origen"] == "base"]
    baja = docentes[-1]
    pp.quitar_de_planta(record, pid, baja["id"])
    assert _carga_de(pp, record, pid, baja["id"]) is None
    assert pp.validaciones(record, pid)["informacion"]["planta"]["bajas"] == v0["informacion"]["planta"]["bajas"] + 1

    # Preliminar: aparece como advertencia (no bloquea) y como docente sin carga.
    (c_pre,) = _cuiles_libres(db_conn, 1)
    f_pre = _crear_pre(pp, record, pid, c_pre)["planta_id"]
    v1 = pp.validaciones(record, pid)
    assert v1["bloqueos"] == bloqueos_base  # una advertencia nunca bloquea
    assert f_pre in [x["planta_id"] for a in v1["advertencias"] if a["codigo"] == "PRELIMINAR_NO_VINCULADO"
                     for x in a["detalle"]]
    assert _carga_de(pp, record, pid, f_pre)["estado"] == "sin_carga"

    # Docencia: asignar el preliminar a una comisión con horario -> Carga lo refleja.
    c = _comision_con(_doc(pp, record, pid), lambda x: x["horarios"])
    assert c is not None
    pp.asignar_docente(record, pid, {"preperiodo_comision_id": c["id"], "planta_id": f_pre, "rol": "JTP"})
    k = _carga_de(pp, record, pid, f_pre)
    assert k["docencia"]["frente_comision"] > 0 and any(x["comision_id"] == c["id"]
                                                         for x in k["docencia"]["comisiones"])
    # Horario nuevo de la comisión -> más horas frente a comisión, sin recalcular.
    antes = k["docencia"]["frente_comision"]
    pp.crear_horario(record, pid, {"preperiodo_comision_id": c["id"], "dia": "Domingo",
                                   "hora_inicio": "08:00", "hora_fin": "10:00"})
    assert _carga_de(pp, record, pid, f_pre)["docencia"]["frente_comision"] == round(antes + 2, 2)

    # Proyecto vigente oficial (origen cronológico anterior) con un docente de la planta -> Carga Investigación.
    a = docentes[0]
    py_id = _proyecto(db_conn, "investigacion", ini - timedelta(days=365), fin + timedelta(days=365))
    _participa(db_conn, "investigacion", py_id, origen["id"], _con_guiones(a["cuil_clave"]), 5)
    ka = _carga_de(pp, record, pid, a["id"])
    assert any(x["proyecto_id"] == py_id for x in ka["investigacion"]["vigente"]["detalle"])

    # Proyecto estimado: sin participantes -> advertencia; con participante -> suma en Carga.
    prid = pp.crear_proyecto_estimado(record, pid, {"tipo": "extension", "nombre": "B10 integral"})[
        "proyecto_estimado_id"]
    assert any(a_["codigo"] == "PROYECTO_ESTIMADO_SIN_PARTICIPANTES" for a_ in pp.validaciones(record, pid)
               ["advertencias"])
    pp.asignar_participante_estimado(record, pid, {"proyecto_estimado_id": prid, "planta_id": a["id"],
                                                   "horas_estimadas": 4})
    assert _carga_de(pp, record, pid, a["id"])["extension"]["estimada"]["horas"] == 4
    # Resolución: no aprobado deja de computar y sale de "pendientes".
    pp.no_aprobar_proyecto_estimado(record, pid, prid)
    assert _carga_de(pp, record, pid, a["id"])["extension"]["estimada"]["horas"] == 0
    v2 = pp.validaciones(record, pid)
    assert v2["informacion"]["proyectos"]["resoluciones"]["no_aprobado"] == 1
    assert prid not in [x["proyecto_estimado_id"] for a_ in v2["advertencias"] if a_["codigo"] == "RESOLUCION_PENDIENTE"
                        for x in a_["detalle"]]
    # Consolidación institucional presente para los docentes en planta, y validación íntegra al final.
    assert all("institucional" in f for f in pp.carga(record, pid)["docentes"])
    assert v2["bloqueos"] == bloqueos_base and v2["advertencias"]
    # Ninguna tabla guarda totales derivados.
    with db_conn.cursor() as cur:
        cur.execute("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema='public' "
                    "AND table_name LIKE 'preperiodo%%' AND column_name ~ "
                    "'(capacidad|carga_total|carga_computable|utilizacion|saldo|sobrecarga|cobertura|conflict|"
                    "total_investigacion|total_extension|horas_computables|carga_institucional)'")
        # Solo datos de planificación / fotos del catálogo académico de la rama base (no cargas derivadas).
        assert sorted(cur.fetchall()) == [("preperiodo_comision_materias", "carga_total_snapshot"),
                                          ("preperiodo_oferta", "capacidad_comision")]


def test_bloque10_arquitectura_rutas_writers_y_cuil():
    from preperiodo.routes import router
    rutas = {p.split("/preperiodo", 1)[-1] for p in (getattr(x, "path", "") for x in router.routes)}
    assert "/validaciones" in rutas
    assert not [p for p in rutas if re.search(r"(^|/)(aprobar|cerrar|congelar|devolver|rechazar)(/|$)|materializ|"
                                              r"periodo-real", p)]
    # Ningún writer nuevo en el catálogo certificado; todos los de Preperíodo en NEXT_WRITER_NAMES.
    assert not [n for n in audit.WRITER_NAMES if n.startswith("preperiodo")]
    assert all(n.startswith("preperiodo.") for n in audit.NEXT_WRITER_NAMES)
    # La lista certificada de CUIL no cambia; la extensión de Preperíodo va aparte.
    assert len(IDENTIDAD.TABLAS_CUIL_V168) == 12 and not [t for t in IDENTIDAD.TABLAS_CUIL_V168 if "preperiodo" in t]
    fuente = (PREPERIODO_DIR / "validaciones.py").read_text(encoding="utf-8")
    assert "INSERT" not in fuente and "UPDATE" not in fuente and "audit" not in fuente
