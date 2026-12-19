"""Preperíodo: Investigación y Extensión VIGENTES (Bloque 6), solo lectura.

Proyecta, sin escribir nada, lo que haría la renovación certificada al crear
el período objetivo (``copiar_investigacion_vigente_periodo`` /
``copiar_extension_vigente_periodo``, paso S7/S8 de la creación atómica de
período): cada participación ACTIVA del departamento en el período de origen
(el último período, ``periodo_anterior``) se renueva con sus mismas horas y
rol solo si ``proyecto_vigente_en_periodo`` (``investigacion.rules``) es
verdadero para el período destino; una misma (cuil, proyecto, rol) se renueva
una sola vez.

Acá el período destino es el objetivo del Preperíodo (fechas de
``fechas_periodo``). Los participantes se relacionan con la planta
proyectada por CUIL normalizado (``cuil_clave``), nunca por nombre: solo
computan los que integran la planta proyectada.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from investigacion import rules as IR

TIPOS = ("investigacion", "extension")

SITUACION_EN_PLANTA = "en_planta"
SITUACION_FUERA_DE_PLANTA = "fuera_de_planta"  # Baja o Alta descartada
SITUACION_NO_EN_PLANTA = "no_en_planta"        # no figura en la planta proyectada


def _texto(valor: Any) -> str:
    return " ".join(str(valor or "").split()) if valor is not None else ""


def _horas(valor: Any) -> float:
    try:
        return round(float(valor or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _fecha_iso(valor: Any) -> str:
    f = IR.fecha_proyecto(valor)
    return f.isoformat() if f else ""


def periodo_destino(anio: int, inicio: date, fin: date) -> dict:
    """Período objetivo con la forma que lee ``proyecto_vigente_en_periodo``."""
    return {"anio": int(anio), "fecha_inicio": inicio.isoformat(), "fecha_fin": fin.isoformat()}


def _proyecto_de_participacion(row: dict) -> dict:
    """Mismo diccionario que arma la renovación certificada."""
    return {
        "estado": row.get("estado_proyecto") or "Activo",
        "fecha_inicio": row.get("fecha_inicio"),
        "fecha_fin": row.get("fecha_fin"),
        "periodo_ejecucion": row.get("periodo_proyecto") or "",
        "anio_llamado": row.get("anio_llamado"),
    }


def renovar_participaciones(participaciones: list[dict], destino: dict) -> tuple[list[dict], int]:
    """Participaciones que la renovación certificada copiaría al destino.

    Devuelve (renovadas, duplicadas_técnicas): la clave de no repetición es
    la del certificado (cuil, proyecto, UPPER(TRIM(rol)))."""
    vistas, renovadas, duplicadas = set(), [], 0
    for row in participaciones:
        if not IR.proyecto_vigente_en_periodo(_proyecto_de_participacion(row), destino):
            continue
        clave = (row.get("cuil"), row.get("proyecto_id"), _texto(row.get("rol")).upper())
        if clave in vistas:
            duplicadas += 1
            continue
        vistas.add(clave)
        renovadas.append(row)
    return renovadas, duplicadas


def _situacion(fila_planta: Optional[dict]) -> str:
    if fila_planta is None:
        return SITUACION_NO_EN_PLANTA
    return SITUACION_EN_PLANTA if fila_planta.get("en_planta") else SITUACION_FUERA_DE_PLANTA


def proyectar(
    tipo: str,
    proyectos: list[dict],
    participaciones: list[dict],
    destino: dict,
    planta_por_clave: dict[str, dict],
    actos: Optional[dict[int, str]] = None,
    referencia: Optional[date] = None,
) -> tuple[list[dict], dict[int, list[dict]], dict]:
    """Proyectos oficiales vigentes del tipo con sus participantes.

    Devuelve (proyectos, por_docente, resumen). ``por_docente``: planta_id
    -> participaciones que computan (solo docentes EN la planta proyectada).
    Un proyecto del departamento sin participantes renovados aparece igual si
    es vigente; uno con participaciones no vigentes, no."""
    actos = actos or {}
    renovadas, duplicadas = renovar_participaciones(participaciones, destino)
    oficiales = {int(p["id"]): p for p in proyectos}

    grupos: dict[Any, dict] = {}
    for row in renovadas:
        pid = row.get("proyecto_id")
        clave = int(pid) if pid is not None else ("sin_proyecto", _texto(row.get("codigo_proyecto")),
                                                  _texto(row.get("nombre_proyecto")))
        grupos.setdefault(clave, {"base": row, "filas": []})["filas"].append(row)
    for pid, p in oficiales.items():
        if pid in grupos:
            continue
        if IR.proyecto_vigente_en_periodo(
            {"estado": p.get("estado"), "fecha_inicio": p.get("fecha_inicio"), "fecha_fin": p.get("fecha_fin"),
             "periodo_ejecucion": p.get("periodo_ejecucion"), "anio_llamado": p.get("anio_llamado")},
            destino,
        ):
            grupos[pid] = {"base": None, "filas": []}

    salida, por_docente = [], {}
    for clave, g in grupos.items():
        oficial = oficiales.get(clave) if isinstance(clave, int) else None
        base = g["base"] or {}
        participantes = []
        for row in g["filas"]:
            fila = planta_por_clave.get(_texto(row.get("cuil_clave")))
            situacion = _situacion(fila)
            computa = situacion == SITUACION_EN_PLANTA
            p = {
                "participacion_id": int(row["id"]),
                "cuil": _texto(row.get("cuil")),
                "nombre": _texto(row.get("docente")) or _texto(row.get("cuil")),
                "rol": _texto(row.get("rol")),
                "horas": _horas(row.get("horas_asignadas")),
                "planta_id": int(fila["id"]) if fila else None,
                "movimiento": fila.get("movimiento") if fila else None,
                "situacion": situacion,
                "computa": computa,
            }
            participantes.append(p)
            if computa:
                por_docente.setdefault(p["planta_id"], []).append({
                    "tipo": tipo,
                    "proyecto_id": clave if isinstance(clave, int) else None,
                    "participacion_id": p["participacion_id"],
                    "codigo": _texto((oficial or base).get("codigo_proyecto")),
                    "nombre": _texto((oficial or base).get("nombre_proyecto")),
                    "rol": p["rol"],
                    "horas": p["horas"],
                })

        fuente = oficial or {
            "estado": base.get("estado_proyecto"), "fecha_inicio": base.get("fecha_inicio"),
            "fecha_fin": base.get("fecha_fin"), "periodo_ejecucion": base.get("periodo_proyecto"),
            "anio_llamado": base.get("anio_llamado"), "codigo_proyecto": base.get("codigo_proyecto"),
            "nombre_proyecto": base.get("nombre_proyecto"),
        }
        inicio, fin = _fecha_iso(fuente.get("fecha_inicio")), _fecha_iso(fuente.get("fecha_fin"))
        fuera = [x for x in participantes if not x["computa"]]
        avisos = []
        if fuera:
            avisos.append(
                f"El proyecto tiene {len(fuera)} participante(s) que no integran la planta proyectada: "
                "sus horas no se computan."
            )
        if not (inicio and fin):
            avisos.append(
                "El proyecto no tiene fechas de inicio y fin completas: la vigencia se derivó del período "
                "de ejecución / año de llamado (regla institucional)."
            )
        if not _texto(fuente.get("codigo_proyecto")):
            avisos.append("El proyecto no tiene código cargado.")
        if oficial is None:
            avisos.append("Participación sin proyecto oficial vinculado (dato heredado).")
        salida.append({
            "id": clave if isinstance(clave, int) else None,
            "tipo": tipo,
            "codigo": _texto(fuente.get("codigo_proyecto")),
            "nombre": _texto(fuente.get("nombre_proyecto")),
            "instituto": _texto((oficial or {}).get("instituto_proyecto")),
            "departamento_creador": _texto((oficial or {}).get("departamento_creador")),
            "estado": _texto(fuente.get("estado")) or "Activo",
            "situacion": IR.situacion_proyecto(
                {"estado": fuente.get("estado"), "fecha_inicio": fuente.get("fecha_inicio"),
                 "fecha_fin": fuente.get("fecha_fin")},
                referencia, hoy=referencia,
            ),
            "fecha_inicio": inicio,
            "fecha_fin": fin,
            "vigencia": IR.texto_periodo_proyecto(fuente.get("fecha_inicio"), fuente.get("fecha_fin"))
            or _texto(fuente.get("periodo_ejecucion")),
            "anio_llamado": _texto(fuente.get("anio_llamado")),
            "resoluciones": actos.get(clave, "") if isinstance(clave, int) else "",
            "participantes": participantes,
            "horas_total": round(sum(x["horas"] for x in participantes), 2),
            "horas_computables": round(sum(x["horas"] for x in participantes if x["computa"]), 2),
            "advertencias": avisos,
        })
    salida.sort(key=lambda x: (x["nombre"].casefold(), x["id"] or 0))
    resumen = {
        "proyectos": len(salida),
        "participaciones": sum(len(x["participantes"]) for x in salida),
        "fuera_de_planta": sum(1 for x in salida for y in x["participantes"] if not y["computa"]),
        "horas_computables": round(sum(x["horas_computables"] for x in salida), 2),
        "duplicadas_descartadas": duplicadas,
    }
    return salida, por_docente, resumen
