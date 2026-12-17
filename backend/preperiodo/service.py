"""Reglas de negocio del Preperiodo.

El ambito de institucion/departamento se obtiene exclusivamente de la sesion.
Los ids de tenant nunca se aceptan desde el cliente.
"""

from __future__ import annotations

import logging
from datetime import date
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
from comisiones.lecturas import Lector as ComisionesLector
from comisiones.repository import ComisionesRepository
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
        "lineas_oferta",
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
    ):
        self.auth = auth
        self.audit_store = audit_store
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