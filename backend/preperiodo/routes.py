"""Endpoints HTTP del modulo Preperiodo.

Estandar del proyecto (E5-A): ninguna ruta lleva parametros en la URL.  Las
consultas con parametros y las escrituras viajan por POST con los
identificadores en el cuerpo (el proxy de Next nunca reenvia query strings).
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, StrictBool

from auth import core
from auth.routes import (
    Authenticated,
    _error,
    _ok,
    _require_csrf,
    authenticated,
)

from .service import PreperiodoError, PreperiodoService


log = logging.getLogger("deptit_next.preperiodo")

router = APIRouter(
    prefix="/preperiodo",
    tags=["preperiodo"],
)

# Identificadores que viajan en el cuerpo y no forman parte de los datos
# que se pasan al servicio.
IDS = {"preperiodo_id", "preperiodo_comision_id"}


class CrearPreperiodoBody(BaseModel):
    anio_objetivo: Any = None
    semestre_objetivo: Any = None
    modo_inicio: str = "vacio"
    observaciones: str = ""


class PreperiodoBody(BaseModel):
    preperiodo_id: Any = None


class BuscarMateriasBody(PreperiodoBody):
    codigo: str = ""
    nombre: str = ""
    cuatrimestre: str = ""
    escuela: str = ""
    carrera: str = ""


class AbrirMateriaPlanificadaBody(PreperiodoBody):
    materia_id: Any = None
    adicionales: Any = None
    opcion_curricular_id: Any = None


class CrearComisionPlanificadaBody(PreperiodoBody):
    materia_id: Any = None
    adicionales: Any = None
    opcion_curricular_id: Any = None
    nombre_comision: str = ""
    turno: str = ""
    sede: str = ""
    modalidad: str = ""
    observaciones: str = ""


class ActualizarComisionPlanificadaBody(CrearComisionPlanificadaBody):
    preperiodo_comision_id: Any = None
    # false = edición no académica (conserva composición y vínculos).
    # Por defecto se recompone.
    recomponer: StrictBool = True


class EliminarComisionPlanificadaBody(PreperiodoBody):
    preperiodo_comision_id: Any = None


class ActualizarOfertaBody(BaseModel):
    # comisiones_planificadas ya no es editable (se deriva de las
    # comisiones reales); si un cliente viejo lo envía, Pydantic lo ignora.
    oferta_id: Any = None
    matricula_estimada: Any = None
    capacidad_comision: Any = None
    ofertar: StrictBool = True
    observaciones: str = ""


def _service(
    request: Request,
) -> PreperiodoService:
    return request.app.state.preperiodo


def _handle(fn):
    try:
        return _ok(fn())

    except PreperiodoError as exc:
        return _error(
            exc.status,
            exc.code,
            exc.message,
        )

    except Exception as exc:
        log.error(
            "preperiodo: error no controlado: %s",
            type(exc).__name__,
        )

        return _error(
            503,
            "UNAVAILABLE",
            core.UNAVAILABLE_MESSAGE,
        )


def _guard_post(request: Request, auth: Authenticated):
    """POST: mismo origen (CSRF) y sesión, en ese orden."""
    if (denied := _require_csrf(request)) is not None:
        return denied

    return auth.failure


def _datos(body: BaseModel) -> dict:
    return body.model_dump(exclude=IDS)


@router.get("")
def overview(
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if auth.failure is not None:
        return auth.failure

    return _handle(
        lambda: _service(request).overview(
            auth.record
        )
    )


@router.post("")
def create(
    body: CrearPreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).create(
            auth.record,
            anio_objetivo=body.anio_objetivo,
            semestre_objetivo=body.semestre_objetivo,
            modo_inicio=body.modo_inicio,
            observaciones=body.observaciones,
        )
    )


@router.post("/detalle")
def detail(
    body: PreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).detail(
            auth.record,
            body.preperiodo_id,
        )
    )


@router.post("/materias/buscar")
def buscar_materias_preperiodo(
    body: BuscarMateriasBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).buscar_materias(
            auth.record,
            body.preperiodo_id,
            _datos(body),
        )
    )


@router.post("/materias/abrir")
def abrir_materia_preperiodo(
    body: AbrirMateriaPlanificadaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).abrir_materia_planificada(
            auth.record,
            body.preperiodo_id,
            _datos(body),
        )
    )


@router.post("/comisiones/crear")
def crear_comision_planificada(
    body: CrearComisionPlanificadaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).create_planned_commission(
            auth.record,
            body.preperiodo_id,
            _datos(body),
        )
    )


@router.post("/comisiones/actualizar")
def actualizar_comision_planificada(
    body: ActualizarComisionPlanificadaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).update_planned_commission(
            auth.record,
            body.preperiodo_id,
            body.preperiodo_comision_id,
            _datos(body),
        )
    )


@router.post("/comisiones/eliminar")
def eliminar_comision_planificada(
    body: EliminarComisionPlanificadaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).delete_planned_commission(
            auth.record,
            body.preperiodo_id,
            body.preperiodo_comision_id,
        )
    )


@router.post("/oferta/actualizar")
def update_offer(
    body: ActualizarOfertaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).update_offer(
            auth.record,
            body.oferta_id,
            matricula_estimada=(
                body.matricula_estimada
            ),
            capacidad_comision=(
                body.capacidad_comision
            ),
            ofertar=body.ofertar,
            observaciones=body.observaciones,
        )
    )
