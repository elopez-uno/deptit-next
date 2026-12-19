"""Reglas de negocio del Preperiodo.

El ambito de institucion/departamento se obtiene exclusivamente de la sesion.
Los ids de tenant nunca se aceptan desde el cliente.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from datetime import date, datetime
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Callable, Optional

from psycopg import Connection
from psycopg.errors import UniqueViolation

import pandas as pd

import audit
from auth import policy
from auth.service import AuthService, SessionRecord

from comisiones import rules as ComisionesRules
from designaciones.rules import (
    CARGOS,
    DEDICACIONES,
    HORAS_POR_DEDICACION,
    ORDEN_JERARQUICO_CARGOS_COMISION,
    TIPOS_DESIGNACION,
    es_funcion_no_docente,
    es_periodo_historico,
    fecha_fin_real_designacion_v269,
    horas_segun_dedicacion,
    normalizar_cargo_para_jerarquia,
    vigente_al_cierre_v269,
)
from docentes.rules import (
    clave_cuil,
    filtrar_por_texto,
    limpiar_cuil,
    normalizar_clave,
    problema_cuil,
    problema_email,
)
from periodos.repository import PeriodosRepository
from analisis.motor.ref.extracted_batch04.fechas import (
    fechas_periodo as _fechas_periodo,
)
from comisiones.lecturas import Lector as ComisionesLector
from comisiones.repository import ComisionesRepository
from comisiones.lecturas import _LectorComoUnidad
from comisiones.proyectos import _porcentaje_horas_no_lectivas_v148
from extension.lecturas import Lecturas as LecturasExtension
from extension.repository import ExtensionRepository
from investigacion.lecturas import Lecturas as LecturasInvestigacion
from investigacion import service as ServicioInvestigacion
from extension import service as ServicioExtension
from designaciones.repository import DesignacionesRepository
from investigacion.repository import InvestigacionRepository
from . import institucional as INST
from . import proyectos_estimados as PE
from . import proyectos_vigentes as PV
from . import validaciones as VALIDACIONES
from .carga import COMPONENTE_INCORPORADO, armar_carga
from .repository import PreperiodoRepository


log = logging.getLogger("deptit_next.preperiodo")


ACTION_READ = policy.Action(
    "preperiodo",
    policy.OP_READ,
    policy.SCOPE_DEPARTMENT,
)

ACTION_WRITE = policy.Action(
    "preperiodo",
    policy.OP_WRITE,
    policy.SCOPE_DEPARTMENT,
)


MSG_DB_READ = (
    "No se pudo leer la información del Preperíodo."
)

MSG_DB_WRITE = (
    "No se pudo registrar el cambio del Preperíodo."
)

MSG_INSTITUTIONAL = (
    "Seleccioná un departamento para trabajar con su Preperíodo."
)


class PreperiodoError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        error_class: str = "ValueError",
    ):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.error_class = error_class


@dataclass(frozen=True)
class Scope:
    institution_id: int
    department_id: int
    institution: dict
    department: dict


def _named(row: dict) -> dict:
    return {
        "id": int(row["id"]),
        "nombre": row.get("nombre"),
    }


def _period(row: Optional[dict]) -> Optional[dict]:
    if row is None:
        return None

    return {
        key: row.get(key)
        for key in (
            "id",
            "nombre",
            "anio",
            "semestre",
            "fecha_inicio",
            "fecha_fin",
            "estado",
            "observaciones",
        )
    }


def _preperiodo(row: Optional[dict]) -> Optional[dict]:
    if row is None:
        return None

    out = dict(row)

    for key in (
        "id",
        "institucion_id",
        "departamento_id",
        "anio_objetivo",
        "semestre_objetivo",
        "periodo_base_oferta_id",
        "periodo_base_planta_id",
        "lineas_oferta",
    ):
        if out.get(key) is not None:
            out[key] = int(out[key])

    for key in (
        "creado_en",
        "actualizado_en",
        "planta_generada_en",
    ):
        value = out.get(key)
        if value is not None and hasattr(value, "isoformat"):
            out[key] = value.isoformat()

    return out


def _oferta(row: dict) -> dict:
    out = dict(row)

    for key in (
        "id",
        "preperiodo_id",
        "materia_id",
        "matricula_historica",
        "matricula_estimada",
        "capacidad_comision",
        "comisiones_sugeridas",
        "comisiones_planificadas",
        "docentes_proyectados",
    ):
        if out.get(key) is not None:
            out[key] = int(out[key])

    if out.get("alumnos_por_comision") is not None:
        out["alumnos_por_comision"] = float(
            out["alumnos_por_comision"]
        )

    for key in (
        "creado_en",
        "actualizado_en",
    ):
        value = out.get(key)
        if value is not None and hasattr(value, "isoformat"):
            out[key] = value.isoformat()

    return out



def _planned_commission(row: dict) -> dict:
    out = dict(row)

    for key in (
        "id",
        "preperiodo_id",
        "materia_id",
        "opcion_curricular_id",
        "periodo_origen_id",
        "comision_origen_id",
        "periodo_origen_anio",
        "periodo_origen_semestre",
    ):
        if out.get(key) is not None:
            out[key] = int(out[key])

    for key in (
        "creado_en",
        "actualizado_en",
    ):
        value = out.get(key)
        if value is not None and hasattr(value, "isoformat"):
            out[key] = value.isoformat()

    out["materias"] = []
    return out


def _planned_materia(row: dict) -> dict:
    out = dict(row)

    for key in (
        "id",
        "preperiodo_comision_id",
        "materia_id",
        "carrera_id_snapshot",
    ):
        if out.get(key) is not None:
            out[key] = int(out[key])

    return out


def _planned_commissions(
    repo: PreperiodoRepository,
    preperiodo_id: int,
) -> list[dict]:
    commissions = [
        _planned_commission(row)
        for row in repo.planned_commissions(preperiodo_id)
    ]

    by_id = {
        int(row["id"]): row
        for row in commissions
    }

    for raw in repo.planned_commission_materias(preperiodo_id):
        materia = _planned_materia(raw)
        cid = int(materia["preperiodo_comision_id"])

        if cid in by_id:
            by_id[cid]["materias"].append(materia)

    return commissions


def _json_value(value):
    if value is None:
        return None

    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass

    if hasattr(value, "item"):
        try:
            value = value.item()
        except Exception:
            pass

    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass

    return value


def _df_records_json(df, columns=None) -> list[dict]:
    if df is None or df.empty:
        return []

    base = df.copy()

    if columns is not None:
        for col in columns:
            if col not in base.columns:
                base[col] = None

        base = base[columns]

    return [
        {
            str(key): _json_value(value)
            for key, value in row.items()
        }
        for row in base.to_dict(orient="records")
    ]


# ------------------------------------------------------------------
# Identidad conceptual de materias / comisiones
# ------------------------------------------------------------------

# Separador con el que Comisiones agrega carreras, escuelas y
# cuatrimestres de una materia unificada (deptit_join_unicos).
SEPARADOR_AGREGADO = " / "


def _valores_agregados(value: Any) -> list[str]:
    """Separa un valor agregado ("A / B") en sus elementos únicos."""
    text = ComisionesRules.limpiar_texto_tabla(value)

    if not text:
        return []

    out: list[str] = []

    for part in text.split(SEPARADOR_AGREGADO):
        part = part.strip()

        if part and part not in out:
            out.append(part)

    return out


def _carreras_de_escuela(
    lector: ComisionesLector,
    df_materias,
    escuela: str,
) -> set[str]:
    """Carreras de una escuela entre las materias disponibles.

    El agregado de una materia compartida ("Carrera A / Carrera B") no
    indica a qué escuela pertenece cada carrera; el detalle por plan sí.
    """
    ids_grupo: set[int] = set()

    for value in df_materias["materia_ids"].tolist():
        for part in str(value or "").split(","):
            part = part.strip()

            if part.isdigit():
                ids_grupo.add(int(part))

    carreras: set[str] = set()
    detalle = lector.materias_detalle()

    if detalle is not None and not detalle.empty:
        mids = pd.to_numeric(
            detalle["materia_id"],
            errors="coerce",
        )
        detalle = detalle[mids.isin(ids_grupo)]

        for carrera, escuela_fila in zip(
            detalle["carrera"].tolist(),
            detalle["escuela"].tolist(),
        ):
            carrera = ComisionesRules.limpiar_texto_tabla(carrera)
            escuela_fila = ComisionesRules.limpiar_texto_tabla(
                escuela_fila
            )

            if carrera and escuela_fila == escuela:
                carreras.add(carrera)

    if carreras:
        return carreras

    # Respaldo: carreras de las materias que pertenecen a la escuela.
    for carrera_agregada, escuela_agregada in zip(
        df_materias["carrera"].tolist(),
        df_materias["escuela"].tolist(),
    ):
        if escuela in _valores_agregados(escuela_agregada):
            carreras.update(_valores_agregados(carrera_agregada))

    return carreras


def _clave_materia(codigo: Any, asignatura: Any) -> str:
    return ComisionesRules.clave_materia_unica_codigo_nombre(
        codigo or "",
        asignatura or "",
    )


def _claves_conceptuales(
    vinculos: list[dict],
    codigo_principal: Any = None,
    asignatura_principal: Any = None,
) -> frozenset:
    """Materias conceptuales (código + nombre) que integran una comisión.

    Se deriva de los vínculos guardados/propuestos, de modo que no depende
    del ``materia_id`` concreto (canónico o histórico) de cada plan.
    """
    claves = {
        _clave_materia(
            row.get("codigo_snapshot"),
            row.get("asignatura_snapshot"),
        )
        for row in vinculos
        if (
            row.get("codigo_snapshot")
            or row.get("asignatura_snapshot")
        )
    }

    if not claves and (codigo_principal or asignatura_principal):
        claves.add(
            _clave_materia(
                codigo_principal,
                asignatura_principal,
            )
        )

    return frozenset(claves)


def _identidad_oferta(
    materia_id: Any,
    codigo: Any,
    asignatura: Any,
    materia_especifica: Any,
    clave_de: Optional[dict[int, str]],
) -> tuple[str, str]:
    """Identidad de una línea de oferta / de la materia principal de una
    comisión: GRUPO CONCEPTUAL oficial de su materia (el mismo que define
    Carrera/s, ver ``_grupos_conceptuales``) + opción específica (OE).

    Dos materias con igual código y nombre pero grupos distintos (p. ej.
    TSO en compartición específica: 972 y 1130) son identidades distintas.
    Solo si la materia no figura en los planes (o la agrupación no está
    disponible) se recurre a código + nombre.
    """
    clave = None

    if clave_de and materia_id is not None:
        try:
            clave = clave_de.get(int(materia_id))
        except (TypeError, ValueError):
            clave = None

    base = (
        f"GRUPO::{clave}"
        if clave is not None
        else f"CN::{_clave_materia(codigo, asignatura)}"
    )

    return (base, _clave_materia(materia_especifica or "", ""))


def _oferta_con_comisiones(
    offer_rows: list[dict],
    planned: list[dict],
    carreras: Optional[dict[int, dict]] = None,
    clave_de: Optional[dict[int, str]] = None,
) -> tuple[list[dict], int]:
    """Serializa la oferta con ``comisiones_planificadas`` derivado de las
    comisiones planificadas reales.

    Regla: cada comisión cuenta 1 (no por vínculos/carreras) en la(s)
    línea(s) del mismo grupo conceptual que su materia PRINCIPAL y, si es
    Optativa/Electiva, de su misma opción específica (``_identidad_oferta``).
    Las materias adicionales de una comisión multicódigo no suman en sus
    propias líneas. Si varias líneas pertenecen al mismo grupo conceptual,
    todas muestran el mismo total y ``lineas_misma_materia`` lo indica.

    Devuelve (filas, comisiones sin línea de oferta).
    """
    conteo: dict[tuple[str, str], int] = {}

    for commission in planned:
        key = _identidad_oferta(
            commission.get("materia_id"),
            commission.get("codigo_principal"),
            commission.get("asignatura_principal"),
            commission.get("materia_especifica"),
            clave_de,
        )
        conteo[key] = conteo.get(key, 0) + 1

    rows = [_oferta(row) for row in offer_rows]

    keys = [
        _identidad_oferta(
            row.get("materia_id"),
            row.get("codigo"),
            row.get("asignatura"),
            row.get("materia_especifica"),
            clave_de,
        )
        for row in rows
    ]

    lineas: dict[tuple[str, str], int] = {}

    for key in keys:
        lineas[key] = lineas.get(key, 0) + 1

    for row, key in zip(rows, keys):
        planned_count = conteo.get(key, 0)
        estimated = row.get("matricula_estimada")

        row["comisiones_planificadas"] = planned_count
        row["alumnos_por_comision"] = (
            round(float(estimated) / planned_count, 1)
            if estimated is not None and planned_count > 0
            else None
        )
        row["lineas_misma_materia"] = lineas[key]

        info_carreras = (carreras or {}).get(int(row["id"])) or {}
        row["carreras"] = list(info_carreras.get("carreras") or [])
        row["carreras_fuente"] = info_carreras.get("fuente")

    sin_linea = sum(
        count
        for key, count in conteo.items()
        if key not in lineas
    )

    return rows, sin_linea


def _grupos_conceptuales(detalle) -> tuple[dict, dict]:
    """Agrupa las materias por plan con la MISMA clave conceptual que la
    unificación oficial de Comisiones (``Lector._unificadas_y_mapa``:
    ``clave_materia_conceptual_v137``, que respeta el modo de compartición
    AUTO / ESPECIFICA / SELECCIONADA), sin pagar el costo de la unificación
    completa en cada lectura del detalle.

    Devuelve (clave por materia_id, filas por clave).
    """
    if detalle is None or detalle.empty:
        return {}, {}

    df = detalle.copy()

    for col, default in (
        ("codigo", ""),
        ("asignatura", ""),
        ("carrera", ""),
        ("estado_materia", ""),
        ("comparticion_modo", ""),
        ("comparticion_grupo", ""),
        ("en_plan", 1),
    ):
        if col not in df.columns:
            df[col] = default

    for col in ("codigo", "asignatura", "carrera", "estado_materia"):
        df[col] = df[col].apply(ComisionesRules.limpiar_texto_tabla)

    df["comparticion_modo"] = df["comparticion_modo"].apply(
        ComisionesRules.normalizar_modo_comparticion_v137
    )
    df["comparticion_grupo"] = (
        df["comparticion_grupo"].fillna("").astype(str).str.strip()
    )
    df["en_plan"] = (
        pd.to_numeric(df["en_plan"], errors="coerce").fillna(1).astype(int)
    )
    df["_mid"] = pd.to_numeric(df["materia_id"], errors="coerce")
    df = df.dropna(subset=["_mid"]).copy()
    df["_mid"] = df["_mid"].astype(int)
    df["materia_id"] = df["_mid"]

    estado = (
        df["estado_materia"].fillna("Activa").astype(str).str.strip()
        .replace("", "Activa").str.lower()
    )
    df["_vigente"] = (df["en_plan"] == 1) & estado.eq("activa")
    df["_clave"] = df.apply(
        ComisionesRules.clave_materia_conceptual_v137,
        axis=1,
    )

    clave_de = dict(zip(df["_mid"].tolist(), df["_clave"].tolist()))
    filas: dict[str, list[dict]] = {}

    for row in df[["_mid", "_clave", "carrera", "_vigente"]].to_dict(
        orient="records"
    ):
        filas.setdefault(row["_clave"], []).append(row)

    return clave_de, filas


def _carreras_de_grupo(filas: list[dict]) -> list[str]:
    """Carreras de las materias vigentes del grupo; si el grupo no tiene
    ninguna vigente, las históricas (igual criterio que la unificación)."""
    vigentes = [row for row in filas if row["_vigente"]]
    base = vigentes or filas

    return sorted({row["carrera"] for row in base if row["carrera"]})


def _carreras_por_linea(
    lector: ComisionesLector,
    clave_de: dict,
    filas: dict,
    offer_rows: list[dict],
) -> dict[int, dict]:
    """Carrera/s de cada línea de oferta.

    Cada línea nace de la clave de inscriptos ``(materia_id, opción)`` del
    período base, por lo que su ``materia_id`` identifica una materia
    conceptual concreta (no solo un código/nombre: en modo ESPECIFICA dos
    materias con el mismo código son líneas distintas, p. ej. TSO).

    - Normal: carreras de los planes que integran esa materia conceptual.
    - Optativa/Electiva con opción específica: carreras de los planes del
      espacio en los que esa opción está habilitada; si no se puede
      resolver la opción, las del espacio.
    """
    opciones_cache: dict[str, Any] = {}
    out: dict[int, dict] = {}

    for row in offer_rows:
        mid = row.get("materia_id")
        clave = clave_de.get(int(mid)) if mid is not None else None

        if clave is None:
            out[int(row["id"])] = {"carreras": [], "fuente": None}
            continue

        grupo = filas.get(clave, [])
        carreras = _carreras_de_grupo(grupo)
        fuente = "plan_de_estudios"

        especifica = ComisionesRules.limpiar_texto_tabla(
            row.get("materia_especifica")
        )
        tipo = ComisionesRules.tipo_espacio_curricular_v120(
            row.get("codigo") or "",
            row.get("asignatura") or "",
        )

        if especifica and tipo:
            if tipo not in opciones_cache:
                opciones_cache[tipo] = lector.repo.materias().opciones(
                    tipo,
                    None,
                )

            opciones = opciones_cache[tipo]
            ids_opcion = []

            if opciones is not None and not opciones.empty:
                buscado = _clave_materia(especifica, "")
                ids_opcion = [
                    int(op_id)
                    for op_id, nombre in zip(
                        opciones["id"].tolist(),
                        opciones["nombre"].tolist(),
                    )
                    if _clave_materia(nombre, "") == buscado
                ]

            # Solo si la opción se identifica sin ambigüedad.
            if len(ids_opcion) == 1:
                vinculos = lector.vinculos_opciones_lote_v127(
                    ids_opcion,
                    solo_vigentes=True,
                )
                ids_grupo = {r["_mid"] for r in grupo}

                if vinculos is not None and not vinculos.empty:
                    mids = pd.to_numeric(
                        vinculos["materia_id"],
                        errors="coerce",
                    )
                    habilitadas = sorted(
                        {
                            ComisionesRules.limpiar_texto_tabla(carrera)
                            for carrera in vinculos[
                                mids.isin(ids_grupo)
                            ]["carrera"].tolist()
                            if ComisionesRules.limpiar_texto_tabla(carrera)
                        }
                    )

                    if habilitadas:
                        carreras = habilitadas
                        fuente = "opcion_curricular"

        out[int(row["id"])] = {
            "carreras": carreras,
            "fuente": fuente,
        }

    return out


def _oferta_conceptual_segura(
    conn,
    scope: "Scope",
    offer_rows: list[dict],
) -> tuple[dict[int, str], dict[int, dict]]:
    """Agrupación conceptual (una sola vez por lectura) y Carrera/s por línea.

    Devuelve (clave conceptual por materia_id, carreras por línea). La misma
    ``clave_de`` se usa para Carrera/s y para el conteo de comisiones
    planificadas / ``lineas_misma_materia``.

    Corre en un SAVEPOINT: si falla, la oferta se devuelve igual (sin
    carreras y contando por código + nombre) y la transacción principal
    sigue viva.
    """
    try:
        with conn.transaction():
            lector = ComisionesLector(
                ComisionesRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                ),
                date.today(),
            )

            clave_de, filas = _grupos_conceptuales(
                lector.materias_detalle()
            )

            carreras = (
                _carreras_por_linea(
                    lector,
                    clave_de,
                    filas,
                    offer_rows,
                )
                if offer_rows
                else {}
            )

            return clave_de, carreras
    except Exception as exc:
        log.warning(
            "preperiodo: agrupación conceptual de oferta no disponible: %s",
            type(exc).__name__,
        )
        return {}, {}


def _materia_canonica(
    lector: ComisionesLector,
    materia_id: Any,
    ids_disponibles: set[int],
) -> Optional[int]:
    """Representante unificado vigente de una materia.

    Devuelve el mismo id si ya es canónico, el representante
    (``materia_id_unificada``) si la materia pertenece a un grupo con un
    representante disponible, o ``None`` si no hay equivalente vigente.
    """
    try:
        mid = int(materia_id)
    except (TypeError, ValueError):
        return None

    if mid in ids_disponibles:
        return mid

    info = lector.materia_comision(mid) or {}

    try:
        rep = int(
            info.get("materia_id_unificada")
            or info.get("materia_id")
        )
    except (TypeError, ValueError):
        return None

    return rep if rep in ids_disponibles else None


def _ids_materias_disponibles(df_materias) -> set[int]:
    if df_materias is None or df_materias.empty:
        return set()

    return set(
        pd.to_numeric(
            df_materias["materia_id"],
            errors="coerce",
        )
        .dropna()
        .astype(int)
        .tolist()
    )


def _catalogos(conn, scope: "Scope") -> dict:
    """Catálogos oficiales de Comisiones para turno / sede / modalidad."""
    sedes: list = []

    try:
        # SAVEPOINT: un fallo de lectura de sedes no aborta la
        # transacción de la lectura principal.
        with conn.transaction():
            sedes = list(
                ComisionesLector(
                    ComisionesRepository(
                        conn,
                        scope.institution_id,
                        scope.department_id,
                    ),
                    date.today(),
                ).opciones_sedes_comision()
            )
    except Exception as exc:
        log.warning(
            "preperiodo: catalogo de sedes no disponible: %s",
            type(exc).__name__,
        )
        sedes = list(
            ComisionesRules.opciones_sedes_comision([])
        )

    return {
        "turnos": list(ComisionesRules.TURNOS_COMISION),
        "sedes": sedes,
        "modalidades": list(
            ComisionesRules.MODALIDADES_COMISION
        ),
    }


# ------------------------------------------------------------------
# Planta docente: derivaciones puras (sin base de datos)
# ------------------------------------------------------------------

MOVIMIENTO_RENOVACION = "renovacion"
MOVIMIENTO_BAJA = "baja"
MOVIMIENTO_ALTA = "alta"
MOVIMIENTO_ALTA_DESCARTADA = "alta_descartada"


def movimiento_planta(origen: Any, en_planta: Any) -> str:
    """Movimiento estimado DERIVADO (nunca elegido por el usuario).

    - base + en planta      -> Renovación estimada
    - base + fuera          -> Baja estimada
    - alta + en planta      -> Alta estimada
    - alta + fuera          -> Alta descartada (no integra la planta)
    """
    if origen == "base":
        return MOVIMIENTO_RENOVACION if en_planta else MOVIMIENTO_BAJA

    if origen == "alta":
        return MOVIMIENTO_ALTA if en_planta else MOVIMIENTO_ALTA_DESCARTADA

    raise ValueError(f"origen de planta desconocido: {origen!r}")


def fechas_periodo_objetivo(anio: Any, semestre: Any) -> tuple[date, date]:
    """Fechas del periodo objetivo con la regla de Periodos
    (``fechas_periodo``: 1 = 01/01-31/07, 2 = 01/08-31/12)."""
    inicio, fin = _fechas_periodo(anio, semestre)
    return date.fromisoformat(inicio), date.fromisoformat(fin)


def designacion_vigente(
    row: dict,
    dia: date,
    periodo_historico: bool,
) -> bool:
    """Vigencia REAL de una designación en ``dia`` con las reglas oficiales.

    - Fechas, suspensión y finalización efectiva: ``vigente_al_cierre_v269``
      (Designaciones): suspendida = no vigente; ``fecha_desde`` posterior =
      todavía no vigente; fin real (efectiva > prevista > hasta) anterior =
      finalizada.
    - Estado: en un período NO histórico manda además el estado actual
      (``Activa``), igual que la foto oficial ``filtrar_foto_v183`` y el
      plantel; una ``Finalizada`` del período en curso es una baja real
      aunque no tenga fecha efectiva. En un período histórico el estado
      ``Finalizada`` puede ser el cierre técnico, que NO es un fin
      (``integraciones/resumen_horas.fin_real``): ahí deciden las fechas.
    """
    if not periodo_historico and _texto(row.get("estado")).upper() != "ACTIVA":
        return False

    return bool(vigente_al_cierre_v269(row, dia))


def _texto(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return " ".join(str(value).split())


def _horas(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if pd.isna(number) else number


def identidades_por_cuil(rows: list[dict]) -> dict[str, dict]:
    """Primera ficha por CUIL (las filas llegan con la ficha local primero,
    como ``DOCENTES_INST_V234_SQL``)."""
    out: dict[str, dict] = {}
    for row in rows:
        key = clave_cuil(row.get("cuil"))
        if key and key not in out:
            out[key] = row
    return out


def agrupar_planta_base(
    designaciones: list[dict],
    identidades: dict[str, dict],
) -> list[dict]:
    """Agrupa las designaciones activas por docente (CUIL por dígitos).

    CUIL visible y nombre: ficha maestra (local primero, luego
    institucional) o, si no existe, el CUIL de la designación, igual que
    ``_docentes_propios_v234``.
    """
    grupos: dict[str, dict] = {}

    for row in designaciones:
        key = clave_cuil(row.get("cuil"))
        if not key:
            continue

        grupo = grupos.get(key)
        if grupo is None:
            ident = identidades.get(key) or {}
            cuil_des = _texto(row.get("cuil")) or key
            cuil = _texto(ident.get("cuil")) or cuil_des
            grupo = {
                "cuil": cuil,
                "cuil_clave": key,
                "nombre": _texto(ident.get("nombre_completo")) or cuil,
                "con_ficha": bool(ident),
                "designaciones": [],
            }
            grupos[key] = grupo

        grupo["designaciones"].append(row)

    return sorted(
        grupos.values(),
        key=lambda g: (g["nombre"].casefold(), g["cuil_clave"]),
    )


def _es_concursada(tipo: Any) -> bool:
    return _texto(tipo).upper() == "CONCURSADO"


def designacion_planta(row: dict, inicio_objetivo: Optional[date]) -> dict:
    """Designación de la planta con sus valores efectivos
    (``COALESCE(proyectado, foto)``) y la marca derivada de vencimiento.

    ``vence_antes_objetivo``: concursada cuyo fin real es anterior al inicio
    del periodo objetivo. La cascada de creación de periodo
    (``copiar_designaciones_periodo``) no la trasladaría.
    """
    cargo = _texto(row.get("cargo_proyectado")) or _texto(row.get("cargo"))
    dedicacion = (
        _texto(row.get("dedicacion_proyectada"))
        or _texto(row.get("dedicacion"))
    )
    tipo = (
        _texto(row.get("tipo_designacion_proyectado"))
        or _texto(row.get("tipo_designacion"))
    )
    horas = (
        _horas(row.get("horas_proyectadas"))
        if row.get("horas_proyectadas") is not None
        else _horas(row.get("horas"))
    )
    fin_real = fecha_fin_real_designacion_v269(row)
    cambio = row.get("origen") == "base" and any(
        row.get(k) is not None
        for k in (
            "cargo_proyectado",
            "dedicacion_proyectada",
            "horas_proyectadas",
            "tipo_designacion_proyectado",
        )
    )

    return {
        "id": int(row["id"]),
        "origen": row.get("origen"),
        "designacion_id": (
            int(row["designacion_id"])
            if row.get("designacion_id") is not None
            else None
        ),
        "cargo": cargo,
        "dedicacion": dedicacion,
        "horas": horas,
        "tipo_designacion": tipo,
        "ad_honorem": _texto(row.get("ad_honorem")) or "No",
        "funcion_no_docente": bool(row.get("funcion_no_docente")),
        "texto_funcion_no_docente": _texto(
            row.get("texto_funcion_no_docente")
        ),
        "numero_resolucion": _texto(row.get("numero_resolucion")),
        "fecha_desde": _texto(row.get("fecha_desde")),
        "fecha_fin_real": fin_real.isoformat() if fin_real else "",
        "cambio_proyectado": cambio,
        "foto": (
            {
                "cargo": _texto(row.get("cargo")),
                "dedicacion": _texto(row.get("dedicacion")),
                "horas": _horas(row.get("horas")),
                "tipo_designacion": _texto(row.get("tipo_designacion")),
            }
            if row.get("origen") == "base"
            else None
        ),
        "vence_antes_objetivo": bool(
            inicio_objetivo is not None
            and _es_concursada(tipo)
            and fin_real is not None
            and fin_real < inicio_objetivo
        ),
    }


def _orden_cargo(cargo: str) -> int:
    canon = normalizar_cargo_para_jerarquia(cargo) or cargo
    try:
        return ORDEN_JERARQUICO_CARGOS_COMISION.index(canon)
    except ValueError:
        return len(ORDEN_JERARQUICO_CARGOS_COMISION)


def designacion_oficial_capacidad(x: dict, origen: str, fuente: str) -> dict:
    """Designación OFICIAL (vigente) como entrada de capacidad: préstamos
    (Bloque 5) y referencia oficial institucional (Bloque 8)."""
    return {
        "id": int(x["id"]),
        "origen": origen,
        "fuente": fuente,
        "departamento_id": x.get("departamento_id"),
        "departamento": _texto(x.get("departamento")),
        "cargo": _texto(x.get("cargo")),
        "dedicacion": _texto(x.get("dedicacion")),
        "tipo_designacion": _texto(x.get("tipo_designacion")),
        "horas": _horas(x.get("horas")),
        "funcion_no_docente": es_funcion_no_docente(x.get("funcion_no_docente")),
        "fecha_desde": _texto(x.get("fecha_desde")),
        "fecha_fin_real": (
            f.isoformat() if (f := fecha_fin_real_designacion_v269(x)) else ""
        ),
        "cambio_proyectado": False,
    }


def docente_planta(row: dict, designaciones: list[dict]) -> dict:
    docencia = [d for d in designaciones if not d["funcion_no_docente"]]
    no_docente = [d for d in designaciones if d["funcion_no_docente"]]
    cargos = sorted(
        {d["cargo"] for d in docencia if d["cargo"]},
        key=lambda c: (_orden_cargo(c), c),
    )

    return {
        "id": int(row["id"]),
        "cuil": _texto(row.get("cuil")),
        "cuil_clave": _texto(row.get("cuil_clave")),
        "nombre": _texto(row.get("nombre_snapshot")) or _texto(row.get("cuil")),
        "origen": row.get("origen"),
        "en_planta": bool(row.get("en_planta")),
        "tipo_alta": row.get("tipo_alta"),
        "departamento_origen": _texto(row.get("departamento_origen_nombre")),
        # Identidad de la fila: preliminar (persona aún no existente en la
        # base maestra) o institucional (incluye preliminares ya vinculados).
        "identidad": (
            "preliminar" if row.get("tipo_alta") == "nuevo" else "institucional"
        ),
        "preliminar": (
            {
                "id": int(row["preliminar_id"]),
                "apellido": _texto(row.get("preliminar_apellido")),
                "nombres": _texto(row.get("preliminar_nombres")),
                "email": _texto(row.get("preliminar_email")),
                "observaciones": _texto(row.get("preliminar_observaciones")),
                "vinculado": row.get("tipo_alta") == "existente",
            }
            if row.get("preliminar_id") is not None
            else None
        ),
        "movimiento": movimiento_planta(row.get("origen"), row.get("en_planta")),
        "cargos": cargos,
        "horas_docencia": round(sum(d["horas"] for d in docencia), 2),
        # Horas de la foto (planta actual/base), sin cambios proyectados.
        "horas_docencia_foto": round(
            sum(d["foto"]["horas"] for d in docencia if d.get("foto")), 2
        ),
        "horas_funcion_no_docente": round(sum(d["horas"] for d in no_docente), 2),
        "solo_funcion_no_docente": bool(designaciones) and not docencia,
        "vence_antes_objetivo": any(d["vence_antes_objetivo"] for d in docencia),
        "observaciones": _texto(row.get("observaciones")),
        "designaciones": designaciones,
    }


def catalogos_designacion() -> dict:
    """Catálogos oficiales de Designaciones para designaciones proyectadas."""
    return {
        "cargos": list(CARGOS),
        "dedicaciones": list(DEDICACIONES),
        "tipos_designacion": list(TIPOS_DESIGNACION),
        "horas_por_dedicacion": dict(HORAS_POR_DEDICACION),
    }


def resumen_planta(docentes: list[dict]) -> dict:
    cuenta = {
        MOVIMIENTO_RENOVACION: 0,
        MOVIMIENTO_BAJA: 0,
        MOVIMIENTO_ALTA: 0,
        MOVIMIENTO_ALTA_DESCARTADA: 0,
    }
    horas_base = 0.0
    horas_proyectadas = 0.0

    for d in docentes:
        cuenta[d["movimiento"]] += 1
        if d["origen"] == "base":
            horas_base += d["horas_docencia_foto"]
        if d["en_planta"]:
            horas_proyectadas += d["horas_docencia"]

    return {
        "base": cuenta[MOVIMIENTO_RENOVACION] + cuenta[MOVIMIENTO_BAJA],
        "renovaciones": cuenta[MOVIMIENTO_RENOVACION],
        "bajas": cuenta[MOVIMIENTO_BAJA],
        "altas": cuenta[MOVIMIENTO_ALTA],
        "altas_descartadas": cuenta[MOVIMIENTO_ALTA_DESCARTADA],
        "proyectada": cuenta[MOVIMIENTO_RENOVACION] + cuenta[MOVIMIENTO_ALTA],
        "preliminares": sum(
            1 for d in docentes if d["en_planta"] and d.get("identidad") == "preliminar"
        ),
        "horas_docencia_base": round(horas_base, 2),
        "horas_docencia_proyectada": round(horas_proyectadas, 2),
    }


def _anterior_o_igual(periodo: Optional[dict], anio: int, semestre: int) -> bool:
    try:
        return (int(periodo["anio"]), int(periodo["semestre"])) >= (anio, semestre)
    except (TypeError, ValueError, KeyError):
        return False



# ------------------------------------------------------------------
# Planta docente: candidatos para Altas estimadas (Bloque 2)
# ------------------------------------------------------------------

MODALIDADES_ALTA = ("existente", "prestamo")
ESTADO_DOCENTE_FALLECIDO = "FALLECIDO"
MIN_CARACTERES_CANDIDATO = 3
MAX_CANDIDATOS = 30

# Mismos textos que Docentes (``docentes/service.py``) para la regla de
# préstamo: un CUIL propio del departamento no puede incorporarse prestado.
MSG_PRESTAMO_PROPIO_LOCAL = (
    "Este CUIL ya está registrado como docente propio en el departamento "
    "actual: no puede incorporarse como prestado."
)
MSG_PRESTAMO_SIN_ORIGEN = (
    "No tiene una designación docente vigente en otro departamento (con su "
    "ficha activa allí) para el período equivalente."
)
MSG_FALLECIDO = "La ficha del docente figura como Fallecido."


def evaluar_candidato(
    cuil_clave: str,
    fichas: list[dict],
    designaciones: list[dict],
    departamento_actual: int,
    hoy: date,
) -> dict:
    """Elegibilidad de un docente EXISTENTE para una Alta estimada.

    Reglas reutilizadas (no se inventan reglas nuevas):

    - Alta propia: cualquier ficha de la base maestra institucional, salvo
      fallecidos. Requiere designación estimada (cargo, dedicación, tipo).
    - Alta en préstamo, como el alta de docente prestado de Docentes y la
      lista de docentes para comisiones (v162/v174):
        * ficha ``Activo`` en el departamento de origen (``PRESTABLES_SQL``);
        * la ficha local, si existe, no es ``Propio`` (``MSG_PROPIO_LOCAL``);
        * designación docente realmente vigente en ese departamento para el
          período equivalente (``CUILES_DOCENTE_ACTIVA_INST_SQL`` + vigencia
          real ``designacion_vigente``).
    """
    local = next(
        (f for f in fichas if f.get("departamento_id") == departamento_actual),
        None,
    )
    principal = local or (fichas[0] if fichas else {})
    fallecido = any(
        _texto(f.get("estado")).upper() == ESTADO_DOCENTE_FALLECIDO
        for f in fichas
    )

    vigentes = [
        d
        for d in designaciones
        if not es_funcion_no_docente(d.get("funcion_no_docente"))
        and designacion_vigente(
            d,
            hoy,
            _texto(d.get("periodo_estado")).casefold() == "cerrado",
        )
    ]

    activas_otro = {
        f.get("departamento_id"): _texto(f.get("departamento"))
        for f in fichas
        if f.get("departamento_id") != departamento_actual
        and _texto(f.get("estado")) == "Activo"
    }
    origenes = sorted(
        (
            {"id": int(dep), "nombre": activas_otro[dep]}
            for dep in {d.get("departamento_id") for d in vigentes}
            if dep in activas_otro and dep is not None
        ),
        key=lambda o: o["nombre"],
    )

    advertencias = []
    if local is None:
        advertencias.append(
            "No tiene ficha en este departamento: deberá crearse al "
            "materializar la propuesta."
        )
    elif _texto(local.get("estado")) not in ("", "Activo"):
        advertencias.append(
            f"La ficha local figura '{_texto(local.get('estado'))}'."
        )

    tipo_local = _texto((local or {}).get("tipo_docente")) or None

    if fallecido:
        motivo_prestamo = MSG_FALLECIDO
    elif tipo_local is not None and tipo_local != "Prestado":
        motivo_prestamo = MSG_PRESTAMO_PROPIO_LOCAL
    elif not origenes:
        motivo_prestamo = MSG_PRESTAMO_SIN_ORIGEN
    else:
        motivo_prestamo = None

    return {
        "cuil": _texto(principal.get("cuil")) or cuil_clave,
        "cuil_clave": cuil_clave,
        "nombre": _texto(principal.get("nombre_completo")) or cuil_clave,
        "fichas": [
            {
                "departamento": _texto(f.get("departamento")),
                "estado": _texto(f.get("estado")),
                "tipo_docente": _texto(f.get("tipo_docente")),
                "local": f.get("departamento_id") == departamento_actual,
            }
            for f in fichas
        ],
        "designaciones_vigentes": [
            {
                "departamento": _texto(d.get("departamento")),
                "cargo": _texto(d.get("cargo")),
                "dedicacion": _texto(d.get("dedicacion")),
                "horas": _horas(d.get("horas")),
                "local": d.get("departamento_id") == departamento_actual,
            }
            for d in vigentes
        ],
        "existente": {
            "puede": not fallecido,
            "motivo": MSG_FALLECIDO if fallecido else None,
        },
        "prestamo": {
            "puede": motivo_prestamo is None,
            "motivo": motivo_prestamo,
            "origenes": origenes,
        },
        "advertencias": advertencias,
    }


def _mismo_valor(propuesto: str, foto: Any, campo: str) -> bool:
    actual = _texto(foto)
    if campo == "cargo":
        actual = normalizar_cargo_para_jerarquia(actual) or actual
    return propuesto.casefold() == actual.casefold()


def cambio_designacion(
    foto: dict,
    cargo: str,
    dedicacion: str,
    tipo_designacion: str,
) -> dict:
    """Cambio proyectado de una designación de la base (D6).

    Cada campo vacío o igual a la foto queda en NULL (sin cambio, nada
    redundante). Las horas se derivan de la dedicación proyectada con la
    regla oficial ``horas_segun_dedicacion``.
    """
    valores = {
        "cargo": cargo,
        "dedicacion": dedicacion,
        "tipo_designacion": tipo_designacion,
    }
    out = {
        campo: (
            None
            if not valor or _mismo_valor(valor, foto.get(campo), campo)
            else valor
        )
        for campo, valor in valores.items()
    }
    out["horas"] = (
        float(horas_segun_dedicacion(out["dedicacion"], foto.get("horas")))
        if out["dedicacion"] is not None
        else None
    )
    return out



# ------------------------------------------------------------------
# Planta docente: docentes preliminares (Bloque 3)
# ------------------------------------------------------------------

MSG_EMAIL_VACIO = "Sin email de contacto."
MSG_HOMONIMO = (
    "Existe otra persona con nombre similar. Verificá que el CUIL sea correcto."
)


def _nombre_normalizado(valor: Any) -> str:
    """``normalizar_clave`` de Docentes + sin tildes ni signos, para comparar
    nombres (nunca como identidad)."""
    texto = unicodedata.normalize("NFKD", normalizar_clave(valor))
    texto = "".join(ch for ch in texto if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^A-Z0-9 ]+", " ", texto).split())


def nombre_similar(apellido: Any, nombres: Any, otro_nombre_completo: Any) -> bool:
    """Coincidencia de nombre (advertencia de homónimo, no identidad):
    mismas palabras en cualquier orden, o mismo apellido + mismo primer
    nombre."""
    ap = _nombre_normalizado(apellido).split()
    no = _nombre_normalizado(nombres).split()
    otro = set(_nombre_normalizado(otro_nombre_completo).split())
    if not ap or not no or not otro:
        return False
    if set(ap) | set(no) == otro:
        return True
    return set(ap) <= otro and no[0] in otro


def posibles_homonimos(
    apellido: Any,
    nombres: Any,
    cuil_clave: str,
    fichas: list[dict],
    preliminares: list[dict],
    excluir_preliminar_id: Optional[int] = None,
) -> list[dict]:
    """Personas con nombre similar y OTRO CUIL en la base maestra
    institucional y entre los preliminares del Preperíodo."""
    out: list[dict] = []
    vistos: set[tuple[str, str]] = set()

    for f in fichas:
        k = clave_cuil(f.get("cuil"))
        if not k or k == cuil_clave or ("base", k) in vistos:
            continue
        if nombre_similar(apellido, nombres, f.get("nombre_completo")):
            vistos.add(("base", k))
            out.append({
                "nombre": _texto(f.get("nombre_completo")),
                "cuil": _texto(f.get("cuil")),
                "origen": "base_maestra",
            })

    for p in preliminares:
        if excluir_preliminar_id is not None and int(p["id"]) == excluir_preliminar_id:
            continue
        k = _texto(p.get("cuil_clave"))
        if k == cuil_clave or ("pre", k) in vistos:
            continue
        completo = f"{_texto(p.get('apellido'))} {_texto(p.get('nombres'))}"
        if nombre_similar(apellido, nombres, completo):
            vistos.add(("pre", k))
            out.append({
                "nombre": f"{_texto(p.get('apellido'))}, {_texto(p.get('nombres'))}",
                "cuil": _texto(p.get("cuil")),
                "origen": "preliminar",
            })

    return out



# ------------------------------------------------------------------
# Docencia proyectada: derivaciones puras (Bloque 4)
# ------------------------------------------------------------------

ESTADO_ASIGNACION_ACTIVA = "activa"
ESTADO_ASIGNACION_QUITADA = "quitada"
ESTADO_ASIGNACION_FUERA = "inactiva_fuera_de_planta"

FUENTE_HORARIO_PERSONALIZADO = "horario_personalizado"
FUENTE_HORARIO_COMISION = "horario_comision"
FUENTE_CARGA_SEMANAL = "carga_semanal"
FUENTE_SIN_DATO = "sin_dato"


def normalizar_franja(dia: Any, hora_inicio: Any, hora_fin: Any) -> dict:
    """Franja horaria con las reglas de Comisiones: día del catálogo
    ``DIAS_SEMANA`` (``normalizar_dia_v95``), horas ``HH:MM`` y horas de la
    franja con ``calcular_horas_desde_texto``. Igual que en Comisiones
    (``agregar_horario``), una franja cuyo fin es anterior al inicio cruza
    la medianoche y es válida; solo se rechaza la de cero horas."""
    dia_n = ComisionesRules.normalizar_dia_v95(dia)
    if dia_n not in ComisionesRules.DIAS_SEMANA:
        raise PreperiodoError(
            422, "INVALID_HORARIO", "El día del horario no es válido."
        )

    horas_txt = []
    for valor in (hora_inicio, hora_fin):
        txt = ComisionesRules.hora_texto_v95(valor)
        try:
            horas_txt.append(datetime.strptime(txt, "%H:%M").strftime("%H:%M"))
        except ValueError:
            raise PreperiodoError(
                422,
                "INVALID_HORARIO",
                "Las horas deben tener el formato HH:MM.",
            ) from None

    hi, hf = horas_txt
    horas = float(ComisionesRules.calcular_horas_desde_texto(hi, hf) or 0)
    if horas <= 0:
        raise PreperiodoError(
            422,
            "INVALID_HORARIO",
            "El horario no es válido. Revisá las horas.",
        )

    return {
        "dia": dia_n,
        "hora_inicio": hi,
        "hora_fin": hf,
        "horas": horas,
    }


def roles_desde_cargos(cargos: list[Any]) -> list[str]:
    """Roles de comisión desde los cargos, como ``roles_docente_periodo``
    (v233): cargo canónico (``normalizar_cargo_para_jerarquia``), sin
    repetidos, ordenados por la jerarquía oficial."""
    roles: list[str] = []
    for cargo in cargos:
        rol = normalizar_cargo_para_jerarquia(cargo) or _texto(cargo)
        if rol and rol not in roles:
            roles.append(rol)
    return sorted(roles, key=lambda r: (_orden_cargo(r), r))


def rol_asignacion(roles: list[str], rol_elegido: Any) -> dict:
    """Regla de ``ComisionesService._rol``: un rol -> automático; varios ->
    uno de ellos (si no se eligió, el primero por jerarquía); ninguno ->
    catálogo ``ROLES_DOCENTE_COMISION`` (requiere elección)."""
    elegido = _texto(rol_elegido)
    if len(roles) == 1:
        return {"rol": roles[0], "modo": "unico", "opciones": roles}
    if roles:
        if elegido in roles:
            return {"rol": elegido, "modo": "elegido", "opciones": roles}
        return {"rol": roles[0], "modo": "jerarquia", "opciones": roles}
    catalogo = list(ComisionesRules.ROLES_DOCENTE_COMISION)
    if elegido in catalogo:
        return {"rol": elegido, "modo": "elegido", "opciones": catalogo}
    return {"rol": "", "modo": "sin_rol", "opciones": catalogo}


def _horas_unicas(franjas: list[dict]) -> float:
    if not franjas:
        return 0.0
    return float(
        ComisionesRules.calcular_horas_unicas_desde_horarios_df(pd.DataFrame(franjas))
        or 0
    )


def horas_asignacion(
    personalizados: list[dict],
    horarios_comision: list[dict],
    carga_semanal: Optional[float],
) -> dict:
    """Horas frente a comisión de una asignación (prioridad acordada):
    1) horario estimado personalizado; 2) horario estimado de la comisión;
    3) carga semanal académica (fallback explícito). Horas únicas sin
    superposición (``calcular_horas_unicas_desde_horarios_df``)."""
    if personalizados:
        return {"horas": round(_horas_unicas(personalizados), 2),
                "fuente": FUENTE_HORARIO_PERSONALIZADO}
    if horarios_comision:
        return {"horas": round(_horas_unicas(horarios_comision), 2),
                "fuente": FUENTE_HORARIO_COMISION}
    if carga_semanal is not None and carga_semanal > 0:
        return {"horas": round(float(carga_semanal), 2), "fuente": FUENTE_CARGA_SEMANAL}
    return {"horas": 0.0, "fuente": FUENTE_SIN_DATO}


def estado_asignacion(quitada: Any, en_planta: Any) -> str:
    """Activa = comisión existente (la fila existe) + docente en planta +
    no quitada manualmente. La inactividad por Baja se DERIVA."""
    if quitada:
        return ESTADO_ASIGNACION_QUITADA
    if not en_planta:
        return ESTADO_ASIGNACION_FUERA
    return ESTADO_ASIGNACION_ACTIVA


def _numero(valor: Any) -> Optional[float]:
    if valor is None:
        return None
    try:
        n = float(str(valor).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None
    return None if pd.isna(n) else n


def carga_semanal_comision(comision: dict, carga_materia: dict[int, Any]) -> Optional[float]:
    """Fallback académico: ``carga_semanal_snapshot`` del vínculo de la
    materia principal (o el primero con dato); si ningún vínculo la tiene,
    la carga semanal de la materia principal."""
    principal = comision.get("materia_id")
    vinculos = comision.get("materias") or []
    ordenados = sorted(vinculos, key=lambda v: 0 if v.get("materia_id") == principal else 1)
    for v in ordenados:
        n = _numero(v.get("carga_semanal_snapshot"))
        if n is not None and n > 0:
            return n
    if principal is not None:
        n = _numero(carga_materia.get(int(principal)))
        if n is not None and n > 0:
            return n
    return None


def superposiciones_locales(franjas_por_docente: dict[int, list[dict]]) -> list[dict]:
    """Superposición del mismo docente entre SUS comisiones proyectadas:
    mismo día (``normalizar_dia_v95``) y solapamiento con la regla oficial
    ``intervalos_solapan`` (contempla franjas que cruzan la medianoche)."""
    R = ComisionesRules
    hallazgos: list[dict] = []
    for planta_id, franjas in franjas_por_docente.items():
        for i, a in enumerate(franjas):
            for b in franjas[i + 1:]:
                if a["comision_id"] == b["comision_id"]:
                    continue
                if R.normalizar_dia_v95(a["dia"]) != R.normalizar_dia_v95(b["dia"]):
                    continue
                if not R.intervalos_solapan(
                    a["hora_inicio"], a["hora_fin"], b["hora_inicio"], b["hora_fin"]
                ):
                    continue
                hallazgos.append({
                    "planta_id": planta_id,
                    "dia": R.normalizar_dia_v95(a["dia"]),
                    "comision_a": a["comision_id"],
                    "horario_a": f"{a['hora_inicio']}-{a['hora_fin']}",
                    "comision_b": b["comision_id"],
                    "horario_b": f"{b['hora_inicio']}-{b['hora_fin']}",
                })
    return hallazgos


def _nombre_comision_norm(valor: Any) -> str:
    return " ".join(str(valor or "").split()).casefold()


def resolver_equivalente(
    planificada: dict,
    identidad_planificada: frozenset,
    fuentes: list[dict],
) -> dict:
    """Comisión histórica equivalente de una comisión planificada SIN
    ``comision_origen_id``.

    Identidad principal (canónica de Preperíodo): identidad académica
    (``_identidad_academica``: materias conceptuales; en OE la materia
    principal) + opción curricular + nombre de comisión. Turno, sede y
    modalidad solo desempatan. Cero candidatos -> ninguna; varios sin un
    único mejor desempate -> ambigua (no se elige)."""
    nombre = _nombre_comision_norm(planificada.get("nombre_comision"))
    opcion = planificada.get("opcion_curricular_id")
    candidatos = [
        f for f in fuentes
        if f["identidad"] == identidad_planificada
        and f.get("opcion_curricular_id") == opcion
        and _nombre_comision_norm(f.get("nombre_comision")) == nombre
    ]
    if not candidatos:
        return {"metodo": "ninguna", "comision_historica_id": None, "candidatos": 0}
    if len(candidatos) == 1:
        return {"metodo": "conceptual", "comision_historica_id": int(candidatos[0]["id"]),
                "candidatos": 1}

    def coincidencias(f):
        return sum(
            _nombre_comision_norm(f.get(k)) == _nombre_comision_norm(planificada.get(k))
            for k in ("turno", "sede", "modalidad")
        )

    puntajes = sorted(((coincidencias(f), f) for f in candidatos), key=lambda x: -x[0])
    if puntajes[0][0] > puntajes[1][0]:
        return {"metodo": "conceptual", "comision_historica_id": int(puntajes[0][1]["id"]),
                "candidatos": len(candidatos)}
    return {"metodo": "ambigua", "comision_historica_id": None, "candidatos": len(candidatos)}



def _franja_salida(h: dict) -> dict:
    return {
        "id": int(h["id"]),
        "dia": h["dia"],
        "hora_inicio": h["hora_inicio"],
        "hora_fin": h["hora_fin"],
        "horas": float(h["horas"]),
        "origen": h["origen"],
    }


def _agrupar(filas: list[dict], clave: str, fn=lambda x: x) -> dict[int, list]:
    out: dict[int, list] = {}
    for f in filas:
        out.setdefault(int(f[clave]), []).append(fn(f))
    return out


def _avisos_comision(hs, activos, historicos, ref) -> list[str]:
    avisos = []
    if not activos:
        avisos.append("Comisión sin docentes proyectados.")
    if not hs:
        avisos.append("Comisión sin horario estimado.")
    if any(a["horas_fuente"] == FUENTE_CARGA_SEMANAL for a in activos):
        avisos.append(
            "Horas tomadas de la carga semanal académica por falta de horario estimado."
        )
    if any(h["situacion"] == "no_disponible" for h in historicos):
        avisos.append("Docente histórico no disponible en la planta proyectada.")
    if ref and ref["metodo"] == "ambigua":
        avisos.append(
            "Hay más de una comisión histórica equivalente: no se eligió antecedente."
        )
    return avisos


def _antecedente_anterior(a: dict, historicas: dict) -> dict:
    h = historicas.get(int(a["comision_historica_id"])) if a.get("comision_historica_id") else None
    fecha = a.get("reemplazada_en")
    return {
        "metodo": a["metodo"],
        "motivo": a["motivo"],
        "comision_historica": (
            {"id": int(h["id"]), "nombre": _texto(h.get("nombre_comision")),
             "periodo": _texto(h.get("periodo"))}
            if h else None
        ),
        "docentes": len(a.get("docentes") or []),
        "horarios_retirados": int(a.get("horarios_retirados") or 0),
        "asignaciones_retiradas": int(a.get("asignaciones_retiradas") or 0),
        "reemplazada_en": fecha.isoformat() if hasattr(fecha, "isoformat") else fecha,
    }


def armar_docencia(comisiones: list[dict], refs: dict[int, dict], datos: dict):
    """Vista de docencia DERIVADA: estado, rol y horas de cada asignación,
    cobertura, situación de los docentes históricos y superposiciones."""
    docentes = datos["docentes"]
    horarios_por_c = _agrupar(datos["horarios"], "preperiodo_comision_id", _franja_salida)
    pers_por_a = _agrupar(datos["personalizados"], "asignacion_id", _franja_salida)
    asig_por_c = _agrupar(datos["asignaciones"], "preperiodo_comision_id")
    hist_por_c = _agrupar(datos["ref_docentes"], "preperiodo_comision_id")
    anteriores_por_c = _agrupar(datos.get("historial") or [], "preperiodo_comision_id")
    planta_por_clave = {d["cuil_clave"]: d for d in docentes.values()}

    salida, franjas_docente, nombres = [], {}, {}
    for c in comisiones:
        cid = int(c["id"])
        nombres[cid] = _texto(c.get("nombre_comision"))
        hs = horarios_por_c.get(cid, [])
        carga = carga_semanal_comision(c, datos["cargas"])

        filas_asig = []
        for a in asig_por_c.get(cid, []):
            d = docentes.get(int(a["planta_id"]), {})
            propios = pers_por_a.get(int(a["id"]), [])
            horas = horas_asignacion(propios, hs, carga)
            estado = estado_asignacion(a["quitada"], d.get("en_planta"))
            rol = rol_asignacion(d.get("roles", []), a.get("rol_elegido"))
            activa = estado == ESTADO_ASIGNACION_ACTIVA
            filas_asig.append({
                "id": int(a["id"]),
                "planta_id": int(a["planta_id"]),
                "nombre": d.get("nombre", ""),
                "cuil": d.get("cuil", ""),
                "movimiento": d.get("movimiento"),
                "identidad": d.get("identidad"),
                "tipo_alta": d.get("tipo_alta"),
                "estado": estado,
                "origen": a["origen"],
                "rol": rol["rol"],
                "rol_modo": rol["modo"],
                "roles_posibles": rol["opciones"],
                # Solo una asignación activa suma horas; la derivada se informa igual.
                "horas": horas["horas"] if activa else 0.0,
                "horas_derivadas": horas["horas"],
                "horas_fuente": horas["fuente"],
                "horarios_personalizados": propios,
            })
            if activa:
                for f in (propios or hs):
                    franjas_docente.setdefault(int(a["planta_id"]), []).append(
                        dict(f, comision_id=cid)
                    )

        activos = [x for x in filas_asig if x["estado"] == ESTADO_ASIGNACION_ACTIVA]
        historicos = []
        for h in hist_por_c.get(cid, []):
            d = planta_por_clave.get(h["cuil_clave"])
            par = next((x for x in filas_asig if d and x["planta_id"] == d["id"]), None)
            if d is None or not d["en_planta"]:
                situacion = "no_disponible"
            elif par is None:
                situacion = "disponible_sin_asignar"
            else:
                situacion = par["estado"]
            historicos.append({
                "nombre": _texto(h.get("nombre")),
                "cuil": _texto(h.get("cuil")),
                "rol": _texto(h.get("rol")),
                "horas": _numero(h.get("horas")),
                "situacion": situacion,
                "movimiento": d["movimiento"] if d else None,
            })

        ref = refs.get(cid)
        hist = (
            datos["historicas"].get(int(ref["comision_historica_id"]))
            if ref and ref.get("comision_historica_id")
            else None
        )
        no_disp = sum(1 for h in historicos if h["situacion"] == "no_disponible")
        salida.append({
            "id": cid,
            "nombre_comision": _texto(c.get("nombre_comision")),
            "turno": _texto(c.get("turno")),
            "sede": _texto(c.get("sede")),
            "modalidad": _texto(c.get("modalidad")),
            "materia_especifica": _texto(c.get("materia_especifica")),
            "materias": [
                {"codigo": _texto(m.get("codigo_snapshot")),
                 "asignatura": _texto(m.get("asignatura_snapshot")),
                 "carrera": _texto(m.get("carrera_snapshot"))}
                for m in (c.get("materias") or [])
            ],
            "referencia": {
                "metodo": ref["metodo"] if ref else None,
                "candidatos": int(ref["candidatos"]) if ref else 0,
                "comision_historica": (
                    {"id": int(hist["id"]), "nombre": _texto(hist.get("nombre_comision")),
                     "periodo": _texto(hist.get("periodo"))}
                    if hist else None
                ),
                "horarios_importados": bool(ref and ref["horarios_importados"]),
                # Trazabilidad: antecedentes reemplazados por cambio académico.
                "anteriores": [
                    _antecedente_anterior(a, datos["historicas"])
                    for a in anteriores_por_c.get(cid, [])
                ],
            },
            "horarios": hs,
            "carga_semanal": carga,
            "asignaciones": filas_asig,
            "historicos": historicos,
            "cobertura": {
                "cubierta": bool(activos),
                "docentes_activos": len(activos),
                "historicos_no_disponibles": no_disp,
            },
            "avisos": _avisos_comision(hs, activos, historicos, ref),
        })

    superposiciones = [
        dict(
            s,
            nombre=docentes.get(s["planta_id"], {}).get("nombre", ""),
            comision_a_nombre=nombres.get(s["comision_a"], ""),
            comision_b_nombre=nombres.get(s["comision_b"], ""),
        )
        for s in superposiciones_locales(franjas_docente)
    ]
    cubiertas = sum(1 for c in salida if c["cobertura"]["cubierta"])
    resumen = {
        "comisiones": len(salida),
        "cubiertas": cubiertas,
        "sin_cobertura": len(salida) - cubiertas,
        "sin_horario": sum(1 for c in salida if not c["horarios"]),
        "con_carga_semanal": sum(
            1 for c in salida
            if any(a["horas_fuente"] == FUENTE_CARGA_SEMANAL
                   and a["estado"] == ESTADO_ASIGNACION_ACTIVA
                   for a in c["asignaciones"])
        ),
        "historicos_no_disponibles": sum(
            c["cobertura"]["historicos_no_disponibles"] for c in salida
        ),
        "superposiciones": len(superposiciones),
        "pendientes_referencia": sum(1 for c in salida if c["referencia"]["metodo"] is None),
    }
    return salida, superposiciones, resumen


_OFICIAL = {
    "investigacion": {"servicio": ServicioInvestigacion, "clase": ServicioInvestigacion.InvestigacionService,
                      "repositorio": ServicioInvestigacion.InvestigacionRepository,
                      "reglas": ServicioInvestigacion.IR, "error": ServicioInvestigacion.InvestigacionError},
    "extension": {"servicio": ServicioExtension, "clase": ServicioExtension.ExtensionService,
                  "repositorio": ServicioExtension.ExtensionRepository,
                  "reglas": ServicioExtension.IR, "error": ServicioExtension.ExtensionError},
}


def _proyecto_oficial_publico(p: Optional[dict]) -> Optional[dict]:
    if not p:
        return None
    return {
        "id": int(p["id"]),
        "codigo": _texto(p.get("codigo_proyecto")),
        "nombre": _texto(p.get("nombre_proyecto")),
        "instituto": _texto(p.get("instituto_proyecto")),
        "anio_llamado": p.get("anio_llamado"),
        "fecha_inicio": _texto(p.get("fecha_inicio")),
        "fecha_fin": _texto(p.get("fecha_fin")),
        "estado": _texto(p.get("estado")),
        "departamento_creador": _texto(p.get("departamento_creador")),
    }


def _acto_publico(a: dict) -> dict:
    return {
        "id": int(a["id"]),
        "etiqueta": ServicioInvestigacion.IR.etiqueta_acto_v263(
            a.get("tipo_documento"), a.get("numero"), a.get("dependencia_emisora")),
        "fecha": _texto(a.get("fecha")),
        "titulo": _texto(a.get("titulo")),
    }


def _periodo_publico(p: Optional[dict]) -> Optional[dict]:
    if not p:
        return None
    return {"id": int(p["id"]), "nombre": _texto(p.get("nombre")), "estado": _texto(p.get("estado"))}


class PreperiodoService:
    def __init__(
        self,
        pool,
        auth: AuthService,
        audit_store: audit.AuditStore,
        *,
        transaction: Optional[
            Callable[[], AbstractContextManager[Connection]]
        ] = None,
        today: Callable[[], date] = date.today,
    ):
        self.auth = auth
        self.audit_store = audit_store
        self._pool = pool
        self._oficiales: dict[str, Any] = {}
        # Fecha de referencia de la vigencia real (inyectable en tests).
        self.today = today
        self._transaction = (
            transaction
            or (lambda: pool.connection(timeout=5))
        )

    # --------------------------------------------------------------
    # Contexto y permisos
    # --------------------------------------------------------------

    def scope(self, record: SessionRecord) -> Scope:
        self.auth.apply_default_context(record)

        user = record.user
        session_scope = record.scope

        effective_role = policy.normalize_role(
            user.get("rol")
        )

        visible = policy.visible_modules(
            effective_role,
            session_scope.get(
                policy.DEPARTMENT_SCOPE_KEY
            ),
        )

        resolution = self.auth.resolve_scope(record)

        if resolution.reason is not None:
            raise PreperiodoError(
                409,
                "SCOPE_NOT_VERIFIED",
                MSG_INSTITUTIONAL,
            )

        if (
            resolution.institution is None
            or resolution.department is None
        ):
            raise PreperiodoError(
                409,
                "SCOPE_INSTITUTIONAL",
                MSG_INSTITUTIONAL,
            )

        if not any(
            module[0] == "preperiodo"
            for module in visible
        ):
            raise PreperiodoError(
                403,
                "MODULE_NOT_VISIBLE",
                "Tu usuario no tiene acceso al módulo Preperíodo.",
                "PermissionError",
            )

        return Scope(
            institution_id=int(
                resolution.institution["id"]
            ),
            department_id=int(
                resolution.department["id"]
            ),
            institution=resolution.institution,
            department=resolution.department,
        )

    def _decision(
        self,
        record: SessionRecord,
        action: policy.Action,
    ) -> policy.Decision:
        actor = policy.actor_from_session(
            record.user,
            record.scope,
        )
        return policy.decide(actor, action)

    def _require_read(
        self,
        record: SessionRecord,
    ) -> None:
        decision = self._decision(
            record,
            ACTION_READ,
        )

        if not decision.allowed:
            raise PreperiodoError(
                403,
                "DENIED",
                (
                    "Tu usuario no tiene permiso para "
                    "consultar el Preperíodo."
                ),
                "PermissionError",
            )

    def _operation(
        self,
        record: SessionRecord,
        name: str,
        *,
        entity_param: Optional[str] = None,
        entity_raw: Any = None,
    ) -> audit.Operation:
        decision = self._decision(
            record,
            ACTION_WRITE,
        )

        audit_actor = audit.actor_from_record(
            record.user,
            record.scope,
            record.meta,
        )

        op = audit.Operation(
            name,
            ACTION_WRITE,
            "preperiodo",
            audit_actor,
            entity_param,
            entity_raw,
        )

        if not decision.allowed:
            self._audit(
                op,
                audit.OUTCOME_DENIED,
                error_code=decision.code,
                metadata={
                    "b10_decision": decision.code,
                },
            )

            raise PreperiodoError(
                403,
                "DENIED",
                (
                    "Solo el Director del Departamento "
                    "puede modificar el Preperíodo."
                ),
                "PermissionError",
            )

        return op

    def _audit(
        self,
        op: audit.Operation,
        outcome: str,
        *,
        error_code: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> bool:
        mode = (
            audit.MODE_POST_OPERATION
            if outcome == audit.OUTCOME_SUCCESS
            else audit.MODE_SEPARATE
        )

        try:
            self.audit_store.append_separate(
                op.event(
                    outcome,
                    mode,
                    error_code=error_code,
                    metadata=metadata,
                )
            )
            return True

        except Exception as exc:
            log.error(
                "preperiodo: auditoria %s de %s fallo (%s)",
                outcome,
                op.name,
                audit.error_code_of(exc),
            )
            return False

    # --------------------------------------------------------------
    # Lecturas
    # --------------------------------------------------------------

    def overview(
        self,
        record: SessionRecord,
    ) -> dict:
        scope = self.scope(record)
        self._require_read(record)

        try:
            with self._transaction() as conn:
                conn.execute(
                    "SET TRANSACTION READ ONLY"
                )

                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                preperiods = repo.list_preperiodos()

        except Exception as exc:
            log.error(
                "preperiodo: lectura overview fallo: %s",
                type(exc).__name__,
            )
            raise PreperiodoError(
                503,
                "DB_READ",
                MSG_DB_READ,
            ) from None

        actor = policy.actor_from_session(
            record.user,
            record.scope,
        )

        return {
            "contexto": {
                "institucion": _named(
                    scope.institution
                ),
                "departamento": _named(
                    scope.department
                ),
            },
            "preperiodos": [
                _preperiodo(row)
                for row in preperiods
            ],
            "permisos": {
                "puede_escribir": policy.decide(
                    actor,
                    ACTION_WRITE,
                ).allowed,
                "es_director": (
                    policy.normalize_role(
                        record.user.get("rol")
                    )
                    == policy.ROLE_DEPARTAMENTO
                ),
                "es_superadmin": (
                    policy.normalize_role(
                        record.user.get("rol")
                    )
                    == policy.ROLE_SUPERADMIN
                ),
            },
        }

    def detail(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
    ) -> dict:
        scope = self.scope(record)
        self._require_read(record)

        try:
            pid = int(preperiodo_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_PREPERIODO",
                "El Preperíodo indicado no es válido.",
            )

        try:
            with self._transaction() as conn:
                conn.execute(
                    "SET TRANSACTION READ ONLY"
                )

                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                pp = repo.get_preperiodo(pid)

                if pp is None:
                    raise PreperiodoError(
                        404,
                        "PREPERIODO_NOT_FOUND",
                        "El Preperíodo no existe en este departamento.",
                    )

                offer = repo.oferta(pid)
                planned = _planned_commissions(
                    repo,
                    pid,
                )

                catalogos = _catalogos(conn, scope)
                clave_de, carreras = _oferta_conceptual_segura(
                    conn,
                    scope,
                    offer,
                )

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error(
                "preperiodo: lectura detalle fallo: %s",
                type(exc).__name__,
            )
            raise PreperiodoError(
                503,
                "DB_READ",
                MSG_DB_READ,
            ) from None

        oferta, sin_oferta = _oferta_con_comisiones(
            offer,
            planned,
            carreras,
            clave_de,
        )

        return {
            "preperiodo": _preperiodo(pp),
            "oferta": oferta,
            "comisiones": planned,
            "comisiones_sin_oferta": sin_oferta,
            "catalogos": catalogos,
        }

    # --------------------------------------------------------------
    # Planta docente (Bloque 1: planta base)
    # --------------------------------------------------------------

    def _designaciones_vigentes(
        self,
        conn,
        scope: Scope,
        repo: PreperiodoRepository,
        periodo: dict,
    ) -> list[dict]:
        """Designaciones del período realmente vigentes HOY
        (``designacion_vigente``: estado + fechas oficiales v269)."""
        periodos = PeriodosRepository(
            conn,
            scope.institution_id,
            scope.department_id,
        )
        historico = es_periodo_historico(
            periodo,
            periodos.last_period(),
            periodos.open_period(),
        )
        hoy = self.today()

        return [
            row
            for row in repo.period_designations(int(periodo["id"]))
            if designacion_vigente(row, hoy, historico)
        ]

    def _generar_planta_base(
        self,
        conn,
        scope: Scope,
        repo: PreperiodoRepository,
        preperiodo_id: int,
    ) -> Optional[dict]:
        """Congela la planta base: docentes con designación REALMENTE
        VIGENTE en el momento de generarla, dentro del periodo actual del
        departamento (el período actual según la regla certificada de
        Periodos; no confundir con el período anterior cronológico, que solo
        usa la proyección de Investigación / Extensión). Sin
        periodos registrados devuelve None (planta pendiente). Corre dentro
        de la transacción del llamador."""
        periodo = PeriodosRepository(
            conn,
            scope.institution_id,
            scope.department_id,
        ).last_period()

        if periodo is None:
            return None

        claimed = repo.claim_planta_generation(
            preperiodo_id,
            int(periodo["id"]),
        )

        if claimed is None:
            raise PreperiodoError(
                409,
                "PLANTA_ALREADY_GENERATED",
                "La planta base de este Preperíodo ya fue generada.",
            )

        designaciones = self._designaciones_vigentes(conn, scope, repo, periodo)
        grupos = agrupar_planta_base(
            designaciones,
            identidades_por_cuil(repo.docentes_identidad()),
        )

        for grupo in grupos:
            fila = repo.insert_planta_base(
                preperiodo_id,
                grupo["cuil"],
                grupo["cuil_clave"],
                grupo["nombre"],
            )

            for row in grupo["designaciones"]:
                repo.insert_planta_designacion_base(int(fila["id"]), row)

        return {
            "generada": True,
            "periodo": _period(periodo),
            "docentes": len(grupos),
            "designaciones": len(designaciones),
        }

    def generar_planta(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
    ) -> dict:
        """Genera la planta base de un Preperíodo que todavía no la tiene
        (por ejemplo, los creados antes de este bloque)."""
        scope = self.scope(record)

        op = self._operation(
            record,
            "preperiodo.planta.generar",
            entity_param="preperiodo_id",
            entity_raw=preperiodo_id,
        )

        try:
            pid = int(preperiodo_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_PREPERIODO",
                "El Preperíodo indicado no es válido.",
            )

        try:
            with self._transaction() as conn:
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                pp = self._require_editable_preperiodo(repo, pid)

                if pp.get("planta_generada_en") is not None:
                    raise PreperiodoError(
                        409,
                        "PLANTA_ALREADY_GENERATED",
                        "La planta base de este Preperíodo ya fue generada.",
                    )

                info = self._generar_planta_base(conn, scope, repo, pid)

                if info is not None:
                    # Con la planta disponible se proponen los docentes
                    # históricos de las comisiones ya planificadas.
                    info["docencia_generada"] = self._generar_referencias(
                        conn, scope, repo, pid, op.correlation_id
                    )

                if info is None:
                    raise PreperiodoError(
                        422,
                        "NO_CURRENT_PERIOD",
                        (
                            "El departamento no tiene períodos registrados: "
                            "no hay designaciones activas para formar la "
                            "planta base."
                        ),
                    )

                audit.insert_on(
                    conn,
                    op.event(
                        audit.OUTCOME_SUCCESS,
                        audit.MODE_IN_TRANSACTION,
                        metadata={
                            "commit_seq": 1,
                            "committing_writer": op.name,
                        },
                    ),
                )

        except PreperiodoError:
            raise

        except Exception as exc:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code=audit.error_code_of(exc),
            )

            log.error(
                "preperiodo: generar planta fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_WRITE",
                MSG_DB_WRITE,
            ) from None

        return {
            "preperiodo_id": pid,
            "planta_base": info,
        }

    def planta(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
    ) -> dict:
        """Planta docente del Preperíodo (solo lectura): base congelada,
        movimientos derivados, resumen y diferencias con la planta vigente."""
        scope = self.scope(record)
        self._require_read(record)

        try:
            pid = int(preperiodo_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_PREPERIODO",
                "El Preperíodo indicado no es válido.",
            )

        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")

                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                pp = repo.get_preperiodo(pid)

                if pp is None:
                    raise PreperiodoError(
                        404,
                        "PREPERIODO_NOT_FOUND",
                        "El Preperíodo no existe en este departamento.",
                    )

                filas = repo.planta(pid)
                designaciones = repo.planta_designaciones(pid)

                claves_pre = [
                    r["cuil_clave"] for r in filas if r.get("tipo_alta") == "nuevo"
                ]
                fichas_pre = repo.fichas_por_claves(claves_pre)
                identidad_inst = repo.docentes_identidad() if claves_pre else []
                preliminares = repo.preliminares(pid) if claves_pre else []

                periodos = PeriodosRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )
                periodo_actual = periodos.last_period()
                periodo_base = (
                    periodos.by_id(int(pp["periodo_base_planta_id"]))
                    if pp.get("periodo_base_planta_id") is not None
                    else None
                )

                generada = pp.get("planta_generada_en") is not None
                vigentes: list[dict] = []
                identidades: dict[str, dict] = {}

                if generada and periodo_actual is not None:
                    vigentes = self._designaciones_vigentes(
                        conn,
                        scope,
                        repo,
                        periodo_actual,
                    )
                    identidades = identidades_por_cuil(
                        repo.docentes_identidad()
                    )

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error(
                "preperiodo: lectura planta fallo: %s",
                type(exc).__name__,
            )
            raise PreperiodoError(
                503,
                "DB_READ",
                MSG_DB_READ,
            ) from None

        anio = int(pp["anio_objetivo"])
        semestre = int(pp["semestre_objetivo"])
        inicio_objetivo, fin_objetivo = fechas_periodo_objetivo(anio, semestre)

        por_planta: dict[int, list[dict]] = {}
        for row in designaciones:
            por_planta.setdefault(int(row["planta_id"]), []).append(
                designacion_planta(row, inicio_objetivo)
            )

        docentes = [
            docente_planta(row, por_planta.get(int(row["id"]), []))
            for row in filas
        ]
        resumen = resumen_planta(docentes)

        claves_institucionales = {f["cuil_clave"] for f in fichas_pre}
        for d in docentes:
            if d["identidad"] != "preliminar":
                continue
            pre = d["preliminar"]
            d["cuil_en_base_maestra"] = d["cuil_clave"] in claves_institucionales
            d["homonimos"] = posibles_homonimos(
                pre["apellido"],
                pre["nombres"],
                d["cuil_clave"],
                identidad_inst,
                preliminares,
                excluir_preliminar_id=pre["id"],
            )
            d["avisos"] = (
                (
                    ["El CUIL ya existe en la base maestra: vinculalo con ese docente."]
                    if d["cuil_en_base_maestra"]
                    else []
                )
                + ([MSG_HOMONIMO] if d["homonimos"] else [])
                + ([MSG_EMAIL_VACIO] if not pre["email"] else [])
            )

        claves_planta = {d["cuil_clave"] for d in docentes if d["cuil_clave"]}
        claves_en_planta_base = {
            d["cuil_clave"]
            for d in docentes
            if d["origen"] == "base" and d["en_planta"]
        }
        vigentes_por_clave = agrupar_planta_base(vigentes, identidades)
        claves_vigentes = {g["cuil_clave"] for g in vigentes_por_clave}

        nuevos = [
            {"cuil": g["cuil"], "nombre": g["nombre"]}
            for g in vigentes_por_clave
            if g["cuil_clave"] not in claves_planta
        ]
        sin_designacion = [
            {"id": d["id"], "cuil": d["cuil"], "nombre": d["nombre"]}
            for d in docentes
            if d["cuil_clave"] in claves_en_planta_base
            and d["cuil_clave"] not in claves_vigentes
        ]

        advertencias: list[dict] = []

        def aviso(codigo: str, mensaje: str, cantidad: Optional[int] = None):
            advertencias.append(
                {"codigo": codigo, "mensaje": mensaje, "cantidad": cantidad}
            )

        if not generada:
            aviso(
                "PLANTA_NO_GENERADA",
                "La planta base todavía no fue generada para este Preperíodo.",
            )
        else:
            if resumen["base"] == 0:
                aviso(
                    "PLANTA_BASE_VACIA",
                    (
                        "El período base no tenía docentes con designación "
                        "vigente al generar la planta."
                    ),
                )

            if _anterior_o_igual(periodo_base, anio, semestre):
                aviso(
                    "PERIODO_BASE_NO_ANTERIOR",
                    (
                        "El período base de la planta no es anterior al "
                        "período objetivo."
                    ),
                )

            if (
                periodo_actual is not None
                and periodo_base is not None
                and int(periodo_actual["id"]) != int(periodo_base["id"])
            ):
                aviso(
                    "PERIODO_ACTUAL_CAMBIO",
                    (
                        f"Desde que se generó la planta se creó el período "
                        f"{periodo_actual.get('nombre')}. La base conserva "
                        f"la foto de {periodo_base.get('nombre')}."
                    ),
                )

            vencen = sum(
                1 for d in docentes if d["en_planta"] and d["vence_antes_objetivo"]
            )
            if vencen:
                aviso(
                    "CONCURSADA_VENCE_ANTES_OBJETIVO",
                    (
                        "Docentes con una designación concursada que vence "
                        "antes del inicio del período objetivo: la creación "
                        "del período no la trasladaría."
                    ),
                    vencen,
                )

            pre_inst = sum(1 for d in docentes if d.get("cuil_en_base_maestra"))
            if pre_inst:
                aviso(
                    "PRELIMINAR_CUIL_INSTITUCIONAL",
                    (
                        "Docentes preliminares cuyo CUIL ya existe en la base "
                        "maestra: vinculalos con el docente existente."
                    ),
                    pre_inst,
                )

            pre_hom = sum(1 for d in docentes if d.get("homonimos"))
            if pre_hom:
                aviso(
                    "PRELIMINAR_HOMONIMOS",
                    (
                        "Docentes preliminares con nombre similar a otra "
                        "persona: verificá sus CUIL."
                    ),
                    pre_hom,
                )

            solo_nd = sum(1 for d in docentes if d["solo_funcion_no_docente"])
            if solo_nd:
                aviso(
                    "SOLO_FUNCION_NO_DOCENTE",
                    (
                        "Docentes de la base cuya única designación activa "
                        "es de función no docente."
                    ),
                    solo_nd,
                )

            if nuevos:
                aviso(
                    "VIGENTES_FUERA_DE_PLANTA",
                    (
                        "Docentes con designación vigente hoy que no están "
                        "en la planta."
                    ),
                    len(nuevos),
                )

            if sin_designacion:
                aviso(
                    "BASE_SIN_DESIGNACION_VIGENTE",
                    (
                        "Docentes de la planta base que hoy ya no tienen "
                        "designación vigente."
                    ),
                    len(sin_designacion),
                )

        editable = (
            bool(pp.get("activo"))
            and str(pp.get("estado") or "").strip().lower() == "borrador"
        )
        actor = policy.actor_from_session(record.user, record.scope)
        puede_escribir = policy.decide(actor, ACTION_WRITE).allowed

        return {
            "preperiodo": _preperiodo(pp),
            "periodo_objetivo": {
                "anio": anio,
                "semestre": semestre,
                "fecha_inicio": inicio_objetivo.isoformat(),
                "fecha_fin": fin_objetivo.isoformat(),
            },
            "generada": generada,
            "periodo_base": _period(periodo_base),
            "resumen": resumen,
            "docentes": docentes,
            "diferencias_vigente": {
                "periodo": _period(periodo_actual) if generada else None,
                "nuevos": nuevos,
                "sin_designacion_activa": sin_designacion,
            },
            "advertencias": advertencias,
            "permisos": {
                "puede_generar": bool(
                    puede_escribir and editable and not generada
                ),
                "puede_editar": bool(puede_escribir and editable and generada),
            },
            "catalogos": catalogos_designacion(),
        }

    # --------------------------------------------------------------
    # Planta docente (Bloque 2: movimientos y cambios proyectados)
    # --------------------------------------------------------------

    def _escribir_planta(
        self,
        record: SessionRecord,
        nombre: str,
        entity_param: str,
        entity_raw: Any,
        fn: Callable[[Any, Scope, PreperiodoRepository, audit.Operation], dict],
    ) -> dict:
        """Writer de la planta: B10 -> transacción -> SUCCESS en la misma
        transacción. Errores de negocio sin evento; fallos de base, FAILED."""
        scope = self.scope(record)
        op = self._operation(
            record,
            nombre,
            entity_param=entity_param,
            entity_raw=entity_raw,
        )

        try:
            with self._transaction() as conn:
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )
                result = fn(conn, scope, repo, op)

                audit.insert_on(
                    conn,
                    op.event(
                        audit.OUTCOME_SUCCESS,
                        audit.MODE_IN_TRANSACTION,
                        metadata={
                            "commit_seq": 1,
                            "committing_writer": op.name,
                        },
                    ),
                )

        except PreperiodoError:
            raise

        except UniqueViolation:
            self._audit(op, audit.OUTCOME_FAILED, error_code="PLANTA_DUPLICATE")
            raise PreperiodoError(
                409,
                "PLANTA_DUPLICATE",
                "El docente ya figura en la planta de este Preperíodo.",
            ) from None

        except Exception as exc:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code=audit.error_code_of(exc),
            )
            log.error(
                "preperiodo: %s fallo: %s",
                nombre,
                type(exc).__name__,
            )
            raise PreperiodoError(503, "DB_WRITE", MSG_DB_WRITE) from None

        return result

    @staticmethod
    def _id_entero(value: Any, code: str, message: str) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            raise PreperiodoError(422, code, message)

    def _planta_editable(
        self,
        repo: PreperiodoRepository,
        preperiodo_id: int,
    ) -> dict:
        pp = self._require_editable_preperiodo(repo, preperiodo_id)

        if pp.get("planta_generada_en") is None:
            raise PreperiodoError(
                409,
                "PLANTA_NOT_GENERATED",
                "Primero generá la planta base de este Preperíodo.",
            )

        return pp

    def _candidatos(
        self,
        conn,
        scope: Scope,
        repo: PreperiodoRepository,
        claves: list[str],
    ) -> dict[str, dict]:
        """Evalúa candidatos con las fichas y las designaciones del período
        equivalente al período actual del departamento."""
        periodo = PeriodosRepository(
            conn,
            scope.institution_id,
            scope.department_id,
        ).last_period()

        fichas = repo.fichas_por_claves(claves)
        designaciones = (
            repo.designaciones_equivalentes_por_claves(claves, int(periodo["id"]))
            if periodo is not None
            else []
        )
        hoy = self.today()

        return {
            k: evaluar_candidato(
                k,
                [f for f in fichas if f["cuil_clave"] == k],
                [d for d in designaciones if d["cuil_clave"] == k],
                scope.department_id,
                hoy,
            )
            for k in claves
        }

    def candidatos_planta(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        texto: Any,
    ) -> dict:
        """Busca docentes EXISTENTES de la base maestra institucional para
        una Alta estimada (propia o en préstamo). Misma búsqueda textual
        que Docentes (``filtrar_por_texto``)."""
        scope = self.scope(record)
        self._require_read(record)
        pid = self._id_entero(
            preperiodo_id,
            "INVALID_PREPERIODO",
            "El Preperíodo indicado no es válido.",
        )
        consulta = " ".join(str(texto or "").split())

        if len(consulta) < MIN_CARACTERES_CANDIDATO:
            return {
                "candidatos": [],
                "total": 0,
                "limitado": False,
                "minimo": MIN_CARACTERES_CANDIDATO,
            }

        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                if repo.get_preperiodo(pid) is None:
                    raise PreperiodoError(
                        404,
                        "PREPERIODO_NOT_FOUND",
                        "El Preperíodo no existe en este departamento.",
                    )

                # El CUIL se guarda con o sin guiones: se agrega la clave de
                # dígitos para que una búsqueda numérica lo encuentre igual.
                encontrados = filtrar_por_texto(
                    [
                        dict(row, cuil_clave=clave_cuil(row.get("cuil")))
                        for row in repo.docentes_identidad()
                    ],
                    consulta,
                    ["nombre_completo", "cuil", "cuil_clave", "legajo"],
                )
                claves: list[str] = []
                for row in encontrados:
                    k = clave_cuil(row.get("cuil"))
                    if k and k not in claves:
                        claves.append(k)

                total = len(claves)
                claves = claves[:MAX_CANDIDATOS]
                evaluados = self._candidatos(conn, scope, repo, claves)
                en_planta = {
                    r["cuil_clave"]: r for r in repo.planta(pid)
                }

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error(
                "preperiodo: candidatos planta fallo: %s",
                type(exc).__name__,
            )
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None

        candidatos = []
        for k in claves:
            c = dict(evaluados[k])
            fila = en_planta.get(k)
            c["en_planta"] = (
                {
                    "planta_id": int(fila["id"]),
                    "movimiento": movimiento_planta(
                        fila["origen"], fila["en_planta"]
                    ),
                }
                if fila
                else None
            )
            candidatos.append(c)

        return {
            "candidatos": candidatos,
            "total": total,
            "limitado": total > len(claves),
            "minimo": MIN_CARACTERES_CANDIDATO,
        }

    def alta_planta(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        data: dict,
    ) -> dict:
        """Alta estimada de un docente existente: propia (con designación
        estimada) o en préstamo desde otro departamento."""
        pid = self._id_entero(
            preperiodo_id,
            "INVALID_PREPERIODO",
            "El Preperíodo indicado no es válido.",
        )
        modalidad = str(data.get("modalidad") or "").strip()
        clave = clave_cuil(data.get("cuil"))
        observaciones = " ".join(str(data.get("observaciones") or "").split())

        if modalidad not in MODALIDADES_ALTA:
            raise PreperiodoError(
                422,
                "INVALID_MODALIDAD",
                "La modalidad del Alta debe ser 'existente' o 'prestamo'.",
            )

        if not clave:
            raise PreperiodoError(
                422,
                "INVALID_CUIL",
                "Seleccioná un docente existente.",
            )

        designacion = None
        if modalidad == "existente":
            designacion = self._designacion_estimada(data)

        def run(conn, scope, repo, op):
            self._planta_editable(repo, pid)
            existente = repo.planta_row_by_clave(pid, clave)

            if existente is not None:
                self._rechazar_alta_existente(existente)

            c = self._candidatos(conn, scope, repo, [clave])[clave]
            if not c["fichas"]:
                raise PreperiodoError(
                    404,
                    "DOCENTE_NOT_FOUND",
                    "El docente no figura en la base maestra de la institución.",
                )

            origen = None
            if modalidad == "existente":
                if not c["existente"]["puede"]:
                    raise PreperiodoError(
                        409, "ALTA_NOT_ALLOWED", c["existente"]["motivo"]
                    )
            else:
                origen = self._origen_prestamo(c, data.get("origen_prestamo_id"))

            fila = repo.insert_planta_alta(
                pid,
                cuil=c["cuil"],
                cuil_clave=clave,
                nombre=c["nombre"],
                tipo_alta=modalidad,
                departamento_origen_id=origen["id"] if origen else None,
                departamento_origen_nombre=origen["nombre"] if origen else None,
                observaciones=observaciones,
            )

            if designacion is not None:
                repo.insert_planta_designacion_estimada(
                    int(fila["id"]), **designacion
                )

            return {
                "preperiodo_id": pid,
                "planta_id": int(fila["id"]),
                "movimiento": MOVIMIENTO_ALTA,
                "asignaciones_propuestas": self._al_entrar_a_planta(
                    conn, scope, repo, pid, int(fila["id"])
                ),
            }

        return self._escribir_planta(
            record, "preperiodo.planta.alta", "cuil", clave, run
        )

    @staticmethod
    def _rechazar_alta_existente(fila: dict) -> None:
        movimiento = movimiento_planta(fila["origen"], fila["en_planta"])
        mensajes = {
            MOVIMIENTO_RENOVACION: (
                "BASE_DOCENTE",
                "El docente integra la planta base (Renovación estimada): "
                "no puede cargarse como Alta.",
            ),
            MOVIMIENTO_BAJA: (
                "BASE_DOCENTE",
                "El docente integra la planta base con Baja estimada: "
                "reincorporalo en lugar de cargarlo como Alta.",
            ),
            MOVIMIENTO_ALTA: (
                "ALREADY_IN_PLANTA",
                "El docente ya tiene un Alta estimada en esta planta.",
            ),
            MOVIMIENTO_ALTA_DESCARTADA: (
                "ALTA_DESCARTADA",
                "El docente tiene un Alta descartada: restaurala en lugar de "
                "crear una nueva.",
            ),
        }
        code, message = mensajes[movimiento]
        if fila.get("tipo_alta") == "nuevo" and movimiento == MOVIMIENTO_ALTA:
            code, message = (
                "PRELIMINAR_DUPLICADO",
                "Ese CUIL ya corresponde a un docente preliminar de esta "
                "planta. Si ya existe en la base maestra, vinculalo.",
            )
        raise PreperiodoError(409, code, message)

    @staticmethod
    def _origen_prestamo(candidato: dict, departamento_origen_id: Any) -> dict:
        prestamo = candidato["prestamo"]
        if not prestamo["puede"]:
            raise PreperiodoError(409, "PRESTAMO_NOT_ALLOWED", prestamo["motivo"])

        origenes = prestamo["origenes"]
        if departamento_origen_id in (None, "") and len(origenes) == 1:
            return origenes[0]

        try:
            dep = int(departamento_origen_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "ORIGEN_REQUIRED",
                "Indicá el departamento de origen del préstamo.",
            )

        origen = next((o for o in origenes if o["id"] == dep), None)
        if origen is None:
            raise PreperiodoError(
                409,
                "ORIGEN_NOT_ALLOWED",
                (
                    "El docente no tiene una designación docente vigente con "
                    "ficha activa en ese departamento."
                ),
            )
        return origen

    @staticmethod
    def _designacion_estimada(data: dict) -> dict:
        cargo = " ".join(str(data.get("cargo") or "").split())
        dedicacion = " ".join(str(data.get("dedicacion") or "").split())
        tipo = " ".join(str(data.get("tipo_designacion") or "").split())

        if cargo not in CARGOS or dedicacion not in DEDICACIONES or tipo not in TIPOS_DESIGNACION:
            raise PreperiodoError(
                422,
                "INVALID_DESIGNACION",
                (
                    "Completá cargo, dedicación y tipo de designación con "
                    "valores del catálogo oficial."
                ),
            )

        return {
            "cargo": cargo,
            "dedicacion": dedicacion,
            "horas": float(horas_segun_dedicacion(dedicacion)),
            "tipo_designacion": tipo,
        }

    def quitar_de_planta(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        planta_id: Any,
    ) -> dict:
        """Quita un docente de la planta proyectada. El movimiento resultante
        se deriva: base -> Baja estimada; alta -> Alta descartada. Nada se
        borra."""
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        fid = self._id_entero(
            planta_id, "INVALID_PLANTA", "El docente indicado no es válido."
        )

        def run(conn, scope, repo, op):
            return self._cambiar_en_planta(conn, scope, repo, pid, fid, False)

        return self._escribir_planta(
            record, "preperiodo.planta.quitar", "planta_id", fid, run
        )

    def reincorporar_a_planta(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        planta_id: Any,
    ) -> dict:
        """Restituye una Baja estimada (vuelve a Renovación) o restaura un
        Alta descartada (vuelve a Alta), sobre la MISMA fila."""
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        fid = self._id_entero(
            planta_id, "INVALID_PLANTA", "El docente indicado no es válido."
        )

        def run(conn, scope, repo, op):
            return self._cambiar_en_planta(conn, scope, repo, pid, fid, True)

        return self._escribir_planta(
            record, "preperiodo.planta.reincorporar", "planta_id", fid, run
        )

    def _cambiar_en_planta(
        self,
        conn,
        scope: Scope,
        repo: PreperiodoRepository,
        pid: int,
        fid: int,
        nuevo: bool,
    ) -> dict:
        self._planta_editable(repo, pid)
        fila = repo.planta_row(pid, fid)

        if fila is None:
            raise PreperiodoError(
                404,
                "PLANTA_NOT_FOUND",
                "El docente no figura en la planta de este Preperíodo.",
            )

        if bool(fila["en_planta"]) == nuevo:
            raise PreperiodoError(
                409,
                "PLANTA_SIN_CAMBIO",
                (
                    "El docente ya integra la planta proyectada."
                    if nuevo
                    else "El docente ya está fuera de la planta proyectada."
                ),
            )

        if nuevo and fila["origen"] == "alta":
            # Restaurar un Alta revalida las reglas con los datos de hoy.
            c = self._candidatos(conn, scope, repo, [fila["cuil_clave"]])[
                fila["cuil_clave"]
            ]
            if fila["tipo_alta"] == "nuevo":
                if c["fichas"]:
                    raise PreperiodoError(
                        409,
                        "PRELIMINAR_CUIL_INSTITUCIONAL",
                        (
                            "Mientras estuvo descartado, el CUIL del docente "
                            "preliminar pasó a existir en la base maestra "
                            f"({c['nombre']}). Vinculalo con ese docente antes "
                            "de restaurarlo."
                        ),
                    )
            elif fila["tipo_alta"] == "prestamo":
                self._origen_prestamo(c, fila["departamento_origen_id"])
            elif not c["existente"]["puede"]:
                raise PreperiodoError(409, "ALTA_NOT_ALLOWED", c["existente"]["motivo"])

        cambiado = repo.set_en_planta(pid, fid, actual=not nuevo, nuevo=nuevo)
        if cambiado is None:
            raise PreperiodoError(
                409,
                "PLANTA_CONFLICT",
                "La planta cambió mientras se guardaba. Actualizá la pantalla.",
            )

        return {
            "preperiodo_id": pid,
            "planta_id": fid,
            "movimiento": movimiento_planta(cambiado["origen"], cambiado["en_planta"]),
            # Restituir / restaurar: las asignaciones conservadas se
            # reactivan solas (derivado); acá se proponen las faltantes.
            "asignaciones_propuestas": (
                self._al_entrar_a_planta(conn, scope, repo, pid, fid) if nuevo else 0
            ),
        }

    def actualizar_designacion_planta(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        planta_designacion_id: Any,
        data: dict,
    ) -> dict:
        """Cambio proyectado de cargo/dedicación/tipo de una Renovación (D6)
        o edición de la designación estimada de un Alta propia. No cambia el
        movimiento; las horas se derivan de la dedicación."""
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        did = self._id_entero(
            planta_designacion_id,
            "INVALID_DESIGNACION",
            "La designación indicada no es válida.",
        )
        cargo = " ".join(str(data.get("cargo") or "").split())
        dedicacion = " ".join(str(data.get("dedicacion") or "").split())
        tipo = " ".join(str(data.get("tipo_designacion") or "").split())

        def run(conn, scope, repo, op):
            self._planta_editable(repo, pid)
            row = repo.planta_designacion(pid, did)

            if row is None:
                raise PreperiodoError(
                    404,
                    "DESIGNACION_NOT_FOUND",
                    "La designación no pertenece a la planta de este Preperíodo.",
                )

            if not row["en_planta"]:
                raise PreperiodoError(
                    409,
                    "DOCENTE_FUERA_DE_PLANTA",
                    (
                        "El docente no integra la planta proyectada: "
                        "reincorporalo antes de proyectar cambios."
                    ),
                )

            if row["origen"] == "estimada":
                valores = self._designacion_estimada(data)
            else:
                cambio = cambio_designacion(row, cargo, dedicacion, tipo)
                for campo, catalogo in (
                    ("cargo", CARGOS),
                    ("dedicacion", DEDICACIONES),
                    ("tipo_designacion", TIPOS_DESIGNACION),
                ):
                    if cambio[campo] is not None and cambio[campo] not in catalogo:
                        raise PreperiodoError(
                            422,
                            "INVALID_DESIGNACION",
                            (
                                "El cambio proyectado debe usar valores del "
                                "catálogo oficial de Designaciones."
                            ),
                        )
                valores = cambio

            if repo.update_planta_designacion_proyectada(
                pid,
                did,
                cargo=valores["cargo"],
                dedicacion=valores["dedicacion"],
                horas=valores["horas"],
                tipo_designacion=valores["tipo_designacion"],
            ) is None:
                raise PreperiodoError(
                    409,
                    "PLANTA_CONFLICT",
                    "La planta cambió mientras se guardaba. Actualizá la pantalla.",
                )

            return {
                "preperiodo_id": pid,
                "planta_designacion_id": did,
                "cambio_proyectado": row["origen"] == "base"
                and any(valores[k] is not None for k in valores),
            }

        return self._escribir_planta(
            record,
            "preperiodo.planta.designacion.actualizar",
            "planta_designacion_id",
            did,
            run,
        )

    # --------------------------------------------------------------
    # Planta docente (Bloque 3: docentes preliminares)
    # --------------------------------------------------------------

    def _validar_preliminar(
        self,
        repo: PreperiodoRepository,
        pid: int,
        data: dict,
        *,
        planta_id: Optional[int] = None,
        preliminar_id: Optional[int] = None,
    ) -> dict:
        """Validación institucional de identidad de un preliminar (crear,
        editar y verificar usan esta misma función).

        CUIL con la lógica de Docentes: ``limpiar_cuil`` + K2
        (``problema_cuil``) + comparación por dígitos (``clave_cuil``).
        Bloquea si el CUIL existe en la base maestra institucional, en la
        planta de este Preperíodo o entre sus preliminares. Los nombres
        similares solo advierten.
        """
        apellido = " ".join(str(data.get("apellido") or "").split())
        nombres = " ".join(str(data.get("nombres") or "").split())
        email = str(data.get("email") or "").strip()
        observaciones = " ".join(str(data.get("observaciones") or "").split())
        cuil = limpiar_cuil(str(data.get("cuil") or "").strip())

        if not apellido or not nombres:
            raise PreperiodoError(
                422,
                "NOMBRE_REQUIRED",
                "Completá apellido y nombres del docente nuevo.",
            )

        problema = problema_cuil(cuil)
        if problema:
            raise PreperiodoError(422, "INVALID_CUIL", problema)

        problema = problema_email(email)
        if problema:
            raise PreperiodoError(422, "INVALID_EMAIL", problema)

        clave = clave_cuil(cuil)

        fichas = repo.fichas_por_claves([clave])
        if fichas:
            f = fichas[0]
            raise PreperiodoError(
                409,
                "CUIL_EN_BASE_MAESTRA",
                (
                    f"El CUIL ya existe en la base maestra institucional "
                    f"({_texto(f.get('nombre_completo'))}, "
                    f"{_texto(f.get('departamento'))}). Usá «Agregar docente "
                    "existente»."
                ),
            )

        fila = repo.planta_row_by_clave(pid, clave)
        if fila is not None and int(fila["id"]) != (planta_id or 0):
            self._rechazar_alta_existente(fila)

        preliminares = repo.preliminares(pid)
        if any(
            p["cuil_clave"] == clave and int(p["id"]) != (preliminar_id or 0)
            for p in preliminares
        ):
            raise PreperiodoError(
                409,
                "PRELIMINAR_DUPLICADO",
                "Ya hay un docente preliminar con ese CUIL en este Preperíodo.",
            )

        designacion = self._designacion_estimada(data)
        homonimos = posibles_homonimos(
            apellido,
            nombres,
            clave,
            repo.docentes_identidad(),
            preliminares,
            excluir_preliminar_id=preliminar_id,
        )
        advertencias = []
        if homonimos:
            advertencias.append(MSG_HOMONIMO)
        if not email:
            advertencias.append(MSG_EMAIL_VACIO)

        return {
            "apellido": apellido,
            "nombres": nombres,
            "cuil": cuil,
            "cuil_clave": clave,
            "email": email,
            "observaciones": observaciones,
            "designacion": designacion,
            "homonimos": homonimos,
            "advertencias": advertencias,
        }

    def verificar_preliminar(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        data: dict,
    ) -> dict:
        """Verificación previa (solo lectura): CUIL, duplicados, homónimos y
        horas derivadas, sin escribir nada."""
        scope = self.scope(record)
        self._require_read(record)
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        fid = data.get("planta_id")
        fid = self._id_entero(fid, "INVALID_PLANTA", "El docente indicado no es válido.") \
            if fid not in (None, "") else None

        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(
                    conn, scope.institution_id, scope.department_id
                )
                if repo.get_preperiodo(pid) is None:
                    raise PreperiodoError(
                        404,
                        "PREPERIODO_NOT_FOUND",
                        "El Preperíodo no existe en este departamento.",
                    )
                fila = repo.planta_row(pid, fid) if fid is not None else None
                try:
                    v = self._validar_preliminar(
                        repo,
                        pid,
                        data,
                        planta_id=fid,
                        preliminar_id=(fila or {}).get("preliminar_id"),
                    )
                except PreperiodoError as exc:
                    if exc.status == 404:
                        raise
                    return {
                        "valido": False,
                        "bloqueo": {"codigo": exc.code, "mensaje": exc.message},
                    }

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error(
                "preperiodo: verificar preliminar fallo: %s",
                type(exc).__name__,
            )
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None

        return {
            "valido": True,
            "cuil": v["cuil"],
            "horas": v["designacion"]["horas"],
            "homonimos": v["homonimos"],
            "advertencias": v["advertencias"],
        }

    def crear_preliminar(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        data: dict,
    ) -> dict:
        """Alta estimada de un docente NUEVO (preliminar). No crea ficha,
        designación, préstamo ni legajo reales."""
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )

        def run(conn, scope, repo, op):
            self._planta_editable(repo, pid)
            v = self._validar_preliminar(repo, pid, data)
            pre = repo.insert_preliminar(
                pid,
                apellido=v["apellido"],
                nombres=v["nombres"],
                cuil=v["cuil"],
                cuil_clave=v["cuil_clave"],
                email=v["email"],
                observaciones=v["observaciones"],
            )
            fila = repo.insert_planta_alta(
                pid,
                cuil=v["cuil"],
                cuil_clave=v["cuil_clave"],
                nombre=f"{v['apellido']}, {v['nombres']}",
                tipo_alta="nuevo",
                departamento_origen_id=None,
                departamento_origen_nombre=None,
                observaciones="",
                preliminar_id=int(pre["id"]),
            )
            repo.insert_planta_designacion_estimada(
                int(fila["id"]), **v["designacion"]
            )
            return {
                "preperiodo_id": pid,
                "planta_id": int(fila["id"]),
                "preliminar_id": int(pre["id"]),
                "movimiento": MOVIMIENTO_ALTA,
                "homonimos": v["homonimos"],
                "advertencias": v["advertencias"],
                "asignaciones_propuestas": self._al_entrar_a_planta(
                    conn, scope, repo, pid, int(fila["id"])
                ),
            }

        return self._escribir_planta(
            record,
            "preperiodo.planta.preliminar.crear",
            "cuil",
            clave_cuil(data.get("cuil")) or None,
            run,
        )

    def _fila_preliminar(
        self,
        repo: PreperiodoRepository,
        pid: int,
        fid: int,
    ) -> dict:
        fila = repo.planta_row(pid, fid)
        if fila is None:
            raise PreperiodoError(
                404,
                "PLANTA_NOT_FOUND",
                "El docente no figura en la planta de este Preperíodo.",
            )
        if fila.get("tipo_alta") != "nuevo" or fila.get("preliminar_id") is None:
            raise PreperiodoError(
                409,
                "NO_ES_PRELIMINAR",
                (
                    "El docente no es un docente preliminar (o ya fue "
                    "vinculado con un docente de la base maestra)."
                ),
            )
        return fila

    def actualizar_preliminar(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        planta_id: Any,
        data: dict,
    ) -> dict:
        """Edita la identidad y la designación estimada de un preliminar.
        Un cambio de CUIL repite TODAS las validaciones institucionales."""
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        fid = self._id_entero(
            planta_id, "INVALID_PLANTA", "El docente indicado no es válido."
        )

        def run(conn, scope, repo, op):
            self._planta_editable(repo, pid)
            fila = self._fila_preliminar(repo, pid, fid)
            prid = int(fila["preliminar_id"])
            v = self._validar_preliminar(
                repo, pid, data, planta_id=fid, preliminar_id=prid
            )
            # El CUIL de la fila de planta se actualiza por la FK compuesta.
            if repo.update_preliminar(
                pid,
                prid,
                apellido=v["apellido"],
                nombres=v["nombres"],
                cuil=v["cuil"],
                cuil_clave=v["cuil_clave"],
                email=v["email"],
                observaciones=v["observaciones"],
            ) is None or repo.update_planta_identidad(
                pid,
                fid,
                cuil=v["cuil"],
                nombre=f"{v['apellido']}, {v['nombres']}",
                tipo_alta="nuevo",
            ) is None or repo.update_designacion_estimada(
                pid, fid, **v["designacion"]
            ) is None:
                raise PreperiodoError(
                    409,
                    "PLANTA_CONFLICT",
                    "La planta cambió mientras se guardaba. Actualizá la pantalla.",
                )
            return {
                "preperiodo_id": pid,
                "planta_id": fid,
                "preliminar_id": prid,
                "homonimos": v["homonimos"],
                "advertencias": v["advertencias"],
                # Un cambio de CUIL puede hacerlo coincidir con un antecedente.
                "asignaciones_propuestas": self._al_entrar_a_planta(
                    conn, scope, repo, pid, fid
                ),
            }

        return self._escribir_planta(
            record, "preperiodo.planta.preliminar.actualizar", "planta_id", fid, run
        )

    def vincular_preliminar(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        planta_id: Any,
    ) -> dict:
        """Vincula un preliminar con el docente de la base maestra que tiene
        su MISMO CUIL. Conserva el mismo ``planta_id`` (y, en bloques
        siguientes, todas sus relaciones), su designación estimada y su
        estado en la planta. No crea fichas oficiales."""
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        fid = self._id_entero(
            planta_id, "INVALID_PLANTA", "El docente indicado no es válido."
        )

        def run(conn, scope, repo, op):
            self._planta_editable(repo, pid)
            fila = self._fila_preliminar(repo, pid, fid)
            clave = fila["cuil_clave"]
            c = self._candidatos(conn, scope, repo, [clave])[clave]

            if not c["fichas"]:
                raise PreperiodoError(
                    409,
                    "CUIL_NO_INSTITUCIONAL",
                    (
                        "El CUIL del preliminar todavía no existe en la base "
                        "maestra. La formalización de un docente nuevo "
                        "corresponde a la etapa de Aprobación."
                    ),
                )
            if not c["existente"]["puede"]:
                raise PreperiodoError(409, "ALTA_NOT_ALLOWED", c["existente"]["motivo"])

            mismo = repo.planta_row_by_clave(pid, clave)
            if mismo is None or int(mismo["id"]) != fid:
                raise PreperiodoError(
                    409,
                    "ALREADY_IN_PLANTA",
                    "Ese docente ya figura en otra fila de esta planta.",
                )

            if repo.update_planta_identidad(
                pid, fid, cuil=c["cuil"], nombre=c["nombre"], tipo_alta="existente"
            ) is None:
                raise PreperiodoError(
                    409,
                    "PLANTA_CONFLICT",
                    "La planta cambió mientras se guardaba. Actualizá la pantalla.",
                )
            return {
                "preperiodo_id": pid,
                "planta_id": fid,
                "preliminar_id": int(fila["preliminar_id"]),
                "identidad": "institucional",
                "advertencias": c["advertencias"],
                "asignaciones_propuestas": self._al_entrar_a_planta(
                    conn, scope, repo, pid, fid
                ),
            }

        return self._escribir_planta(
            record, "preperiodo.planta.preliminar.vincular", "planta_id", fid, run
        )

    # --------------------------------------------------------------
    # Docencia proyectada (Bloque 4)
    # --------------------------------------------------------------

    def _docencia_editable(
        self,
        repo: PreperiodoRepository,
        pid: int,
        *,
        requiere_planta: bool,
    ) -> dict:
        """Bloquea el Preperíodo (FOR UPDATE) si sigue editable."""
        pp = repo.lock_preperiodo_editable(pid)
        if pp is None:
            self._require_editable_preperiodo(repo, pid)  # 404 / 409 precisos
            raise PreperiodoError(
                409,
                "PREPERIODO_NOT_EDITABLE",
                "El Preperíodo ya no está disponible para edición.",
            )
        if requiere_planta and pp.get("planta_generada_en") is None:
            raise PreperiodoError(
                409,
                "PLANTA_NOT_GENERATED",
                "Primero generá la planta base de este Preperíodo.",
            )
        return pp

    def _docentes_historicos(self, lector, comision_id: int) -> list[dict]:
        """Docentes de la comisión histórica con las lecturas certificadas:
        ``Lector.asignaciones_comision`` (foto al cierre si el período es
        histórico); en un período no histórico, solo las asignaciones
        Activas."""
        df = lector.asignaciones_comision(int(comision_id))
        if df is None or df.empty:
            return []
        filas = df.to_dict(orient="records")
        periodo = lector.repo.read_raw(
            "SELECT periodo_id FROM comisiones WHERE id = %s", [int(comision_id)]
        )
        pid_hist = (
            int(periodo.iloc[0]["periodo_id"])
            if periodo is not None and not periodo.empty
            and pd.notna(periodo.iloc[0]["periodo_id"])
            else None
        )
        if pid_hist is None or not lector.es_historico(pid_hist):
            filas = [
                f for f in filas
                if _texto(f.get("estado") or "Activa").casefold() == "activa"
            ]
        out, vistos = [], set()
        for f in filas:
            k = clave_cuil(f.get("cuil"))
            if not k or k in vistos:
                continue
            vistos.add(k)
            out.append({
                "cuil": _texto(f.get("cuil")),
                "cuil_clave": k,
                "nombre": _texto(f.get("docente")) or _texto(f.get("cuil")),
                "rol": _texto(f.get("rol")),
                "horas": _numero(f.get("horas_asignadas")),
                "asignacion_origen_id": (
                    int(f["id"]) if pd.notna(f.get("id")) else None
                ),
            })
        return out

    def _fuentes_historicas(self, repo, periodo_hist, reclamadas) -> list[dict]:
        """Comisiones del período histórico con su identidad académica
        canónica (las ya reclamadas por un ``comision_origen_id`` quedan
        fuera)."""
        out = []
        if periodo_hist is None:
            return out
        for f in repo.source_commissions(int(periodo_hist["id"])):
            if int(f["id"]) in reclamadas:
                continue
            vinculos = repo.source_comision_materias(int(f["id"]))
            if not vinculos and f.get("materia_id") is not None:
                respaldo = repo.basic_materia_snapshot(int(f["materia_id"]))
                vinculos = [respaldo] if respaldo else []
            out.append(dict(
                f,
                identidad=self._identidad_academica(
                    f.get("opcion_curricular_id") is not None,
                    vinculos,
                    f.get("codigo_principal"),
                    f.get("asignatura_principal"),
                ),
            ))
        return out

    def _importar_horarios(self, repo, lector, cid: int, hid: int) -> int:
        n = 0
        df = lector.horarios_comision(int(hid))
        for h in ([] if df is None or df.empty else df.to_dict(orient="records")):
            try:
                f = normalizar_franja(h.get("dia"), h.get("hora_inicio"), h.get("hora_fin"))
            except PreperiodoError:
                continue  # franja histórica inválida (día fuera de catálogo o 0 horas)
            if repo.insert_horario(
                cid,
                origen="historico",
                horario_origen_id=int(h["id"]) if pd.notna(h.get("id")) else None,
                conflicto_ignorar=True,
                **f,
            ):
                n += 1
        return n

    def _importar_personalizado(self, repo, lector, asignacion_id: int, origen_id: int) -> None:
        reales = lector.horarios_reales_asignacion(int(origen_id))
        for h in ([] if reales is None or reales.empty else reales.to_dict(orient="records")):
            if h.get("id") is None or pd.isna(h.get("id")):
                continue  # sin horario personalizado: hereda el de la comisión
            try:
                f = normalizar_franja(h.get("dia"), h.get("hora_inicio"), h.get("hora_fin"))
            except PreperiodoError:
                continue
            repo.insert_horario_asignacion(
                int(asignacion_id),
                origen="historico",
                horario_origen_id=int(h["id"]),
                conflicto_ignorar=True,
                **f,
            )

    def _lector(self, conn, scope: Scope) -> ComisionesLector:
        return ComisionesLector(
            ComisionesRepository(conn, scope.institution_id, scope.department_id),
            self.today(),
        )

    def _antecedente(
        self,
        repo: PreperiodoRepository,
        c: dict,
        periodo_hist: Optional[dict],
        fuentes_cache: dict,
        reclamadas: set[int],
        *,
        verificar_origen: bool = False,
    ) -> dict:
        """Antecedente histórico de una comisión planificada: su
        ``comision_origen_id`` (si sigue existiendo) o la equivalencia
        conceptual única (``resolver_equivalente``).

        ``verificar_origen`` (recálculo por cambio académico): la comisión
        de origen solo sigue siendo antecedente si su identidad académica
        (``_identidad_academica`` + opción curricular) coincide con la
        nueva composición."""
        identidad = self._identidad_academica(
            c.get("opcion_curricular_id") is not None,
            c.get("materias") or [],
            c.get("codigo_principal"),
            c.get("asignatura_principal"),
        )
        origen_id = c.get("comision_origen_id")
        real = repo.comision_real(int(origen_id)) if origen_id else None
        if real is not None:
            if not verificar_origen:
                return {"metodo": "origen", "comision_historica_id": int(origen_id),
                        "candidatos": 1}
            origen = next(
                (f for f in self._fuentes_historicas(
                    repo,
                    {"id": real["periodo_id"]} if real.get("periodo_id") else None,
                    set(),
                ) if int(f["id"]) == int(origen_id)),
                None,
            )
            if (
                origen is not None
                and origen["identidad"] == identidad
                and origen.get("opcion_curricular_id") == c.get("opcion_curricular_id")
            ):
                return {"metodo": "origen", "comision_historica_id": int(origen_id),
                        "candidatos": 1}
        if "fuentes" not in fuentes_cache:
            fuentes_cache["fuentes"] = self._fuentes_historicas(
                repo, periodo_hist, reclamadas
            )
        return resolver_equivalente(c, identidad, fuentes_cache["fuentes"])

    def _proponer_historicos(
        self,
        repo: PreperiodoRepository,
        lector_fn: Callable[[], Any],
        pid: int,
        *,
        comision_ids: Optional[set[int]] = None,
        planta_ids: Optional[set[int]] = None,
    ) -> int:
        """Propone (crea) la asignación histórica de cada docente de la foto
        histórica de una comisión que HOY integra la planta proyectada.

        Solo crea el par docente-comisión si nunca existió: una asignación
        quitada por el usuario sigue quitada; una inactiva por Baja se
        reactiva sola (la inactividad es derivada) al volver el docente.
        ``comision_ids`` / ``planta_ids`` acotan la revisión."""
        planta = {
            r["cuil_clave"]: r
            for r in repo.planta(pid)
            if r["en_planta"]
            and r.get("cuil_clave")
            and (planta_ids is None or int(r["id"]) in planta_ids)
        }
        if not planta:
            return 0
        vigentes = {
            int(r["preperiodo_comision_id"])
            for r in repo.referencias(pid)
            if r.get("comision_historica_id") and r["docentes_importados"]
        }
        lector = None
        creadas = 0
        for d in repo.referencia_docentes(pid):
            cid = int(d["preperiodo_comision_id"])
            if cid not in vigentes or (comision_ids is not None and cid not in comision_ids):
                continue
            fila = planta.get(d["cuil_clave"])
            if fila is None:
                continue  # no disponible: no se asigna ni cubre
            if repo.asignacion_por_par(cid, int(fila["id"])) is not None:
                continue  # el par ya existe (activo, quitado o inactivo): no se pisa
            nueva = repo.insert_asignacion(
                pid, cid, int(fila["id"]),
                origen="historico",
                asignacion_origen_id=d.get("asignacion_origen_id"),
                conflicto_ignorar=True,
            )
            if not nueva:
                continue
            creadas += 1
            if d.get("asignacion_origen_id"):
                lector = lector or lector_fn()
                self._importar_personalizado(
                    repo, lector, int(nueva["id"]), int(d["asignacion_origen_id"])
                )
        return creadas

    def _al_entrar_a_planta(self, conn, scope: Scope, repo, pid: int, fid: int) -> int:
        """Regeneración automática: un docente que pasa a integrar la planta
        (Alta, preliminar, restitución, restauración o vinculación) se
        propone en las comisiones cuyo antecedente histórico lo incluye."""
        fila = repo.planta_row(pid, fid)
        if fila is None or not fila["en_planta"]:
            return 0
        return self._proponer_historicos(
            repo, lambda: self._lector(conn, scope), pid, planta_ids={int(fid)}
        )

    def _importar_antecedente(self, repo, lector_fn, cid: int, ref: dict) -> int:
        """Importa UNA sola vez los horarios estimados y la foto de docentes
        del antecedente. Devuelve la cantidad de horarios importados."""
        hid = ref.get("comision_historica_id") if ref else None
        if not hid:
            return 0
        n = 0
        if not ref["horarios_importados"]:
            n = self._importar_horarios(repo, lector_fn(), cid, int(hid))
            repo.marcar_referencia(cid, horarios=True)
        if not ref["docentes_importados"]:
            for d in self._docentes_historicos(lector_fn(), int(hid)):
                repo.insert_referencia_docente(cid, d)
            repo.marcar_referencia(cid, docentes=True)
        return n

    def _generar_referencias(
        self,
        conn,
        scope: Scope,
        repo: PreperiodoRepository,
        pid: int,
        correlation_id: Optional[str],
        comision_ids: Optional[list[int]] = None,
    ) -> dict:
        """Referencia histórica IDEMPOTENTE de las comisiones planificadas.

        - Resuelve el antecedente (``comision_origen_id`` o equivalencia
          conceptual única). Una referencia establecida no se reemplaza
          aquí (solo un cambio académico la recalcula); ``ninguna`` /
          ``ambigua`` se reintentan.
        - Copia los horarios históricos como estimados UNA sola vez
          (``horarios_importados``): si el usuario después los cambió o
          eliminó, no se pisan.
        - Guarda la foto de los docentes históricos UNA vez.
        - Con planta generada, propone a los docentes históricos que hoy
          integran la planta (``_proponer_historicos``).
        """
        pp = repo.get_preperiodo(pid)
        todas = _planned_commissions(repo, pid)
        elegidas = set(comision_ids) if comision_ids is not None else None
        planificadas = [c for c in todas if elegidas is None or int(c["id"]) in elegidas]
        cuenta = {"referencias": 0, "horarios": 0, "asignaciones": 0, "ambiguas": 0}
        if not planificadas:
            return cuenta

        cache_lector: dict = {}

        def lector_fn():
            if "l" not in cache_lector:
                cache_lector["l"] = self._lector(conn, scope)
            return cache_lector["l"]

        periodo_hist = repo.same_semester_previous_year(
            int(pp["anio_objetivo"]), int(pp["semestre_objetivo"])
        )
        reclamadas = {
            int(c["comision_origen_id"]) for c in todas if c.get("comision_origen_id")
        }
        refs = {int(r["preperiodo_comision_id"]): r for r in repo.referencias(pid)}
        fuentes_cache: dict = {}

        for c in planificadas:
            cid = int(c["id"])
            ref = refs.get(cid)
            if ref is None or ref["metodo"] in ("ninguna", "ambigua"):
                res = self._antecedente(repo, c, periodo_hist, fuentes_cache, reclamadas)
                repo.upsert_referencia(
                    cid,
                    metodo=res["metodo"],
                    comision_historica_id=res["comision_historica_id"],
                    candidatos=res["candidatos"],
                    correlation_id=correlation_id,
                )
                cuenta["referencias"] += 1
                cuenta["ambiguas"] += res["metodo"] == "ambigua"
                ref = self._referencia(repo, pid, cid)

            cuenta["horarios"] += self._importar_antecedente(repo, lector_fn, cid, ref)

        if pp.get("planta_generada_en") is not None:
            cuenta["asignaciones"] += self._proponer_historicos(
                repo, lector_fn, pid,
                comision_ids={int(c["id"]) for c in planificadas},
            )

        return cuenta

    @staticmethod
    def _referencia(repo: PreperiodoRepository, pid: int, cid: int) -> Optional[dict]:
        return next(
            (r for r in repo.referencias(pid) if int(r["preperiodo_comision_id"]) == cid),
            None,
        )

    def _clave_academica(self, c: dict) -> tuple:
        """Lo que define conceptualmente a una comisión planificada para su
        antecedente: identidad académica canónica (``_identidad_academica``),
        materia principal y opción curricular. Nombre, turno, sede,
        modalidad y observaciones NO forman parte."""
        return (
            self._identidad_academica(
                c.get("opcion_curricular_id") is not None,
                c.get("materias") or [],
                c.get("codigo_principal"),
                c.get("asignatura_principal"),
            ),
            _clave_materia(c.get("codigo_principal"), c.get("asignatura_principal")),
            c.get("opcion_curricular_id"),
        )

    def _recalcular_antecedente(
        self,
        conn,
        scope: Scope,
        repo: PreperiodoRepository,
        pid: int,
        cid: int,
        correlation_id: Optional[str],
    ) -> dict:
        """Cambió la composición académica de la comisión: invalida y
        recalcula su antecedente histórico.

        - El antecedente anterior queda en ``preperiodo_referencia_historial``
          (con la foto de sus docentes).
        - Se retira solo lo AUTOMÁTICO del antecedente anterior: horarios
          copiados nunca editados y propuestas históricas sin ninguna
          decisión del usuario. Horarios manuales, asignaciones manuales,
          quitadas, con rol elegido o con horario personalizado editado se
          conservan.
        - El nuevo antecedente puede quedar ``ninguna`` / ``ambigua``: no se
          inventa una coincidencia.
        - Los horarios del nuevo antecedente se copian solo si la comisión
          quedó sin horarios (no se mezclan con horarios del usuario)."""
        pp = repo.get_preperiodo(pid)
        c = self._planned_commission_by_id(repo, pid, cid)
        anterior = self._referencia(repo, pid, cid)
        if c is None:
            return {"recalculada": False}
        if anterior is None:
            self._generar_referencias(conn, scope, repo, pid, correlation_id, [cid])
            return {"recalculada": False}

        todas = _planned_commissions(repo, pid)
        reclamadas = {
            int(x["comision_origen_id"])
            for x in todas
            if x.get("comision_origen_id") and int(x["id"]) != cid
        }
        periodo_hist = repo.same_semester_previous_year(
            int(pp["anio_objetivo"]), int(pp["semestre_objetivo"])
        )
        res = self._antecedente(
            repo, c, periodo_hist, {}, reclamadas, verificar_origen=True
        )
        mismo = (
            res["comision_historica_id"] is not None
            and anterior.get("comision_historica_id") is not None
            and int(res["comision_historica_id"]) == int(anterior["comision_historica_id"])
        )
        if mismo:
            return {"recalculada": False, "metodo": anterior["metodo"]}

        docentes_previos = [
            d for d in repo.referencia_docentes(pid)
            if int(d["preperiodo_comision_id"]) == cid
        ]
        horarios_retirados = repo.delete_horarios_historicos(cid)
        asignaciones_retiradas = repo.delete_asignaciones_automaticas(cid)
        repo.insert_referencia_historial(
            cid,
            anterior,
            docentes=docentes_previos,
            horarios_retirados=horarios_retirados,
            asignaciones_retiradas=asignaciones_retiradas,
            correlation_id=correlation_id,
        )
        repo.delete_referencia_docentes(cid)
        repo.reemplazar_referencia(
            cid,
            metodo=res["metodo"],
            comision_historica_id=res["comision_historica_id"],
            candidatos=res["candidatos"],
            correlation_id=correlation_id,
        )
        if repo.cantidad_horarios(cid) > 0:
            # El usuario ya definió horarios: no se mezclan con los nuevos.
            repo.marcar_referencia(cid, horarios=True)

        cache_lector: dict = {}

        def lector_fn():
            if "l" not in cache_lector:
                cache_lector["l"] = self._lector(conn, scope)
            return cache_lector["l"]

        horarios = self._importar_antecedente(
            repo, lector_fn, cid, self._referencia(repo, pid, cid)
        )
        asignaciones = 0
        if pp.get("planta_generada_en") is not None:
            asignaciones = self._proponer_historicos(
                repo, lector_fn, pid, comision_ids={cid}
            )
        return {
            "recalculada": True,
            "metodo": res["metodo"],
            "horarios_retirados": horarios_retirados,
            "asignaciones_retiradas": asignaciones_retiradas,
            "horarios_importados": horarios,
            "asignaciones_propuestas": asignaciones,
        }

    def generar_docencia(self, record: SessionRecord, preperiodo_id: Any) -> dict:
        """Genera (idempotente) las referencias históricas faltantes de todas
        las comisiones planificadas, sin pisar decisiones del usuario."""
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            return {
                "preperiodo_id": pid,
                **self._generar_referencias(conn, scope, repo, pid, op.correlation_id),
            }

        return self._escribir_planta(
            record, "preperiodo.docencia.generar", "preperiodo_id", pid, run
        )

    def _docentes_por_planta(self, conn, scope, repo, pid: int, inicio_objetivo: date) -> dict:
        """Docentes de la planta con su movimiento derivado y sus roles
        posibles (designación proyectada; préstamos: designación vigente del
        departamento de origen)."""
        por_planta: dict[int, list[dict]] = {}
        for row in repo.planta_designaciones(pid):
            por_planta.setdefault(int(row["planta_id"]), []).append(
                designacion_planta(row, inicio_objetivo)
            )
        filas = {int(r["id"]): r for r in repo.planta(pid)}
        docentes = {
            fid: docente_planta(r, por_planta.get(fid, [])) for fid, r in filas.items()
        }
        for d in docentes.values():
            d["roles"] = roles_desde_cargos(d["cargos"])
            # Capacidad (Bloque 5): designaciones proyectadas de la planta
            # (foto + cambio proyectado, o estimada de Altas y preliminares).
            d["designaciones_capacidad"] = [
                dict(
                    x,
                    departamento_id=scope.department_id,
                    fuente=(
                        "estimada" if x["origen"] == "estimada"
                        else "proyectada" if x["cambio_proyectado"] else "foto"
                    ),
                )
                for x in d["designaciones"]
            ]

        prestamos = [d for d in docentes.values() if d["tipo_alta"] == "prestamo"]
        if prestamos:
            periodo = PeriodosRepository(
                conn, scope.institution_id, scope.department_id
            ).last_period()
            desig = (
                repo.designaciones_equivalentes_por_claves(
                    [d["cuil_clave"] for d in prestamos], int(periodo["id"])
                )
                if periodo is not None
                else []
            )
            hoy = self.today()
            for d in prestamos:
                origen = filas[d["id"]].get("departamento_origen_id")
                vigentes = [
                    x for x in desig
                    if x["cuil_clave"] == d["cuil_clave"]
                    and x.get("departamento_id") == origen
                    and designacion_vigente(
                        x, hoy, _texto(x.get("periodo_estado")).casefold() == "cerrado"
                    )
                ]
                d["roles"] = roles_desde_cargos([
                    x.get("cargo") for x in vigentes
                    if not es_funcion_no_docente(x.get("funcion_no_docente"))
                ])
                # Préstamo: capacidad desde la designación VIGENTE del
                # departamento de origen (no se crea una designación local).
                d["designaciones_capacidad"] = [
                    designacion_oficial_capacidad(x, "prestamo", "departamento_origen")
                    for x in vigentes
                ]
        return docentes

    def docencia(self, record: SessionRecord, preperiodo_id: Any) -> dict:
        """Docencia proyectada (solo lectura): comisiones planificadas con su
        referencia histórica, horarios estimados, asignaciones (estado, rol y
        horas derivados), docentes históricos, cobertura y superposiciones."""
        scope = self.scope(record)
        self._require_read(record)
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )

        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(conn, scope.institution_id, scope.department_id)
                pp, comisiones, refs, datos = self._leer_docencia(conn, scope, repo, pid)

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error("preperiodo: lectura docencia fallo: %s", type(exc).__name__)
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None

        salida, superposiciones, resumen = armar_docencia(comisiones, refs, datos)
        editable = (
            bool(pp.get("activo"))
            and str(pp.get("estado") or "").strip().lower() == "borrador"
        )
        actor = policy.actor_from_session(record.user, record.scope)
        puede = policy.decide(actor, ACTION_WRITE).allowed and editable

        return {
            "preperiodo_id": pid,
            "planta_generada": pp.get("planta_generada_en") is not None,
            "comisiones": salida,
            "resumen": resumen,
            "superposiciones": superposiciones,
            "permisos": {
                "puede_editar": bool(puede),
                "puede_asignar": bool(puede and pp.get("planta_generada_en") is not None),
            },
            "catalogos": {"dias": list(ComisionesRules.DIAS_SEMANA)},
        }

    def _leer_docencia(self, conn, scope: Scope, repo: PreperiodoRepository, pid: int):
        """Lecturas de la docencia proyectada (compartidas por Docencia y
        Carga): una sola fuente para que ambas vistas coincidan."""
        pp = repo.get_preperiodo(pid)
        if pp is None:
            raise PreperiodoError(
                404, "PREPERIODO_NOT_FOUND",
                "El Preperíodo no existe en este departamento.",
            )
        inicio, _ = fechas_periodo_objetivo(pp["anio_objetivo"], pp["semestre_objetivo"])
        comisiones = _planned_commissions(repo, pid)
        refs = {int(r["preperiodo_comision_id"]): r for r in repo.referencias(pid)}
        historial = repo.referencia_historial(pid)
        datos = {
            "historial": historial,
            "ref_docentes": repo.referencia_docentes(pid),
            "horarios": repo.horarios(pid),
            "asignaciones": repo.asignaciones(pid),
            "personalizados": repo.horarios_asignacion(pid),
            "docentes": self._docentes_por_planta(conn, scope, repo, pid, inicio),
            "historicas": {
                int(r["id"]): r for r in repo.comisiones_reales(
                    [int(r["comision_historica_id"])
                     for r in list(refs.values()) + historial
                     if r.get("comision_historica_id")]
                )
            },
            "cargas": repo.materias_carga_semanal(
                [int(c["materia_id"]) for c in comisiones
                 if c.get("materia_id") is not None]
            ),
        }
        return pp, comisiones, refs, datos

    def carga(self, record: SessionRecord, preperiodo_id: Any) -> dict:
        """Carga docente proyectada y capacidad (Bloque 5), DERIVADA en cada
        lectura (no hay totales persistidos ni acción de recálculo)."""
        scope = self.scope(record)
        self._require_read(record)
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )

        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(conn, scope.institution_id, scope.department_id)
                local = self._carga_local(conn, scope, repo, pid)
                institucional = self._consolidacion_institucional(conn, scope, repo, local)

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error("preperiodo: lectura carga fallo: %s", type(exc).__name__)
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None

        filas = local["filas"]
        for f in filas:
            if f["planta_id"] in institucional["docentes"]:
                f["institucional"] = institucional["docentes"][f["planta_id"]]
        resumen = dict(local["resumen"])
        consolidados = list(institucional["docentes"].values())
        resumen["institucional"] = {
            "sobrecarga": sum(1 for x in consolidados if x["estado"] == "sobrecarga"),
            "con_otros_departamentos": sum(1 for x in consolidados if x["otros_departamentos"]),
            "conflictos": sum(1 for x in consolidados if "CONFLICTO_HORARIO_INTERDEPARTAMENTAL"
                              in x["indicadores"]),
            "incompletas": sum(1 for x in consolidados if x["incompleta"]),
        }
        return {
            "preperiodo_id": pid,
            "planta_generada": local["pp"].get("planta_generada_en") is not None,
            "docentes": filas,
            "resumen": resumen,
            "componentes": {
                # Vigentes (Bloque 6) + estimados (Bloque 7) + institucional (Bloque 8).
                "investigacion": COMPONENTE_INCORPORADO,
                "extension": COMPONENTE_INCORPORADO,
                "estimados": COMPONENTE_INCORPORADO,
                "institucional": COMPONENTE_INCORPORADO,
            },
            "periodo_origen_proyectos": local["periodo_origen"],
            "otros_preperiodos": institucional["preperiodos"],
        }

    def validaciones(self, record: SessionRecord, preperiodo_id: Any) -> dict:
        """Estado integral del Preperíodo (Bloque 10): bloqueos estructurales,
        advertencias de planificación, información y resumen por módulo.
        DERIVADO en cada lectura y de solo lectura (no aprueba ni cierra nada;
        lo reutilizará ``feat-preperiodo-aprobacion``)."""
        scope = self.scope(record)
        self._require_read(record)
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(conn, scope.institution_id, scope.department_id)
                local = self._carga_local(conn, scope, repo, pid)
                institucional = self._consolidacion_institucional(conn, scope, repo, local)
                planta = repo.planta(pid)
                integridad = repo.integridad(pid)
        except PreperiodoError:
            raise
        except Exception as exc:
            log.error("preperiodo: lectura de validaciones fallo: %s", type(exc).__name__)
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None
        out = VALIDACIONES.consolidar(planta, local["comisiones"], local["filas"], institucional["docentes"],
                                      local["vigentes"], local["estimados"], integridad)
        pp = local["pp"]
        return dict(out, preperiodo_id=pid, preperiodo_estado=_texto(pp.get("estado")),
                    planta_generada=pp.get("planta_generada_en") is not None)

    def _carga_local(self, conn, scope: Scope, repo: PreperiodoRepository, pid: int) -> dict:
        """Motor LOCAL de carga de UN Preperíodo (Bloques 5-7): docencia,
        no lectivas, Investigación / Extensión vigentes y estimadas, capacidad
        local. NO consolida con otros departamentos: la capa institucional lo
        invoca para cada Preperíodo y nunca al revés (sin recursión)."""
        pp, comisiones, refs, datos = self._leer_docencia(conn, scope, repo, pid)
        # Porcentaje del departamento con la lectura certificada
        # (``config_productividad_departamento``, acotado a 0..200).
        porcentaje = float(
            _porcentaje_horas_no_lectivas_v148(
                _LectorComoUnidad(self._lector(conn, scope))
            ) or 0
        )
        proyectos = self._proyectos_vigentes(conn, scope, repo, pp, datos["docentes"])
        estimados = self._proyectos_estimados(repo, pid)
        salida, superposiciones, _ = armar_docencia(comisiones, refs, datos)
        por_docente: dict[int, dict[str, list[dict]]] = {}
        for tipo in PV.TIPOS:
            for fid, items in proyectos[tipo]["por_docente"].items():
                por_docente.setdefault(fid, {})[tipo] = items
            for fid, items in estimados[tipo]["por_docente"].items():
                por_docente.setdefault(fid, {})[f"{tipo}_estimada"] = items
        filas, resumen = armar_carga(
            datos["docentes"], salida, superposiciones, porcentaje, por_docente
        )
        # Qué componentes existen (otro departamento puede estar a mitad de
        # planificación: ausencia no es "0 definitivo").
        motivos = []
        if pp.get("planta_generada_en") is None:
            motivos.append("La planta proyectada todavía no se generó.")
        if not comisiones:
            motivos.append("Todavía no hay comisiones planificadas.")
        elif not refs:
            motivos.append("La docencia proyectada todavía no se generó.")
        return {
            "pp": pp,
            "docentes": datos["docentes"],
            "filas": filas,
            "resumen": resumen,
            "periodo_origen": proyectos["periodo_origen"],
            "incompleta": motivos,
            # Para la validación integral (misma lectura, sin recalcular).
            "comisiones": salida,
            "vigentes": proyectos,
            "estimados": estimados,
        }

    def _consolidacion_institucional(self, conn, scope: Scope, repo: PreperiodoRepository,
                                     local: dict) -> dict:
        """Capa INSTITUCIONAL (Bloque 8) para los docentes de ESTA planta.

        Por cada otro departamento de la institución donde la persona (misma
        clave de CUIL; nunca por nombre) tiene presencia, una sola fuente:
        su Preperíodo relevante (mismo objetivo, activo, no cancelado) leído
        con el motor LOCAL ``_carga_local`` -- nunca con esta capa --, o la
        referencia oficial certificada si no lo tiene (designaciones vigentes
        de la lectura institucional y renovación certificada de proyectos
        vigentes; sin docencia proyectada). Solo lectura; nada se guarda."""
        pp = local["pp"]
        pid = int(pp["id"])
        anio, semestre = int(pp["anio_objetivo"]), int(pp["semestre_objetivo"])
        dep_local = scope.department_id
        nombres = repo.departamentos_institucion()
        relevantes = INST.preperiodos_relevantes(
            repo.preperiodos_mismo_objetivo(anio, semestre), pid, dep_local
        )
        locales = {
            fid: d for fid, d in local["docentes"].items()
            if d.get("en_planta") and d.get("cuil_clave")
        }
        claves = sorted({d["cuil_clave"] for d in locales.values()})

        # Motor LOCAL de cada otro Preperíodo relevante (no ambiguo).
        otros: dict[int, dict] = {}
        for dep_b, info in relevantes.items():
            if info["ambigua"]:
                continue
            fila_pp = info["preperiodos"][0]
            sc = Scope(institution_id=scope.institution_id, department_id=dep_b,
                       institution=scope.institution,
                       department={"id": dep_b, "nombre": fila_pp["departamento"]})
            try:
                with conn.transaction():
                    res = self._carga_local(
                        conn, sc, PreperiodoRepository(conn, scope.institution_id, dep_b), int(fila_pp["id"])
                    )
            except Exception as exc:  # otro departamento no rompe la lectura local
                log.error("preperiodo: carga local de otro departamento fallo: %s", type(exc).__name__)
                otros[dep_b] = {"pp": fila_pp, "error": True}
                continue
            por_clave: dict[str, dict] = {}
            for d in sorted(res["docentes"].values(), key=lambda x: (bool(x.get("en_planta")), -int(x["id"]))):
                if d.get("cuil_clave"):
                    por_clave[d["cuil_clave"]] = d
            otros[dep_b] = {"pp": fila_pp, "res": res, "por_clave": por_clave,
                            "filas": {f["planta_id"]: f for f in res["filas"]}}

        # Referencia oficial (departamentos sin Preperíodo relevante).
        origen = repo.periodo_anterior_a(anio, semestre)
        inicio, fin = fechas_periodo_objetivo(anio, semestre)
        oficiales: list[dict] = []
        participaciones: dict[str, list[dict]] = {t: [] for t in PV.TIPOS}
        if origen is not None and claves:
            hoy = self.today()
            oficiales = [
                x for x in repo.designaciones_equivalentes_por_claves(claves, int(origen["id"]), con_ficha=True)
                if designacion_vigente(x, hoy, _texto(x.get("periodo_estado")).casefold() == "cerrado")
            ]
            destino = PV.periodo_destino(anio, inicio, fin)
            for tipo in PV.TIPOS:
                por_dep: dict[Any, list[dict]] = {}
                for r in repo.participaciones_institucionales(tipo, claves, int(origen["id"])):
                    por_dep.setdefault(r.get("departamento_id"), []).append(r)
                for filas_dep in por_dep.values():  # la renovación certificada es por departamento
                    participaciones[tipo] += PV.renovar_participaciones(filas_dep, destino)[0]

        departamento_local = {"id": dep_local, "nombre": nombres.get(dep_local, "")}
        docentes = {}
        for fid, d in locales.items():
            k = d["cuil_clave"]
            deps = {x["departamento_id"] for x in oficiales if x["cuil_clave"] == k}
            deps |= {p["departamento_id"] for t in PV.TIPOS for p in participaciones[t] if p["cuil_clave"] == k}
            deps |= {dep_b for dep_b, o in otros.items() if k in o.get("por_clave", {})}
            deps = sorted(x for x in deps if x is not None and int(x) != dep_local)
            aportes = [
                self._aporte_departamento(int(dep_b), nombres.get(int(dep_b), ""), k, relevantes.get(int(dep_b)),
                                          otros.get(int(dep_b)), oficiales, participaciones)
                for dep_b in deps
            ]
            fila = next(f for f in local["filas"] if f["planta_id"] == fid)
            propias = [x for x in d.get("designaciones_capacidad") or []
                       if x.get("fuente") != "departamento_origen"]
            docentes[fid] = INST.consolidar_docente(fila, propias, departamento_local, pid, aportes)

        return {
            "docentes": docentes,
            "preperiodos": [
                {"departamento_id": dep_b, "departamento": nombres.get(dep_b, ""), "ambigua": info["ambigua"],
                 "preperiodos": [{"id": int(x["id"]), "estado": x["estado"]} for x in info["preperiodos"]]}
                for dep_b, info in sorted(relevantes.items())
            ],
        }

    @staticmethod
    def _aporte_departamento(dep_b: int, nombre: str, clave: str, relevante: Optional[dict],
                             otro: Optional[dict], oficiales: list[dict],
                             participaciones: dict[str, list[dict]]) -> dict:
        """Aporte de UN otro departamento para la persona ``clave`` (fuente
        exclusiva: proyección del Preperíodo o referencia oficial)."""
        def referencia(fuente: str, motivos: list[str], preperiodo: Optional[dict]) -> dict:
            comp = {
                tipo: {
                    "vigente": {"detalle": [
                        {"tipo": tipo, "proyecto_id": p.get("proyecto_id"), "participacion_id": int(p["id"]),
                         "codigo": _texto(p.get("codigo_proyecto")), "nombre": _texto(p.get("nombre_proyecto")),
                         "rol": _texto(p.get("rol")), "horas": _horas(p.get("horas_asignadas"))}
                        for p in participaciones[tipo]
                        if p["cuil_clave"] == clave and p.get("departamento_id") == dep_b
                    ]},
                    "estimada": {"detalle": []},
                }
                for tipo in PV.TIPOS
            }
            return {
                "departamento_id": dep_b, "departamento": nombre, "fuente": fuente,
                "preperiodo": preperiodo, "presencia": None, "incompleta": True,
                "motivos": motivos + [INST.SIN_PROYECCION + " (docencia): no hay regla oficial que la proyecte; "
                                      "capacidad y proyectos vigentes como referencia oficial."],
                "designaciones": [
                    designacion_oficial_capacidad(x, "oficial", "referencia_oficial")
                    for x in oficiales if x["cuil_clave"] == clave and x.get("departamento_id") == dep_b
                ],
                "docencia": None, **comp,
            }

        def info_pp(f: dict) -> dict:
            return {"id": int(f["id"]), "anio": int(f["anio_objetivo"]), "semestre": int(f["semestre_objetivo"]),
                    "estado": f["estado"]}

        if relevante is None:
            return referencia(INST.FUENTE_REFERENCIA, [], None)
        if relevante["ambigua"]:
            return referencia(INST.FUENTE_AMBIGUA, [
                f"Hay {len(relevante['preperiodos'])} Preperíodos relevantes para el mismo objetivo: no se elige "
                "uno; fuente ambigua."], None)
        if otro is None or otro.get("error"):
            return referencia(INST.FUENTE_REFERENCIA, ["No se pudo leer el Preperíodo de este departamento."],
                              info_pp(relevante["preperiodos"][0]))
        pp_b = info_pp(otro["pp"])
        res = otro["res"]
        if res["pp"].get("planta_generada_en") is None:
            return referencia(INST.FUENTE_REFERENCIA, list(res["incompleta"]), pp_b)
        fila_planta = otro["por_clave"].get(clave)
        base = {"departamento_id": dep_b, "departamento": nombre, "fuente": INST.FUENTE_PREPERIODO,
                "preperiodo": pp_b, "incompleta": bool(res["incompleta"]), "motivos": list(res["incompleta"])}
        if fila_planta is None or not fila_planta.get("en_planta"):
            presencia = "no_en_planta" if fila_planta is None else fila_planta.get("movimiento")
            return dict(base, presencia=presencia, designaciones=[], docencia=None,
                        investigacion=None, extension=None,
                        motivos=base["motivos"] + ["No integra la planta proyectada de este departamento: no aporta "
                                                   "capacidad ni carga."])
        fila = otro["filas"][int(fila_planta["id"])]
        return dict(
            base, presencia="en_planta", movimiento=fila_planta.get("movimiento"),
            tipo_alta=fila_planta.get("tipo_alta"),
            # Solo las designaciones PROPIAS de ese departamento: las de origen
            # de un préstamo pertenecen a otro departamento (se cuentan allí).
            designaciones=[x for x in fila_planta.get("designaciones_capacidad") or []
                           if x.get("fuente") != "departamento_origen"],
            docencia={k: fila["docencia"][k] for k in ("frente_comision", "no_lectivas", "total",
                                                       "horas_sin_horario", "horas_con_horario_unicas")}
            | {"comisiones": [{k: c[k] for k in ("comision", "materias", "horas", "fuente", "franjas")}
                              for c in fila["docencia"]["comisiones"]]},
            investigacion=fila["investigacion"], extension=fila["extension"],
        )


    def _proyectos_vigentes(self, conn, scope: Scope, repo: PreperiodoRepository,
                            pp: dict, docentes: dict) -> dict:
        """Investigación y Extensión vigentes en el período objetivo: proyección
        de la renovación certificada desde el período institucional
        INMEDIATAMENTE ANTERIOR al objetivo (regla certificada
        ``get_periodo_anterior_cronologico``). Es determinístico respecto del
        objetivo: crear después un período más nuevo no cambia la fuente.
        Sin período anterior no hay participaciones. Solo lectura."""
        inicio, fin = fechas_periodo_objetivo(pp["anio_objetivo"], pp["semestre_objetivo"])
        destino = PV.periodo_destino(int(pp["anio_objetivo"]), inicio, fin)
        origen = repo.periodo_anterior_a(int(pp["anio_objetivo"]), int(pp["semestre_objetivo"]))
        # Relación por CUIL normalizado (nunca por nombre); si una persona
        # tuviera más de una fila, gana la que integra la planta proyectada.
        planta_por_clave: dict[str, dict] = {}
        for d in sorted(docentes.values(), key=lambda x: (bool(x.get("en_planta")), -int(x["id"]))):
            if d.get("cuil_clave"):
                planta_por_clave[d["cuil_clave"]] = d
        out: dict = {
            "periodo_origen": (
                {"id": int(origen["id"]), "nombre": _texto(origen.get("nombre"))} if origen else None
            ),
            "periodo_objetivo": destino,
            "aviso_origen": (
                None if origen else
                "No existe un período institucional anterior al período objetivo: no hay "
                "participaciones oficiales para proyectar."
            ),
        }
        lecturas = {
            "investigacion": lambda: LecturasInvestigacion(
                InvestigacionRepository(conn, scope.institution_id, scope.department_id), self.today(), None),
            "extension": lambda: LecturasExtension(
                ExtensionRepository(conn, scope.institution_id, scope.department_id), self.today(), None),
        }
        for tipo in PV.TIPOS:
            participaciones = (
                repo.participaciones_origen(tipo, int(origen["id"])) if origen is not None else []
            )
            ids = sorted({int(x["proyecto_id"]) for x in participaciones if x.get("proyecto_id") is not None})
            oficiales = repo.proyectos_oficiales(tipo, ids)
            proyectos_ids = [int(x["id"]) for x in oficiales]
            _, actos = lecturas[tipo]().actos_por_proyecto(proyectos_ids) if proyectos_ids else (None, {})
            lista, por_docente, resumen = PV.proyectar(
                tipo, oficiales, participaciones, destino, planta_por_clave, actos, inicio
            )
            out[tipo] = {"proyectos": lista, "por_docente": por_docente, "resumen": resumen}
        return out

    def _proyectos_estimados(self, repo: PreperiodoRepository, pid: int) -> dict:
        """Proyectos estimados del Preperíodo por tipo (derivación pura sobre
        las filas guardadas; el estado de cada participante se deriva). La
        resolución (Bloque 9) se completa con los datos OFICIALES actuales del
        proyecto vinculado, leídos de su tabla (no hay copias)."""
        proyectos = repo.proyectos_estimados(pid)
        participantes = repo.participantes_estimados(pid)
        for p in participantes:
            p["movimiento"] = movimiento_planta(p["planta_origen"], p["en_planta"])
        pp = repo.get_preperiodo(pid) or {}
        periodo_real = None
        if pp.get("anio_objetivo") is not None:
            periodo_real = repo.periodo_real_objetivo(int(pp["anio_objetivo"]), int(pp["semestre_objetivo"]))
        out = {}
        for tipo in PE.TIPOS:
            propios = [x for x in proyectos if x["tipo"] == tipo]
            ids = sorted({int(x["vinculo_proyecto_id"]) for x in propios if x.get("vinculo_proyecto_id")})
            oficiales = repo.proyectos_oficiales_por_id(tipo, ids)
            actos = repo.actos_proyectos(tipo, ids)
            horas_oficiales = (repo.horas_oficiales_proyectos(tipo, ids, int(periodo_real["id"]))
                               if periodo_real else {})
            resoluciones = {}
            for x in propios:
                vid = x.get("vinculo_proyecto_id")
                oficial = oficiales.get(int(vid)) if vid else None
                intento = x.get("formalizacion_pendiente")
                formalizacion = None
                if intento:
                    oid = self._identidad_oficial(repo, intento)
                    formalizacion = dict(intento, proyecto_oficial=_proyecto_oficial_publico(
                        repo.proyecto_oficial(tipo, oid)) if oid is not None else None)
                resoluciones[int(x["id"])] = PE.estado_resolucion(
                    x, _proyecto_oficial_publico(oficial), [_acto_publico(a) for a in actos.get(int(vid), [])]
                    if vid else [], _periodo_publico(periodo_real), formalizacion)
            lista, por_docente, resumen = PE.armar(tipo, proyectos, participantes, resoluciones, horas_oficiales)
            out[tipo] = {"proyectos": lista, "por_docente": por_docente, "resumen": resumen}
        return out

    @staticmethod
    def _tipo_proyecto(tipo: Any) -> str:
        tipo_txt = str(tipo or "").strip()
        if tipo_txt not in PE.TIPOS:
            raise PreperiodoError(
                422, "INVALID_TIPO_PROYECTO",
                "El tipo de proyecto debe ser 'investigacion' o 'extension'.",
            )
        return tipo_txt

    def proyectos_estimados(self, record: SessionRecord, preperiodo_id: Any, tipo: Any) -> dict:
        """Pestañas Investigación / Extensión: proyectos ESTIMADOS del
        Preperíodo y candidatos (docentes de la planta proyectada activa)."""
        scope = self.scope(record)
        self._require_read(record)
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        tipo_txt = self._tipo_proyecto(tipo)

        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(conn, scope.institution_id, scope.department_id)
                pp = repo.get_preperiodo(pid)
                if pp is None:
                    raise PreperiodoError(
                        404, "PREPERIODO_NOT_FOUND",
                        "El Preperíodo no existe en este departamento.",
                    )
                res = self._proyectos_estimados(repo, pid)[tipo_txt]
                planta = repo.planta(pid)
                actos = [
                    {"id": int(d["id"]), "etiqueta": ServicioInvestigacion.IR.etiqueta_acto_v263(
                        d.get("tipo_documento"), d.get("numero"), d.get("dependencia_emisora")),
                     "fecha": _texto(d.get("fecha")), "titulo": _texto(d.get("titulo"))}
                    for d in DesignacionesRepository(conn, scope.institution_id, scope.department_id).documentos()
                ]

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error("preperiodo: lectura proyectos estimados fallo: %s", type(exc).__name__)
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None

        candidatos = [
            {
                "planta_id": int(f["id"]),
                "nombre": _texto(f.get("nombre_snapshot")) or _texto(f.get("cuil")),
                "cuil": _texto(f.get("cuil")),
                "movimiento": movimiento_planta(f["origen"], f["en_planta"]),
                "tipo_alta": f.get("tipo_alta"),
                "departamento_origen": _texto(f.get("departamento_origen_nombre")),
            }
            for f in planta
            if f["en_planta"]
        ]
        oficial = _OFICIAL[tipo_txt]
        return {
            "preperiodo_id": pid,
            "tipo": tipo_txt,
            "editable": bool(pp.get("activo")) and pp.get("estado") == "borrador",
            "planta_generada": pp.get("planta_generada_en") is not None,
            "proyectos": res["proyectos"],
            "resumen": res["resumen"],
            "candidatos": candidatos,
            # Formalización (Bloque 9): permisos OFICIALES (no solo los del
            # Preperíodo), estados de alta certificados y actos disponibles del
            # repositorio de Resoluciones y respaldos.
            "formalizacion": {
                "puede_vincular": self._decision(record, oficial["servicio"].ACTION_READ).allowed,
                "puede_crear_oficial": self._decision(record, oficial["servicio"].SPEC_GUARDAR_PROYECTO.action).allowed,
                "puede_vincular_acto": self._decision(record, oficial["servicio"].SPEC_VINCULAR_ACTO.action).allowed,
                "estados_alta": list(oficial["reglas"].ESTADOS_ALTA),
                "actos": actos,
            },
        }

    # ---------------------------------------------------------- escrituras (Bloque 7)

    @staticmethod
    def _datos_proyecto(data: dict) -> tuple[str, str]:
        nombre = _texto(data.get("nombre"))
        observaciones = str(data.get("observaciones") or "").strip()
        if not nombre:
            raise PreperiodoError(422, "INVALID_NOMBRE_PROYECTO",
                                  "Ingresá un nombre provisorio para el proyecto.")
        if len(nombre) > PE.MAX_NOMBRE:
            raise PreperiodoError(422, "INVALID_NOMBRE_PROYECTO",
                                  f"El nombre no puede superar {PE.MAX_NOMBRE} caracteres.")
        if len(observaciones) > PE.MAX_OBSERVACIONES:
            raise PreperiodoError(422, "INVALID_OBSERVACIONES",
                                  f"Las observaciones no pueden superar {PE.MAX_OBSERVACIONES} caracteres.")
        return nombre, observaciones

    @staticmethod
    def _horas_estimadas(valor: Any) -> float:
        horas = PE.normalizar_horas(valor)
        if horas is None:
            raise PreperiodoError(
                422, "INVALID_HORAS_ESTIMADAS",
                "Las horas estimadas deben ser un número mayor a 0.",
            )
        return horas

    def _proyecto_editable(self, repo: PreperiodoRepository, pid: int, proyecto_id: int,
                           *, permitir_descartado: bool = False) -> dict:
        pr = repo.proyecto_estimado(pid, proyecto_id, for_update=True)
        if pr is None:
            raise PreperiodoError(404, "PROYECTO_ESTIMADO_NOT_FOUND",
                                  "El proyecto estimado no existe en este Preperíodo.")
        if pr["descartado"] and not permitir_descartado:
            raise PreperiodoError(409, "PROYECTO_ESTIMADO_DESCARTADO",
                                  "El proyecto está descartado: restauralo antes de modificarlo.")
        return pr

    def crear_proyecto_estimado(self, record: SessionRecord, preperiodo_id: Any, data: dict) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        tipo = self._tipo_proyecto(data.get("tipo"))
        nombre, observaciones = self._datos_proyecto(data)

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            nuevo = repo.insert_proyecto_estimado(pid, tipo, nombre, observaciones)
            return {"preperiodo_id": pid, "proyecto_estimado_id": int(nuevo["id"]), "tipo": tipo}

        return self._escribir_planta(record, "preperiodo.proyecto_estimado.crear",
                                     "preperiodo_id", pid, run)

    def actualizar_proyecto_estimado(self, record: SessionRecord, preperiodo_id: Any, data: dict) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        prid = self._id_entero(data.get("proyecto_estimado_id"), "INVALID_PROYECTO_ESTIMADO",
                               "El proyecto estimado indicado no es válido.")
        nombre, observaciones = self._datos_proyecto(data)

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            self._proyecto_editable(repo, pid, prid)
            repo.update_proyecto_estimado(prid, nombre, observaciones)
            return {"preperiodo_id": pid, "proyecto_estimado_id": prid}

        return self._escribir_planta(record, "preperiodo.proyecto_estimado.actualizar",
                                     "proyecto_estimado_id", prid, run)

    def _cambiar_descarte(self, record, preperiodo_id, proyecto_id, descartar: bool) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        prid = self._id_entero(proyecto_id, "INVALID_PROYECTO_ESTIMADO",
                               "El proyecto estimado indicado no es válido.")

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            pr = self._proyecto_editable(repo, pid, prid, permitir_descartado=True)
            if descartar:
                self._sin_formalizacion_en_curso(pr)
            if descartar and pr.get("resolucion") == PE.RESOLUCION_APROBADO:
                raise PreperiodoError(
                    409, "RESOLUCION_FORMALIZADA",
                    "El proyecto está aprobado y vinculado a un proyecto oficial: no puede descartarse.",
                )
            if bool(pr["descartado"]) == descartar:
                raise PreperiodoError(
                    409, "PROYECTO_ESTIMADO_SIN_CAMBIO",
                    "El proyecto ya estaba descartado." if descartar
                    else "El proyecto no estaba descartado.",
                )
            repo.set_proyecto_descartado(prid, actual=not descartar, nuevo=descartar)
            return {"preperiodo_id": pid, "proyecto_estimado_id": prid, "descartado": descartar}

        nombre = ("preperiodo.proyecto_estimado.descartar" if descartar
                  else "preperiodo.proyecto_estimado.restaurar")
        return self._escribir_planta(record, nombre, "proyecto_estimado_id", prid, run)

    def descartar_proyecto_estimado(self, record, preperiodo_id, proyecto_id) -> dict:
        """Descarta en la planificación (no borra): conserva participantes y
        horas, y deja de computar."""
        return self._cambiar_descarte(record, preperiodo_id, proyecto_id, True)

    def restaurar_proyecto_estimado(self, record, preperiodo_id, proyecto_id) -> dict:
        """Restaura el mismo proyecto: vuelven a computar los participantes no
        quitados cuyo docente esté en planta."""
        return self._cambiar_descarte(record, preperiodo_id, proyecto_id, False)

    # ---------------------------------------------------------- resolución (Bloque 9)

    def _resolucion_pendiente(self, pr: dict) -> None:
        if pr.get("resolucion") == PE.RESOLUCION_APROBADO:
            raise PreperiodoError(
                409, "RESOLUCION_FORMALIZADA",
                f"El proyecto ya está aprobado y vinculado al proyecto oficial #{pr.get('vinculo_proyecto_id')}: "
                "una formalización no se deshace desde el Preperíodo (requiere un flujo de corrección/anulación).",
            )
        if pr.get("resolucion") != PE.RESOLUCION_PENDIENTE:
            raise PreperiodoError(
                409, "RESOLUCION_NO_PENDIENTE",
                "El proyecto no está pendiente: reabrí la resolución antes de resolverlo de nuevo.",
            )

    def _cambiar_resolucion(self, record, preperiodo_id, proyecto_id, nueva: str) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido.")
        prid = self._id_entero(proyecto_id, "INVALID_PROYECTO_ESTIMADO",
                               "El proyecto estimado indicado no es válido.")

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            pr = self._proyecto_editable(repo, pid, prid, permitir_descartado=True)
            if nueva == PE.RESOLUCION_NO_APROBADO:
                # Un descartado puede resolverse como no aprobado (coherente).
                self._resolucion_pendiente(pr)
                self._sin_formalizacion_en_curso(pr)
                actual = PE.RESOLUCION_PENDIENTE
            else:  # reapertura explícita: solo desde no aprobado
                if pr.get("resolucion") == PE.RESOLUCION_APROBADO:
                    self._resolucion_pendiente(pr)
                if pr.get("resolucion") != PE.RESOLUCION_NO_APROBADO:
                    raise PreperiodoError(409, "RESOLUCION_SIN_CAMBIO", "El proyecto ya está pendiente.")
                actual = PE.RESOLUCION_NO_APROBADO
            if repo.set_resolucion(prid, actual=actual, nueva=nueva) is None:
                raise PreperiodoError(409, "RESOLUCION_CONCURRENTE",
                                      "La resolución cambió mientras tanto. Actualizá la pantalla.")
            return {"preperiodo_id": pid, "proyecto_estimado_id": prid, "resolucion": nueva}

        nombre = ("preperiodo.proyecto_estimado.no_aprobar" if nueva == PE.RESOLUCION_NO_APROBADO
                  else "preperiodo.proyecto_estimado.reabrir")
        return self._escribir_planta(record, nombre, "proyecto_estimado_id", prid, run)

    def no_aprobar_proyecto_estimado(self, record, preperiodo_id, proyecto_id) -> dict:
        """Pendiente -> No aprobado: conserva proyecto, participantes, horas e
        historial; deja de computar. No escribe tablas oficiales."""
        return self._cambiar_resolucion(record, preperiodo_id, proyecto_id, PE.RESOLUCION_NO_APROBADO)

    def reabrir_resolucion_estimado(self, record, preperiodo_id, proyecto_id) -> dict:
        """No aprobado -> Pendiente (reapertura explícita y auditada mientras
        el Preperíodo siga editable). Un aprobado no se reabre."""
        return self._cambiar_resolucion(record, preperiodo_id, proyecto_id, PE.RESOLUCION_PENDIENTE)

    def _sin_formalizacion_en_curso(self, pr: dict) -> None:
        if pr.get("formalizacion_pendiente"):
            raise PreperiodoError(
                409, "FORMALIZACION_EN_CURSO",
                "El proyecto tiene una formalización en curso: reintentá la vinculación o cancelala antes.",
            )

    def _permiso_oficial(self, record: SessionRecord, action: policy.Action, nombre: str,
                         prid: int) -> None:
        """Permiso del dominio OFICIAL (Investigación / Extensión / documentos)
        comprobado ANTES de escribir nada: el Preperíodo no es un atajo. El
        DENIED se registra como evento de la operación del PREPERÍODO (no se
        fabrica un evento del writer oficial, que no llegó a ejecutarse); si se
        llamara al servicio oficial, él mismo auditaría su propio DENIED."""
        decision = self._decision(record, action)
        if decision.allowed:
            return
        # La acción del evento es la acción OFICIAL denegada por B10; la
        # operación es la del Preperíodo que la requería.
        op = audit.Operation(nombre, action, "preperiodo",
                             audit.actor_from_record(record.user, record.scope, record.meta),
                             "proyecto_estimado_id", prid)
        self._audit(op, audit.OUTCOME_DENIED, error_code=decision.code,
                    metadata={"b10_decision": decision.code})
        raise PreperiodoError(
            403, "DENIED_OFICIAL",
            "Tu usuario puede planificar, pero no tiene permiso para esta operación en el módulo oficial "
            f"({action.domain}). La resolución queda pendiente hasta que intervenga quien tenga ese permiso.",
            "PermissionError",
        )

    def buscar_proyectos_oficiales(self, record: SessionRecord, preperiodo_id: Any, tipo: Any, texto: Any) -> dict:
        """Búsqueda explícita (código o nombre) en el catálogo oficial del TIPO
        de la institución. Solo lectura; nunca autovincula."""
        scope = self.scope(record)
        self._require_read(record)
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido.")
        tipo_txt = self._tipo_proyecto(tipo)
        q = _texto(texto)
        if len(q) < 2:
            raise PreperiodoError(422, "BUSQUEDA_CORTA", "Ingresá al menos 2 caracteres del código o del nombre.")
        if not self._decision(record, _OFICIAL[tipo_txt]["servicio"].ACTION_READ).allowed:
            raise PreperiodoError(403, "DENIED_OFICIAL", "Tu usuario no puede consultar proyectos oficiales.")
        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(conn, scope.institution_id, scope.department_id)
                if repo.get_preperiodo(pid) is None:
                    raise PreperiodoError(404, "PREPERIODO_NOT_FOUND",
                                          "El Preperíodo no existe en este departamento.")
                filas = repo.buscar_proyectos_oficiales(tipo_txt, q)
                vinculados = {
                    int(x["vinculo_proyecto_id"]): int(x["id"])
                    for x in repo.proyectos_estimados(pid, tipo_txt) if x.get("vinculo_proyecto_id")
                }
        except PreperiodoError:
            raise
        except Exception as exc:
            log.error("preperiodo: busqueda de proyectos oficiales fallo: %s", type(exc).__name__)
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None
        return {
            "tipo": tipo_txt,
            "resultados": [
                dict(_proyecto_oficial_publico(f), vinculado_a_estimado=vinculados.get(int(f["id"])))
                for f in filas
            ],
        }

    def _validar_vinculable(self, repo: PreperiodoRepository, pid: int, pr: dict, oficial_id: int) -> dict:
        if pr.get("descartado"):
            raise PreperiodoError(409, "PROYECTO_ESTIMADO_DESCARTADO",
                                  "El proyecto está descartado: restauralo antes de aprobarlo.")
        self._resolucion_pendiente(pr)
        oficial = repo.proyecto_oficial(pr["tipo"], oficial_id)
        if oficial is None:
            raise PreperiodoError(
                404, "PROYECTO_OFICIAL_NOT_FOUND",
                "El proyecto oficial indicado no existe en el catálogo de "
                f"{'Investigación' if pr['tipo'] == 'investigacion' else 'Extensión'} de la institución.",
            )
        otro = next((x for x in repo.proyectos_estimados(pid, pr["tipo"])
                     if x.get("vinculo_proyecto_id") == oficial_id and int(x["id"]) != int(pr["id"])), None)
        if otro is not None:
            raise PreperiodoError(409, "PROYECTO_OFICIAL_YA_VINCULADO",
                                  f"Ese proyecto oficial ya está vinculado al estimado «{_texto(otro['nombre'])}» "
                                  "de este Preperíodo.")
        return oficial

    def vincular_proyecto_oficial(self, record: SessionRecord, preperiodo_id: Any, data: dict) -> dict:
        """Aprobado por VINCULACIÓN con un proyecto oficial existente del mismo
        tipo e institución, elegido por el usuario. No escribe tablas
        oficiales; conserva la planificación."""
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido.")
        prid = self._id_entero(data.get("proyecto_estimado_id"), "INVALID_PROYECTO_ESTIMADO",
                               "El proyecto estimado indicado no es válido.")
        oficial_id = self._id_entero(data.get("proyecto_oficial_id"), "INVALID_PROYECTO_OFICIAL",
                                     "El proyecto oficial indicado no es válido.")

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            pr = self._proyecto_editable(repo, pid, prid, permitir_descartado=True)
            if not self._decision(record, _OFICIAL[pr["tipo"]]["servicio"].ACTION_READ).allowed:
                raise PreperiodoError(403, "DENIED_OFICIAL", "Tu usuario no puede consultar proyectos oficiales.")
            self._sin_formalizacion_en_curso(pr)
            self._validar_vinculable(repo, pid, pr, oficial_id)
            repo.set_resolucion(prid, actual=PE.RESOLUCION_PENDIENTE, nueva=PE.RESOLUCION_APROBADO,
                                modo=PE.MODO_VINCULADO, proyecto_oficial_id=oficial_id, tipo=pr["tipo"])
            return {"preperiodo_id": pid, "proyecto_estimado_id": prid, "resolucion": PE.RESOLUCION_APROBADO,
                    "modo": PE.MODO_VINCULADO, "proyecto_oficial_id": oficial_id}

        return self._escribir_planta(record, "preperiodo.proyecto_estimado.vincular_oficial",
                                     "proyecto_estimado_id", prid, run)

    # ---------------------------------------------------------- formalización (Bloque 9, no atómica: D6)
    #
    # Los writers oficiales certificados de alta de proyecto y de vínculo de
    # acto NO son atómicos (D6/E7: cada COMMIT es propio y un error revierte
    # solo el COMMIT en curso). El Preperíodo NO los envuelve en una transacción
    # superior: los ejecuta por el SERVICIO oficial (su B10, B12I, COMMITs y
    # auditoría normales) y deja un estado explícito y recuperable:
    #   1. ``formalizar_iniciar``  registra el intento (datos confirmados);
    #   2. servicio oficial        alta del proyecto (+ acto, como la pantalla oficial);
    #   3. ``formalizar``          vincula el estimado (aprobado/formalizado) y
    #                              limpia el intento.
    # Si 2 o 3 fallan, el intento persiste. Reintentar es idempotente: el
    # proyecto oficial se reconoce con la regla de duplicado del writer oficial
    # (código, o nombre + fechas), así que nunca se crea otro. Solo se limpia el
    # intento cuando se verifica que NO existe proyecto oficial (no hay
    # compensaciones sobre datos oficiales).

    def _servicio_oficial(self, tipo: str):
        """Servicio OFICIAL con la misma fuente de conexiones, la misma sesión y
        el mismo almacén de auditoría. Se usa su API pública sin cambios."""
        if tipo not in self._oficiales:
            self._oficiales[tipo] = _OFICIAL[tipo]["clase"](
                self._pool, self.auth, self.audit_store, today=self.today, transaction=self._transaction)
        return self._oficiales[tipo]

    @staticmethod
    def _identidad_oficial(repo: PreperiodoRepository, intento: dict) -> Optional[int]:
        return repo.proyecto_oficial_por_identidad(
            intento["tipo"], intento.get("codigo") or "", intento.get("nombre") or "",
            intento.get("fecha_inicio"), intento.get("fecha_fin"))

    def _datos_formalizacion(self, tipo: str, data: dict) -> dict:
        """Pre-validación (para no registrar un intento inválido) con los MISMOS
        helpers y mensajes del alta oficial. No hay una API pública de
        validación: se reutilizan los helpers del servicio oficial sin copiar
        su lógica. DEPENDENCIA DOCUMENTADA (deuda menor): si el dominio oficial
        publica una validación reutilizable, migrar este único punto. La validación
        AUTORITATIVA la vuelve a hacer el alta oficial al ejecutarse."""
        svc = _OFICIAL[tipo]["servicio"]
        try:
            nombre = svc._text(data.get("nombre"))
            codigo = svc._text(data.get("codigo"))
            instituto = svc._text(data.get("instituto"))
            anio = svc._anio(data.get("anio_llamado"))
            inicio, fin = svc._fecha(data.get("fecha_inicio")), svc._fecha(data.get("fecha_fin"))
            estado = svc._text(data.get("estado"))
            obs = svc._text(data.get("observaciones"))
        except _OFICIAL[tipo]["error"]:
            raise PreperiodoError(422, "FORMALIZACION_INVALIDA",
                                  "Completá los datos oficiales: año del llamado (1900-2100), fecha de inicio y de "
                                  "finalización válidas.") from None
        if estado not in _OFICIAL[tipo]["reglas"].ESTADOS_ALTA:
            raise PreperiodoError(422, "FORMALIZACION_INVALIDA", svc.MSG_VALOR_INVALIDO)
        if not nombre.strip():
            raise PreperiodoError(422, "FORMALIZACION_INVALIDA", svc.MSG_NOMBRE)
        if fin < inicio:
            raise PreperiodoError(422, "FORMALIZACION_INVALIDA", svc.MSG_FECHAS)
        documento_id = None
        if data.get("documento_id") not in (None, ""):
            documento_id = self._id_entero(data.get("documento_id"), "INVALID_DOCUMENTO",
                                           "El acto administrativo indicado no es válido.")
        return {"tipo": tipo, "nombre": nombre.strip(), "codigo": codigo.strip(), "instituto": instituto,
                "anio_llamado": int(anio), "fecha_inicio": inicio.isoformat(), "fecha_fin": fin.isoformat(),
                "estado": estado, "observaciones": obs, "documento_id": documento_id}

    def _permisos_formalizacion(self, record: SessionRecord, intento: dict, nombre: str, prid: int) -> None:
        svc = _OFICIAL[intento["tipo"]]["servicio"]
        self._permiso_oficial(record, svc.SPEC_GUARDAR_PROYECTO.action, nombre, prid)
        if intento.get("documento_id") is not None:
            self._permiso_oficial(record, svc.SPEC_VINCULAR_ACTO.action, nombre, prid)

    def formalizar_proyecto_estimado(self, record: SessionRecord, preperiodo_id: Any, data: dict) -> dict:
        """Aprobado por FORMALIZACIÓN: registra el intento, crea el proyecto
        oficial con el SERVICIO oficial (writer certificado de alta y, si se
        eligió, vínculo del acto v261, con sus COMMITs y auditoría propios) y
        vincula el estimado. No crea períodos ni participaciones oficiales."""
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido.")
        prid = self._id_entero(data.get("proyecto_estimado_id"), "INVALID_PROYECTO_ESTIMADO",
                               "El proyecto estimado indicado no es válido.")
        tipo = self._tipo_proyecto(data.get("tipo"))
        intento = self._datos_formalizacion(tipo, data)
        nombre_iniciar = "preperiodo.proyecto_estimado.formalizar_iniciar"
        self._permisos_formalizacion(record, intento, nombre_iniciar, prid)

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            pr = self._proyecto_editable(repo, pid, prid, permitir_descartado=True)
            if pr["tipo"] != tipo:
                raise PreperiodoError(422, "INVALID_TIPO_PROYECTO", "El tipo no coincide con el proyecto estimado.")
            if pr.get("descartado"):
                raise PreperiodoError(409, "PROYECTO_ESTIMADO_DESCARTADO",
                                      "El proyecto está descartado: restauralo antes de formalizarlo.")
            self._resolucion_pendiente(pr)
            self._sin_formalizacion_en_curso(pr)
            if intento["documento_id"] is not None and intento["documento_id"] not in {
                    int(d["id"]) for d in DesignacionesRepository(
                        conn, scope.institution_id, scope.department_id).documentos()}:
                raise PreperiodoError(422, "INVALID_DOCUMENTO",
                                      "El acto administrativo no existe en el repositorio de Resoluciones y "
                                      "respaldos del departamento.")
            if self._identidad_oficial(repo, intento) is not None:
                raise PreperiodoError(
                    409, "PROYECTO_OFICIAL_EXISTENTE",
                    f"{_OFICIAL[tipo]['servicio'].MSG_ALTA_DUP} No se creó otro: usá «Vincular con proyecto "
                    "oficial» para elegirlo.",
                )
            registrado = dict(intento, iniciada_en=datetime.now().astimezone().isoformat(timespec="seconds"))
            if repo.set_formalizacion_pendiente(prid, registrado, habia=False) is None:
                raise PreperiodoError(409, "RESOLUCION_CONCURRENTE",
                                      "La resolución cambió mientras tanto. Actualizá la pantalla.")
            return {}

        self._escribir_planta(record, nombre_iniciar, "proyecto_estimado_id", prid, run)
        return self._completar_formalizacion(record, pid, prid)

    def reintentar_formalizacion(self, record: SessionRecord, preperiodo_id: Any, proyecto_id: Any) -> dict:
        """Retoma una formalización en curso con los datos registrados: si el
        proyecto oficial ya existe, no lo vuelve a crear (solo completa el acto
        pendiente y el vínculo)."""
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido.")
        prid = self._id_entero(proyecto_id, "INVALID_PROYECTO_ESTIMADO",
                               "El proyecto estimado indicado no es válido.")
        return self._completar_formalizacion(record, pid, prid)

    def cancelar_formalizacion(self, record: SessionRecord, preperiodo_id: Any, proyecto_id: Any) -> dict:
        """Cancela un intento SIN proyecto oficial creado (no toca datos
        oficiales). Si el proyecto oficial ya existe, se rechaza: corresponde
        completar la vinculación."""
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido.")
        prid = self._id_entero(proyecto_id, "INVALID_PROYECTO_ESTIMADO",
                               "El proyecto estimado indicado no es válido.")
        return self._limpiar_intento(record, pid, prid, None)

    def _limpiar_intento(self, record: SessionRecord, pid: int, prid: int, iniciada_en: Optional[str]) -> dict:
        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            pr = self._proyecto_editable(repo, pid, prid, permitir_descartado=True)
            intento = pr.get("formalizacion_pendiente")
            if not intento or (iniciada_en is not None and intento.get("iniciada_en") != iniciada_en):
                raise PreperiodoError(409, "FORMALIZACION_SIN_CURSO",
                                      "El proyecto no tiene una formalización en curso.")
            oid = self._identidad_oficial(repo, intento)
            if oid is not None:
                raise PreperiodoError(
                    409, "FORMALIZACION_CON_PROYECTO_OFICIAL",
                    f"El proyecto oficial #{oid} ya fue creado: completá la vinculación con «Reintentar».",
                )
            if repo.set_formalizacion_pendiente(prid, None, habia=True) is None:
                raise PreperiodoError(409, "RESOLUCION_CONCURRENTE",
                                      "La resolución cambió mientras tanto. Actualizá la pantalla.")
            return {"preperiodo_id": pid, "proyecto_estimado_id": prid, "formalizacion_pendiente": None}

        return self._escribir_planta(record, "preperiodo.proyecto_estimado.formalizar_cancelar",
                                     "proyecto_estimado_id", prid, run)

    def _leer_formalizacion(self, record: SessionRecord, pid: int, prid: int) -> tuple[dict, Optional[int], set]:
        """Intento registrado, proyecto oficial reconocido por la regla de
        duplicado del writer oficial y actos ya vinculados a ese proyecto."""
        scope = self.scope(record)
        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(conn, scope.institution_id, scope.department_id)
                if repo.get_preperiodo(pid) is None:
                    raise PreperiodoError(404, "PREPERIODO_NOT_FOUND",
                                          "El Preperíodo no existe en este departamento.")
                pr = repo.proyecto_estimado(pid, prid)
                if pr is None:
                    raise PreperiodoError(404, "PROYECTO_ESTIMADO_NOT_FOUND",
                                          "El proyecto estimado no existe en este Preperíodo.")
                intento = pr.get("formalizacion_pendiente")
                if not intento:
                    self._resolucion_pendiente(pr)
                    raise PreperiodoError(409, "FORMALIZACION_SIN_CURSO",
                                          "El proyecto no tiene una formalización en curso.")
                oid = self._identidad_oficial(repo, intento)
                actos = ({int(a["id"]) for a in repo.actos_proyectos(intento["tipo"], [oid]).get(oid, [])}
                         if oid is not None else set())
        except PreperiodoError:
            raise
        except Exception as exc:
            log.error("preperiodo: lectura de formalizacion fallo: %s", type(exc).__name__)
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None
        return intento, oid, actos

    def _vincular_acto_oficial(self, record: SessionRecord, intento: dict, oid: int) -> None:
        """Acto pendiente de un proyecto oficial ya creado: API pública del
        servicio oficial (writer v261 con su B12I: la huella es la del
        proyecto oficial tal como el servicio oficial la lee)."""
        tipo = intento["tipo"]
        scope = self.scope(record)
        with self._transaction() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            df = _OFICIAL[tipo]["repositorio"](conn, scope.institution_id, scope.department_id).proyecto_por_id(oid)
            huella = _OFICIAL[tipo]["servicio"].huella_proyecto(df.iloc[0].to_dict() if not df.empty else None)
        self._servicio_oficial(tipo).vincular_acto(record, {
            "proyecto_ids": [int(oid)], "documento_id": intento["documento_id"],
            "huellas": {str(int(oid)): huella}, "individual": True})

    def _completar_formalizacion(self, record: SessionRecord, pid: int, prid: int) -> dict:
        intento, oid, actos = self._leer_formalizacion(record, pid, prid)
        tipo = intento["tipo"]
        self._permisos_formalizacion(record, intento, "preperiodo.proyecto_estimado.formalizar", prid)
        error_oficial = _OFICIAL[tipo]["error"]
        # Paso 2: servicio oficial (COMMITs y auditoría propios, sin cambios).
        duplicado_detectado = False
        try:
            if oid is None:
                alta = self._servicio_oficial(tipo).guardar_proyecto(record, {
                    k: intento.get(k) for k in ("nombre", "codigo", "instituto", "anio_llamado", "fecha_inicio",
                                                "fecha_fin", "estado", "observaciones", "documento_id")})
                # El writer oficial encontró un proyecto con la misma identidad certificada que apareció entre el
                # chequeo previo y el alta (carrera): no creó otro.
                duplicado_detectado = bool((alta or {}).get("sin_cambios"))
            elif intento.get("documento_id") is not None and int(intento["documento_id"]) not in actos:
                self._vincular_acto_oficial(record, intento, oid)
        except error_oficial as exc:
            self._fallo_formalizacion(record, pid, prid, intento, exc.status, exc.code, exc.message)
        except Exception as exc:
            log.error("preperiodo: formalizacion oficial fallo: %s", type(exc).__name__)
            self._fallo_formalizacion(record, pid, prid, intento, 503, "DB_ERROR", MSG_DB_WRITE)
        intento, oid, actos = self._leer_formalizacion(record, pid, prid)
        if oid is None:  # el alta oficial no dejó un proyecto reconocible (p. ej. "ya existía" y se borró)
            self._fallo_formalizacion(record, pid, prid, intento, 409, "SIN_PROYECTO",
                                      "El alta oficial no dejó un proyecto reconocible.")
        if duplicado_detectado:
            # No se vincula en esta misma llamada un proyecto que creó otra persona: el intento queda pendiente
            # (recuperable) y el usuario confirma con «Reintentar vinculación», que lo reconoce por la misma regla.
            raise PreperiodoError(
                409, "FORMALIZACION_PENDIENTE_VINCULACION",
                f"El alta oficial detectó un proyecto oficial existente con la misma identidad (#{oid}), creado "
                "mientras tanto: no se creó otro. Revisalo y usá «Reintentar vinculación» para vincularlo.",
            )

        # Paso 3: vínculo del estimado (aprobado / formalizado) y fin del intento.
        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=False)
            pr = self._proyecto_editable(repo, pid, prid, permitir_descartado=True)
            actual = pr.get("formalizacion_pendiente") or {}
            if actual.get("iniciada_en") != intento.get("iniciada_en"):
                raise PreperiodoError(409, "RESOLUCION_CONCURRENTE",
                                      "La formalización cambió mientras tanto. Actualizá la pantalla.")
            self._validar_vinculable(repo, pid, pr, oid)
            if repo.set_resolucion(prid, actual=PE.RESOLUCION_PENDIENTE, nueva=PE.RESOLUCION_APROBADO,
                                   modo=PE.MODO_FORMALIZADO, proyecto_oficial_id=oid, tipo=tipo) is None:
                raise PreperiodoError(409, "RESOLUCION_CONCURRENTE",
                                      "La resolución cambió mientras tanto. Actualizá la pantalla.")
            return {"preperiodo_id": pid, "proyecto_estimado_id": prid, "resolucion": PE.RESOLUCION_APROBADO,
                    "modo": PE.MODO_FORMALIZADO, "proyecto_oficial_id": oid}

        try:
            return self._escribir_planta(record, "preperiodo.proyecto_estimado.formalizar",
                                         "proyecto_estimado_id", prid, run)
        except PreperiodoError as exc:
            raise PreperiodoError(
                exc.status if exc.status >= 500 else 409, "FORMALIZACION_PENDIENTE_VINCULACION",
                f"El proyecto oficial #{oid} quedó creado, pero no se pudo vincular al estimado: {exc.message} "
                "La formalización queda pendiente de vinculación: reintentá cuando se resuelva (no se creará "
                "otro proyecto oficial).",
            ) from None

    def _fallo_formalizacion(self, record: SessionRecord, pid: int, prid: int, intento: dict,
                             status: int, code: str, mensaje: str) -> None:
        """Falla del paso oficial: se mira el estado REAL. Con proyecto oficial
        creado, el intento queda (pendiente de vinculación, reintentable). Sin
        proyecto oficial, el intento se limpia (nada oficial que reconciliar)."""
        try:
            _, oid, _ = self._leer_formalizacion(record, pid, prid)
        except PreperiodoError:
            oid = -1  # no se pudo verificar: se conserva el intento
        if oid is not None:
            detalle = f"El proyecto oficial #{oid} quedó creado" if oid > 0 else "No se pudo verificar el alta"
            raise PreperiodoError(
                status if status >= 500 else 409, "FORMALIZACION_PENDIENTE_VINCULACION",
                f"{detalle}, pero la formalización no terminó: {mensaje} Queda pendiente: reintentá cuando se "
                "resuelva (no se creará otro proyecto oficial).",
            )
        try:
            self._limpiar_intento(record, pid, prid, intento.get("iniciada_en"))
        except PreperiodoError:
            pass  # el intento sigue registrado: puede reintentarse o cancelarse
        codigo = {403: "DENIED_OFICIAL", 422: "FORMALIZACION_INVALIDA"}.get(status, "FORMALIZACION_FALLIDA")
        raise PreperiodoError(status, codigo, f"{mensaje} No se creó ningún proyecto oficial.")

    def asignar_participante_estimado(self, record: SessionRecord, preperiodo_id: Any, data: dict) -> dict:
        """Docente de la planta ACTIVA (renovación, alta, préstamo o
        preliminar) con sus horas estimadas (> 0) en un proyecto estimado."""
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        prid = self._id_entero(data.get("proyecto_estimado_id"), "INVALID_PROYECTO_ESTIMADO",
                               "El proyecto estimado indicado no es válido.")
        fid = self._id_entero(data.get("planta_id"), "INVALID_PLANTA",
                              "El docente indicado no es válido.")
        horas = self._horas_estimadas(data.get("horas_estimadas"))

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=True)
            self._proyecto_editable(repo, pid, prid)
            fila = repo.planta_row(pid, fid)
            if fila is None:
                raise PreperiodoError(404, "PLANTA_NOT_FOUND",
                                      "El docente no figura en la planta de este Preperíodo.")
            if not fila["en_planta"]:
                baja = movimiento_planta(fila["origen"], fila["en_planta"]) == MOVIMIENTO_BAJA
                raise PreperiodoError(
                    409, "DOCENTE_FUERA_DE_PLANTA",
                    "No se puede asignar un docente con Baja estimada." if baja
                    else "No se puede asignar un Alta descartada.",
                )
            par = repo.participante_por_par(prid, fid)
            if par is not None:
                raise PreperiodoError(
                    409,
                    "PARTICIPANTE_QUITADO" if par["quitada"] else "PARTICIPANTE_DUPLICADO",
                    "Ese docente fue quitado del proyecto: restauralo en lugar de agregarlo otra vez."
                    if par["quitada"] else "El docente ya participa de este proyecto.",
                )
            nuevo = repo.insert_participante_estimado(pid, prid, fid, horas)
            return {"preperiodo_id": pid, "participante_id": int(nuevo["id"]), "horas_estimadas": horas}

        return self._escribir_participante(record, "preperiodo.proyecto_estimado.participante.asignar",
                                           "proyecto_estimado_id", prid, run)

    def horas_participante_estimado(self, record: SessionRecord, preperiodo_id: Any, data: dict) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        paid = self._id_entero(data.get("participante_id"), "INVALID_PARTICIPANTE",
                               "El participante indicado no es válido.")
        horas = self._horas_estimadas(data.get("horas_estimadas"))

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=True)
            p = self._participante(repo, pid, paid)
            self._proyecto_editable(repo, pid, int(p["proyecto_estimado_id"]))
            repo.update_horas_participante(paid, horas)
            return {"preperiodo_id": pid, "participante_id": paid, "horas_estimadas": horas}

        return self._escribir_planta(record, "preperiodo.proyecto_estimado.participante.horas",
                                     "participante_id", paid, run)

    @staticmethod
    def _participante(repo: PreperiodoRepository, pid: int, paid: int) -> dict:
        p = repo.participante_estimado(pid, paid, for_update=True)
        if p is None:
            raise PreperiodoError(404, "PARTICIPANTE_NOT_FOUND",
                                  "El participante no existe en este Preperíodo.")
        return p

    def _cambiar_participante(self, record, preperiodo_id, participante_id, quitar: bool) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        paid = self._id_entero(participante_id, "INVALID_PARTICIPANTE",
                               "El participante indicado no es válido.")

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=True)
            p = self._participante(repo, pid, paid)
            self._proyecto_editable(repo, pid, int(p["proyecto_estimado_id"]))
            if bool(p["quitada"]) == quitar:
                raise PreperiodoError(
                    409, "PARTICIPANTE_SIN_CAMBIO",
                    "El participante ya estaba quitado." if quitar
                    else "El participante no estaba quitado.",
                )
            if not quitar and not p["en_planta"]:
                raise PreperiodoError(
                    409, "DOCENTE_FUERA_DE_PLANTA",
                    "El docente no integra la planta proyectada: reincorporalo antes de "
                    "restaurar la participación.",
                )
            repo.set_participante_quitado(paid, actual=not quitar, nuevo=quitar)
            return {"preperiodo_id": pid, "participante_id": paid,
                    "estado": PE.estado_participante(quitar, p["en_planta"])}

        nombre = ("preperiodo.proyecto_estimado.participante.quitar" if quitar
                  else "preperiodo.proyecto_estimado.participante.restaurar")
        return self._escribir_planta(record, nombre, "participante_id", paid, run)

    def quitar_participante_estimado(self, record, preperiodo_id, participante_id) -> dict:
        """Quita manualmente (no borra). Restituir al docente NO la reactiva."""
        return self._cambiar_participante(record, preperiodo_id, participante_id, True)

    def restaurar_participante_estimado(self, record, preperiodo_id, participante_id) -> dict:
        return self._cambiar_participante(record, preperiodo_id, participante_id, False)

    def _escribir_participante(self, record, nombre, entity_param, entity_raw, fn) -> dict:
        """Como ``_escribir_planta``; el par proyecto-docente repetido por una
        carrera concurrente es un error de negocio propio."""
        try:
            return self._escribir_planta(record, nombre, entity_param, entity_raw, fn)
        except PreperiodoError as exc:
            if exc.code == "PLANTA_DUPLICATE":
                raise PreperiodoError(
                    409, "PARTICIPANTE_DUPLICADO", "El docente ya participa de este proyecto.",
                ) from None
            raise

    def proyectos_vigentes(self, record: SessionRecord, preperiodo_id: Any, tipo: Any) -> dict:
        """Pestañas Investigación / Extensión: proyectos oficiales vigentes en
        el período objetivo y la situación de cada participante respecto de la
        planta proyectada (consulta; sin escrituras)."""
        scope = self.scope(record)
        self._require_read(record)
        pid = self._id_entero(
            preperiodo_id, "INVALID_PREPERIODO", "El Preperíodo indicado no es válido."
        )
        tipo_txt = str(tipo or "").strip()
        if tipo_txt not in PV.TIPOS:
            raise PreperiodoError(
                422, "INVALID_TIPO_PROYECTO",
                "El tipo de proyecto debe ser 'investigacion' o 'extension'.",
            )

        try:
            with self._transaction() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                repo = PreperiodoRepository(conn, scope.institution_id, scope.department_id)
                pp = repo.get_preperiodo(pid)
                if pp is None:
                    raise PreperiodoError(
                        404, "PREPERIODO_NOT_FOUND",
                        "El Preperíodo no existe en este departamento.",
                    )
                inicio, _ = fechas_periodo_objetivo(pp["anio_objetivo"], pp["semestre_objetivo"])
                docentes = self._docentes_por_planta(conn, scope, repo, pid, inicio)
                res = self._proyectos_vigentes(conn, scope, repo, pp, docentes)

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error("preperiodo: lectura proyectos fallo: %s", type(exc).__name__)
            raise PreperiodoError(503, "DB_READ", MSG_DB_READ) from None

        return {
            "preperiodo_id": pid,
            "tipo": tipo_txt,
            "planta_generada": pp.get("planta_generada_en") is not None,
            "periodo_origen": res["periodo_origen"],
            "periodo_objetivo": res["periodo_objetivo"],
            "aviso_origen": res["aviso_origen"],
            "proyectos": res[tipo_txt]["proyectos"],
            "resumen": res[tipo_txt]["resumen"],
        }

    def asignar_docente(self, record: SessionRecord, preperiodo_id: Any, data: dict) -> dict:
        """Asignación manual de un docente de la planta ACTIVA a una comisión
        planificada (renovación, alta, préstamo o preliminar)."""
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        cid = self._id_entero(data.get("preperiodo_comision_id"), "INVALID_PLANNED_COMMISSION",
                              "La comisión planificada indicada no es válida.")
        fid = self._id_entero(data.get("planta_id"), "INVALID_PLANTA",
                              "El docente indicado no es válido.")
        rol = _texto(data.get("rol")) or None

        def run(conn, scope, repo, op):
            pp = self._docencia_editable(repo, pid, requiere_planta=True)
            if repo.get_planned_commission(pid, cid) is None:
                raise PreperiodoError(404, "PLANNED_COMMISSION_NOT_FOUND",
                                      "La comisión planificada no existe en este Preperíodo.")
            fila = repo.planta_row(pid, fid)
            if fila is None:
                raise PreperiodoError(404, "PLANTA_NOT_FOUND",
                                      "El docente no figura en la planta de este Preperíodo.")
            if not fila["en_planta"]:
                baja = movimiento_planta(fila["origen"], fila["en_planta"]) == MOVIMIENTO_BAJA
                raise PreperiodoError(
                    409, "DOCENTE_FUERA_DE_PLANTA",
                    "No se puede asignar un docente con Baja estimada." if baja
                    else "No se puede asignar un Alta descartada.",
                )
            par = repo.asignacion_por_par(cid, fid)
            if par is not None:
                raise PreperiodoError(
                    409,
                    "ASIGNACION_QUITADA" if par["quitada"] else "ASIGNACION_DUPLICADA",
                    "Esa asignación fue quitada: restaurala en lugar de crear otra."
                    if par["quitada"] else "El docente ya está asignado a esa comisión.",
                )
            inicio, _ = fechas_periodo_objetivo(pp["anio_objetivo"], pp["semestre_objetivo"])
            roles = self._docentes_por_planta(conn, scope, repo, pid, inicio)[fid]["roles"]
            self._validar_rol(roles, rol)
            nueva = repo.insert_asignacion(pid, cid, fid, origen="manual", rol_elegido=rol)
            return {"preperiodo_id": pid, "asignacion_id": int(nueva["id"])}

        return self._escribir_planta(record, "preperiodo.docencia.asignar", "planta_id", fid, run)

    @staticmethod
    def _validar_rol(roles: list[str], rol: Optional[str]) -> None:
        if not rol or len(roles) == 1:
            return
        opciones = roles or list(ComisionesRules.ROLES_DOCENTE_COMISION)
        if rol not in opciones:
            raise PreperiodoError(
                422, "INVALID_ROL",
                "El rol debe ser uno de los cargos del docente (o del catálogo si no tiene cargo).",
            )

    def _cambiar_asignacion(self, record, preperiodo_id, asignacion_id, quitar: bool) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        aid = self._id_entero(asignacion_id, "INVALID_ASIGNACION",
                              "La asignación indicada no es válida.")

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=True)
            a = repo.asignacion(pid, aid)
            if a is None:
                raise PreperiodoError(404, "ASIGNACION_NOT_FOUND",
                                      "La asignación no existe en este Preperíodo.")
            if bool(a["quitada"]) == quitar:
                raise PreperiodoError(
                    409, "ASIGNACION_SIN_CAMBIO",
                    "La asignación ya estaba quitada." if quitar
                    else "La asignación no estaba quitada.",
                )
            if not quitar and not a["en_planta"]:
                raise PreperiodoError(
                    409, "DOCENTE_FUERA_DE_PLANTA",
                    "El docente no integra la planta proyectada: reincorporalo antes de "
                    "restaurar la asignación.",
                )
            if repo.set_quitada(aid, actual=not quitar, nuevo=quitar) is None:
                raise PreperiodoError(409, "PLANTA_CONFLICT",
                                      "La asignación cambió mientras se guardaba. "
                                      "Actualizá la pantalla.")
            return {"preperiodo_id": pid, "asignacion_id": aid,
                    "estado": estado_asignacion(quitar, a["en_planta"])}

        nombre = "preperiodo.docencia.quitar" if quitar else "preperiodo.docencia.restaurar"
        return self._escribir_planta(record, nombre, "asignacion_id", aid, run)

    def quitar_asignacion(self, record, preperiodo_id, asignacion_id) -> dict:
        """Quita manualmente (no borra). Restituir al docente NO la reactiva."""
        return self._cambiar_asignacion(record, preperiodo_id, asignacion_id, True)

    def restaurar_asignacion(self, record, preperiodo_id, asignacion_id) -> dict:
        """Restaura explícitamente una asignación quitada (misma fila)."""
        return self._cambiar_asignacion(record, preperiodo_id, asignacion_id, False)

    def rol_asignacion_docente(self, record, preperiodo_id, asignacion_id, rol: Any) -> dict:
        """Elige el rol solo cuando el docente tiene varios cargos (o ninguno:
        catálogo), como la pantalla de Comisiones."""
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        aid = self._id_entero(asignacion_id, "INVALID_ASIGNACION",
                              "La asignación indicada no es válida.")
        rol_txt = _texto(rol) or None

        def run(conn, scope, repo, op):
            pp = self._docencia_editable(repo, pid, requiere_planta=True)
            a = repo.asignacion(pid, aid)
            if a is None:
                raise PreperiodoError(404, "ASIGNACION_NOT_FOUND",
                                      "La asignación no existe en este Preperíodo.")
            inicio, _ = fechas_periodo_objetivo(pp["anio_objetivo"], pp["semestre_objetivo"])
            roles = self._docentes_por_planta(
                conn, scope, repo, pid, inicio)[int(a["planta_id"])]["roles"]
            if len(roles) == 1:
                raise PreperiodoError(409, "ROL_DERIVADO",
                                      "El docente tiene un único cargo: el rol se deriva "
                                      "automáticamente.")
            self._validar_rol(roles, rol_txt)
            repo.set_rol_elegido(aid, rol_txt)
            return {"preperiodo_id": pid, "asignacion_id": aid,
                    "rol": rol_asignacion(roles, rol_txt)["rol"]}

        return self._escribir_planta(record, "preperiodo.docencia.rol", "asignacion_id", aid, run)

    def crear_horario(self, record, preperiodo_id, data: dict) -> dict:
        """Agrega una franja estimada a la comisión o, con ``asignacion_id``,
        al horario personalizado de esa asignación."""
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        personal = data.get("asignacion_id") not in (None, "")
        destino = (
            self._id_entero(data.get("asignacion_id"), "INVALID_ASIGNACION",
                            "La asignación indicada no es válida.")
            if personal else
            self._id_entero(data.get("preperiodo_comision_id"), "INVALID_PLANNED_COMMISSION",
                            "La comisión planificada indicada no es válida.")
        )
        franja = normalizar_franja(data.get("dia"), data.get("hora_inicio"), data.get("hora_fin"))

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=personal)
            if personal:
                if repo.asignacion(pid, destino) is None:
                    raise PreperiodoError(404, "ASIGNACION_NOT_FOUND",
                                          "La asignación no existe en este Preperíodo.")
                nuevo = repo.insert_horario_asignacion(destino, origen="manual", **franja)
            else:
                if repo.get_planned_commission(pid, destino) is None:
                    raise PreperiodoError(404, "PLANNED_COMMISSION_NOT_FOUND",
                                          "La comisión planificada no existe en este Preperíodo.")
                nuevo = repo.insert_horario(destino, origen="manual", **franja)
            return {"preperiodo_id": pid, "horario_id": int(nuevo["id"]), **franja}

        return self._escribir_horario(
            record, "preperiodo.docencia.horario.crear",
            "asignacion_id" if personal else "preperiodo_comision_id", destino, run,
        )

    def actualizar_horario(self, record, preperiodo_id, data: dict) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        hid = self._id_entero(data.get("horario_id"), "INVALID_HORARIO",
                              "El horario indicado no es válido.")
        personal = data.get("personalizado") is True
        franja = normalizar_franja(data.get("dia"), data.get("hora_inicio"), data.get("hora_fin"))

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=personal)
            if repo.horario(pid, hid, personal) is None:
                raise PreperiodoError(404, "HORARIO_NOT_FOUND",
                                      "El horario no existe en este Preperíodo.")
            repo.update_horario(hid, personal, **franja)
            return {"preperiodo_id": pid, "horario_id": hid, **franja}

        return self._escribir_horario(
            record, "preperiodo.docencia.horario.actualizar", "horario_id", hid, run
        )

    def eliminar_horario(self, record, preperiodo_id, data: dict) -> dict:
        pid = self._id_entero(preperiodo_id, "INVALID_PREPERIODO",
                              "El Preperíodo indicado no es válido.")
        hid = self._id_entero(data.get("horario_id"), "INVALID_HORARIO",
                              "El horario indicado no es válido.")
        personal = data.get("personalizado") is True

        def run(conn, scope, repo, op):
            self._docencia_editable(repo, pid, requiere_planta=personal)
            if repo.horario(pid, hid, personal) is None:
                raise PreperiodoError(404, "HORARIO_NOT_FOUND",
                                      "El horario no existe en este Preperíodo.")
            repo.delete_horario(hid, personal)
            return {"preperiodo_id": pid, "horario_id": hid, "eliminado": True}

        return self._escribir_horario(
            record, "preperiodo.docencia.horario.eliminar", "horario_id", hid, run
        )

    def _escribir_horario(self, record, nombre, entity_param, entity_raw, fn) -> dict:
        """Como ``_escribir_planta``, pero la misma franja exacta repetida es
        un error de negocio propio."""
        try:
            return self._escribir_planta(record, nombre, entity_param, entity_raw, fn)
        except PreperiodoError as exc:
            if exc.code == "PLANTA_DUPLICATE":
                raise PreperiodoError(
                    409, "HORARIO_DUPLICADO", "Esa franja horaria ya está cargada.",
                ) from None
            raise

    # --------------------------------------------------------------
    # Buscador de materias para planificar comisiones
    # --------------------------------------------------------------

    def buscar_materias(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        data: dict,
    ) -> dict:
        scope = self.scope(record)
        self._require_read(record)

        try:
            pid = int(preperiodo_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_PREPERIODO",
                "El Preperíodo indicado no es válido.",
            )

        filtros = {
            key: str(data.get(key) or "").strip()
            for key in (
                "codigo",
                "nombre",
                "cuatrimestre",
                "escuela",
                "carrera",
            )
        }

        try:
            with self._transaction() as conn:
                with conn.transaction():
                    conn.execute(
                        "SET TRANSACTION READ ONLY"
                    )

                    repo = PreperiodoRepository(
                        conn,
                        scope.institution_id,
                        scope.department_id,
                    )

                    pp = repo.get_preperiodo(pid)

                    if pp is None:
                        raise PreperiodoError(
                            404,
                            "PREPERIODO_NOT_FOUND",
                            (
                                "El Preperíodo no existe "
                                "en este departamento."
                            ),
                        )

                    lector = ComisionesLector(
                        ComisionesRepository(
                            conn,
                            scope.institution_id,
                            scope.department_id,
                        ),
                        date.today(),
                    )

                    df = lector.materias_para_comisiones()

                    if df is None or df.empty:
                        return {
                            "preperiodo_id": pid,
                            "cuatrimestres": ["Todos"],
                            "escuelas": ["Todas"],
                            "carreras": ["Todas"],
                            "cantidad": 0,
                            "materias": [],
                        }

                    # Una materia unificada agrega sus cuatrimestres,
                    # escuelas y carreras como "A / B". Las opciones
                    # muestran cada valor una sola vez y el filtro es
                    # por pertenencia (no por igualdad del agregado).
                    def unicos(column: str) -> list[str]:
                        return sorted(
                            {
                                item
                                for value in df[column].tolist()
                                for item in _valores_agregados(value)
                            }
                        )

                    cuatrimestres = ["Todos"] + unicos(
                        "cuatrimestre"
                    )

                    escuelas = ["Todas"] + unicos("escuela")

                    escuela = (
                        filtros["escuela"]
                        or "Todas"
                    )

                    if escuela == "Todas":
                        carreras = ["Todas"] + unicos("carrera")
                    else:
                        carreras = ["Todas"] + sorted(
                            _carreras_de_escuela(
                                lector,
                                df,
                                escuela,
                            )
                        )

                    filtrado = (
                        ComisionesRules
                        .filtrar_materias_para_comisiones(
                            df,
                            codigo_parcial=filtros["codigo"],
                            nombre_parcial=filtros["nombre"],
                        )
                    )

                    for column, value, todos in (
                        (
                            "cuatrimestre",
                            filtros["cuatrimestre"],
                            "Todos",
                        ),
                        ("escuela", escuela, "Todas"),
                        (
                            "carrera",
                            filtros["carrera"],
                            "Todas",
                        ),
                    ):
                        if (
                            filtrado.empty
                            or not value
                            or value == todos
                        ):
                            continue

                        filtrado = filtrado[
                            filtrado[column].apply(
                                lambda agregado, value=value: (
                                    value
                                    in _valores_agregados(agregado)
                                )
                            )
                        ].reset_index(drop=True)

                    columnas = [
                        "materia_id",
                        "codigo",
                        "asignatura",
                        "carrera",
                        "escuela",
                        "plan_version",
                        "anio",
                        "cuatrimestre",
                        "carga_semanal",
                        "carga_total",
                        "comparticion_modo",
                        "comparticion_grupo",
                        "cantidad_carreras",
                        "cantidad_escuelas",
                    ]

                    materias = _df_records_json(
                        filtrado,
                        columnas,
                    )

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error(
                "preperiodo: buscar materias fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_READ",
                MSG_DB_READ,
            ) from None

        return {
            "preperiodo_id": pid,
            "cuatrimestres": cuatrimestres,
            "escuelas": escuelas,
            "carreras": carreras,
            "cantidad": len(materias),
            "materias": materias,
        }

    def abrir_materia_planificada(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        data: dict,
    ) -> dict:
        scope = self.scope(record)
        self._require_read(record)

        try:
            pid = int(preperiodo_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_PREPERIODO",
                "El Preperíodo indicado no es válido.",
            )

        try:
            materia_id = int(
                data.get("materia_id")
            )
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_MATERIA",
                "La materia seleccionada no es válida.",
            )

        raw_adicionales = (
            data.get("adicionales")
            or []
        )

        if not isinstance(
            raw_adicionales,
            list,
        ):
            raise PreperiodoError(
                422,
                "INVALID_ADDITIONAL_SUBJECTS",
                (
                    "La composición adicional "
                    "de la comisión no es válida."
                ),
            )

        adicionales = []

        try:
            for value in raw_adicionales:
                mid = int(value)

                if mid not in adicionales:
                    adicionales.append(mid)

        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_ADDITIONAL_SUBJECTS",
                (
                    "La composición adicional "
                    "de la comisión no es válida."
                ),
            )

        raw_opcion = data.get(
            "opcion_curricular_id"
        )

        if raw_opcion in (
            None,
            "",
        ):
            opcion_id = None

        else:
            try:
                opcion_id = int(raw_opcion)

            except (TypeError, ValueError):
                raise PreperiodoError(
                    422,
                    "INVALID_CURRICULAR_OPTION",
                    (
                        "La opción curricular "
                        "seleccionada no es válida."
                    ),
                )

        try:
            with self._transaction() as conn:
                with conn.transaction():
                    conn.execute(
                        "SET TRANSACTION READ ONLY"
                    )

                    repo = PreperiodoRepository(
                        conn,
                        scope.institution_id,
                        scope.department_id,
                    )

                    pp = repo.get_preperiodo(pid)

                    if pp is None:
                        raise PreperiodoError(
                            404,
                            "PREPERIODO_NOT_FOUND",
                            (
                                "El Preperíodo no existe "
                                "en este departamento."
                            ),
                        )

                    lector = ComisionesLector(
                        ComisionesRepository(
                            conn,
                            scope.institution_id,
                            scope.department_id,
                        ),
                        date.today(),
                    )

                    df_materias = (
                        lector.materias_para_comisiones()
                    )

                    if (
                        df_materias is None
                        or df_materias.empty
                    ):
                        raise PreperiodoError(
                            409,
                            "NO_SUBJECTS",
                            (
                                "No hay materias disponibles "
                                "en los planes de estudio."
                            ),
                        )

                    ids_disponibles = set(
                        pd.to_numeric(
                            df_materias["materia_id"],
                            errors="coerce",
                        )
                        .dropna()
                        .astype(int)
                        .tolist()
                    )

                    # Acepta ids históricos (p. ej. de comisiones
                    # copiadas) y los resuelve al representante.
                    canonica = _materia_canonica(
                        lector,
                        materia_id,
                        ids_disponibles,
                    )

                    if canonica is None:
                        raise PreperiodoError(
                            404,
                            "MATERIA_NOT_FOUND",
                            (
                                "La materia seleccionada "
                                "no está disponible."
                            ),
                        )

                    materia_id = canonica

                    info = (
                        lector.materia_comision(
                            materia_id
                        )
                        or {}
                    )

                    codigo = (
                        ComisionesRules
                        .limpiar_texto_tabla(
                            info.get(
                                "codigo",
                                "",
                            )
                        )
                    )

                    asignatura = (
                        ComisionesRules
                        .limpiar_texto_tabla(
                            info.get(
                                "asignatura",
                                "",
                            )
                        )
                    )

                    es_oe = (
                        ComisionesRules
                        .es_materia_optativa_electiva(
                            codigo,
                            asignatura,
                        )
                    )

                    tipo_espacio = (
                        ComisionesRules
                        .tipo_espacio_curricular_v120(
                            codigo,
                            asignatura,
                        )
                    )

                    adicionales_disponibles = []
                    opciones_curriculares = []
                    opcion_nombre = None

                    if es_oe:
                        if adicionales:
                            raise PreperiodoError(
                                422,
                                "INVALID_COMPOSITION",
                                (
                                    "Una Optativa/Electiva "
                                    "no puede combinarse con "
                                    "otros códigos en la misma "
                                    "comisión."
                                ),
                            )

                        df_opciones = (
                            lector
                            .opciones_curriculares_para_materia_v120(
                                materia_id
                            )
                        )

                        columnas_opciones = [
                            "id",
                            "tipo",
                            "codigo",
                            "nombre",
                            "escuela_oferente",
                            "estado",
                            "cantidad_planes",
                            "materia_ids_habilitados",
                        ]

                        opciones_curriculares = (
                            _df_records_json(
                                df_opciones,
                                columnas_opciones,
                            )
                        )

                        opciones_validas = {
                            int(row["id"])
                            for row
                            in opciones_curriculares
                            if row.get("id") is not None
                        }

                        if (
                            opcion_id is not None
                            and opcion_id
                            not in opciones_validas
                        ):
                            raise PreperiodoError(
                                422,
                                "INVALID_CURRICULAR_OPTION",
                                (
                                    "La opción curricular "
                                    "no está habilitada para "
                                    "la materia seleccionada."
                                ),
                            )

                        if opcion_id is not None:
                            for row in opciones_curriculares:
                                if (
                                    row.get("id")
                                    is not None
                                    and int(row["id"])
                                    == opcion_id
                                ):
                                    opcion_nombre = (
                                        str(
                                            row.get(
                                                "nombre"
                                            )
                                            or ""
                                        ).strip()
                                        or None
                                    )
                                    break

                    else:
                        if opcion_id is not None:
                            raise PreperiodoError(
                                422,
                                "INVALID_CURRICULAR_OPTION",
                                (
                                    "Solo las materias "
                                    "Optativa/Electiva usan "
                                    "una opción curricular."
                                ),
                            )

                        clave_principal = (
                            ComisionesRules
                            .clave_materia_unica_codigo_nombre(
                                codigo,
                                asignatura,
                            )
                        )

                        df_adicionales = (
                            df_materias.copy()
                        )

                        claves = df_adicionales.apply(
                            lambda row:
                            ComisionesRules
                            .clave_materia_unica_codigo_nombre(
                                row.get(
                                    "codigo",
                                    "",
                                ),
                                row.get(
                                    "asignatura",
                                    "",
                                ),
                            ),
                            axis=1,
                        )

                        no_oe = ~df_adicionales.apply(
                            lambda row:
                            ComisionesRules
                            .es_materia_optativa_electiva(
                                row.get(
                                    "codigo",
                                    "",
                                ),
                                row.get(
                                    "asignatura",
                                    "",
                                ),
                            ),
                            axis=1,
                        )

                        df_adicionales = (
                            df_adicionales[
                                (
                                    claves
                                    != clave_principal
                                )
                                & no_oe
                            ].copy()
                        )

                        mapa_adicionales = (
                            ComisionesRules
                            .opciones_desde_df_materias_comisiones(
                                df_adicionales
                            )
                        )

                        adicionales_disponibles = [
                            {
                                "etiqueta": etiqueta,
                                "materia_id": int(mid),
                            }
                            for etiqueta, mid
                            in mapa_adicionales.items()
                        ]

                        ids_validos = {
                            int(mid)
                            for mid
                            in mapa_adicionales.values()
                        }

                        if any(
                            mid not in ids_validos
                            for mid in adicionales
                        ):
                            raise PreperiodoError(
                                422,
                                "INVALID_COMPOSITION",
                                (
                                    "Una de las materias "
                                    "adicionales seleccionadas "
                                    "no es válida."
                                ),
                            )

                    try:
                        seleccion = (
                            lector
                            .materias_conceptuales_seleccionadas_v122(
                                materia_id,
                                adicionales,
                            )
                        )

                        if (
                            es_oe
                            and opcion_id is None
                        ):
                            vinculos = []

                        else:
                            vinculos = (
                                lector
                                .preparar_vinculos_multiples_materias_comision_v122(
                                    materia_id,
                                    adicionales,
                                    opcion_curricular_id=(
                                        opcion_id
                                    ),
                                    incluir_historicas=False,
                                )
                            )

                    except ValueError as exc:
                        raise PreperiodoError(
                            422,
                            "INVALID_COMPOSITION",
                            str(exc),
                        ) from None

                    seleccion_out = []

                    for item in seleccion:
                        item_info = (
                            item.get("info")
                            or {}
                        )

                        seleccion_out.append(
                            {
                                "materia_id": int(
                                    item["materia_id"]
                                ),
                                "codigo": str(
                                    item.get(
                                        "codigo"
                                    )
                                    or ""
                                ),
                                "asignatura": str(
                                    item.get(
                                        "asignatura"
                                    )
                                    or ""
                                ),
                                "carrera": (
                                    ComisionesRules
                                    .limpiar_texto_tabla(
                                        item_info.get(
                                            "carrera",
                                            "",
                                        )
                                    )
                                ),
                                "escuela": (
                                    ComisionesRules
                                    .limpiar_texto_tabla(
                                        item_info.get(
                                            "escuela",
                                            "",
                                        )
                                    )
                                ),
                                "plan_version": (
                                    ComisionesRules
                                    .limpiar_texto_tabla(
                                        item_info.get(
                                            "plan_version",
                                            "",
                                        )
                                    )
                                ),
                            }
                        )

                    vinculos_out = []

                    for vinculo in vinculos:
                        vinculos_out.append(
                            {
                                key: _json_value(
                                    vinculo.get(key)
                                )
                                for key in (
                                    "materia_id",
                                    "carrera_id_snapshot",
                                    "carrera_snapshot",
                                    "escuela_snapshot",
                                    "plan_version_snapshot",
                                    "anio_snapshot",
                                    "cuatrimestre_snapshot",
                                    "dictado_snapshot",
                                    "carga_semanal_snapshot",
                                    "carga_total_snapshot",
                                    "codigo_snapshot",
                                    "asignatura_snapshot",
                                )
                            }
                        )

        except PreperiodoError:
            raise

        except Exception as exc:
            log.error(
                "preperiodo: abrir materia fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_READ",
                MSG_DB_READ,
            ) from None

        return {
            "preperiodo_id": pid,
            "materia": {
                "materia_id": materia_id,
                "codigo": codigo,
                "asignatura": asignatura,
                "carrera": _json_value(
                    info.get("carrera")
                ),
                "escuela": _json_value(
                    info.get("escuela")
                ),
                "plan_version": _json_value(
                    info.get("plan_version")
                ),
                "anio": _json_value(
                    info.get("anio")
                ),
                "cuatrimestre": _json_value(
                    info.get("cuatrimestre")
                ),
                "carga_semanal": _json_value(
                    info.get("carga_semanal")
                ),
            },
            "es_oe": bool(es_oe),
            "tipo_espacio": tipo_espacio or "",
            "adicionales_disponibles": (
                adicionales_disponibles
            ),
            "adicionales_seleccionados": (
                adicionales
            ),
            "opciones_curriculares": (
                opciones_curriculares
            ),
            "opcion_curricular_id": opcion_id,
            "materia_especifica": opcion_nombre,
            "seleccion": seleccion_out,
            "vinculos_preview": vinculos_out,
            "es_multicodigo": (
                len(seleccion_out) > 1
            ),
            "es_compartida": (
                len(vinculos_out) > 1
            ),
        }

    # --------------------------------------------------------------
    # Comisiones planificadas: escritura
    # --------------------------------------------------------------

    def _planned_commission_input(
        self,
        data: dict,
    ) -> dict:
        try:
            materia_id = int(data.get("materia_id"))
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_MATERIA",
                "La materia seleccionada no es válida.",
            )

        raw_adicionales = data.get("adicionales") or []

        if not isinstance(raw_adicionales, list):
            raise PreperiodoError(
                422,
                "INVALID_ADDITIONAL_SUBJECTS",
                "La composición adicional de la comisión no es válida.",
            )

        adicionales = []

        try:
            for value in raw_adicionales:
                mid = int(value)

                if mid not in adicionales:
                    adicionales.append(mid)

        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_ADDITIONAL_SUBJECTS",
                "La composición adicional de la comisión no es válida.",
            )

        raw_opcion = data.get("opcion_curricular_id")

        if raw_opcion in (None, ""):
            opcion_id = None
        else:
            try:
                opcion_id = int(raw_opcion)
            except (TypeError, ValueError):
                raise PreperiodoError(
                    422,
                    "INVALID_CURRICULAR_OPTION",
                    "La opción curricular seleccionada no es válida.",
                )

        nombre = str(
            data.get("nombre_comision") or ""
        ).strip()

        if not nombre:
            raise PreperiodoError(
                422,
                "INVALID_COMMISSION_NAME",
                "Ingresá un nombre para la comisión.",
            )

        return {
            "materia_id": materia_id,
            "adicionales": adicionales,
            "opcion_curricular_id": opcion_id,
            "nombre_comision": nombre,
            "turno": str(
                data.get("turno") or ""
            ).strip(),
            "sede": str(
                data.get("sede") or ""
            ).strip(),
            "modalidad": str(
                data.get("modalidad") or ""
            ).strip(),
            "observaciones": str(
                data.get("observaciones") or ""
            ).strip(),
        }

    def _require_editable_preperiodo(
        self,
        repo: PreperiodoRepository,
        preperiodo_id: int,
    ) -> dict:
        pp = repo.get_preperiodo(
            preperiodo_id
        )

        if pp is None:
            raise PreperiodoError(
                404,
                "PREPERIODO_NOT_FOUND",
                "El Preperíodo no existe en este departamento.",
            )

        estado = str(
            pp.get("estado") or ""
        ).strip().lower()

        if (
            not bool(pp.get("activo"))
            or estado != "borrador"
        ):
            raise PreperiodoError(
                409,
                "PREPERIODO_NOT_EDITABLE",
                "El Preperíodo ya no está disponible para edición.",
            )

        return pp

    def _resolve_planned_composition(
        self,
        conn,
        scope: Scope,
        parsed: dict,
    ) -> dict:
        materia_id = int(
            parsed["materia_id"]
        )

        adicionales = list(
            parsed["adicionales"]
        )

        opcion_id = parsed[
            "opcion_curricular_id"
        ]

        lector = ComisionesLector(
            ComisionesRepository(
                conn,
                scope.institution_id,
                scope.department_id,
            ),
            date.today(),
        )

        df_materias = (
            lector.materias_para_comisiones()
        )

        if (
            df_materias is None
            or df_materias.empty
        ):
            raise PreperiodoError(
                409,
                "NO_SUBJECTS",
                "No hay materias disponibles en los planes de estudio.",
            )

        ids_disponibles = set(
            pd.to_numeric(
                df_materias["materia_id"],
                errors="coerce",
            )
            .dropna()
            .astype(int)
            .tolist()
        )

        canonica = _materia_canonica(
            lector,
            materia_id,
            ids_disponibles,
        )

        if canonica is None:
            raise PreperiodoError(
                404,
                "MATERIA_NOT_FOUND",
                "La materia seleccionada no está disponible.",
            )

        materia_id = canonica

        info = (
            lector.materia_comision(
                materia_id
            )
            or {}
        )

        codigo = (
            ComisionesRules
            .limpiar_texto_tabla(
                info.get("codigo", "")
            )
        )

        asignatura = (
            ComisionesRules
            .limpiar_texto_tabla(
                info.get("asignatura", "")
            )
        )

        es_oe = (
            ComisionesRules
            .es_materia_optativa_electiva(
                codigo,
                asignatura,
            )
        )

        materia_especifica = None

        if es_oe:
            if adicionales:
                raise PreperiodoError(
                    422,
                    "INVALID_COMPOSITION",
                    (
                        "Una Optativa/Electiva no puede combinarse "
                        "con otros códigos en la misma comisión."
                    ),
                )

            if opcion_id is None:
                raise PreperiodoError(
                    422,
                    "CURRICULAR_OPTION_REQUIRED",
                    (
                        "Seleccioná la opción curricular concreta "
                        "para la Optativa/Electiva."
                    ),
                )

            df_opciones = (
                lector
                .opciones_curriculares_para_materia_v120(
                    materia_id
                )
            )

            opciones = _df_records_json(
                df_opciones,
                [
                    "id",
                    "nombre",
                    "estado",
                    "materia_ids_habilitados",
                ],
            )

            seleccionada = next(
                (
                    row
                    for row in opciones
                    if (
                        row.get("id") is not None
                        and int(row["id"]) == opcion_id
                    )
                ),
                None,
            )

            if seleccionada is None:
                raise PreperiodoError(
                    422,
                    "INVALID_CURRICULAR_OPTION",
                    (
                        "La opción curricular no está habilitada "
                        "para la materia seleccionada."
                    ),
                )

            materia_especifica = (
                str(
                    seleccionada.get("nombre")
                    or ""
                ).strip()
                or None
            )

        else:
            if opcion_id is not None:
                raise PreperiodoError(
                    422,
                    "INVALID_CURRICULAR_OPTION",
                    (
                        "Solo las materias Optativa/Electiva "
                        "usan una opción curricular."
                    ),
                )

            clave_principal = (
                ComisionesRules
                .clave_materia_unica_codigo_nombre(
                    codigo,
                    asignatura,
                )
            )

            df_adicionales = (
                df_materias.copy()
            )

            claves = df_adicionales.apply(
                lambda row:
                ComisionesRules
                .clave_materia_unica_codigo_nombre(
                    row.get("codigo", ""),
                    row.get("asignatura", ""),
                ),
                axis=1,
            )

            no_oe = ~df_adicionales.apply(
                lambda row:
                ComisionesRules
                .es_materia_optativa_electiva(
                    row.get("codigo", ""),
                    row.get("asignatura", ""),
                ),
                axis=1,
            )

            df_adicionales = (
                df_adicionales[
                    (claves != clave_principal)
                    & no_oe
                ].copy()
            )

            mapa_adicionales = (
                ComisionesRules
                .opciones_desde_df_materias_comisiones(
                    df_adicionales
                )
            )

            ids_validos = {
                int(mid)
                for mid
                in mapa_adicionales.values()
            }

            invalidos = [
                mid
                for mid in adicionales
                if mid not in ids_validos
            ]

            if invalidos:
                raise PreperiodoError(
                    422,
                    "INVALID_COMPOSITION",
                    (
                        "Una de las materias adicionales "
                        "seleccionadas no es válida."
                    ),
                )

        try:
            seleccion = (
                lector
                .materias_conceptuales_seleccionadas_v122(
                    materia_id,
                    adicionales,
                )
            )

            if not seleccion:
                raise ValueError(
                    "La comisión no tiene una materia válida."
                )

            materia_principal_id = int(
                seleccion[0]["materia_id"]
            )

            adicionales_canonicos = [
                int(item["materia_id"])
                for item in seleccion[1:]
            ]

            vinculos = (
                lector
                .preparar_vinculos_multiples_materias_comision_v122(
                    materia_principal_id,
                    adicionales_canonicos,
                    opcion_curricular_id=opcion_id,
                    incluir_historicas=False,
                )
            )

        except ValueError as exc:
            raise PreperiodoError(
                422,
                "INVALID_COMPOSITION",
                str(exc),
            ) from None

        if not vinculos:
            raise PreperiodoError(
                422,
                "INVALID_COMPOSITION",
                "La comisión no generó una composición válida.",
            )

        return {
            "materia_id": materia_principal_id,
            "adicionales": adicionales_canonicos,
            "opcion_curricular_id": opcion_id,
            "materia_especifica": materia_especifica,
            "es_oe": bool(es_oe),
            "es_multicodigo": len(seleccion) > 1,
            "codigo": codigo,
            "asignatura": asignatura,
            "vinculos": vinculos,
        }

    @staticmethod
    def _identidad_academica(
        es_oe: bool,
        vinculos: list[dict],
        codigo_principal: Any,
        asignatura_principal: Any,
    ) -> frozenset:
        """Identidad académica comparable de una comisión.

        - Normal / multicódigo: materias conceptuales (código + nombre)
          que la integran, derivadas de sus vínculos.
        - OE: la materia principal (la opción se compara aparte).

        No depende del ``materia_id`` concreto ni de qué planes quedaron
        vinculados, de modo que una comisión copiada (ids históricos o
        vínculo de respaldo) se compara correctamente con una manual.
        """
        if es_oe:
            return frozenset(
                {
                    _clave_materia(
                        codigo_principal,
                        asignatura_principal,
                    )
                }
            )

        return _claves_conceptuales(
            vinculos,
            codigo_principal,
            asignatura_principal,
        )

    def _assert_no_planned_duplicate(
        self,
        repo: PreperiodoRepository,
        preperiodo_id: int,
        parsed: dict,
        composition: dict,
        *,
        exclude_id: Optional[int] = None,
    ) -> None:
        def norm(value) -> str:
            return str(
                value or ""
            ).strip().casefold()

        target_identity = self._identidad_academica(
            composition.get("opcion_curricular_id")
            is not None,
            composition["vinculos"],
            composition.get("codigo"),
            composition.get("asignatura"),
        )

        for existing in _planned_commissions(
            repo,
            preperiodo_id,
        ):
            existing_id = int(
                existing["id"]
            )

            if (
                exclude_id is not None
                and existing_id == exclude_id
            ):
                continue

            if (
                int(existing.get("opcion_curricular_id") or 0)
                != int(
                    composition.get(
                        "opcion_curricular_id"
                    )
                    or 0
                )
            ):
                continue

            if (
                norm(existing.get("nombre_comision"))
                != norm(parsed["nombre_comision"])
            ):
                continue

            if (
                norm(existing.get("turno"))
                != norm(parsed["turno"])
            ):
                continue

            if (
                norm(existing.get("sede"))
                != norm(parsed["sede"])
            ):
                continue

            if (
                norm(existing.get("modalidad"))
                != norm(parsed["modalidad"])
            ):
                continue

            existing_identity = self._identidad_academica(
                existing.get("opcion_curricular_id")
                is not None,
                existing.get("materias", []),
                existing.get("codigo_principal"),
                existing.get("asignatura_principal"),
            )

            if existing_identity == target_identity:
                raise PreperiodoError(
                    409,
                    "PLANNED_COMMISSION_EXISTS",
                    (
                        "Ya existe una comisión planificada "
                        "con la misma composición y datos."
                    ),
                )

    def _planned_commission_by_id(
        self,
        repo: PreperiodoRepository,
        preperiodo_id: int,
        preperiodo_comision_id: int,
    ) -> Optional[dict]:
        return next(
            (
                row
                for row in _planned_commissions(
                    repo,
                    preperiodo_id,
                )
                if int(row["id"])
                == int(preperiodo_comision_id)
            ),
            None,
        )

    def create_planned_commission(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        data: dict,
    ) -> dict:
        scope = self.scope(record)

        op = self._operation(
            record,
            "preperiodo.comision.crear",
            entity_param="preperiodo_id",
            entity_raw=preperiodo_id,
        )

        try:
            pid = int(preperiodo_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_PREPERIODO",
                "El Preperíodo indicado no es válido.",
            )

        parsed = self._planned_commission_input(
            data
        )

        try:
            with self._transaction() as conn:
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                self._require_editable_preperiodo(
                    repo,
                    pid,
                )

                composition = (
                    self._resolve_planned_composition(
                        conn,
                        scope,
                        parsed,
                    )
                )

                self._assert_no_planned_duplicate(
                    repo,
                    pid,
                    parsed,
                    composition,
                )

                created = (
                    repo.create_planned_commission_manual(
                        pid,
                        materia_id=composition[
                            "materia_id"
                        ],
                        nombre_comision=parsed[
                            "nombre_comision"
                        ],
                        turno=parsed["turno"],
                        sede=parsed["sede"],
                        modalidad=parsed["modalidad"],
                        materia_especifica=composition[
                            "materia_especifica"
                        ],
                        opcion_curricular_id=composition[
                            "opcion_curricular_id"
                        ],
                        observaciones=parsed[
                            "observaciones"
                        ],
                    )
                )

                if created is None:
                    raise PreperiodoError(
                        409,
                        "PREPERIODO_NOT_EDITABLE",
                        (
                            "El Preperíodo ya no está "
                            "disponible para edición."
                        ),
                    )

                cid = int(
                    created["id"]
                )

                origen_vinculo = (
                    "preperiodo_manual_oe"
                    if composition["es_oe"]
                    else (
                        "preperiodo_manual_multicodigo"
                        if composition["es_multicodigo"]
                        else "preperiodo_manual"
                    )
                )

                for raw in composition["vinculos"]:
                    link = dict(raw)
                    link["origen"] = origen_vinculo

                    repo.insert_planned_commission_materia(
                        cid,
                        link,
                    )

                # Referencia histórica de la nueva comisión (horarios
                # estimados y docentes históricos disponibles).
                self._generar_referencias(
                    conn,
                    scope,
                    repo,
                    pid,
                    op.correlation_id,
                    comision_ids=[cid],
                )

                refreshed = (
                    self._planned_commission_by_id(
                        repo,
                        pid,
                        cid,
                    )
                )

                if refreshed is None:
                    raise RuntimeError(
                        "No se pudo releer la comisión creada."
                    )

                audit.insert_on(
                    conn,
                    op.event(
                        audit.OUTCOME_SUCCESS,
                        audit.MODE_IN_TRANSACTION,
                        metadata={
                            "commit_seq": 1,
                            "committing_writer": op.name,
                        },
                    ),
                )

        except PreperiodoError:
            raise

        except Exception as exc:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code=audit.error_code_of(exc),
            )

            log.error(
                "preperiodo: crear comision fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_WRITE",
                MSG_DB_WRITE,
            ) from None

        return {
            "preperiodo_id": pid,
            "comision": refreshed,
        }

    def _planned_commission_data_input(
        self,
        data: dict,
    ) -> dict:
        """Campos NO académicos + la composición que el cliente cree vigente
        (solo para verificar que no intenta cambiarla sin recomponer)."""

        def optional_id(value, code: str, message: str):
            if value in (None, ""):
                return None

            try:
                return int(value)
            except (TypeError, ValueError):
                raise PreperiodoError(422, code, message)

        nombre = str(
            data.get("nombre_comision") or ""
        ).strip()

        if not nombre:
            raise PreperiodoError(
                422,
                "INVALID_COMMISSION_NAME",
                "Ingresá un nombre para la comisión.",
            )

        return {
            "materia_id": optional_id(
                data.get("materia_id"),
                "INVALID_MATERIA",
                "La materia seleccionada no es válida.",
            ),
            "opcion_curricular_id": optional_id(
                data.get("opcion_curricular_id"),
                "INVALID_CURRICULAR_OPTION",
                "La opción curricular seleccionada no es válida.",
            ),
            "tiene_adicionales": bool(
                data.get("adicionales")
            ),
            "nombre_comision": nombre,
            "turno": str(
                data.get("turno") or ""
            ).strip(),
            "sede": str(
                data.get("sede") or ""
            ).strip(),
            "modalidad": str(
                data.get("modalidad") or ""
            ).strip(),
            "observaciones": str(
                data.get("observaciones") or ""
            ).strip(),
        }

    def _update_planned_commission_data(
        self,
        op: audit.Operation,
        scope: Scope,
        pid: int,
        cid: int,
        data: dict,
    ) -> dict:
        """Actualiza nombre/turno/sede/modalidad/observaciones sin tocar
        materia principal, opción curricular, materia específica ni
        vínculos (no se recomponen ni se reemplazan)."""
        parsed = self._planned_commission_data_input(
            data
        )

        try:
            with self._transaction() as conn:
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                self._require_editable_preperiodo(
                    repo,
                    pid,
                )

                current = self._planned_commission_by_id(
                    repo,
                    pid,
                    cid,
                )

                if current is None:
                    raise PreperiodoError(
                        404,
                        "PLANNED_COMMISSION_NOT_FOUND",
                        (
                            "La comisión planificada no existe "
                            "en este Preperíodo."
                        ),
                    )

                if (
                    parsed["tiene_adicionales"]
                    or parsed["materia_id"]
                    != current.get("materia_id")
                    or parsed["opcion_curricular_id"]
                    != current.get("opcion_curricular_id")
                ):
                    raise PreperiodoError(
                        422,
                        "COMPOSITION_CHANGE_REQUIRES_RECOMPOSE",
                        (
                            "La composición enviada no coincide con "
                            "la guardada. Para cambiar la composición "
                            "académica hay que recomponer la comisión."
                        ),
                    )

                self._assert_no_planned_duplicate(
                    repo,
                    pid,
                    parsed,
                    {
                        "materia_id": current.get("materia_id"),
                        "opcion_curricular_id": current.get(
                            "opcion_curricular_id"
                        ),
                        "codigo": current.get(
                            "codigo_principal"
                        ),
                        "asignatura": current.get(
                            "asignatura_principal"
                        ),
                        "vinculos": current.get(
                            "materias",
                            [],
                        ),
                    },
                    exclude_id=cid,
                )

                updated = (
                    repo.update_planned_commission_data(
                        pid,
                        cid,
                        nombre_comision=parsed[
                            "nombre_comision"
                        ],
                        turno=parsed["turno"],
                        sede=parsed["sede"],
                        modalidad=parsed["modalidad"],
                        observaciones=parsed[
                            "observaciones"
                        ],
                    )
                )

                if updated is None:
                    raise PreperiodoError(
                        409,
                        "PREPERIODO_NOT_EDITABLE",
                        (
                            "La comisión ya no puede modificarse "
                            "porque el Preperíodo no está en borrador."
                        ),
                    )

                refreshed = (
                    self._planned_commission_by_id(
                        repo,
                        pid,
                        cid,
                    )
                )

                if refreshed is None:
                    raise RuntimeError(
                        "No se pudo releer la comisión actualizada."
                    )

                # Cambio NO académico: no invalida un antecedente válido;
                # solo reintenta uno todavía no determinado (ninguna /
                # ambigua), donde turno, sede y modalidad desempatan.
                self._generar_referencias(
                    conn, scope, repo, pid, op.correlation_id, [cid]
                )

                audit.insert_on(
                    conn,
                    op.event(
                        audit.OUTCOME_SUCCESS,
                        audit.MODE_IN_TRANSACTION,
                        metadata={
                            "commit_seq": 1,
                            "committing_writer": op.name,
                        },
                    ),
                )

        except PreperiodoError:
            raise

        except Exception as exc:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code=audit.error_code_of(exc),
            )

            log.error(
                "preperiodo: actualizar datos de comision fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_WRITE",
                MSG_DB_WRITE,
            ) from None

        return {
            "preperiodo_id": pid,
            "comision": refreshed,
        }

    def update_planned_commission(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        preperiodo_comision_id: Any,
        data: dict,
    ) -> dict:
        scope = self.scope(record)

        op = self._operation(
            record,
            "preperiodo.comision.actualizar",
            entity_param="preperiodo_comision_id",
            entity_raw=preperiodo_comision_id,
        )

        try:
            pid = int(preperiodo_id)
            cid = int(preperiodo_comision_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_PLANNED_COMMISSION",
                "La comisión planificada indicada no es válida.",
            )

        # Edición NO académica: conserva composición y vínculos.
        if data.get("recomponer") is False:
            return self._update_planned_commission_data(
                op,
                scope,
                pid,
                cid,
                data,
            )

        parsed = self._planned_commission_input(
            data
        )

        try:
            with self._transaction() as conn:
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                self._require_editable_preperiodo(
                    repo,
                    pid,
                )

                current = repo.get_planned_commission(
                    pid,
                    cid,
                )

                if current is None:
                    raise PreperiodoError(
                        404,
                        "PLANNED_COMMISSION_NOT_FOUND",
                        (
                            "La comisión planificada no existe "
                            "en este Preperíodo."
                        ),
                    )

                composition = (
                    self._resolve_planned_composition(
                        conn,
                        scope,
                        parsed,
                    )
                )

                self._assert_no_planned_duplicate(
                    repo,
                    pid,
                    parsed,
                    composition,
                    exclude_id=cid,
                )

                antes = self._planned_commission_by_id(repo, pid, cid)

                updated = (
                    repo.update_planned_commission(
                        pid,
                        cid,
                        materia_id=composition[
                            "materia_id"
                        ],
                        nombre_comision=parsed[
                            "nombre_comision"
                        ],
                        turno=parsed["turno"],
                        sede=parsed["sede"],
                        modalidad=parsed["modalidad"],
                        materia_especifica=composition[
                            "materia_especifica"
                        ],
                        opcion_curricular_id=composition[
                            "opcion_curricular_id"
                        ],
                        observaciones=parsed[
                            "observaciones"
                        ],
                    )
                )

                if updated is None:
                    raise PreperiodoError(
                        409,
                        "PREPERIODO_NOT_EDITABLE",
                        (
                            "La comisión ya no puede modificarse "
                            "porque el Preperíodo no está en borrador."
                        ),
                    )

                repo.clear_planned_commission_materias(
                    pid,
                    cid,
                )

                origen_vinculo = (
                    "preperiodo_edicion_oe"
                    if composition["es_oe"]
                    else (
                        "preperiodo_edicion_multicodigo"
                        if composition["es_multicodigo"]
                        else "preperiodo_edicion"
                    )
                )

                for raw in composition["vinculos"]:
                    link = dict(raw)
                    link["origen"] = origen_vinculo

                    repo.insert_planned_commission_materia(
                        cid,
                        link,
                    )

                refreshed = (
                    self._planned_commission_by_id(
                        repo,
                        pid,
                        cid,
                    )
                )

                if refreshed is None:
                    raise RuntimeError(
                        "No se pudo releer la comisión actualizada."
                    )

                # Cambio académico (misma noción que la recomposición:
                # ``_identidad_academica`` + principal + opción) -> el
                # antecedente histórico se invalida y recalcula. Sin cambio
                # académico solo se reintenta uno no determinado.
                if self._clave_academica(antes) != self._clave_academica(refreshed):
                    antecedente = self._recalcular_antecedente(
                        conn, scope, repo, pid, cid, op.correlation_id
                    )
                else:
                    self._generar_referencias(
                        conn, scope, repo, pid, op.correlation_id, [cid]
                    )
                    antecedente = {"recalculada": False}

                audit.insert_on(
                    conn,
                    op.event(
                        audit.OUTCOME_SUCCESS,
                        audit.MODE_IN_TRANSACTION,
                        metadata={
                            "commit_seq": 1,
                            "committing_writer": op.name,
                        },
                    ),
                )

        except PreperiodoError:
            raise

        except Exception as exc:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code=audit.error_code_of(exc),
            )

            log.error(
                "preperiodo: actualizar comision fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_WRITE",
                MSG_DB_WRITE,
            ) from None

        return {
            "preperiodo_id": pid,
            "comision": refreshed,
            "antecedente": antecedente,
        }

    def delete_planned_commission(
        self,
        record: SessionRecord,
        preperiodo_id: Any,
        preperiodo_comision_id: Any,
    ) -> dict:
        scope = self.scope(record)

        op = self._operation(
            record,
            "preperiodo.comision.eliminar",
            entity_param="preperiodo_comision_id",
            entity_raw=preperiodo_comision_id,
        )

        try:
            pid = int(preperiodo_id)
            cid = int(preperiodo_comision_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_PLANNED_COMMISSION",
                "La comisión planificada indicada no es válida.",
            )

        try:
            with self._transaction() as conn:
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                self._require_editable_preperiodo(
                    repo,
                    pid,
                )

                current = repo.get_planned_commission(
                    pid,
                    cid,
                )

                if current is None:
                    raise PreperiodoError(
                        404,
                        "PLANNED_COMMISSION_NOT_FOUND",
                        (
                            "La comisión planificada no existe "
                            "en este Preperíodo."
                        ),
                    )

                deleted = (
                    repo.delete_planned_commission(
                        pid,
                        cid,
                    )
                )

                if deleted is None:
                    raise PreperiodoError(
                        409,
                        "PREPERIODO_NOT_EDITABLE",
                        (
                            "La comisión ya no puede eliminarse "
                            "porque el Preperíodo no está en borrador."
                        ),
                    )

                audit.insert_on(
                    conn,
                    op.event(
                        audit.OUTCOME_SUCCESS,
                        audit.MODE_IN_TRANSACTION,
                        metadata={
                            "commit_seq": 1,
                            "committing_writer": op.name,
                        },
                    ),
                )

        except PreperiodoError:
            raise

        except Exception as exc:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code=audit.error_code_of(exc),
            )

            log.error(
                "preperiodo: eliminar comision fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_WRITE",
                MSG_DB_WRITE,
            ) from None

        return {
            "preperiodo_id": pid,
            "preperiodo_comision_id": cid,
            "eliminada": True,
        }
    # --------------------------------------------------------------
    # Crear Preperiodo
    # --------------------------------------------------------------

    def create(
        self,
        record: SessionRecord,
        *,
        anio_objetivo: Any,
        semestre_objetivo: Any,
        modo_inicio: str = "vacio",
        observaciones: str = "",
    ) -> dict:
        scope = self.scope(record)

        op = self._operation(
            record,
            "preperiodo.crear",
        )

        try:
            anio = int(anio_objetivo)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_YEAR",
                "El año objetivo no es válido.",
            )

        try:
            semestre = int(semestre_objetivo)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_SEMESTER",
                "El semestre objetivo no es válido.",
            )

        if anio < 2000 or anio > 2200:
            raise PreperiodoError(
                422,
                "INVALID_YEAR",
                "El año objetivo debe estar entre 2000 y 2200.",
            )

        if semestre not in (1, 2):
            raise PreperiodoError(
                422,
                "INVALID_SEMESTER",
                "El semestre objetivo debe ser 1 o 2.",
            )

        modo = str(modo_inicio or "vacio").strip().lower()

        if modo not in {
            "vacio",
            "mismo_cuatrimestre_anterior",
        }:
            raise PreperiodoError(
                422,
                "INVALID_START_MODE",
                (
                    "El punto de partida debe ser 'vacio' "
                    "o 'mismo_cuatrimestre_anterior'."
                ),
            )

        try:
            with self._transaction() as conn:
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                existing = repo.active_for_target(
                    anio,
                    semestre,
                )

                if existing is not None:
                    raise PreperiodoError(
                        409,
                        "PREPERIODO_EXISTS",
                        (
                            "Ya existe un Preperíodo activo "
                            f"para {anio}-{semestre}."
                        ),
                    )

                source_period = None
                source_id: Optional[int] = None

                if modo == "mismo_cuatrimestre_anterior":
                    source_period = (
                        repo.same_semester_previous_year(
                            anio,
                            semestre,
                        )
                    )

                    if source_period is None:
                        raise PreperiodoError(
                            422,
                            "PREVIOUS_PERIOD_NOT_FOUND",
                            (
                                "No existe un período del mismo "
                                "cuatrimestre del año anterior "
                                f"para usar como base de {anio}-{semestre}."
                            ),
                        )

                    source_id = int(source_period["id"])

                created = repo.create_preperiodo(
                    anio_objetivo=anio,
                    semestre_objetivo=semestre,
                    modo_inicio=modo,
                    periodo_base_oferta_id=source_id,
                    observaciones=observaciones.strip(),
                )

                copied_count = 0

                if source_id is not None:
                    comisiones_repo = ComisionesRepository(
                        conn,
                        scope.institution_id,
                        scope.department_id,
                    )

                    lector = ComisionesLector(
                        comisiones_repo,
                        date.today(),
                    )

                    ids_disponibles = _ids_materias_disponibles(
                        lector.materias_para_comisiones()
                    )

                    for source in repo.source_commissions(
                        source_id
                    ):
                        # La comisión planificada guarda la materia
                        # canónica (representante unificado), igual
                        # que una comisión creada a mano. Si no hay
                        # equivalente vigente se conserva la original.
                        # El origen histórico queda en
                        # comision_origen_id / periodo_origen_id y en
                        # los vínculos copiados.
                        canonica = (
                            _materia_canonica(
                                lector,
                                source.get("materia_id"),
                                ids_disponibles,
                            )
                            if source.get("materia_id") is not None
                            else None
                        )

                        planned_row = (
                            repo.create_planned_commission_from_source(
                                int(created["id"]),
                                source_id,
                                (
                                    dict(source, materia_id=canonica)
                                    if canonica is not None
                                    else source
                                ),
                            )
                        )

                        links = repo.source_comision_materias(
                            int(source["id"])
                        )

                        if (
                            not links
                            and source.get("materia_id") is not None
                        ):
                            # Vínculo de respaldo con la materia
                            # ORIGINAL (dato histórico real).
                            fallback = repo.basic_materia_snapshot(
                                int(source["materia_id"])
                            )

                            links = (
                                [fallback]
                                if fallback is not None
                                else []
                            )

                        for link in links:
                            repo.insert_planned_commission_materia(
                                int(planned_row["id"]),
                                link,
                            )

                        copied_count += 1

                    # La demanda historica sigue siendo informacion
                    # auxiliar del mismo periodo base. No determina
                    # que comisiones pueden crearse o eliminarse.
                    historico = (
                        lector.inscriptos_asignaturas_periodo_v248(
                            source_id
                        )
                    )

                    historico_rows = (
                        []
                        if historico is None or historico.empty
                        else historico.to_dict(orient="records")
                    )

                    repo.seed_offer_from_rows(
                        int(created["id"]),
                        historico_rows,
                    )

                # Planta base: designaciones activas del periodo actual,
                # en la misma transaccion y el mismo writer de la creacion.
                planta_base = self._generar_planta_base(
                    conn,
                    scope,
                    repo,
                    int(created["id"]),
                ) or {"generada": False}

                # Referencia histórica de las comisiones copiadas (horarios
                # y docentes), trazable con el correlation_id de la creación.
                docencia_generada = self._generar_referencias(
                    conn,
                    scope,
                    repo,
                    int(created["id"]),
                    op.correlation_id,
                )

                result = repo.get_preperiodo(
                    int(created["id"])
                )

                offer = repo.oferta(
                    int(created["id"])
                )

                planned = _planned_commissions(
                    repo,
                    int(created["id"]),
                )

                catalogos = _catalogos(conn, scope)
                clave_de, carreras = _oferta_conceptual_segura(
                    conn,
                    scope,
                    offer,
                )

                audit.insert_on(
                    conn,
                    op.event(
                        audit.OUTCOME_SUCCESS,
                        audit.MODE_IN_TRANSACTION,
                        metadata={
                            "commit_seq": 1,
                            "committing_writer": op.name,
                        },
                    ),
                )

        except PreperiodoError:
            raise

        except UniqueViolation:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code="PREPERIODO_EXISTS",
            )

            raise PreperiodoError(
                409,
                "PREPERIODO_EXISTS",
                (
                    "Ya existe un Preperíodo activo "
                    "para ese período objetivo."
                ),
            ) from None

        except Exception as exc:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code=audit.error_code_of(exc),
            )

            log.error(
                "preperiodo: creacion fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_WRITE",
                MSG_DB_WRITE,
            ) from None

        oferta, sin_oferta = _oferta_con_comisiones(
            offer,
            planned,
            carreras,
            clave_de,
        )

        return {
            "preperiodo": _preperiodo(result),
            "modo_inicio": modo,
            "comisiones_copiadas": copied_count,
            "planta_base": planta_base,
            "docencia_generada": docencia_generada,
            "periodo_base_oferta": _period(source_period),
            "oferta": oferta,
            "comisiones": planned,
            "comisiones_sin_oferta": sin_oferta,
            "catalogos": catalogos,
        }
    # --------------------------------------------------------------
    # Editar oferta / demanda
    # --------------------------------------------------------------

    def update_offer(
        self,
        record: SessionRecord,
        oferta_id: Any,
        *,
        matricula_estimada: Any = None,
        capacidad_comision: Any = None,
        ofertar: bool = True,
        observaciones: str = "",
    ) -> dict:
        scope = self.scope(record)

        op = self._operation(
            record,
            "preperiodo.oferta.actualizar",
            entity_param="oferta_id",
            entity_raw=oferta_id,
        )

        try:
            oid = int(oferta_id)
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_OFFER",
                "La línea de oferta no es válida.",
            )

        def optional_non_negative(
            value: Any,
            field: str,
        ) -> Optional[int]:
            if value in (None, ""):
                return None

            try:
                parsed = int(value)
            except (TypeError, ValueError):
                raise PreperiodoError(
                    422,
                    "INVALID_VALUE",
                    f"{field} debe ser un número entero.",
                )

            if parsed < 0:
                raise PreperiodoError(
                    422,
                    "INVALID_VALUE",
                    f"{field} no puede ser negativo.",
                )

            return parsed

        estimated = optional_non_negative(
            matricula_estimada,
            "La matrícula estimada",
        )

        capacity = optional_non_negative(
            capacidad_comision,
            "La capacidad por comisión",
        )

        if capacity == 0:
            raise PreperiodoError(
                422,
                "INVALID_CAPACITY",
                "La capacidad por comisión debe ser mayor que cero.",
            )

        # ``comisiones_planificadas`` no es editable: se deriva de las
        # comisiones planificadas reales (ver _oferta_con_comisiones).

        try:
            with self._transaction() as conn:
                repo = PreperiodoRepository(
                    conn,
                    scope.institution_id,
                    scope.department_id,
                )

                updated = repo.update_oferta(
                    oid,
                    matricula_estimada=estimated,
                    capacidad_comision=capacity,
                    ofertar=bool(ofertar),
                    observaciones=observaciones.strip(),
                )

                if updated is None:
                    raise PreperiodoError(
                        404,
                        "OFFER_NOT_EDITABLE",
                        (
                            "La línea no existe o el "
                            "Preperíodo ya no está en borrador."
                        ),
                    )

                preperiodo_id = int(
                    updated["preperiodo_id"]
                )

                refreshed = repo.oferta(
                    preperiodo_id
                )

                planned_commissions = _planned_commissions(
                    repo,
                    preperiodo_id,
                )

                clave_de, carreras = _oferta_conceptual_segura(
                    conn,
                    scope,
                    refreshed,
                )

                audit.insert_on(
                    conn,
                    op.event(
                        audit.OUTCOME_SUCCESS,
                        audit.MODE_IN_TRANSACTION,
                        metadata={
                            "commit_seq": 1,
                            "committing_writer": op.name,
                        },
                    ),
                )

        except PreperiodoError:
            raise

        except Exception as exc:
            self._audit(
                op,
                audit.OUTCOME_FAILED,
                error_code=audit.error_code_of(exc),
            )

            log.error(
                "preperiodo: actualizacion oferta fallo: %s",
                type(exc).__name__,
            )

            raise PreperiodoError(
                503,
                "DB_WRITE",
                MSG_DB_WRITE,
            ) from None

        oferta, sin_oferta = _oferta_con_comisiones(
            refreshed,
            planned_commissions,
            carreras,
            clave_de,
        )

        return {
            "preperiodo_id": preperiodo_id,
            "oferta": oferta,
            "comisiones_sin_oferta": sin_oferta,
        }