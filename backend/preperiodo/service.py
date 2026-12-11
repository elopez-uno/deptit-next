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

import audit
from auth import policy
from auth.service import AuthService, SessionRecord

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
        "periodo_referencia_id",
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

                periods = repo.reference_periods()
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
            "periodos_referencia": [
                _period(row)
                for row in periods
            ],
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

        return {
            "preperiodo": _preperiodo(pp),
            "oferta": [
                _oferta(row)
                for row in offer
            ],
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
        periodo_referencia_id: Any = None,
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

        reference_id: Optional[int]

        if periodo_referencia_id in (
            None,
            "",
        ):
            reference_id = None
        else:
            try:
                reference_id = int(
                    periodo_referencia_id
                )
            except (TypeError, ValueError):
                raise PreperiodoError(
                    422,
                    "INVALID_REFERENCE",
                    "El período de referencia no es válido.",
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

                if reference_id is not None:
                    reference = repo.reference_period(
                        reference_id
                    )

                    if reference is None:
                        raise PreperiodoError(
                            422,
                            "REFERENCE_OUT_OF_SCOPE",
                            (
                                "El período de referencia no "
                                "pertenece al departamento actual."
                            ),
                        )

                created = repo.create_preperiodo(
                    anio_objetivo=anio,
                    semestre_objetivo=semestre,
                    periodo_referencia_id=reference_id,
                    observaciones=observaciones.strip(),
                )

                seeded = 0

                if reference_id is not None:
                    comisiones_repo = ComisionesRepository(
                        conn,
                        scope.institution_id,
                        scope.department_id,
                    )

                    lector = ComisionesLector(
                        comisiones_repo,
                        date.today(),
                    )

                    historico = (
                        lector.inscriptos_asignaturas_periodo_v248(
                            reference_id
                        )
                    )

                    historico_rows = (
                        []
                        if historico is None or historico.empty
                        else historico.to_dict(orient="records")
                    )

                    seeded = repo.seed_offer_from_rows(
                        int(created["id"]),
                        historico_rows,
                    )

                result = repo.get_preperiodo(
                    int(created["id"])
                )

                offer = repo.oferta(
                    int(created["id"])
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

        return {
            "preperiodo": _preperiodo(
                result
            ),
            "oferta": [
                _oferta(row)
                for row in offer
            ],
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
        comisiones_planificadas: Any = 0,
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

        try:
            planned = int(
                comisiones_planificadas
            )
        except (TypeError, ValueError):
            raise PreperiodoError(
                422,
                "INVALID_COMMISSIONS",
                (
                    "La cantidad de comisiones "
                    "planificadas no es válida."
                ),
            )

        if planned < 0:
            raise PreperiodoError(
                422,
                "INVALID_COMMISSIONS",
                (
                    "La cantidad de comisiones "
                    "planificadas no puede ser negativa."
                ),
            )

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
                    comisiones_planificadas=planned,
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

        return {
            "preperiodo_id": preperiodo_id,
            "oferta": [
                _oferta(row)
                for row in refreshed
            ],
        }