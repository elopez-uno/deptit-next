"""Validación integral del Preperíodo (Bloque 10): lectura DERIVADA y de solo lectura.

No define reglas nuevas de planificación: consolida lo que ya calculan Planta, Docencia, Carga (local e
institucional) y Proyectos (vigentes y estimados), más una verificación estructural de integridad. Nada se
persiste. ``feat-preperiodo-aprobacion`` decidirá cuáles advertencias bloquean APROBAR; acá solo son
BLOQUEOS las inconsistencias que hacen inválida la propuesta (datos que no deberían poder existir).

Estados:
- ``integro``            sin bloqueos ni advertencias;
- ``con_advertencias``   sin bloqueos, con advertencias de planificación (el borrador sigue normalmente);
- ``con_bloqueos``       al menos una inconsistencia estructural.
"""

from __future__ import annotations

from typing import Any, Iterable

ESTADO_INTEGRO = "integro"
ESTADO_CON_ADVERTENCIAS = "con_advertencias"
ESTADO_CON_BLOQUEOS = "con_bloqueos"

MODULOS = ("planta", "docencia", "carga", "institucional", "proyectos")

# Avisos ya calculados por el motor de carga (``preperiodo.carga``): se reutilizan sus códigos.
_AVISO_CARGA = {
    "SUPERPOSICION": ("SUPERPOSICION_LOCAL", "Docentes con franjas superpuestas entre sus comisiones proyectadas"),
    "CARGA_SEMANAL": ("CARGA_SEMANAL_SIN_HORARIO",
                      "Docentes con horas tomadas de la carga semanal académica por falta de horario"),
}
# Indicadores de la consolidación institucional (``preperiodo.institucional``).
_INDICADOR = {
    "CONFLICTO_HORARIO_INTERDEPARTAMENTAL": ("SUPERPOSICION_INTERDEPARTAMENTAL",
                                             "Docentes con superposición horaria con otros departamentos"),
    "PROYECCION_INSTITUCIONAL_INCOMPLETA": ("PROYECCION_INSTITUCIONAL_INCOMPLETA",
                                            "Docentes con proyección institucional incompleta"),
    "REFERENCIA_OFICIAL_NO_INCLUIDA": ("REFERENCIA_OFICIAL_NO_PROYECTADA",
                                       "Docentes con Investigación/Extensión vigente en departamentos sin "
                                       "Preperíodo (referencia oficial no incluida en la carga proyectada)"),
}

# Integridad estructural (``PreperiodoRepository.integridad``): código -> mensaje.
_INTEGRIDAD = {
    "identidad_invalida": ("IDENTIDAD_INVALIDA", "planta",
                           "Filas de planta con identidad institucional sin CUIL válido (11 dígitos): se corrige en "
                           "la ficha de Docentes (la corrección de CUIL se propaga al Preperíodo)"),
    "ficha_inexistente": ("FICHA_INSTITUCIONAL_INEXISTENTE", "planta",
                          "Filas de planta cuyo CUIL ya no corresponde a ninguna ficha docente de la institución"),
    "preliminar_inconsistente": ("PRELIMINAR_INCONSISTENTE", "planta",
                                 "Filas de planta preliminares sin su identidad preliminar o con otro CUIL"),
    "asignacion_cruzada": ("RELACION_IMPOSIBLE", "docencia",
                           "Asignaciones cuyo docente o comisión pertenece a otro Preperíodo"),
    "participante_cruzado": ("RELACION_IMPOSIBLE", "proyectos",
                             "Participantes cuyo docente o proyecto pertenece a otro Preperíodo"),
    "constraint_no_validada": ("CONSTRAINT_NO_VALIDADA", "planta",
                               "Restricciones de las tablas del Preperíodo sin validar sobre los datos existentes"),
}


def _item(codigo: str, modulo: str, mensaje: str, detalle: Iterable[Any] = ()) -> dict:
    detalle = list(detalle)
    return {"codigo": codigo, "modulo": modulo, "mensaje": mensaje, "cantidad": len(detalle) or 1,
            "detalle": detalle}


def _docente(f: dict) -> dict:
    return {"planta_id": f.get("planta_id"), "nombre": f.get("nombre") or ""}


def _proyecto(p: dict) -> dict:
    return {"proyecto_estimado_id": p.get("id"), "tipo": p.get("tipo"), "nombre": p.get("nombre") or ""}


def consolidar(
    planta: list[dict],
    comisiones: list[dict],
    filas_carga: list[dict],
    institucional: dict[int, dict],
    vigentes: dict[str, dict],
    estimados: dict[str, dict],
    integridad: dict[str, list[dict]],
) -> dict:
    """Bloqueos, advertencias e información a partir de las lecturas existentes (sin reglas propias)."""
    bloqueos: list[dict] = []
    advertencias: list[dict] = []

    # --- bloqueos estructurales
    for clave, (codigo, modulo, mensaje) in _INTEGRIDAD.items():
        filas = integridad.get(clave) or []
        if filas:
            bloqueos.append(_item(codigo, modulo, mensaje, filas))
    proyectos = [p for tipo in ("investigacion", "extension") for p in (estimados.get(tipo) or {}).get("proyectos", [])]
    rotos = [p for p in proyectos if p["resolucion"].get("vinculo_integro") is False]
    if rotos:
        bloqueos.append(_item("VINCULO_OFICIAL_ROTO", "proyectos",
                              "Proyectos aprobados cuyo proyecto oficial vinculado ya no existe",
                              [dict(_proyecto(p), vinculo_proyecto_id=p["resolucion"].get("vinculo_proyecto_id"))
                               for p in rotos]))
    en_curso = [p for p in proyectos if p["resolucion"].get("formalizacion_pendiente")]
    if en_curso:
        bloqueos.append(_item("FORMALIZACION_PENDIENTE", "proyectos",
                              "Formalizaciones iniciadas que todavía requieren reconciliación "
                              "(reintentar o cancelar)",
                              [dict(_proyecto(p), estado=p["resolucion"]["formalizacion_pendiente"]["estado"])
                               for p in en_curso]))
    otras = [(p, i) for p in proyectos for i in p["resolucion"].get("inconsistencias") or []
             if not i.startswith("Vínculo roto")]
    if otras:
        bloqueos.append(_item("RESOLUCION_INCONSISTENTE", "proyectos",
                              "Resoluciones de proyectos en un estado imposible",
                              [dict(_proyecto(p), inconsistencia=i) for p, i in otras]))

    # --- advertencias de planificación (consolidadas de cada módulo)
    sin_cobertura = [c for c in comisiones if not (c.get("cobertura") or {}).get("cubierta")]
    if sin_cobertura:
        advertencias.append(_item("COMISION_SIN_COBERTURA", "docencia", "Comisiones sin docente activo asignado",
                                  [{"preperiodo_comision_id": c.get("id"),
                                    "nombre": c.get("nombre_comision") or c.get("nombre") or ""}
                                   for c in sin_cobertura]))
    for estado, codigo, mensaje in (("sin_carga", "DOCENTE_SIN_CARGA", "Docentes de la planta sin carga computable"),
                                    ("sobrecarga", "SOBRECARGA_LOCAL",
                                     "Docentes con carga computable por encima de su capacidad local")):
        filas = [f for f in filas_carga if f.get("estado") == estado]
        if filas:
            advertencias.append(_item(codigo, "carga", mensaje, [_docente(f) for f in filas]))
    for aviso, (codigo, mensaje) in _AVISO_CARGA.items():
        filas = [f for f in filas_carga if any(a.get("codigo") == aviso for a in f.get("advertencias") or [])]
        if filas:
            advertencias.append(_item(codigo, "carga", mensaje, [_docente(f) for f in filas]))
    nombres = {f.get("planta_id"): f.get("nombre") or "" for f in filas_carga}
    sobre_inst = [fid for fid, x in institucional.items() if x.get("estado") == "sobrecarga"]
    if sobre_inst:
        advertencias.append(_item("SOBRECARGA_INSTITUCIONAL", "institucional",
                                  "Docentes con carga institucional proyectada por encima de la capacidad "
                                  "institucional", [{"planta_id": fid, "nombre": nombres.get(fid, "")}
                                                    for fid in sobre_inst]))
    for indicador, (codigo, mensaje) in _INDICADOR.items():
        fids = [fid for fid, x in institucional.items() if indicador in (x.get("indicadores") or [])]
        if fids:
            advertencias.append(_item(codigo, "institucional", mensaje,
                                      [{"planta_id": fid, "nombre": nombres.get(fid, "")} for fid in fids]))
    sin_pp = sorted({(a.get("departamento_id"), a.get("departamento") or "")
                     for x in institucional.values() for a in x.get("otros_departamentos") or []
                     if a.get("fuente") != "preperiodo"}, key=lambda t: (str(t[1]), t[0] or 0))
    if sin_pp:
        advertencias.append(_item("DEPARTAMENTO_SIN_PREPERIODO", "institucional",
                                  "Departamentos con docentes compartidos que no tienen un Preperíodo relevante "
                                  "(se usa la referencia oficial o no hay proyección)",
                                  [{"departamento_id": d, "departamento": n} for d, n in sin_pp]))
    sin_part = [p for p in proyectos if not p.get("descartado") and not p.get("participantes")]
    if sin_part:
        advertencias.append(_item("PROYECTO_ESTIMADO_SIN_PARTICIPANTES", "proyectos",
                                  "Proyectos estimados sin docentes asignados", [_proyecto(p) for p in sin_part]))
    fuera = [{"tipo": tipo, "proyecto": v.get("nombre") or "", "nombre": x.get("nombre") or "",
              "cuil": x.get("cuil") or ""}
             for tipo in ("investigacion", "extension") for v in (vigentes.get(tipo) or {}).get("proyectos", [])
             for x in v.get("participantes") or [] if not x.get("computa")]
    if fuera:
        advertencias.append(_item("PARTICIPANTE_VIGENTE_FUERA_DE_PLANTA", "proyectos",
                                  "Participantes de proyectos oficiales vigentes que no están en la planta "
                                  "proyectada", fuera))
    pendientes = [p for p in proyectos if not p.get("descartado")
                  and p["resolucion"].get("estado") == "pendiente"]
    if pendientes:
        advertencias.append(_item("RESOLUCION_PENDIENTE", "proyectos",
                                  "Proyectos estimados con resolución pendiente", [_proyecto(p) for p in pendientes]))
    preliminares = [f for f in planta if f.get("en_planta") and f.get("tipo_alta") == "nuevo"]
    if preliminares:
        advertencias.append(_item("PRELIMINAR_NO_VINCULADO", "planta",
                                  "Docentes preliminares todavía no vinculados con una ficha institucional",
                                  [{"planta_id": f.get("id"), "nombre": f.get("nombre_snapshot") or ""}
                                   for f in preliminares]))

    # --- información
    en_planta = [f for f in planta if f.get("en_planta")]
    informacion = {
        "planta": {"en_planta": len(en_planta),
                   "renovaciones": sum(1 for f in en_planta if f.get("origen") == "base"),
                   "altas": sum(1 for f in en_planta if f.get("origen") == "alta"),
                   "bajas": sum(1 for f in planta if f.get("origen") == "base" and not f.get("en_planta")),
                   "preliminares": len(preliminares)},
        "docencia": {"comisiones": len(comisiones), "sin_cobertura": len(sin_cobertura)},
        "carga": {"docentes": len(filas_carga)},
        "institucional": {"docentes_con_otros_departamentos": sum(
            1 for x in institucional.values() if x.get("otros_departamentos"))},
        "proyectos": {
            "estimados": len([p for p in proyectos if not p.get("descartado")]),
            "descartados": len([p for p in proyectos if p.get("descartado")]),
            "resoluciones": {r: sum(1 for p in proyectos if p["resolucion"].get("estado") == r)
                             for r in ("pendiente", "aprobado", "no_aprobado")},
            "vigentes": sum(len((vigentes.get(t) or {}).get("proyectos", [])) for t in ("investigacion", "extension")),
        },
    }

    resumen = {m: {"bloqueos": sum(1 for b in bloqueos if b["modulo"] == m),
                   "advertencias": sum(1 for a in advertencias if a["modulo"] == m)} for m in MODULOS}
    estado = (ESTADO_CON_BLOQUEOS if bloqueos else ESTADO_CON_ADVERTENCIAS if advertencias else ESTADO_INTEGRO)
    return {
        "estado": estado,
        "tecnicamente_integro": not bloqueos,
        "bloqueos": bloqueos,
        "advertencias": advertencias,
        "informacion": informacion,
        "resumen": resumen,
    }
