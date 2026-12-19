"""Preperíodo: consolidación INSTITUCIONAL de la carga de un docente (Bloque 8).

Capa separada del motor LOCAL (``carga.py``): recibe el resultado local de
este Preperíodo y los APORTES ya derivados de los demás departamentos (cada
uno calculado con el motor local de su propio Preperíodo, o con la
referencia oficial certificada), y los consolida. No lee la base ni vuelve a
consolidar los otros Preperíodos: no hay recursión entre motores.

Un aporte por departamento (fuente exclusiva, para no sumar una designación
oficial y su versión proyectada):

- ``preperiodo``: el Preperíodo relevante de ese departamento (mismo
  objetivo); su proyección reemplaza a los datos oficiales de ese
  departamento.
- ``referencia_oficial``: sin Preperíodo relevante; capacidad desde las
  designaciones oficiales vigentes (lectura institucional certificada) y
  proyectos vigentes por la renovación certificada. Sin docencia proyectada:
  no hay regla certificada que la proyecte.
- ``ambigua``: más de un Preperíodo relevante en el departamento; no se elige
  uno: se usa la referencia oficial y se advierte.

Reglas consolidadas:
    Capacidad institucional = capacidad_proyectada(designaciones locales
        propias + designaciones de cada departamento) -- saneamiento v265
        (por departamento y designación, nunca por persona), función no
        docente excluida.
    Frente a comisión institucional = horas ÚNICAS de las franjas de todos
        los departamentos + horas sin horario (fallback) de cada uno, aparte.
    No lectivas institucionales = suma de las de cada departamento (cada
        Preperíodo las deriva con su regla y su porcentaje).
    Carga institucional PROYECTADA = carga de este Preperíodo + carga de los
        otros Preperíodos relevantes (docencia en horas únicas + I/E vigente y
        estimada, sin duplicados técnicos por identidad de la participación).
        La REFERENCIA OFICIAL de departamentos sin Preperíodo (I/E vigentes
        conocidas) se informa aparte y NO se suma: no es una proyección.
    Capacidad institucional: la capacidad oficial de un departamento sin
        Preperíodo se usa como mejor referencia disponible, identificada, y se
        marca que la capacidad no es plenamente proyectada.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from comisiones import rules as ComisionesRules

from .carga import balance, capacidad_proyectada, horas_unicas

FUENTE_PREPERIODO = "preperiodo"
FUENTE_REFERENCIA = "referencia_oficial"
FUENTE_AMBIGUA = "ambigua"

SIN_PROYECCION = "Sin proyección disponible para este departamento"

ESTADOS_RELEVANTES = ("borrador", "listo_aprobacion", "aprobado")


def _r2(valor: Any) -> float:
    try:
        return round(float(valor or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def preperiodos_relevantes(filas: Iterable[dict], excluir_id: int, excluir_departamento: int) -> dict[int, dict]:
    """Agrupa por departamento los Preperíodos relevantes de OTROS
    departamentos (mismo objetivo ya filtrado por la lectura). Con más de uno
    en un departamento, la fuente es ambigua: no se elige ninguno."""
    por_dep: dict[int, list[dict]] = {}
    for f in filas:
        if int(f["id"]) == int(excluir_id) or int(f["departamento_id"]) == int(excluir_departamento):
            continue
        if not f.get("activo", True) or f.get("estado") not in ESTADOS_RELEVANTES:
            continue
        por_dep.setdefault(int(f["departamento_id"]), []).append(f)
    return {
        dep: {"ambigua": len(filas_dep) > 1, "preperiodos": sorted(filas_dep, key=lambda x: int(x["id"]))}
        for dep, filas_dep in por_dep.items()
    }


def _franjas(departamento_id: int, departamento: str, local: bool, comisiones: list[dict],
             preperiodo_id: Optional[int]) -> list[dict]:
    out = []
    for c in comisiones or []:
        for f in c.get("franjas") or []:
            out.append({
                "dia": f.get("dia"), "hora_inicio": f.get("hora_inicio"), "hora_fin": f.get("hora_fin"),
                "comision": c.get("comision") or "", "materias": c.get("materias") or "",
                "departamento_id": departamento_id, "departamento": departamento, "local": local,
                "preperiodo_id": preperiodo_id,
            })
    return out


def conflictos_interdepartamentales(franjas: list[dict]) -> list[dict]:
    """Superposiciones entre franjas de DEPARTAMENTOS distintos con la regla
    oficial (``normalizar_dia_v95`` + ``intervalos_solapan``, contempla el
    cruce de medianoche). Contiguas no se superponen."""
    R = ComisionesRules
    out = []
    for i, a in enumerate(franjas):
        for b in franjas[i + 1:]:
            if a["departamento_id"] == b["departamento_id"]:
                continue
            if R.normalizar_dia_v95(a["dia"]) != R.normalizar_dia_v95(b["dia"]):
                continue
            if not R.intervalos_solapan(a["hora_inicio"], a["hora_fin"], b["hora_inicio"], b["hora_fin"]):
                continue
            x, y = (a, b) if a["local"] or not b["local"] else (b, a)
            out.append({
                "dia": R.normalizar_dia_v95(a["dia"]),
                "involucra_local": bool(a["local"] or b["local"]),
                "a": {k: x[k] for k in ("hora_inicio", "hora_fin", "comision", "materias", "departamento",
                                       "departamento_id", "preperiodo_id", "local")},
                "b": {k: y[k] for k in ("hora_inicio", "hora_fin", "comision", "materias", "departamento",
                                       "departamento_id", "preperiodo_id", "local")},
            })
    return out


def _items_proyectos(componente: Optional[dict], preperiodo_id: Optional[int]) -> list[tuple[tuple, dict]]:
    """Participaciones con su identidad: vigente = id oficial de la
    participación; estimada = (Preperíodo, participante)."""
    if not componente:
        return []
    out = []
    for p in (componente.get("vigente") or {}).get("detalle") or []:
        out.append((("vigente", p.get("tipo"), p.get("participacion_id")), dict(p, parte="vigente")))
    for p in (componente.get("estimada") or {}).get("detalle") or []:
        out.append((("estimada", preperiodo_id, p.get("participante_id")), dict(p, parte="estimada")))
    return out


def total_aporte(a: dict) -> float:
    doc = (a.get("docencia") or {}).get("total", 0)
    proy = sum(_r2(p["horas"]) for t in ("investigacion", "extension")
               for _, p in _items_proyectos(a.get(t), (a.get("preperiodo") or {}).get("id")))
    return round(_r2(doc) + proy, 2)


def consolidar_docente(
    local: dict,
    designaciones_locales: list[dict],
    departamento_local: dict,
    preperiodo_local_id: int,
    aportes: list[dict],
) -> dict:
    """Capa institucional de UN docente local.

    ``local``: fila del motor local (``carga_docente``) de este Preperíodo.
    ``designaciones_locales``: sus designaciones de capacidad PROPIAS de este
    departamento (sin las de origen de un préstamo: ese departamento entra
    como aporte, una sola vez). ``aportes``: un dict por otro departamento."""
    dep_id, dep_nombre = int(departamento_local["id"]), departamento_local.get("nombre") or ""

    # Capacidad institucional: una fuente por departamento, saneada.
    entradas = [dict(x, departamento=x.get("departamento") or dep_nombre, departamento_id=dep_id)
                for x in designaciones_locales]
    for a in aportes:
        entradas += [dict(x, departamento=x.get("departamento") or a["departamento"],
                          departamento_id=a["departamento_id"], fuente_institucional=a["fuente"])
                     for x in a.get("designaciones") or []]
    cap = capacidad_proyectada(entradas)

    # Docencia: horas únicas entre departamentos + fallback aparte.
    docl = local["docencia"]
    franjas = _franjas(dep_id, dep_nombre, True, docl.get("comisiones"), preperiodo_local_id)
    sin_horario = _r2(docl.get("horas_sin_horario"))
    no_lectivas = _r2(docl.get("no_lectivas"))
    suma_frente = _r2(docl.get("frente_comision"))
    for a in aportes:
        d = a.get("docencia")
        if not d:
            continue
        franjas += _franjas(a["departamento_id"], a["departamento"], False, d.get("comisiones"),
                            (a.get("preperiodo") or {}).get("id"))
        sin_horario += _r2(d.get("horas_sin_horario"))
        no_lectivas += _r2(d.get("no_lectivas"))
        suma_frente += _r2(d.get("frente_comision"))
    frente = round(horas_unicas(franjas) + sin_horario, 2)
    no_lectivas = round(no_lectivas, 2)
    docencia_total = round(frente + no_lectivas, 2)

    # Proyectos PROYECTADOS (este Preperíodo + otros Preperíodos): sin
    # duplicados técnicos (identidad de la participación). La referencia
    # oficial se acumula aparte.
    proyectados = [a for a in aportes if a["fuente"] == FUENTE_PREPERIODO]
    referencias = [a for a in aportes if a["fuente"] != FUENTE_PREPERIODO]
    proyectos = {}
    for tipo in ("investigacion", "extension"):
        vistos, items = set(), []
        fuentes = [(local.get(tipo), preperiodo_local_id, dep_nombre)] + [
            (a.get(tipo), (a.get("preperiodo") or {}).get("id"), a["departamento"]) for a in proyectados]
        for comp, ppid, dep in fuentes:
            for clave, p in _items_proyectos(comp, ppid):
                if clave in vistos:
                    continue
                vistos.add(clave)
                items.append(dict(p, departamento=dep))
        proyectos[tipo] = {
            "horas": round(sum(_r2(p["horas"]) for p in items), 2),
            "vigente": round(sum(_r2(p["horas"]) for p in items if p["parte"] == "vigente"), 2),
            "estimada": round(sum(_r2(p["horas"]) for p in items if p["parte"] == "estimada"), 2),
        }

    carga = round(docencia_total + proyectos["investigacion"]["horas"] + proyectos["extension"]["horas"], 2)
    bal = balance(cap["horas"], carga)
    conflictos = conflictos_interdepartamentales(franjas)

    # Referencia oficial adicional (NO incluida en la carga proyectada).
    referencia = {"investigacion": 0.0, "extension": 0.0}
    for tipo in referencia:
        vistos = set()
        for a in referencias:
            for clave, p in _items_proyectos(a.get(tipo), None):
                if clave not in vistos:
                    vistos.add(clave)
                    referencia[tipo] += _r2(p["horas"])
        referencia[tipo] = round(referencia[tipo], 2)
    referencia["horas"] = round(referencia["investigacion"] + referencia["extension"], 2)
    referencia["departamentos"] = [a["departamento"] for a in referencias]

    otros_proyectada = round(sum(total_aporte(a) for a in proyectados), 2)
    otros_referencia = referencia["horas"]
    incompleta = any(a.get("incompleta") for a in aportes)
    capacidad_con_referencia = any(
        x.get("fuente") == "referencia_oficial" and x.get("aporta")
        for x in cap["designaciones"]
    )

    indicadores = []
    if not aportes:
        indicadores.append("SIN_OTROS_DEPARTAMENTOS")
    elif otros_proyectada + otros_referencia > 0:
        indicadores.append("CARGA_EN_OTROS_DEPARTAMENTOS")
    indicadores.append({
        "con_disponibilidad": "CAPACIDAD_INSTITUCIONAL_DISPONIBLE",
        "capacidad_completa": "CAPACIDAD_INSTITUCIONAL_COMPLETA",
        "sobrecarga": "SOBRECARGA_INSTITUCIONAL",
        "sin_carga": "SIN_CARGA_INSTITUCIONAL",
    }[bal["estado"]])
    if any(c["involucra_local"] for c in conflictos):
        indicadores.append("CONFLICTO_HORARIO_INTERDEPARTAMENTAL")
    if incompleta:
        indicadores.append("PROYECCION_INSTITUCIONAL_INCOMPLETA")
    if referencia["horas"] > 0:
        indicadores.append("REFERENCIA_OFICIAL_NO_INCLUIDA")
    if capacidad_con_referencia:
        indicadores.append("CAPACIDAD_CON_REFERENCIA_OFICIAL")
    if any(a["fuente"] == FUENTE_AMBIGUA for a in aportes):
        indicadores.append("FUENTE_AMBIGUA")

    avisos = []
    if bal["estado"] == "sobrecarga":
        avisos.append(f"Sobrecarga institucional proyectada: {bal['exceso']:g} hs por encima de la capacidad "
                      "institucional.")
    if any(c["involucra_local"] for c in conflictos):
        avisos.append(f"{sum(1 for c in conflictos if c['involucra_local'])} superposición(es) horaria(s) con "
                      "comisiones de otros departamentos.")
    if referencia["horas"] > 0:
        avisos.append(f"Referencia oficial: {referencia['horas']:g} hs de Investigación/Extensión vigentes en "
                      "departamentos sin Preperíodo — no incluidas en la carga institucional proyectada.")
    if capacidad_con_referencia:
        avisos.append("La capacidad institucional incluye designaciones oficiales de departamentos sin Preperíodo "
                      "(referencia): no es plenamente proyectada.")
    for a in aportes:
        for m in a.get("motivos") or []:
            avisos.append(f"{a['departamento']}: {m}")

    return {
        "capacidad": cap,
        "capacidad_local": local["capacidad"]["horas"],
        "carga_local": local["carga_computable"],
        "carga_otros_proyectada": otros_proyectada,
        "carga_otros_referencia": otros_referencia,
        "docencia": {
            "frente_comision": frente,
            "suma_por_departamento": round(suma_frente, 2),
            "horas_superpuestas": max(round(suma_frente - frente, 2), 0.0),
            "horas_sin_horario": round(sin_horario, 2),
            "no_lectivas": no_lectivas,
            "total": docencia_total,
        },
        "investigacion": proyectos["investigacion"],
        "extension": proyectos["extension"],
        "carga": carga,
        "carga_proyectada": carga,
        "referencia_oficial": referencia,
        "capacidad_plenamente_proyectada": not capacidad_con_referencia,
        **bal,
        "otros_departamentos": [
            dict(a, total=total_aporte(a), incluido_en_proyectada=a["fuente"] == FUENTE_PREPERIODO)
            for a in aportes
        ],
        "conflictos": conflictos,
        "incompleta": incompleta,
        "indicadores": indicadores,
        "advertencias": avisos,
    }
