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


class PlantaCandidatosBody(PreperiodoBody):
    texto: str = ""


class PlantaAltaBody(PreperiodoBody):
    # modalidad: "existente" (Alta propia, con designación estimada) o
    # "prestamo" (desde otro departamento). El movimiento lo deriva el
    # sistema: nunca viaja desde el cliente.
    cuil: str = ""
    modalidad: str = ""
    # Departamento de origen del préstamo; se valida contra los orígenes
    # elegibles (E5-A: ningún campo del body nombra el ámbito).
    origen_prestamo_id: Any = None
    cargo: str = ""
    dedicacion: str = ""
    tipo_designacion: str = ""
    observaciones: str = ""


class PlantaFilaBody(PreperiodoBody):
    planta_id: Any = None


class PlantaDesignacionBody(PreperiodoBody):
    planta_designacion_id: Any = None
    cargo: str = ""
    dedicacion: str = ""
    tipo_designacion: str = ""


class PlantaPreliminarBody(PreperiodoBody):
    # Docente NUEVO (aún inexistente en la base maestra). CUIL obligatorio.
    # Sin legajo, resolución ni horas: las horas se derivan de la dedicación.
    planta_id: Any = None
    apellido: str = ""
    nombres: str = ""
    cuil: str = ""
    email: str = ""
    observaciones: str = ""
    cargo: str = ""
    dedicacion: str = ""
    tipo_designacion: str = ""


class DocenciaAsignarBody(PreperiodoBody):
    preperiodo_comision_id: Any = None
    planta_id: Any = None
    # Solo si el docente tiene varios cargos (o ninguno): si no, se deriva.
    rol: str = ""


class DocenciaAsignacionBody(PreperiodoBody):
    asignacion_id: Any = None
    rol: str = ""


class DocenciaHorarioBody(PreperiodoBody):
    # Franja estimada de la comisión (preperiodo_comision_id) o personalizada
    # de una asignación (asignacion_id). Editar/eliminar usan horario_id.
    preperiodo_comision_id: Any = None
    asignacion_id: Any = None
    horario_id: Any = None
    personalizado: StrictBool = False
    dia: str = ""
    hora_inicio: str = ""
    hora_fin: str = ""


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


@router.post("/planta")
def planta(
    body: PreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).planta(
            auth.record,
            body.preperiodo_id,
        )
    )


@router.post("/planta/generar")
def generar_planta(
    body: PreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).generar_planta(
            auth.record,
            body.preperiodo_id,
        )
    )


@router.post("/planta/candidatos")
def candidatos_planta(
    body: PlantaCandidatosBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).candidatos_planta(
            auth.record,
            body.preperiodo_id,
            body.texto,
        )
    )


@router.post("/planta/alta")
def alta_planta(
    body: PlantaAltaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).alta_planta(
            auth.record,
            body.preperiodo_id,
            body.model_dump(exclude={"preperiodo_id"}),
        )
    )


@router.post("/planta/quitar")
def quitar_de_planta(
    body: PlantaFilaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).quitar_de_planta(
            auth.record,
            body.preperiodo_id,
            body.planta_id,
        )
    )


@router.post("/planta/reincorporar")
def reincorporar_a_planta(
    body: PlantaFilaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).reincorporar_a_planta(
            auth.record,
            body.preperiodo_id,
            body.planta_id,
        )
    )


@router.post("/planta/designacion/actualizar")
def actualizar_designacion_planta(
    body: PlantaDesignacionBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).actualizar_designacion_planta(
            auth.record,
            body.preperiodo_id,
            body.planta_designacion_id,
            body.model_dump(exclude={"preperiodo_id", "planta_designacion_id"}),
        )
    )


@router.post("/planta/preliminar/verificar")
def verificar_preliminar(
    body: PlantaPreliminarBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).verificar_preliminar(
            auth.record,
            body.preperiodo_id,
            body.model_dump(exclude={"preperiodo_id"}),
        )
    )


@router.post("/planta/preliminar/crear")
def crear_preliminar(
    body: PlantaPreliminarBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).crear_preliminar(
            auth.record,
            body.preperiodo_id,
            body.model_dump(exclude={"preperiodo_id", "planta_id"}),
        )
    )


@router.post("/planta/preliminar/actualizar")
def actualizar_preliminar(
    body: PlantaPreliminarBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).actualizar_preliminar(
            auth.record,
            body.preperiodo_id,
            body.planta_id,
            body.model_dump(exclude={"preperiodo_id", "planta_id"}),
        )
    )


@router.post("/planta/preliminar/vincular")
def vincular_preliminar(
    body: PlantaFilaBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).vincular_preliminar(
            auth.record,
            body.preperiodo_id,
            body.planta_id,
        )
    )


@router.post("/docencia")
def docencia(
    body: PreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).docencia(auth.record, body.preperiodo_id)
    )


@router.post("/carga")
def carga(
    body: PreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).carga(auth.record, body.preperiodo_id)
    )


@router.post("/validaciones")
def validaciones(
    body: PreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).validaciones(auth.record, body.preperiodo_id)
    )


@router.post("/docencia/generar")
def generar_docencia(
    body: PreperiodoBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).generar_docencia(auth.record, body.preperiodo_id)
    )


@router.post("/docencia/asignar")
def asignar_docente(
    body: DocenciaAsignarBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).asignar_docente(auth.record, body.preperiodo_id, body.model_dump(exclude={"preperiodo_id"}))
    )


@router.post("/docencia/asignacion/quitar")
def quitar_asignacion(
    body: DocenciaAsignacionBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).quitar_asignacion(auth.record, body.preperiodo_id, body.asignacion_id)
    )


@router.post("/docencia/asignacion/restaurar")
def restaurar_asignacion(
    body: DocenciaAsignacionBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).restaurar_asignacion(auth.record, body.preperiodo_id, body.asignacion_id)
    )


@router.post("/docencia/asignacion/rol")
def rol_asignacion_docente(
    body: DocenciaAsignacionBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).rol_asignacion_docente(auth.record, body.preperiodo_id, body.asignacion_id, body.rol)
    )


@router.post("/docencia/horario/crear")
def crear_horario(
    body: DocenciaHorarioBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).crear_horario(auth.record, body.preperiodo_id, body.model_dump(exclude={"preperiodo_id"}))
    )


@router.post("/docencia/horario/actualizar")
def actualizar_horario(
    body: DocenciaHorarioBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).actualizar_horario(auth.record, body.preperiodo_id, body.model_dump(exclude={"preperiodo_id"}))
    )


@router.post("/docencia/horario/eliminar")
def eliminar_horario(
    body: DocenciaHorarioBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).eliminar_horario(auth.record, body.preperiodo_id, body.model_dump(exclude={"preperiodo_id"}))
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


class ProyectosBody(PreperiodoBody):
    tipo: Any = None


@router.post("/proyectos-vigentes")
def proyectos_vigentes(
    body: ProyectosBody,
    request: Request,
    auth: Authenticated = Depends(authenticated),
):
    """Investigación / Extensión vigentes en el período objetivo (consulta)."""
    if (stop := _guard_post(request, auth)) is not None:
        return stop

    return _handle(
        lambda: _service(request).proyectos_vigentes(
            auth.record, body.preperiodo_id, body.tipo
        )
    )


class ProyectoEstimadoBody(PreperiodoBody):
    tipo: Any = None
    proyecto_estimado_id: Any = None
    nombre: Any = None
    observaciones: Any = None


class ParticipanteEstimadoBody(PreperiodoBody):
    proyecto_estimado_id: Any = None
    participante_id: Any = None
    planta_id: Any = None
    horas_estimadas: Any = None


def _post_estimados(request: Request, auth: Authenticated, fn):
    if (stop := _guard_post(request, auth)) is not None:
        return stop
    return _handle(lambda: fn(_service(request), auth.record))


@router.post("/proyectos-estimados")
def proyectos_estimados(body: ProyectosBody, request: Request,
                        auth: Authenticated = Depends(authenticated)):
    """Proyectos estimados del Preperíodo por tipo y candidatos de la planta."""
    return _post_estimados(request, auth, lambda s, r: s.proyectos_estimados(
        r, body.preperiodo_id, body.tipo))


@router.post("/proyectos-estimados/crear")
def crear_proyecto_estimado(body: ProyectoEstimadoBody, request: Request,
                            auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.crear_proyecto_estimado(
        r, body.preperiodo_id, body.model_dump()))


@router.post("/proyectos-estimados/actualizar")
def actualizar_proyecto_estimado(body: ProyectoEstimadoBody, request: Request,
                                 auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.actualizar_proyecto_estimado(
        r, body.preperiodo_id, body.model_dump()))


@router.post("/proyectos-estimados/descartar")
def descartar_proyecto_estimado(body: ProyectoEstimadoBody, request: Request,
                                auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.descartar_proyecto_estimado(
        r, body.preperiodo_id, body.proyecto_estimado_id))


@router.post("/proyectos-estimados/restaurar")
def restaurar_proyecto_estimado(body: ProyectoEstimadoBody, request: Request,
                                auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.restaurar_proyecto_estimado(
        r, body.preperiodo_id, body.proyecto_estimado_id))


@router.post("/proyectos-estimados/participante/asignar")
def asignar_participante_estimado(body: ParticipanteEstimadoBody, request: Request,
                                  auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.asignar_participante_estimado(
        r, body.preperiodo_id, body.model_dump()))


@router.post("/proyectos-estimados/participante/horas")
def horas_participante_estimado(body: ParticipanteEstimadoBody, request: Request,
                                auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.horas_participante_estimado(
        r, body.preperiodo_id, body.model_dump()))


@router.post("/proyectos-estimados/participante/quitar")
def quitar_participante_estimado(body: ParticipanteEstimadoBody, request: Request,
                                 auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.quitar_participante_estimado(
        r, body.preperiodo_id, body.participante_id))


@router.post("/proyectos-estimados/participante/restaurar")
def restaurar_participante_estimado(body: ParticipanteEstimadoBody, request: Request,
                                    auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.restaurar_participante_estimado(
        r, body.preperiodo_id, body.participante_id))


# --- Resolución y formalización de proyectos estimados (Bloque 9) -------------


class ResolucionEstimadoBody(PreperiodoBody):
    proyecto_estimado_id: Any = None


class BusquedaOficialBody(PreperiodoBody):
    tipo: Any = None
    texto: Any = None


class VinculoOficialBody(PreperiodoBody):
    proyecto_estimado_id: Any = None
    proyecto_oficial_id: Any = None


class FormalizacionBody(PreperiodoBody):
    proyecto_estimado_id: Any = None
    tipo: Any = None
    nombre: Any = None
    codigo: Any = None
    instituto: Any = None
    anio_llamado: Any = None
    fecha_inicio: Any = None
    fecha_fin: Any = None
    estado: Any = None
    observaciones: Any = None
    documento_id: Any = None


@router.post("/proyectos-estimados/no-aprobar")
def no_aprobar_proyecto_estimado(body: ResolucionEstimadoBody, request: Request,
                                 auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.no_aprobar_proyecto_estimado(
        r, body.preperiodo_id, body.proyecto_estimado_id))


@router.post("/proyectos-estimados/reabrir")
def reabrir_resolucion_estimado(body: ResolucionEstimadoBody, request: Request,
                                auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.reabrir_resolucion_estimado(
        r, body.preperiodo_id, body.proyecto_estimado_id))


@router.post("/proyectos-estimados/oficiales/buscar")
def buscar_proyectos_oficiales(body: BusquedaOficialBody, request: Request,
                               auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.buscar_proyectos_oficiales(
        r, body.preperiodo_id, body.tipo, body.texto))


@router.post("/proyectos-estimados/vincular")
def vincular_proyecto_oficial(body: VinculoOficialBody, request: Request,
                              auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.vincular_proyecto_oficial(
        r, body.preperiodo_id, body.model_dump()))


@router.post("/proyectos-estimados/formalizar")
def formalizar_proyecto_estimado(body: FormalizacionBody, request: Request,
                                 auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.formalizar_proyecto_estimado(
        r, body.preperiodo_id, body.model_dump()))


@router.post("/proyectos-estimados/formalizar/reintentar")
def reintentar_formalizacion(body: ResolucionEstimadoBody, request: Request,
                             auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.reintentar_formalizacion(
        r, body.preperiodo_id, body.proyecto_estimado_id))


@router.post("/proyectos-estimados/formalizar/cancelar")
def cancelar_formalizacion(body: ResolucionEstimadoBody, request: Request,
                           auth: Authenticated = Depends(authenticated)):
    return _post_estimados(request, auth, lambda s, r: s.cancelar_formalizacion(
        r, body.preperiodo_id, body.proyecto_estimado_id))
