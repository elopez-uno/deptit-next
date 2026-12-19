"""Preperíodo: carga docente proyectada y capacidad (Bloque 5).

Motor DERIVADO y de solo lectura: nada de esto se persiste. Cada lectura
recalcula a partir de la planta proyectada (Bloques 1-3) y de la docencia
proyectada (Bloque 4), de modo que cualquier Alta, Baja, restitución, cambio
proyectado, asignación, horario o cambio en la cantidad de docentes activos
de una comisión se refleja en la lectura siguiente.

Reglas institucionales reutilizadas:

- Capacidad (``capacidad_proyectos_docente_v184`` / ``horas_contratadas_
  docencia_institucional_v184``): saneamiento ``_sanear_designaciones_
  institucionales_v265`` (cargo válido del catálogo y sin designaciones
  duplicadas), exclusión de la función no docente (``es_funcion_no_docente``,
  como ``designaciones_docente_contexto_v182``) y suma de ``horas``. Se aplica
  a las designaciones PROYECTADAS del docente.
- No lectivas (``_horas_no_lectivas_v151``, período en curso): porcentaje del
  departamento (``config_productividad_departamento``, leído con
  ``_porcentaje_horas_no_lectivas_v148``) sobre las horas del docente en
  CADA comisión; con 2 o más docentes activos en la comisión se aplica la
  mitad del porcentaje. Redondeo a 2 decimales por comisión.

- Frente a comisión: horas ÚNICAS del docente entre todas sus comisiones
  activas (``calcular_horas_unicas_desde_horarios_df``, como el análisis
  certificado); las horas tomadas de la carga semanal (sin horario) se suman
  aparte. La superposición se sigue advirtiendo.

Investigación y Extensión: parte VIGENTE desde los proyectos oficiales
(Bloque 6) + parte ESTIMADA desde los proyectos estimados del Preperíodo
(Bloque 7). Las actividades especiales y la mirada institucional (otros
departamentos, Bloque 8) quedan pendientes, sin horas simuladas.
"""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd

from comisiones import rules as ComisionesRules
from comisiones.proyectos import _sanear_designaciones_institucionales_v265
from designaciones.rules import es_funcion_no_docente

# Estados derivados (nunca elegidos por el usuario).
ESTADO_SIN_CARGA = "sin_carga"
ESTADO_CON_DISPONIBILIDAD = "con_disponibilidad"
ESTADO_CAPACIDAD_COMPLETA = "capacidad_completa"
ESTADO_SOBRECARGA = "sobrecarga"

ETIQUETAS_ESTADO = {
    ESTADO_SIN_CARGA: "Sin carga",
    ESTADO_CON_DISPONIBILIDAD: "Con disponibilidad",
    ESTADO_CAPACIDAD_COMPLETA: "Capacidad completa",
    ESTADO_SOBRECARGA: "Sobrecarga proyectada",
}

# Motivo por el que una designación aporta (o no) capacidad.
APORTA = "docente"
NO_APORTA_FUNCION_NO_DOCENTE = "funcion_no_docente"
NO_APORTA_DUPLICADA = "duplicada"
NO_APORTA_CARGO_NO_VALIDO = "cargo_no_valido"
NO_APORTA_SIN_HORAS = "sin_horas"

COMPONENTE_PENDIENTE = "pendiente"
# Investigación / Extensión con la parte vigente (oficial) incorporada; la
# estimada sigue pendiente (Bloque 7).
COMPONENTE_VIGENTE = "vigente"
# Bloque 7: vigente (oficial) + estimada (proyectos estimados del Preperíodo).
COMPONENTE_INCORPORADO = "incorporado"

FUENTE_CARGA_SEMANAL = "carga_semanal"


def _r2(valor: Any) -> float:
    try:
        return round(float(valor or 0), 2)
    except (TypeError, ValueError):
        return 0.0


# ------------------------------------------------------------------ no lectivas
def horas_no_lectivas_comision_v151(horas: Any, porcentaje_base: Any, docentes_activos: Any) -> dict:
    """Cuerpo por comisión de ``_horas_no_lectivas_v151``
    (``comisiones/proyectos.py``), sin cambiar su semántica:

        cantidad_docentes = int(conteo or 1)
        pct_aplicado = pct_base si cantidad_docentes <= 1, si no pct_base / 2
        no_lectivas = round(horas * pct_aplicado / 100, 2)

    La función certificada obtiene las horas y el conteo de la base real
    (asignaciones Activas); acá se le pasan los valores PROYECTADOS. Un test
    diferencial la compara contra la certificada."""
    try:
        cantidad = int(docentes_activos or 1) or 1
    except (TypeError, ValueError):
        cantidad = 1
    pct_base = float(porcentaje_base or 0)
    pct_aplicado = pct_base if cantidad <= 1 else pct_base / 2.0
    return {
        "porcentaje_aplicado": pct_aplicado,
        "horas_no_lectivas": round(float(horas or 0) * pct_aplicado / 100.0, 2),
    }


# ------------------------------------------------------------------ capacidad
def _fila_v265(d: dict) -> dict:
    return {
        "id": d["id"],
        "departamento_id": d.get("departamento_id"),
        "departamento": d.get("departamento") or "",
        "cargo": d.get("cargo") or "",
        "dedicacion": d.get("dedicacion") or "",
        "tipo_designacion": d.get("tipo_designacion") or "",
        "estado": "Activa",
        "horas": d.get("horas"),
        "fecha_desde": d.get("fecha_desde") or "",
        "fecha_hasta": d.get("fecha_fin_real") or "",
        "funcion_no_docente": 1 if d.get("funcion_no_docente") else 0,
    }


def capacidad_proyectada(designaciones: list[dict]) -> dict:
    """Capacidad docente proyectada con la regla institucional v184 sobre las
    designaciones proyectadas: v265 (cargo válido + sin duplicadas) ->
    exclusión de función no docente -> suma de horas.

    Cada designación se informa con ``aporta`` y su ``motivo``; una
    designación sin horas derivables queda fuera y se advierte."""
    if not designaciones:
        return {"horas": 0.0, "designaciones": []}

    # Identidad POSICIONAL para el saneamiento: las designaciones pueden venir
    # de tablas distintas (planta proyectada, designaciones oficiales de otro
    # departamento) cuyos ids coinciden; el id real se conserva en la salida.
    filas = [dict(_fila_v265(d), id=pos) for pos, d in enumerate(designaciones)]
    saneadas = _sanear_designaciones_institucionales_v265(pd.DataFrame(filas))
    conservadas = set(saneadas["id"].tolist()) if not saneadas.empty else set()

    desglose, total = [], 0.0
    for pos, (d, f) in enumerate(zip(designaciones, filas)):
        horas = _r2(d.get("horas"))
        if pos not in conservadas:
            unica = _sanear_designaciones_institucionales_v265(pd.DataFrame([f]))
            motivo = NO_APORTA_CARGO_NO_VALIDO if unica.empty else NO_APORTA_DUPLICADA
        elif es_funcion_no_docente(f["funcion_no_docente"]):
            motivo = NO_APORTA_FUNCION_NO_DOCENTE
        elif horas <= 0:
            motivo = NO_APORTA_SIN_HORAS
        else:
            motivo = APORTA
        aporta = motivo == APORTA
        if aporta:
            total += horas
        desglose.append({
            "id": d["id"],
            "origen": d.get("origen"),
            "fuente": d.get("fuente"),
            "departamento_id": d.get("departamento_id"),
            "departamento": d.get("departamento") or "",
            "cargo": d.get("cargo") or "",
            "dedicacion": d.get("dedicacion") or "",
            "tipo_designacion": d.get("tipo_designacion") or "",
            "horas": horas,
            "cambio_proyectado": bool(d.get("cambio_proyectado")),
            "funcion_no_docente": bool(d.get("funcion_no_docente")),
            "aporta": aporta,
            "motivo": motivo,
        })
    return {"horas": round(total, 2), "designaciones": desglose}


# ------------------------------------------------------------------ indicadores
def balance(capacidad: Any, carga: Any) -> dict:
    """Saldo, disponible, exceso, utilización y estado derivados.

    - carga = 0 -> Sin carga (aunque la capacidad sea 0).
    - capacidad = 0 y carga > 0 -> Sobrecarga proyectada.
    - carga < capacidad -> Con disponibilidad; = -> Capacidad completa;
      > -> Sobrecarga proyectada.
    Comparación sobre valores redondeados a 2 decimales. Con capacidad 0 la
    utilización no se calcula (``None``)."""
    cap, car = _r2(capacidad), _r2(carga)
    saldo = round(cap - car, 2)
    if car <= 0:
        estado = ESTADO_SIN_CARGA
    elif saldo > 0:
        estado = ESTADO_CON_DISPONIBILIDAD
    elif saldo == 0:
        estado = ESTADO_CAPACIDAD_COMPLETA
    else:
        estado = ESTADO_SOBRECARGA
    return {
        "saldo": saldo,
        "disponible": saldo if saldo >= 0 else 0.0,
        "exceso": 0.0 if saldo >= 0 else abs(saldo),
        "utilizacion": round(car / cap * 100.0, 2) if cap > 0 else None,
        "estado": estado,
        "estado_etiqueta": ETIQUETAS_ESTADO[estado],
    }


def componente_proyectos(participaciones: list[dict], estimadas: Optional[list[dict]] = None) -> dict:
    """Investigación / Extensión de un docente:

        total = VIGENTE (participaciones oficiales proyectadas, Bloque 6)
              + ESTIMADA (participaciones activas en proyectos estimados del
                Preperíodo, Bloque 7)

    Cada participación legítima suma (varios proyectos, o varios roles en un
    proyecto); la deduplicación técnica ya se aplicó al proyectarlas. Sin
    horas no lectivas sobre proyectos."""
    estimadas = list(estimadas or [])
    vigente = round(sum(_r2(p.get("horas")) for p in participaciones), 2)
    estimada = round(sum(_r2(p.get("horas")) for p in estimadas), 2)
    return {
        "horas": round(vigente + estimada, 2),
        "estado": COMPONENTE_INCORPORADO,
        "vigente": {"horas": vigente, "detalle": list(participaciones)},
        "estimada": {"horas": estimada, "detalle": estimadas},
    }


def horas_unicas(franjas: list[dict]) -> float:
    """Horas únicas con la regla certificada
    ``calcular_horas_unicas_desde_horarios_df`` (por día; superposiciones
    unidas; una franja con fin <= inicio cruza la medianoche)."""
    if not franjas:
        return 0.0
    return round(float(ComisionesRules.calcular_horas_unicas_desde_horarios_df(
        pd.DataFrame([{k: f.get(k) for k in ("dia", "hora_inicio", "hora_fin")} for f in franjas])
    ) or 0), 2)


def _aviso(codigo: str, mensaje: str) -> dict:
    return {"codigo": codigo, "mensaje": mensaje}


# ------------------------------------------------------------------ por docente
def carga_docente(
    docente: dict,
    asignaciones: list[dict],
    porcentaje_no_lectivas: float,
    superpuesto: bool = False,
    proyectos: Optional[dict[str, list[dict]]] = None,
) -> dict:
    """Resultado derivado de UN docente proyectado.

    ``asignaciones``: sus asignaciones ACTIVAS (Bloque 4) con ``horas``,
    ``horas_fuente``, ``franjas`` efectivas (personalizado o comisión; vacío
    si usa carga semanal) y ``docentes_activos`` de la comisión.
    ``proyectos``: participaciones que computan: ``investigacion`` / ``extension``
    (vigentes, Bloque 6) e ``investigacion_estimada`` / ``extension_estimada`` (Bloque 7).

        Frente a comisión = horas ÚNICAS de las franjas de todas sus
                            comisiones + horas fallback sin horario
        Docencia = frente a comisión + no lectivas (v151, por comisión)
        Computable = Docencia + Investigación (vigente + estimada) + Extensión (vigente + estimada)
        Saldo = capacidad - computable
    Las actividades especiales se informan aparte y NO computan."""
    cap = capacidad_proyectada(docente.get("designaciones_capacidad") or [])
    proyectos = proyectos or {}

    comisiones, suma, no_lectivas, fallback = [], 0.0, 0.0, 0
    franjas, horas_sin_horario = [], 0.0
    for a in asignaciones:
        horas = _r2(a.get("horas"))
        nl = horas_no_lectivas_comision_v151(
            horas, porcentaje_no_lectivas, a.get("docentes_activos")
        )
        suma += horas
        no_lectivas += nl["horas_no_lectivas"]
        fallback += a.get("horas_fuente") == FUENTE_CARGA_SEMANAL
        if a.get("franjas"):
            franjas.extend(a["franjas"])
        else:
            # Sin horario (carga semanal): se suma aparte, sin inventar franjas.
            horas_sin_horario += horas
        comisiones.append({
            "comision_id": a["comision_id"],
            "asignacion_id": a["asignacion_id"],
            "comision": a.get("comision") or "",
            "materias": a.get("materias") or "",
            "rol": a.get("rol") or "",
            "horas": horas,
            "fuente": a.get("horas_fuente"),
            "docentes_activos": int(a.get("docentes_activos") or 0),
            "porcentaje_aplicado": nl["porcentaje_aplicado"],
            "no_lectivas": nl["horas_no_lectivas"],
            # Franjas efectivas (vacío si usa carga semanal): para horas únicas
            # y conflictos institucionales (Bloque 8).
            "franjas": [
                {k: f.get(k) for k in ("dia", "hora_inicio", "hora_fin")}
                for f in a.get("franjas") or []
            ],
        })
    unicas = horas_unicas(franjas)
    frente = round(unicas + horas_sin_horario, 2)
    suma, no_lectivas = round(suma, 2), round(no_lectivas, 2)
    superpuestas = max(round(suma - frente, 2), 0.0)
    docencia_total = round(frente + no_lectivas, 2)

    investigacion = componente_proyectos(proyectos.get("investigacion") or [],
                                         proyectos.get("investigacion_estimada"))
    extension = componente_proyectos(proyectos.get("extension") or [],
                                     proyectos.get("extension_estimada"))
    computable = round(docencia_total + investigacion["horas"] + extension["horas"], 2)
    bal = balance(cap["horas"], computable)

    avisos = []
    if bal["estado"] == ESTADO_SOBRECARGA:
        avisos.append(_aviso(
            "SOBRECARGA",
            f"La carga computable ({computable:g} hs) supera la capacidad proyectada "
            f"({cap['horas']:g} hs) en {bal['exceso']:g} hs.",
        ))
    if bal["estado"] == ESTADO_SIN_CARGA:
        avisos.append(_aviso("SIN_CARGA", "Docente de la planta proyectada sin carga computable."))
    for d in cap["designaciones"]:
        if d["motivo"] in (NO_APORTA_SIN_HORAS, NO_APORTA_CARGO_NO_VALIDO):
            avisos.append(_aviso(
                "CAPACIDAD_NO_DERIVABLE",
                f"No se puede derivar la capacidad de la designación "
                f"{d['cargo'] or 'sin cargo'} {d['dedicacion']}".rstrip() + (
                    ": el cargo no es del catálogo de Designaciones."
                    if d["motivo"] == NO_APORTA_CARGO_NO_VALIDO
                    else ": no tiene horas según su dedicación."
                ),
            ))
    if cap["horas"] <= 0:
        avisos.append(_aviso(
            "SIN_CAPACIDAD",
            "Sin capacidad docente proyectada: ninguna designación aporta horas"
            + (" (solo función no docente)." if cap["designaciones"] and all(
                d["motivo"] == NO_APORTA_FUNCION_NO_DOCENTE for d in cap["designaciones"])
               else "."),
        ))
    if fallback:
        avisos.append(_aviso(
            "CARGA_SEMANAL",
            f"Horas de {fallback} comisión(es) tomadas de la carga semanal académica "
            "por falta de horario estimado.",
        ))
    if superpuesto or superpuestas > 0:
        avisos.append(_aviso(
            "SUPERPOSICION",
            "Tiene franjas superpuestas entre sus comisiones proyectadas"
            + (f": el total usa horas únicas y no cuenta dos veces {superpuestas:g} hs." if superpuestas > 0
               else "."),
        ))

    return {
        "planta_id": docente["id"],
        "nombre": docente.get("nombre") or "",
        "cuil": docente.get("cuil") or "",
        "identidad": docente.get("identidad"),
        "movimiento": docente.get("movimiento"),
        "tipo_alta": docente.get("tipo_alta"),
        "departamento_origen": docente.get("departamento_origen") or "",
        "capacidad": cap,
        "docencia": {
            "frente_comision": frente,
            # Detalle: suma visual de las comisiones vs. total en horas únicas.
            "suma_por_comision": suma,
            "horas_superpuestas": superpuestas,
            "horas_con_horario_unicas": unicas,
            "horas_sin_horario": round(horas_sin_horario, 2),
            "no_lectivas": no_lectivas,
            "total": docencia_total,
            "porcentaje_no_lectivas": _r2(porcentaje_no_lectivas),
            "comisiones": comisiones,
        },
        "investigacion": investigacion,
        "extension": extension,
        # Informativas: no consumen dedicación ni forman parte del total.
        "actividades_especiales": {"computa": False, "estado": COMPONENTE_PENDIENTE, "detalle": []},
        # Marcador del motor LOCAL: el servicio lo reemplaza por la consolidación
        # institucional (otros Preperíodos / referencia oficial) de cada docente en planta.
        "institucional": {
            "estado": COMPONENTE_PENDIENTE,
            "carga_otros_departamentos": None,
            "capacidad_consolidada": None,
            "conflictos": [],
            "superposiciones": [],
        },
        "carga_computable": computable,
        **bal,
        "advertencias": avisos,
    }


def armar_carga(
    docentes: dict[int, dict],
    comisiones_docencia: list[dict],
    superposiciones: list[dict],
    porcentaje_no_lectivas: float,
    proyectos_por_docente: Optional[dict[int, dict[str, list[dict]]]] = None,
) -> tuple[list[dict], dict]:
    """Carga de TODOS los docentes de la planta proyectada (en planta).

    Bajas y Altas descartadas no integran la planta proyectada: no figuran
    ni suman. Las asignaciones se toman de la docencia derivada (Bloque 4):
    solo las activas, con sus horas y fuente ya resueltas."""
    por_docente: dict[int, list[dict]] = {}
    for c in comisiones_docencia:
        activos = int(c["cobertura"]["docentes_activos"])
        materias = " · ".join(
            f"{m['codigo']} {m['asignatura']}".strip() for m in c.get("materias") or []
        )
        for a in c["asignaciones"]:
            if a["estado"] != "activa":
                continue
            por_docente.setdefault(int(a["planta_id"]), []).append({
                "comision_id": c["id"],
                "asignacion_id": a["id"],
                "comision": c.get("nombre_comision") or "",
                "materias": materias,
                "rol": a.get("rol") or "",
                "horas": a["horas"],
                "horas_fuente": a["horas_fuente"],
                # Franjas efectivas con la misma precedencia del Bloque 4.
                "franjas": (
                    a.get("horarios_personalizados") or []
                    if a["horas_fuente"] == "horario_personalizado"
                    else c.get("horarios") or []
                    if a["horas_fuente"] == "horario_comision"
                    else []
                ),
                "docentes_activos": activos,
            })
    superpuestos = {int(s["planta_id"]) for s in superposiciones}

    filas = [
        carga_docente(d, por_docente.get(fid, []), porcentaje_no_lectivas, fid in superpuestos,
                      (proyectos_por_docente or {}).get(fid))
        for fid, d in docentes.items()
        if d.get("en_planta")
    ]
    filas.sort(key=lambda f: (f["nombre"].casefold(), f["planta_id"]))

    estados = {e: 0 for e in ETIQUETAS_ESTADO}
    for f in filas:
        estados[f["estado"]] += 1
    resumen = {
        "docentes": len(filas),
        "capacidad": round(sum(f["capacidad"]["horas"] for f in filas), 2),
        "frente_comision": round(sum(f["docencia"]["frente_comision"] for f in filas), 2),
        "no_lectivas": round(sum(f["docencia"]["no_lectivas"] for f in filas), 2),
        "investigacion": round(sum(f["investigacion"]["horas"] for f in filas), 2),
        "extension": round(sum(f["extension"]["horas"] for f in filas), 2),
        "carga_computable": round(sum(f["carga_computable"] for f in filas), 2),
        "exceso": round(sum(f["exceso"] for f in filas), 2),
        "porcentaje_no_lectivas": _r2(porcentaje_no_lectivas),
        "estados": estados,
        "con_advertencias": sum(1 for f in filas if f["advertencias"]),
    }
    return filas, resumen
