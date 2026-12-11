"""Endpoints HTTP del modulo Preperiodo."""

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


class CrearPreperiodoBody(BaseModel):
    anio_objetivo: Any = None
    semestre_objetivo: Any = None
    periodo_referencia_id: Any = None
    observaciones: str = ""


class ActualizarOfertaBody(BaseModel):
    matricula_estimada: Any = None
    capacidad_comision: Any = None
    comisiones_planificadas: Any = 0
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


@router.get("/{preperiodo_id}")
def detail(
    preperiodo_id: str,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if auth.failure is not None:
        return auth.failure

    return _handle(
        lambda: _service(request).detail(
            auth.record,
            preperiodo_id,
        )
    )


@router.post("")
def create(
    body: CrearPreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (
        denied := _require_csrf(request)
    ) is not None:
        return denied

    if auth.failure is not None:
        return auth.failure

    return _handle(
        lambda: _service(request).create(
            auth.record,
            anio_objetivo=body.anio_objetivo,
            semestre_objetivo=body.semestre_objetivo,
            periodo_referencia_id=(
                body.periodo_referencia_id
            ),
            observaciones=body.observaciones,
        )
    )


@router.put("/oferta/{oferta_id}")
def update_offer(
    oferta_id: str,
    body: ActualizarOfertaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (
        denied := _require_csrf(request)
    ) is not None:
        return denied

    if auth.failure is not None:
        return auth.failure

    return _handle(
        lambda: _service(request).update_offer(
            auth.record,
            oferta_id,
            matricula_estimada=(
                body.matricula_estimada
            ),
            capacidad_comision=(
                body.capacidad_comision
            ),
            comisiones_planificadas=(
                body.comisiones_planificadas
            ),
            ofertar=body.ofertar,
            observaciones=body.observaciones,
        )
    )