"""Corrección institucional de CUIL (v168) en las tablas de Preperíodo Planta.

Extensión NEXT de ``docentes.identidad.migrar_referencias``: la lista certificada ``TABLAS_CUIL_V168`` NO se
modifica (sus conteos y su verificación de remanentes siguen siendo los del certificado); estas tablas se
migran en la MISMA transacción del writer certificado y, si algo queda inconsistente, la operación completa se
revierte.

Auditoría de las tablas nuevas que guardan identidad (Bloque 10):

* ``preperiodo_planta`` (``cuil``, ``cuil_clave``): referencia OPERATIVA a la persona institucional (base,
  Alta de existente, préstamo). Acompaña la corrección, como ``asignaciones_docentes_comision``. Todas las
  relaciones (asignaciones, horarios, designaciones proyectadas, participantes) van por ``planta_id`` y no se
  tocan. Si en el mismo Preperíodo ya hay otra fila con el CUIL nuevo, no se fusionan personas: se rechaza.
* ``preperiodo_docentes_preliminares`` (``cuil``, ``cuil_clave``):
    - preliminar YA VINCULADO (su fila de planta es ``tipo_alta='existente'``): por la semántica de
      "vincular" es la misma persona institucional (mismo CUIL), así que acompaña la corrección. Se actualiza
      el preliminar y la FK compuesta ``ON UPDATE CASCADE`` arrastra la fila de planta.
    - preliminar NO vinculado (``tipo_alta='nuevo'``): identidad PROPIA del Preperíodo. No cambia aunque
      coincida con el CUIL de una ficha institucional que se corrige.
* ``preperiodo_referencia_docentes`` (``cuil``, ``cuil_clave``): copia operativa de los docentes de la comisión
  histórica, usada para proponer asignaciones por CUIL. Acompaña la corrección igual que el historial oficial
  (``asignaciones_docentes_comision``), con la misma deduplicación certificada: si la comisión ya tiene la fila
  con el CUIL nuevo, se elimina la vieja duplicada.
* No acompañan: ``preperiodo_referencia_historial.docentes`` (traza de antecedentes reemplazados, nunca se
  usa para emparejar), y las tablas por ``planta_id`` (asignaciones, horarios, designaciones proyectadas,
  participantes), que no guardan CUIL.

Alcance: la institución del writer (todas sus Preperíodos, de todos sus departamentos), igual que la identidad
institucional v168.
"""

from __future__ import annotations

from typing import Any

MSG_DUPLICADO_PLANTA = (
    "El CUIL nuevo ya figura en la planta proyectada de un Preperíodo de la institución "
    "({detalle}). Para evitar fusionar personas por error, no se realizó ningún cambio: "
    "resolvé primero esa fila en el Preperíodo."
)

_PLANTA_INST = """
    FROM public.preperiodo_planta pl
    JOIN public.preperiodos pp ON pp.id = pl.preperiodo_id
    WHERE pp.institucion_id = %s
"""

# Filas de planta que acompañan: sin preliminar, o con preliminar ya vinculado.
_ACOMPANA = "(pl.preliminar_id IS NULL OR pl.tipo_alta = 'existente')"


def _vacio() -> dict:
    return {"actualizados": 0, "duplicados_eliminados": 0, "por_tabla": {}, "remanentes": 0}


def migrar_cuil_preperiodo(repo: Any, origen: str, destino: str, clave_o: str, clave_d: str) -> dict:
    """Migra ``clave_o`` -> ``destino`` en Preperíodo (``repo``: ``DocentesRepository`` del writer)."""
    inst = repo.inst
    res = _vacio()

    def contar(tabla: str, actualizados: int, eliminados: int = 0) -> None:
        res["por_tabla"][tabla] = {"actualizados": actualizados, "duplicados_eliminados": eliminados}
        res["actualizados"] += actualizados
        res["duplicados_eliminados"] += eliminados

    if clave_o != clave_d:
        choques = repo._all(
            f"""SELECT DISTINCT pp.id, pp.anio_objetivo, pp.semestre_objetivo, pp.departamento_id
                {_PLANTA_INST} AND pl.cuil_clave = %s
                  AND EXISTS (SELECT 1 FROM public.preperiodo_planta o
                              WHERE o.preperiodo_id = pl.preperiodo_id AND o.cuil_clave = %s)
                  AND {_ACOMPANA}""",
            [inst, clave_o, clave_d],
        )
        choques += repo._all(
            """SELECT DISTINCT pp.id, pp.anio_objetivo, pp.semestre_objetivo, pp.departamento_id
               FROM public.preperiodo_docentes_preliminares pre
               JOIN public.preperiodos pp ON pp.id = pre.preperiodo_id
               JOIN public.preperiodo_planta pl ON pl.preliminar_id = pre.id AND pl.tipo_alta = 'existente'
               WHERE pp.institucion_id = %s AND pre.cuil_clave = %s
                 AND EXISTS (SELECT 1 FROM public.preperiodo_docentes_preliminares o
                             WHERE o.preperiodo_id = pre.preperiodo_id AND o.cuil_clave = %s)""",
            [inst, clave_o, clave_d],
        )
        if choques:
            from docentes.identidad import IdentidadError
            detalle = ", ".join(sorted({f"Preperíodo {c['anio_objetivo']}-{c['semestre_objetivo']} "
                                        f"(departamento {c['departamento_id']})" for c in choques}))
            raise IdentidadError(MSG_DUPLICADO_PLANTA.format(detalle=detalle))

    # 1) Preliminares ya vinculados: el CASCADE de la FK compuesta lleva el cuil_clave a la planta.
    n_pre = repo._mutate(
        """UPDATE public.preperiodo_docentes_preliminares pre
           SET cuil = %s, cuil_clave = %s, actualizado_en = now()
           FROM public.preperiodo_planta pl, public.preperiodos pp
           WHERE pl.preliminar_id = pre.id AND pl.tipo_alta = 'existente'
             AND pp.id = pre.preperiodo_id AND pp.institucion_id = %s AND pre.cuil_clave = %s""",
        [destino, clave_d, inst, clave_o],
    )
    contar("preperiodo_docentes_preliminares", n_pre)

    # 2) Planta: CUIL visible y clave (la clave de las vinculadas ya llegó por el CASCADE).
    n_pl = repo._mutate(
        f"""UPDATE public.preperiodo_planta pl
            SET cuil = %s, cuil_clave = %s, actualizado_en = now()
            FROM public.preperiodos pp
            WHERE pp.id = pl.preperiodo_id AND pp.institucion_id = %s
              AND pl.cuil_clave IN (%s, %s) AND COALESCE(pl.cuil, '') <> %s
              AND {_ACOMPANA}
              AND (pl.cuil_clave = %s OR pl.preliminar_id IS NOT NULL)""",
        [destino, clave_d, inst, clave_o, clave_d, destino, clave_o],
    )
    contar("preperiodo_planta", n_pl)

    # 3) Docentes de la comisión histórica: deduplicación certificada por (comisión planificada, clave).
    if clave_o != clave_d:
        n_del = repo._mutate(
            """DELETE FROM public.preperiodo_referencia_docentes rd
               USING public.preperiodo_comisiones c, public.preperiodos pp
               WHERE c.id = rd.preperiodo_comision_id AND pp.id = c.preperiodo_id AND pp.institucion_id = %s
                 AND rd.cuil_clave = %s
                 AND EXISTS (SELECT 1 FROM public.preperiodo_referencia_docentes o
                             WHERE o.preperiodo_comision_id = rd.preperiodo_comision_id AND o.cuil_clave = %s)""",
            [inst, clave_o, clave_d],
        )
    else:
        n_del = 0
    n_ref = repo._mutate(
        """UPDATE public.preperiodo_referencia_docentes rd
           SET cuil = %s, cuil_clave = %s
           FROM public.preperiodo_comisiones c, public.preperiodos pp
           WHERE c.id = rd.preperiodo_comision_id AND pp.id = c.preperiodo_id AND pp.institucion_id = %s
             AND rd.cuil_clave = %s AND COALESCE(rd.cuil, '') <> %s""",
        [destino, clave_d, inst, clave_o, destino],
    )
    contar("preperiodo_referencia_docentes", n_ref, n_del)

    # Verificación (como la certificada): nada que deba acompañar sigue con el CUIL anterior.
    if clave_o != clave_d:
        rem = repo._all(
            f"""SELECT
                  (SELECT count(*) {_PLANTA_INST} AND pl.cuil_clave = %s AND {_ACOMPANA})
                + (SELECT count(*) FROM public.preperiodo_referencia_docentes rd
                   JOIN public.preperiodo_comisiones c ON c.id = rd.preperiodo_comision_id
                   JOIN public.preperiodos pp ON pp.id = c.preperiodo_id
                   WHERE pp.institucion_id = %s AND rd.cuil_clave = %s) AS n""",
            [inst, clave_o, inst, clave_o],
        )
        res["remanentes"] = int(rem[0]["n"]) if rem else 0
    return res
