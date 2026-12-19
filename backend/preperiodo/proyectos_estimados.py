"""Preperíodo: proyectos ESTIMADOS de Investigación y Extensión (Bloque 7).

Hipótesis de planificación guardadas en el Preperíodo
(``preperiodo_proyectos_estimados`` / ``preperiodo_proyecto_participantes``).
Nunca se escriben en las tablas oficiales.

Estado DERIVADO de cada participante (solo "quitada" es una decisión
guardada):
- ``quitada``: el usuario la quitó; no se reactiva sola.
- ``fuera_de_planta``: el docente tiene Baja o es un Alta descartada; la
  relación se conserva y vuelve a computar sola si regresa a la planta.
- ``activa``: computa, salvo que el proyecto esté descartado.

Las horas estimadas computan directo como Investigación / Extensión: sin
horas no lectivas y sin franjas.

Resolución (Bloque 9), SEPARADA del descarte de planificación:
- ``pendiente``: estimado; computa si está activo.
- ``aprobado``: vinculado a un proyecto oficial (existente o formalizado con
  el writer oficial); sigue computando según la PLANIFICACIÓN (las horas
  oficiales se muestran aparte, no reemplazan a las planificadas).
- ``no_aprobado``: se conserva todo (participantes, horas, historial) pero
  deja de computar.
"""

from __future__ import annotations

import math
from typing import Any, Optional

TIPOS = ("investigacion", "extension")
# Horas estimadas: sin tope. Las validaciones certificadas de alta/edición de
# participaciones (``validar_horas_v187``) solo bloquean horas negativas; el
# rango 0..100 existe únicamente en la importación masiva por Excel. La
# sobrecarga se advierte en Carga. Precisión: 2 decimales (round(h, 2)).
DECIMALES_HORAS = 2
MAX_NOMBRE = 300
MAX_OBSERVACIONES = 2000

ESTADO_ACTIVA = "activa"
ESTADO_QUITADA = "quitada"
ESTADO_FUERA_DE_PLANTA = "fuera_de_planta"

AVISO_SIN_DOCENTES = "Proyecto estimado sin docentes asignados"

RESOLUCION_PENDIENTE = "pendiente"
RESOLUCION_APROBADO = "aprobado"
RESOLUCION_NO_APROBADO = "no_aprobado"
RESOLUCIONES = (RESOLUCION_PENDIENTE, RESOLUCION_APROBADO, RESOLUCION_NO_APROBADO)
MODO_VINCULADO = "vinculado"
MODO_FORMALIZADO = "formalizado"

PARTICIPANTES_SIN_PERIODO = "planificadas_pendientes_materializacion"
PARTICIPANTES_PERIODO_EXISTE = "periodo_real_existe_sin_materializar"
MSG_PARTICIPANTES_SIN_PERIODO = (
    "Participaciones planificadas pendientes de materialización en el período real "
    "(el período objetivo todavía no existe)."
)
MSG_PARTICIPANTES_PERIODO_EXISTE = (
    "El período real objetivo existe, pero no hay un mecanismo institucional certificado para volcar "
    "participantes planificados: quedan solo en la planificación (se cargan en Investigación / Extensión "
    "o en el flujo de apertura)."
)

# Formalización en curso (no atómica por D6): estado explícito y recuperable.
FORMALIZACION_INICIADA = "iniciada_sin_proyecto_oficial"
FORMALIZACION_PENDIENTE_VINCULACION = "pendiente_de_vinculacion"
MSG_FORMALIZACION_INICIADA = (
    "Formalización iniciada: todavía no hay un proyecto oficial creado con estos datos. "
    "Reintentá o cancelá el intento."
)
MSG_FORMALIZACION_PENDIENTE_VINCULACION = (
    "Formalización pendiente de vinculación: el proyecto oficial ya fue creado, pero el estimado todavía no "
    "quedó vinculado. Reintentá (no se creará otro proyecto oficial)."
)


def _texto(valor: Any) -> str:
    return " ".join(str(valor or "").split())


def _horas(valor: Any) -> float:
    try:
        return round(float(valor or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def estado_participante(quitada: Any, en_planta: Any) -> str:
    if quitada:
        return ESTADO_QUITADA
    return ESTADO_ACTIVA if en_planta else ESTADO_FUERA_DE_PLANTA


def computa(participante: dict, proyecto_descartado: Any, resolucion: Any = RESOLUCION_PENDIENTE) -> bool:
    """Computa en la Carga: proyecto no descartado, NO "no aprobado" y
    participante activo (no quitado y en la planta)."""
    return (
        not proyecto_descartado
        and (resolucion or RESOLUCION_PENDIENTE) != RESOLUCION_NO_APROBADO
        and estado_participante(participante.get("quitada"), participante.get("en_planta")) == ESTADO_ACTIVA
    )


def estado_resolucion(pr: dict, oficial: Optional[dict], actos: list[dict], periodo_real: Optional[dict],
                      formalizacion: Optional[dict] = None) -> dict:
    """Estado consolidado de la resolución (lectura que reutilizan la validación integral y la futura Aprobación): datos
    oficiales leídos de su fuente, integridad del vínculo y situación de los
    participantes planificados. No escribe nada."""
    resolucion = pr.get("resolucion") or RESOLUCION_PENDIENTE
    tipo = pr.get("tipo")
    vinculo = pr.get("vinculo_proyecto_id")
    fk = pr.get("proyecto_investigacion_id") if tipo == "investigacion" else pr.get("proyecto_extension_id")
    inconsistencias = []
    integro = None
    if resolucion == RESOLUCION_APROBADO:
        integro = fk is not None and oficial is not None
        if not integro:
            inconsistencias.append(
                f"Vínculo roto: el proyecto oficial #{vinculo} ya no existe en el catálogo oficial."
            )
    if resolucion == RESOLUCION_APROBADO and pr.get("descartado"):
        inconsistencias.append("Proyecto aprobado marcado como descartado.")
    participantes = None
    if resolucion == RESOLUCION_APROBADO:
        participantes = PARTICIPANTES_PERIODO_EXISTE if periodo_real else PARTICIPANTES_SIN_PERIODO
    return {
        "estado": resolucion,
        "modo": pr.get("resolucion_modo"),
        "resuelto_en": pr.get("resuelto_en").isoformat() if hasattr(pr.get("resuelto_en"), "isoformat")
        else pr.get("resuelto_en"),
        "vinculo_proyecto_id": vinculo,
        "vinculo_integro": integro,
        "proyecto_oficial": oficial,
        "actos": actos,
        "participantes_estado": participantes,
        "participantes_mensaje": (
            None if participantes is None
            else MSG_PARTICIPANTES_PERIODO_EXISTE if participantes == PARTICIPANTES_PERIODO_EXISTE
            else MSG_PARTICIPANTES_SIN_PERIODO
        ),
        "periodo_real": periodo_real,
        "inconsistencias": inconsistencias,
        "formalizacion_pendiente": _formalizacion_pendiente(formalizacion),
    }


def _formalizacion_pendiente(f: Optional[dict]) -> Optional[dict]:
    """Intento registrado (datos confirmados) + proyecto oficial reconocido
    por la regla de duplicado del writer oficial, si ya existe."""
    if not f:
        return None
    oficial = f.get("proyecto_oficial")
    estado = FORMALIZACION_PENDIENTE_VINCULACION if oficial else FORMALIZACION_INICIADA
    return {
        "estado": estado,
        "mensaje": MSG_FORMALIZACION_PENDIENTE_VINCULACION if oficial else MSG_FORMALIZACION_INICIADA,
        "iniciada_en": f.get("iniciada_en"),
        "datos": {k: f.get(k) for k in ("nombre", "codigo", "instituto", "anio_llamado", "fecha_inicio",
                                        "fecha_fin", "estado", "observaciones", "documento_id")},
        "proyecto_oficial": oficial,
    }


def armar(
    tipo: str,
    proyectos: list[dict],
    participantes: list[dict],
    resoluciones: Optional[dict[int, dict]] = None,
    horas_oficiales: Optional[dict[tuple[int, str], float]] = None,
) -> tuple[list[dict], dict[int, list[dict]], dict]:
    """Proyectos estimados del tipo con sus participantes.

    ``participantes``: filas del repositorio (con ``en_planta`` y
    ``movimiento`` de la planta). Devuelve (proyectos, por_docente, resumen);
    ``por_docente``: planta_id -> participaciones que computan."""
    por_proyecto: dict[int, list[dict]] = {}
    for p in participantes:
        if p.get("tipo") == tipo:
            por_proyecto.setdefault(int(p["proyecto_estimado_id"]), []).append(p)

    salida, por_docente = [], {}
    for pr in proyectos:
        if pr.get("tipo") != tipo:
            continue
        descartado = bool(pr.get("descartado"))
        resolucion = pr.get("resolucion") or RESOLUCION_PENDIENTE
        res = (resoluciones or {}).get(int(pr["id"])) or estado_resolucion(pr, None, [], None)
        oficial_id = (res.get("proyecto_oficial") or {}).get("id")
        filas = []
        for p in por_proyecto.get(int(pr["id"]), []):
            estado = estado_participante(p.get("quitada"), p.get("en_planta"))
            cuenta = computa(p, descartado, resolucion)
            clave = "".join(ch for ch in str(p.get("cuil") or "") if ch.isdigit())
            oficiales = (horas_oficiales or {}).get((int(oficial_id), clave)) if oficial_id else None
            fila = {
                "participante_id": int(p["id"]),
                "planta_id": int(p["planta_id"]),
                "nombre": _texto(p.get("nombre_snapshot")) or _texto(p.get("cuil")),
                "cuil": _texto(p.get("cuil")),
                "movimiento": p.get("movimiento"),
                "tipo_alta": p.get("tipo_alta"),
                "departamento_origen": _texto(p.get("departamento_origen_nombre")),
                "horas_estimadas": _horas(p.get("horas_estimadas")),
                "horas_oficiales": oficiales,
                "estado": estado,
                "computa": cuenta,
            }
            filas.append(fila)
            if cuenta:
                por_docente.setdefault(fila["planta_id"], []).append({
                    "tipo": tipo,
                    "proyecto_estimado_id": int(pr["id"]),
                    "participante_id": fila["participante_id"],
                    "nombre": _texto(pr.get("nombre")),
                    "horas": fila["horas_estimadas"],
                    "horas_oficiales": oficiales,
                    "resolucion": resolucion,
                })
        avisos = []
        if not filas:
            avisos.append(AVISO_SIN_DOCENTES)
        if resolucion == RESOLUCION_NO_APROBADO:
            avisos.append("Proyecto no aprobado: se conserva la planificación, pero sus horas no se computan.")
        elif filas and not descartado and not any(f["computa"] for f in filas):
            avisos.append("Ningún participante del proyecto computa horas (quitados o fuera de la planta).")
        fuera = sum(1 for f in filas if f["estado"] == ESTADO_FUERA_DE_PLANTA)
        if fuera:
            avisos.append(
                f"{fuera} participante(s) no integran la planta proyectada (Baja o Alta descartada): "
                "sus horas no se computan."
            )
        salida.append({
            "id": int(pr["id"]),
            "tipo": tipo,
            "nombre": _texto(pr.get("nombre")),
            "observaciones": str(pr.get("observaciones") or ""),
            "descartado": descartado,
            "resolucion": res,
            "participantes": filas,
            "horas_computables": round(sum(f["horas_estimadas"] for f in filas if f["computa"]), 2),
            "advertencias": avisos,
        })
    activos = [x for x in salida if not x["descartado"]]
    resumen = {
        "proyectos": len(activos),
        "descartados": len(salida) - len(activos),
        "resoluciones": {r: sum(1 for x in salida if x["resolucion"]["estado"] == r) for r in RESOLUCIONES},
        "vinculos_rotos": sum(1 for x in salida if x["resolucion"]["vinculo_integro"] is False),
        "formalizaciones_en_curso": sum(1 for x in salida if x["resolucion"].get("formalizacion_pendiente")),
        "participaciones_activas": sum(1 for x in activos for f in x["participantes"] if f["computa"]),
        "horas_computables": round(sum(x["horas_computables"] for x in activos), 2),
    }
    return salida, por_docente, resumen


def normalizar_horas(valor: Any) -> Optional[float]:
    """Horas estimadas válidas: número finito > 0, redondeado a 2 decimales
    (como el sistema oficial) y todavía > 0; si no, None. Sin tope."""
    if isinstance(valor, bool):
        return None
    try:
        h = float(str(valor).strip().replace(",", ".")) if isinstance(valor, str) else float(valor)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(h):
        return None
    h = round(h, DECIMALES_HORAS)
    return h if h > 0 else None
