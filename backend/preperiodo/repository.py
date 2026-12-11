"""Acceso a datos del Preperiodo.

Todas las consultas quedan acotadas por institucion y departamento.
El repositorio no decide permisos: eso corresponde a service.py.
"""

from __future__ import annotations

from typing import Any, Optional

from psycopg.rows import dict_row


class PreperiodoRepository:
    def __init__(self, conn, institution_id: int, department_id: int):
        self.conn = conn
        self.institution_id = int(institution_id)
        self.department_id = int(department_id)

    def _all(self, query: str, params=()) -> list[dict]:
        with self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return list(cur.fetchall())

    def _one(self, query: str, params=()) -> Optional[dict]:
        with self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return cur.fetchone()

    # ------------------------------------------------------------------
    # Periodos que pueden usarse como referencia historica
    # ------------------------------------------------------------------

    def reference_periods(self) -> list[dict]:
        return self._all(
            """
            SELECT
                id,
                nombre,
                anio,
                semestre,
                fecha_inicio,
                fecha_fin,
                estado,
                observaciones
            FROM public.periodos
            WHERE institucion_id = %s
              AND departamento_id = %s
            ORDER BY
                anio DESC NULLS LAST,
                semestre DESC NULLS LAST,
                id DESC
            """,
            (self.institution_id, self.department_id),
        )

    def reference_period(self, periodo_id: int) -> Optional[dict]:
        return self._one(
            """
            SELECT
                id,
                nombre,
                anio,
                semestre,
                fecha_inicio,
                fecha_fin,
                estado,
                observaciones
            FROM public.periodos
            WHERE id = %s
              AND institucion_id = %s
              AND departamento_id = %s
            """,
            (
                int(periodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    # ------------------------------------------------------------------
    # Preperiodos
    # ------------------------------------------------------------------

    def list_preperiodos(self) -> list[dict]:
        return self._all(
            """
            SELECT
                pp.id,
                pp.institucion_id,
                pp.departamento_id,
                pp.anio_objetivo,
                pp.semestre_objetivo,
                pp.periodo_referencia_id,
                pp.estado,
                pp.activo,
                pp.observaciones,
                pp.creado_en,
                pp.actualizado_en,

                pr.nombre AS periodo_referencia_nombre,
                pr.anio AS periodo_referencia_anio,
                pr.semestre AS periodo_referencia_semestre,

                (
                    SELECT COUNT(*)
                    FROM public.preperiodo_oferta po
                    WHERE po.preperiodo_id = pp.id
                ) AS lineas_oferta

            FROM public.preperiodos pp

            LEFT JOIN public.periodos pr
              ON pr.id = pp.periodo_referencia_id

            WHERE pp.institucion_id = %s
              AND pp.departamento_id = %s

            ORDER BY
                pp.activo DESC,
                pp.anio_objetivo DESC,
                pp.semestre_objetivo DESC,
                pp.id DESC
            """,
            (self.institution_id, self.department_id),
        )

    def get_preperiodo(self, preperiodo_id: int) -> Optional[dict]:
        return self._one(
            """
            SELECT
                pp.id,
                pp.institucion_id,
                pp.departamento_id,
                pp.anio_objetivo,
                pp.semestre_objetivo,
                pp.periodo_referencia_id,
                pp.estado,
                pp.activo,
                pp.observaciones,
                pp.creado_en,
                pp.actualizado_en,

                pr.nombre AS periodo_referencia_nombre,
                pr.anio AS periodo_referencia_anio,
                pr.semestre AS periodo_referencia_semestre

            FROM public.preperiodos pp

            LEFT JOIN public.periodos pr
              ON pr.id = pp.periodo_referencia_id

            WHERE pp.id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            """,
            (
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def active_for_target(
        self,
        anio_objetivo: int,
        semestre_objetivo: int,
    ) -> Optional[dict]:
        return self._one(
            """
            SELECT *
            FROM public.preperiodos
            WHERE institucion_id = %s
              AND departamento_id = %s
              AND anio_objetivo = %s
              AND semestre_objetivo = %s
              AND activo = true
            LIMIT 1
            """,
            (
                self.institution_id,
                self.department_id,
                int(anio_objetivo),
                int(semestre_objetivo),
            ),
        )

    def create_preperiodo(
        self,
        *,
        anio_objetivo: int,
        semestre_objetivo: int,
        periodo_referencia_id: Optional[int],
        observaciones: str,
    ) -> dict:
        return self._one(
            """
            INSERT INTO public.preperiodos (
                institucion_id,
                departamento_id,
                anio_objetivo,
                semestre_objetivo,
                periodo_referencia_id,
                estado,
                activo,
                observaciones
            )
            VALUES (
                %s,
                %s,
                %s,
                %s,
                %s,
                'borrador',
                true,
                %s
            )
            RETURNING *
            """,
            (
                self.institution_id,
                self.department_id,
                int(anio_objetivo),
                int(semestre_objetivo),
                (
                    int(periodo_referencia_id)
                    if periodo_referencia_id is not None
                    else None
                ),
                observaciones or None,
            ),
        )

    # ------------------------------------------------------------------
    # Oferta / demanda provisional
    # ------------------------------------------------------------------

    def seed_offer_from_rows(
        self,
        preperiodo_id: int,
        rows: list[dict],
    ) -> int:
        """Persiste la foto inicial ya resuelta por Comisiones.

        ``rows`` proviene de
        ``Lector.inscriptos_asignaturas_periodo_v248``.
        Por lo tanto, la identificacion de asignatura/opcion y la
        matricula historica no se recalculan en Preperiodo.
        """

        if not rows:
            return 0

        sql = """
            INSERT INTO public.preperiodo_oferta (
                preperiodo_id,
                materia_id,
                codigo_snapshot,
                asignatura_snapshot,
                materia_especifica,
                matricula_historica,
                matricula_estimada,
                capacidad_comision,
                comisiones_planificadas,
                docentes_proyectados,
                ofertar
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, NULL, NULL, %s, 0, true
            )
            ON CONFLICT DO NOTHING
        """

        def text_value(value):
            if value is None:
                return None

            value = str(value).strip()

            if value in {"", "<NA>", "nan", "NaN", "NaT"}:
                return None

            return value

        def non_negative(value) -> int:
            try:
                return max(int(value), 0)
            except (TypeError, ValueError):
                return 0

        inserted = 0

        with self.conn.cursor() as cur:
            for row in rows:
                try:
                    materia_id = int(
                        row.get("materia_id_inscriptos")
                    )
                except (TypeError, ValueError):
                    continue

                codigo = text_value(
                    row.get("codigo_materia")
                )

                asignatura = text_value(
                    row.get("asignatura_base")
                ) or text_value(
                    row.get("asignatura")
                )

                materia_especifica = text_value(
                    row.get("materia_especifica")
                )

                matricula_historica = non_negative(
                    row.get("cantidad")
                )

                comisiones_planificadas = non_negative(
                    row.get("cantidad_comisiones")
                )

                cur.execute(
                    sql,
                    (
                        int(preperiodo_id),
                        materia_id,
                        codigo,
                        asignatura,
                        materia_especifica,
                        matricula_historica,
                        comisiones_planificadas,
                    ),
                )

                inserted += max(int(cur.rowcount), 0)

        return inserted

    def oferta(self, preperiodo_id: int) -> list[dict]:
        return self._all(
            """
            SELECT
                po.id,
                po.preperiodo_id,
                po.materia_id,

                COALESCE(m.codigo, po.codigo_snapshot)
                    AS codigo,

                COALESCE(m.asignatura, po.asignatura_snapshot)
                    AS asignatura,

                po.materia_especifica,

                po.matricula_historica,
                po.matricula_estimada,
                po.capacidad_comision,

                CASE
                    WHEN po.matricula_estimada IS NOT NULL
                     AND po.capacidad_comision IS NOT NULL
                     AND po.capacidad_comision > 0
                    THEN CEIL(
                        po.matricula_estimada::numeric
                        / po.capacidad_comision
                    )::integer
                    ELSE NULL
                END AS comisiones_sugeridas,

                po.comisiones_planificadas,
                po.docentes_proyectados,

                CASE
                    WHEN po.docentes_proyectados >= 1
                    THEN 'Cubierta'
                    ELSE 'Sin cobertura'
                END AS cobertura,

                CASE
                    WHEN po.matricula_estimada IS NOT NULL
                     AND po.comisiones_planificadas > 0
                    THEN ROUND(
                        po.matricula_estimada::numeric
                        / po.comisiones_planificadas,
                        1
                    )
                    ELSE NULL
                END AS alumnos_por_comision,

                po.ofertar,
                po.observaciones,
                po.creado_en,
                po.actualizado_en

            FROM public.preperiodo_oferta po

            JOIN public.preperiodos pp
              ON pp.id = po.preperiodo_id

            LEFT JOIN public.materias m
              ON m.id = po.materia_id

            WHERE po.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s

            ORDER BY
                COALESCE(m.codigo, po.codigo_snapshot),
                COALESCE(m.asignatura, po.asignatura_snapshot),
                po.materia_especifica,
                po.id
            """,
            (
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def update_oferta(
        self,
        oferta_id: int,
        *,
        matricula_estimada: Optional[int],
        capacidad_comision: Optional[int],
        comisiones_planificadas: int,
        ofertar: bool,
        observaciones: str,
    ) -> Optional[dict]:
        return self._one(
            """
            UPDATE public.preperiodo_oferta po
            SET
                matricula_estimada = %s,
                capacidad_comision = %s,
                comisiones_planificadas = %s,
                ofertar = %s,
                observaciones = %s,
                actualizado_en = now()

            FROM public.preperiodos pp

            WHERE po.id = %s
              AND pp.id = po.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND pp.estado = 'borrador'

            RETURNING po.*
            """,
            (
                matricula_estimada,
                capacidad_comision,
                int(comisiones_planificadas),
                bool(ofertar),
                observaciones or None,
                int(oferta_id),
                self.institution_id,
                self.department_id,
            ),
        )