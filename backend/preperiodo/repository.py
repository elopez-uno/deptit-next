"""Acceso a datos del Preperiodo.

Todas las consultas quedan acotadas por institucion y departamento.
El repositorio no decide permisos: eso corresponde a service.py.
"""

from __future__ import annotations

from typing import Any, Optional

from psycopg.rows import dict_row
from psycopg.types.json import Json

from comisiones.lecturas_docentes import DOCENTES_INST_V234_SQL
from designaciones.rules import condicion_periodo_equivalente_sql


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
                pp.modo_inicio,
                pp.periodo_base_oferta_id,
                pp.periodo_base_planta_id,
                pp.planta_generada_en,
                pp.estado,
                pp.activo,
                pp.observaciones,
                pp.creado_en,
                pp.actualizado_en,

                pb.nombre AS periodo_base_oferta_nombre,
                pb.anio AS periodo_base_oferta_anio,
                pb.semestre AS periodo_base_oferta_semestre,
                pl.nombre AS periodo_base_planta_nombre,

                (
                    SELECT COUNT(*)
                    FROM public.preperiodo_oferta po
                    WHERE po.preperiodo_id = pp.id
                ) AS lineas_oferta

            FROM public.preperiodos pp

            LEFT JOIN public.periodos pb
              ON pb.id = pp.periodo_base_oferta_id

            LEFT JOIN public.periodos pl
              ON pl.id = pp.periodo_base_planta_id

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
                pp.modo_inicio,
                pp.periodo_base_oferta_id,
                pp.periodo_base_planta_id,
                pp.planta_generada_en,
                pp.estado,
                pp.activo,
                pp.observaciones,
                pp.creado_en,
                pp.actualizado_en,

                pb.nombre AS periodo_base_oferta_nombre,
                pb.anio AS periodo_base_oferta_anio,
                pb.semestre AS periodo_base_oferta_semestre,
                pl.nombre AS periodo_base_planta_nombre

            FROM public.preperiodos pp

            LEFT JOIN public.periodos pb
              ON pb.id = pp.periodo_base_oferta_id

            LEFT JOIN public.periodos pl
              ON pl.id = pp.periodo_base_planta_id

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
        modo_inicio: str,
        periodo_base_oferta_id: Optional[int],
        observaciones: str,
    ) -> dict:
        return self._one(
            """
            INSERT INTO public.preperiodos (
                institucion_id,
                departamento_id,
                anio_objetivo,
                semestre_objetivo,
                modo_inicio,
                periodo_base_oferta_id,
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
                str(modo_inicio),
                (
                    int(periodo_base_oferta_id)
                    if periodo_base_oferta_id is not None
                    else None
                ),
                observaciones or None,
            ),
        )

    # ------------------------------------------------------------------
    # Comisiones planificadas
    # ------------------------------------------------------------------

    def same_semester_previous_year(
        self,
        anio_objetivo: int,
        semestre_objetivo: int,
    ) -> Optional[dict]:
        """Periodo real del mismo semestre del año inmediatamente anterior."""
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
            WHERE institucion_id = %s
              AND departamento_id = %s
              AND anio = %s
              AND semestre = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            (
                self.institution_id,
                self.department_id,
                int(anio_objetivo) - 1,
                int(semestre_objetivo),
            ),
        )

    def source_commissions(
        self,
        periodo_id: int,
    ) -> list[dict]:
        """Comisiones efectivamente activas del periodo usado como base."""
        return self._all(
            """
            SELECT
                c.id,
                c.periodo_id,
                c.materia_id,
                c.nombre_comision,
                c.turno,
                c.sede,
                c.modalidad,
                c.estado,
                c.materia_especifica,
                c.opcion_curricular_id,

                m.codigo AS codigo_principal,
                m.asignatura AS asignatura_principal

            FROM public.comisiones c

            LEFT JOIN public.materias m
              ON m.id = c.materia_id

            WHERE c.institucion_id = %s
              AND c.departamento_id = %s
              AND c.periodo_id = %s
              AND LOWER(
                    COALESCE(
                        NULLIF(BTRIM(c.estado), ''),
                        'Activa'
                    )
                  ) = 'activa'

            ORDER BY
                COALESCE(m.codigo, ''),
                COALESCE(m.asignatura, ''),
                c.nombre_comision,
                c.id
            """,
            (
                self.institution_id,
                self.department_id,
                int(periodo_id),
            ),
        )

    def source_comision_materias(
        self,
        comision_id: int,
    ) -> list[dict]:
        """Composicion certificada de una comision oficial."""
        return self._all(
            """
            SELECT
                cm.materia_id,
                cm.carrera_id_snapshot,
                cm.carrera_snapshot,
                cm.escuela_snapshot,
                cm.plan_version_snapshot,
                cm.anio_snapshot,
                cm.cuatrimestre_snapshot,
                cm.dictado_snapshot,
                cm.carga_semanal_snapshot,
                cm.carga_total_snapshot,
                cm.codigo_snapshot,
                cm.asignatura_snapshot,
                cm.origen

            FROM public.comision_materias cm

            JOIN public.comisiones c
              ON c.id = cm.comision_id
             AND c.institucion_id = cm.institucion_id
             AND c.departamento_id = cm.departamento_id

            WHERE cm.comision_id = %s
              AND cm.institucion_id = %s
              AND cm.departamento_id = %s

            ORDER BY cm.id
            """,
            (
                int(comision_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def basic_materia_snapshot(
        self,
        materia_id: int,
    ) -> Optional[dict]:
        """Fallback defensivo para comisiones historicas sin comision_materias."""
        return self._one(
            """
            SELECT
                m.id AS materia_id,
                NULL::bigint AS carrera_id_snapshot,
                NULL::text AS carrera_snapshot,
                NULL::text AS escuela_snapshot,
                NULL::text AS plan_version_snapshot,
                NULL::text AS anio_snapshot,
                NULL::text AS cuatrimestre_snapshot,
                NULL::text AS dictado_snapshot,
                NULL::text AS carga_semanal_snapshot,
                NULL::text AS carga_total_snapshot,
                m.codigo AS codigo_snapshot,
                m.asignatura AS asignatura_snapshot,
                'fallback_principal'::text AS origen
            FROM public.materias m
            WHERE m.id = %s
              AND m.institucion_id = %s
            LIMIT 1
            """,
            (
                int(materia_id),
                self.institution_id,
            ),
        )

    def get_planned_commission(
        self,
        preperiodo_id: int,
        preperiodo_comision_id: int,
    ) -> Optional[dict]:
        return self._one(
            """
            SELECT pc.*
            FROM public.preperiodo_comisiones pc

            JOIN public.preperiodos pp
              ON pp.id = pc.preperiodo_id

            WHERE pc.id = %s
              AND pc.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            """,
            (
                int(preperiodo_comision_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def create_planned_commission_manual(
        self,
        preperiodo_id: int,
        *,
        materia_id: int,
        nombre_comision: str,
        turno: str,
        sede: str,
        modalidad: str,
        materia_especifica: Optional[str],
        opcion_curricular_id: Optional[int],
        observaciones: str,
    ) -> Optional[dict]:
        return self._one(
            """
            INSERT INTO public.preperiodo_comisiones (
                preperiodo_id,
                materia_id,
                nombre_comision,
                turno,
                sede,
                modalidad,
                materia_especifica,
                opcion_curricular_id,
                origen,
                periodo_origen_id,
                comision_origen_id,
                observaciones
            )
            SELECT
                pp.id,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s,
                'manual',
                NULL,
                NULL,
                %s
            FROM public.preperiodos pp
            WHERE pp.id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND LOWER(COALESCE(pp.estado, '')) = 'borrador'
            RETURNING *
            """,
            (
                int(materia_id),
                str(nombre_comision).strip(),
                str(turno or "").strip() or None,
                str(sede or "").strip() or None,
                str(modalidad or "").strip() or None,
                (
                    str(materia_especifica).strip()
                    if materia_especifica
                    else None
                ),
                (
                    int(opcion_curricular_id)
                    if opcion_curricular_id is not None
                    else None
                ),
                str(observaciones or "").strip() or None,
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def update_planned_commission(
        self,
        preperiodo_id: int,
        preperiodo_comision_id: int,
        *,
        materia_id: int,
        nombre_comision: str,
        turno: str,
        sede: str,
        modalidad: str,
        materia_especifica: Optional[str],
        opcion_curricular_id: Optional[int],
        observaciones: str,
    ) -> Optional[dict]:
        return self._one(
            """
            UPDATE public.preperiodo_comisiones pc
            SET
                materia_id = %s,
                nombre_comision = %s,
                turno = %s,
                sede = %s,
                modalidad = %s,
                materia_especifica = %s,
                opcion_curricular_id = %s,
                observaciones = %s,
                actualizado_en = NOW()
            FROM public.preperiodos pp
            WHERE pc.id = %s
              AND pc.preperiodo_id = %s
              AND pp.id = pc.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND LOWER(COALESCE(pp.estado, '')) = 'borrador'
            RETURNING pc.*
            """,
            (
                int(materia_id),
                str(nombre_comision).strip(),
                str(turno or "").strip() or None,
                str(sede or "").strip() or None,
                str(modalidad or "").strip() or None,
                (
                    str(materia_especifica).strip()
                    if materia_especifica
                    else None
                ),
                (
                    int(opcion_curricular_id)
                    if opcion_curricular_id is not None
                    else None
                ),
                str(observaciones or "").strip() or None,
                int(preperiodo_comision_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def update_planned_commission_data(
        self,
        preperiodo_id: int,
        preperiodo_comision_id: int,
        *,
        nombre_comision: str,
        turno: str,
        sede: str,
        modalidad: str,
        observaciones: str,
    ) -> Optional[dict]:
        """Edición NO académica: no toca materia, opción curricular,
        materia específica ni vínculos."""
        return self._one(
            """
            UPDATE public.preperiodo_comisiones pc
            SET
                nombre_comision = %s,
                turno = %s,
                sede = %s,
                modalidad = %s,
                observaciones = %s,
                actualizado_en = NOW()
            FROM public.preperiodos pp
            WHERE pc.id = %s
              AND pc.preperiodo_id = %s
              AND pp.id = pc.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND LOWER(COALESCE(pp.estado, '')) = 'borrador'
            RETURNING pc.*
            """,
            (
                str(nombre_comision).strip(),
                str(turno or "").strip() or None,
                str(sede or "").strip() or None,
                str(modalidad or "").strip() or None,
                str(observaciones or "").strip() or None,
                int(preperiodo_comision_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def clear_planned_commission_materias(
        self,
        preperiodo_id: int,
        preperiodo_comision_id: int,
    ) -> int:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM public.preperiodo_comision_materias pcm
                USING
                    public.preperiodo_comisiones pc,
                    public.preperiodos pp
                WHERE pcm.preperiodo_comision_id = pc.id
                  AND pc.id = %s
                  AND pc.preperiodo_id = %s
                  AND pp.id = pc.preperiodo_id
                  AND pp.institucion_id = %s
                  AND pp.departamento_id = %s
                  AND pp.activo = true
                  AND LOWER(COALESCE(pp.estado, '')) = 'borrador'
                """,
                (
                    int(preperiodo_comision_id),
                    int(preperiodo_id),
                    self.institution_id,
                    self.department_id,
                ),
            )
            return int(cur.rowcount or 0)

    def delete_planned_commission(
        self,
        preperiodo_id: int,
        preperiodo_comision_id: int,
    ) -> Optional[dict]:
        return self._one(
            """
            DELETE FROM public.preperiodo_comisiones pc
            USING public.preperiodos pp
            WHERE pc.id = %s
              AND pc.preperiodo_id = %s
              AND pp.id = pc.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND LOWER(COALESCE(pp.estado, '')) = 'borrador'
            RETURNING pc.*
            """,
            (
                int(preperiodo_comision_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )
    def create_planned_commission_from_source(
        self,
        preperiodo_id: int,
        periodo_origen_id: int,
        source: dict,
    ) -> dict:
        return self._one(
            """
            INSERT INTO public.preperiodo_comisiones (
                preperiodo_id,
                materia_id,
                nombre_comision,
                turno,
                sede,
                modalidad,
                materia_especifica,
                opcion_curricular_id,
                origen,
                periodo_origen_id,
                comision_origen_id,
                observaciones
            )
            VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s,
                'periodo_anterior',
                %s, %s,
                NULL
            )
            RETURNING *
            """,
            (
                int(preperiodo_id),
                (
                    int(source["materia_id"])
                    if source.get("materia_id") is not None
                    else None
                ),
                str(source.get("nombre_comision") or "").strip(),
                source.get("turno"),
                source.get("sede"),
                source.get("modalidad"),
                source.get("materia_especifica"),
                (
                    int(source["opcion_curricular_id"])
                    if source.get("opcion_curricular_id") is not None
                    else None
                ),
                int(periodo_origen_id),
                int(source["id"]),
            ),
        )

    def insert_planned_commission_materia(
        self,
        preperiodo_comision_id: int,
        row: dict,
    ) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.preperiodo_comision_materias (
                    preperiodo_comision_id,
                    materia_id,
                    carrera_id_snapshot,
                    carrera_snapshot,
                    escuela_snapshot,
                    plan_version_snapshot,
                    anio_snapshot,
                    cuatrimestre_snapshot,
                    dictado_snapshot,
                    carga_semanal_snapshot,
                    carga_total_snapshot,
                    codigo_snapshot,
                    asignatura_snapshot,
                    origen
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT DO NOTHING
                """,
                (
                    int(preperiodo_comision_id),
                    (
                        int(row["materia_id"])
                        if row.get("materia_id") is not None
                        else None
                    ),
                    (
                        int(row["carrera_id_snapshot"])
                        if row.get("carrera_id_snapshot") is not None
                        else None
                    ),
                    row.get("carrera_snapshot"),
                    row.get("escuela_snapshot"),
                    row.get("plan_version_snapshot"),
                    row.get("anio_snapshot"),
                    row.get("cuatrimestre_snapshot"),
                    row.get("dictado_snapshot"),
                    row.get("carga_semanal_snapshot"),
                    row.get("carga_total_snapshot"),
                    row.get("codigo_snapshot"),
                    row.get("asignatura_snapshot"),
                    row.get("origen"),
                ),
            )

    def planned_commissions(
        self,
        preperiodo_id: int,
    ) -> list[dict]:
        return self._all(
            """
            SELECT
                pc.id,
                pc.preperiodo_id,
                pc.materia_id,
                pc.nombre_comision,
                pc.turno,
                pc.sede,
                pc.modalidad,
                pc.materia_especifica,
                pc.opcion_curricular_id,
                pc.origen,
                pc.periodo_origen_id,
                pc.comision_origen_id,
                pc.observaciones,
                pc.creado_en,
                pc.actualizado_en,

                m.codigo AS codigo_principal,
                m.asignatura AS asignatura_principal,

                p.nombre AS periodo_origen_nombre,
                p.anio AS periodo_origen_anio,
                p.semestre AS periodo_origen_semestre

            FROM public.preperiodo_comisiones pc

            JOIN public.preperiodos pp
              ON pp.id = pc.preperiodo_id

            LEFT JOIN public.materias m
              ON m.id = pc.materia_id

            LEFT JOIN public.periodos p
              ON p.id = pc.periodo_origen_id

            WHERE pc.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s

            ORDER BY
                COALESCE(m.codigo, ''),
                COALESCE(m.asignatura, ''),
                pc.nombre_comision,
                pc.id
            """,
            (
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def planned_commission_materias(
        self,
        preperiodo_id: int,
    ) -> list[dict]:
        return self._all(
            """
            SELECT
                pcm.id,
                pcm.preperiodo_comision_id,
                pcm.materia_id,
                pcm.carrera_id_snapshot,
                pcm.carrera_snapshot,
                pcm.escuela_snapshot,
                pcm.plan_version_snapshot,
                pcm.anio_snapshot,
                pcm.cuatrimestre_snapshot,
                pcm.dictado_snapshot,
                pcm.carga_semanal_snapshot,
                pcm.carga_total_snapshot,
                pcm.codigo_snapshot,
                pcm.asignatura_snapshot,
                pcm.origen

            FROM public.preperiodo_comision_materias pcm

            JOIN public.preperiodo_comisiones pc
              ON pc.id = pcm.preperiodo_comision_id

            JOIN public.preperiodos pp
              ON pp.id = pc.preperiodo_id

            WHERE pc.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s

            ORDER BY
                pcm.preperiodo_comision_id,
                pcm.id
            """,
            (
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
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

        ``comisiones_planificadas`` es una columna LEGACY (ver
        COMMENT ON COLUMN en 0004): aqui guarda, como dato historico,
        la cantidad de comisiones del periodo base. No se lee ni se
        edita; el valor visible se deriva de preperiodo_comisiones.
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

                -- comisiones_planificadas y alumnos_por_comision NO se
                -- leen de la columna legacy: el servicio los deriva de
                -- las comisiones planificadas reales
                -- (service._oferta_con_comisiones).
                po.docentes_proyectados,

                CASE
                    WHEN po.docentes_proyectados >= 1
                    THEN 'Cubierta'
                    ELSE 'Sin cobertura'
                END AS cobertura,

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
        ofertar: bool,
        observaciones: str,
    ) -> Optional[dict]:
        # comisiones_planificadas no se edita: se deriva de las
        # comisiones planificadas reales en el servicio.
        return self._one(
            """
            UPDATE public.preperiodo_oferta po
            SET
                matricula_estimada = %s,
                capacidad_comision = %s,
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
                bool(ofertar),
                observaciones or None,
                int(oferta_id),
                self.institution_id,
                self.department_id,
            ),
        )
    # ------------------------------------------------------------------
    # Planta docente (Bloque 1: planta base)
    # ------------------------------------------------------------------

    def period_designations(self, periodo_id: int) -> list[dict]:
        """Designaciones del departamento en el periodo indicado, con su
        estado y fechas. La vigencia real la decide el servicio con la
        regla oficial (estado + ``vigente_al_cierre_v269``)."""
        return self._all(
            """
            SELECT
                d.id,
                d.cuil,
                d.cargo,
                d.dedicacion,
                d.horas,
                d.tipo_designacion,
                d.ad_honorem,
                d.estado,
                COALESCE(d.funcion_no_docente, 0) AS funcion_no_docente,
                COALESCE(d.texto_funcion_no_docente, '')
                    AS texto_funcion_no_docente,
                COALESCE(d.numero_resolucion, '') AS numero_resolucion,
                d.fecha_desde,
                d.fecha_hasta,
                d.fecha_hasta_prevista,
                d.fecha_finalizacion_efectiva
            FROM public.designaciones d
            WHERE d.institucion_id = %s
              AND d.departamento_id = %s
              AND d.periodo_id = %s
              AND COALESCE(TRIM(d.cuil), '') <> ''
            ORDER BY d.id
            """,
            (
                self.institution_id,
                self.department_id,
                int(periodo_id),
            ),
        )

    def claim_planta_generation(
        self,
        preperiodo_id: int,
        periodo_base_planta_id: int,
    ) -> Optional[dict]:
        """Marca la planta como generada (una sola vez y solo en borrador).

        Devuelve None si el Preperiodo no es editable o la planta ya existe:
        el UPDATE condicional serializa generaciones concurrentes.
        """
        return self._one(
            """
            UPDATE public.preperiodos
            SET
                periodo_base_planta_id = %s,
                planta_generada_en = now(),
                actualizado_en = now()
            WHERE id = %s
              AND institucion_id = %s
              AND departamento_id = %s
              AND activo = true
              AND estado = 'borrador'
              AND planta_generada_en IS NULL
            RETURNING id, periodo_base_planta_id, planta_generada_en
            """,
            (
                int(periodo_base_planta_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def insert_planta_base(
        self,
        preperiodo_id: int,
        cuil: str,
        cuil_clave: str,
        nombre: str,
    ) -> dict:
        return self._one(
            """
            INSERT INTO public.preperiodo_planta (
                preperiodo_id,
                cuil,
                cuil_clave,
                nombre_snapshot,
                origen,
                en_planta
            )
            VALUES (%s, %s, %s, %s, 'base', true)
            RETURNING id
            """,
            (
                int(preperiodo_id),
                cuil,
                cuil_clave,
                nombre or None,
            ),
        )

    def insert_planta_designacion_base(
        self,
        planta_id: int,
        row: dict,
    ) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.preperiodo_planta_designaciones (
                    planta_id,
                    origen,
                    designacion_id,
                    cargo,
                    dedicacion,
                    horas,
                    tipo_designacion,
                    ad_honorem,
                    funcion_no_docente,
                    texto_funcion_no_docente,
                    numero_resolucion,
                    fecha_desde,
                    fecha_hasta,
                    fecha_hasta_prevista,
                    fecha_finalizacion_efectiva
                )
                VALUES (
                    %s, 'base', %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s
                )
                """,
                (
                    int(planta_id),
                    int(row["id"]),
                    row.get("cargo"),
                    row.get("dedicacion"),
                    row.get("horas"),
                    row.get("tipo_designacion"),
                    row.get("ad_honorem"),
                    bool(row.get("funcion_no_docente")),
                    row.get("texto_funcion_no_docente") or None,
                    row.get("numero_resolucion") or None,
                    row.get("fecha_desde"),
                    row.get("fecha_hasta"),
                    row.get("fecha_hasta_prevista"),
                    row.get("fecha_finalizacion_efectiva"),
                ),
            )

    def planta(self, preperiodo_id: int) -> list[dict]:
        return self._all(
            """
            SELECT
                pl.id,
                pl.preperiodo_id,
                pl.cuil,
                pl.cuil_clave,
                pl.nombre_snapshot,
                pl.origen,
                pl.en_planta,
                pl.tipo_alta,
                pl.departamento_origen_id,
                pl.departamento_origen_nombre,
                pl.observaciones,
                pl.preliminar_id,
                pr.apellido AS preliminar_apellido,
                pr.nombres AS preliminar_nombres,
                pr.email AS preliminar_email,
                pr.observaciones AS preliminar_observaciones
            FROM public.preperiodo_planta pl
            JOIN public.preperiodos pp
              ON pp.id = pl.preperiodo_id
            LEFT JOIN public.preperiodo_docentes_preliminares pr
              ON pr.id = pl.preliminar_id
            WHERE pl.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            ORDER BY
                LOWER(COALESCE(pl.nombre_snapshot, '')),
                pl.cuil_clave,
                pl.id
            """,
            (
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def planta_designaciones(self, preperiodo_id: int) -> list[dict]:
        return self._all(
            """
            SELECT
                pd.id,
                pd.planta_id,
                pd.origen,
                pd.designacion_id,
                pd.cargo,
                pd.dedicacion,
                pd.horas,
                pd.tipo_designacion,
                pd.ad_honorem,
                pd.funcion_no_docente,
                pd.texto_funcion_no_docente,
                pd.numero_resolucion,
                pd.fecha_desde,
                pd.fecha_hasta,
                pd.fecha_hasta_prevista,
                pd.fecha_finalizacion_efectiva,
                pd.cargo_proyectado,
                pd.dedicacion_proyectada,
                pd.horas_proyectadas,
                pd.tipo_designacion_proyectado
            FROM public.preperiodo_planta_designaciones pd
            JOIN public.preperiodo_planta pl
              ON pl.id = pd.planta_id
            JOIN public.preperiodos pp
              ON pp.id = pl.preperiodo_id
            WHERE pl.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            ORDER BY pd.planta_id, pd.id
            """,
            (
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def docentes_identidad(self) -> list[dict]:
        """Fichas maestras de la institución, la local primero
        (``DOCENTES_INST_V234_SQL`` de Comisiones, sin modificar)."""
        return self._all(
            DOCENTES_INST_V234_SQL,
            (self.institution_id, self.department_id),
        )

    # ------------------------------------------------------------------
    # Planta docente (Bloque 2: movimientos)
    # ------------------------------------------------------------------

    _PLANTA_COLS = """
                pl.id,
                pl.preperiodo_id,
                pl.cuil,
                pl.cuil_clave,
                pl.nombre_snapshot,
                pl.origen,
                pl.en_planta,
                pl.tipo_alta,
                pl.departamento_origen_id,
                pl.departamento_origen_nombre,
                pl.observaciones,
                pl.preliminar_id
    """

    def planta_row(self, preperiodo_id: int, planta_id: int) -> Optional[dict]:
        return self._one(
            f"""
            SELECT {self._PLANTA_COLS}
            FROM public.preperiodo_planta pl
            JOIN public.preperiodos pp
              ON pp.id = pl.preperiodo_id
            WHERE pl.id = %s
              AND pl.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            """,
            (
                int(planta_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def planta_row_by_clave(
        self,
        preperiodo_id: int,
        cuil_clave: str,
    ) -> Optional[dict]:
        return self._one(
            f"""
            SELECT {self._PLANTA_COLS}
            FROM public.preperiodo_planta pl
            JOIN public.preperiodos pp
              ON pp.id = pl.preperiodo_id
            WHERE pl.preperiodo_id = %s
              AND pl.cuil_clave = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            """,
            (
                int(preperiodo_id),
                cuil_clave,
                self.institution_id,
                self.department_id,
            ),
        )

    def set_en_planta(
        self,
        preperiodo_id: int,
        planta_id: int,
        *,
        actual: bool,
        nuevo: bool,
    ) -> Optional[dict]:
        """Cambia ``en_planta`` solo si el valor actual es el esperado y el
        Preperiodo sigue activo en borrador (serializa clics concurrentes)."""
        return self._one(
            """
            UPDATE public.preperiodo_planta pl
            SET
                en_planta = %s,
                actualizado_en = now()
            FROM public.preperiodos pp
            WHERE pl.id = %s
              AND pl.preperiodo_id = %s
              AND pl.en_planta = %s
              AND pp.id = pl.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND pp.estado = 'borrador'
            RETURNING pl.id, pl.origen, pl.en_planta
            """,
            (
                bool(nuevo),
                int(planta_id),
                int(preperiodo_id),
                bool(actual),
                self.institution_id,
                self.department_id,
            ),
        )

    def insert_planta_alta(
        self,
        preperiodo_id: int,
        *,
        cuil: str,
        cuil_clave: str,
        nombre: str,
        tipo_alta: str,
        departamento_origen_id: Optional[int],
        departamento_origen_nombre: Optional[str],
        observaciones: str,
        preliminar_id: Optional[int] = None,
    ) -> dict:
        return self._one(
            """
            INSERT INTO public.preperiodo_planta (
                preperiodo_id,
                cuil,
                cuil_clave,
                nombre_snapshot,
                origen,
                en_planta,
                tipo_alta,
                departamento_origen_id,
                departamento_origen_nombre,
                observaciones,
                preliminar_id
            )
            VALUES (%s, %s, %s, %s, 'alta', true, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                int(preperiodo_id),
                cuil,
                cuil_clave,
                nombre or None,
                tipo_alta,
                departamento_origen_id,
                departamento_origen_nombre,
                observaciones or None,
                preliminar_id,
            ),
        )

    def insert_planta_designacion_estimada(
        self,
        planta_id: int,
        *,
        cargo: str,
        dedicacion: str,
        horas: float,
        tipo_designacion: str,
    ) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.preperiodo_planta_designaciones (
                    planta_id,
                    origen,
                    cargo_proyectado,
                    dedicacion_proyectada,
                    horas_proyectadas,
                    tipo_designacion_proyectado
                )
                VALUES (%s, 'estimada', %s, %s, %s, %s)
                """,
                (int(planta_id), cargo, dedicacion, horas, tipo_designacion),
            )

    def planta_designacion(
        self,
        preperiodo_id: int,
        planta_designacion_id: int,
    ) -> Optional[dict]:
        return self._one(
            """
            SELECT
                pd.*,
                pl.en_planta,
                pl.origen AS planta_origen,
                pl.tipo_alta
            FROM public.preperiodo_planta_designaciones pd
            JOIN public.preperiodo_planta pl
              ON pl.id = pd.planta_id
            JOIN public.preperiodos pp
              ON pp.id = pl.preperiodo_id
            WHERE pd.id = %s
              AND pl.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            """,
            (
                int(planta_designacion_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def update_planta_designacion_proyectada(
        self,
        preperiodo_id: int,
        planta_designacion_id: int,
        *,
        cargo: Optional[str],
        dedicacion: Optional[str],
        horas: Optional[float],
        tipo_designacion: Optional[str],
    ) -> Optional[dict]:
        """Guarda el cambio proyectado (o la designación estimada). Solo si
        el docente integra la planta y el Preperiodo sigue en borrador."""
        return self._one(
            """
            UPDATE public.preperiodo_planta_designaciones pd
            SET
                cargo_proyectado = %s,
                dedicacion_proyectada = %s,
                horas_proyectadas = %s,
                tipo_designacion_proyectado = %s,
                actualizado_en = now()
            FROM public.preperiodo_planta pl, public.preperiodos pp
            WHERE pd.id = %s
              AND pl.id = pd.planta_id
              AND pl.preperiodo_id = %s
              AND pl.en_planta = true
              AND pp.id = pl.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND pp.estado = 'borrador'
            RETURNING pd.id
            """,
            (
                cargo,
                dedicacion,
                horas,
                tipo_designacion,
                int(planta_designacion_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    # --- candidatos (lecturas institucionales mínimas) -------------------

    def fichas_por_claves(self, claves: list[str]) -> list[dict]:
        if not claves:
            return []
        return self._all(
            """
            SELECT
                doc.id,
                doc.departamento_id,
                COALESCE(dep.nombre, 'Sin departamento') AS departamento,
                doc.cuil,
                regexp_replace(COALESCE(doc.cuil, ''), '[^0-9]', '', 'g') AS cuil_clave,
                CASE
                    WHEN COALESCE(TRIM(doc.apellido), '') <> ''
                      OR COALESCE(TRIM(doc.nombres), '') <> ''
                    THEN TRIM(CONCAT_WS(', ', NULLIF(TRIM(doc.apellido), ''),
                                        NULLIF(TRIM(doc.nombres), '')))
                    WHEN COALESCE(TRIM(doc.nombre), '') <> '' THEN TRIM(doc.nombre)
                    ELSE doc.cuil
                END AS nombre_completo,
                COALESCE(doc.estado, 'Activo') AS estado,
                COALESCE(doc.tipo_docente, 'Propio') AS tipo_docente
            FROM public.docentes doc
            LEFT JOIN public.departamentos dep
              ON dep.id = doc.departamento_id
            WHERE doc.institucion_id = %s
              AND regexp_replace(COALESCE(doc.cuil, ''), '[^0-9]', '', 'g') = ANY(%s)
            ORDER BY
                CASE WHEN doc.departamento_id = %s THEN 0 ELSE 1 END,
                doc.id DESC
            """,
            (self.institution_id, list(claves), self.department_id),
        )

    def designaciones_equivalentes_por_claves(
        self,
        claves: list[str],
        periodo_id: int,
        *,
        con_ficha: bool = False,
    ) -> list[dict]:
        """Designaciones de esos CUIL en el período equivalente (mismo año y
        semestre, o mismo nombre: ``condicion_periodo_equivalente_sql``) de
        todos los departamentos de la institución. ``con_ficha``: solo las de
        departamentos donde la persona tiene ficha docente (condición de la
        lectura institucional certificada ``DESIG_INST_V149_SQL``)."""
        if not claves:
            return []
        ficha = (
            """
              AND EXISTS (
                  SELECT 1 FROM public.docentes docx
                  WHERE docx.institucion_id = d.institucion_id
                    AND docx.departamento_id IS NOT DISTINCT FROM d.departamento_id
                    AND regexp_replace(COALESCE(docx.cuil, ''), '[^0-9]', '', 'g')
                        = regexp_replace(COALESCE(d.cuil, ''), '[^0-9]', '', 'g')
              )"""
            if con_ficha else ""
        )
        return self._all(
            f"""
            WITH pr AS (
                SELECT id, institucion_id, nombre, anio, semestre
                FROM public.periodos
                WHERE id = %s
                  AND institucion_id = %s
                LIMIT 1
            )
            SELECT
                d.id,
                d.departamento_id,
                COALESCE(dep.nombre, '') AS departamento,
                regexp_replace(COALESCE(d.cuil, ''), '[^0-9]', '', 'g') AS cuil_clave,
                d.cargo,
                d.dedicacion,
                d.horas,
                d.tipo_designacion,
                d.estado,
                COALESCE(d.funcion_no_docente, 0) AS funcion_no_docente,
                d.fecha_desde,
                d.fecha_hasta,
                d.fecha_hasta_prevista,
                d.fecha_finalizacion_efectiva,
                p.estado AS periodo_estado
            FROM public.designaciones d
            JOIN public.periodos p
              ON p.id = d.periodo_id
            JOIN pr
              ON {condicion_periodo_equivalente_sql('p', 'pr')}
            LEFT JOIN public.departamentos dep
              ON dep.id = d.departamento_id
            WHERE d.institucion_id = %s
              AND p.departamento_id IS NOT DISTINCT FROM d.departamento_id
              AND regexp_replace(COALESCE(d.cuil, ''), '[^0-9]', '', 'g') = ANY(%s)
              {ficha}
            ORDER BY dep.nombre, d.id
            """,
            (
                int(periodo_id),
                self.institution_id,
                self.institution_id,
                list(claves),
            ),
        )

    # ------------------------------------------------------------------
    # Planta docente (Bloque 3: docentes preliminares)
    # ------------------------------------------------------------------

    def preliminares(self, preperiodo_id: int) -> list[dict]:
        return self._all(
            """
            SELECT pr.*
            FROM public.preperiodo_docentes_preliminares pr
            JOIN public.preperiodos pp
              ON pp.id = pr.preperiodo_id
            WHERE pr.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            ORDER BY pr.id
            """,
            (int(preperiodo_id), self.institution_id, self.department_id),
        )

    def insert_preliminar(
        self,
        preperiodo_id: int,
        *,
        apellido: str,
        nombres: str,
        cuil: str,
        cuil_clave: str,
        email: Optional[str],
        observaciones: Optional[str],
    ) -> dict:
        return self._one(
            """
            INSERT INTO public.preperiodo_docentes_preliminares (
                preperiodo_id,
                apellido,
                nombres,
                cuil,
                cuil_clave,
                email,
                observaciones
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                int(preperiodo_id),
                apellido,
                nombres,
                cuil,
                cuil_clave,
                email or None,
                observaciones or None,
            ),
        )

    def update_preliminar(
        self,
        preperiodo_id: int,
        preliminar_id: int,
        *,
        apellido: str,
        nombres: str,
        cuil: str,
        cuil_clave: str,
        email: Optional[str],
        observaciones: Optional[str],
    ) -> Optional[dict]:
        """Actualiza la identidad preliminar (solo en borrador). Un cambio de
        CUIL se propaga a la fila de planta por la FK compuesta
        (ON UPDATE CASCADE), que respeta la unicidad de la planta."""
        return self._one(
            """
            UPDATE public.preperiodo_docentes_preliminares pr
            SET
                apellido = %s,
                nombres = %s,
                cuil = %s,
                cuil_clave = %s,
                email = %s,
                observaciones = %s,
                actualizado_en = now()
            FROM public.preperiodos pp
            WHERE pr.id = %s
              AND pr.preperiodo_id = %s
              AND pp.id = pr.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND pp.estado = 'borrador'
            RETURNING pr.id
            """,
            (
                apellido,
                nombres,
                cuil,
                cuil_clave,
                email or None,
                observaciones or None,
                int(preliminar_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def update_planta_identidad(
        self,
        preperiodo_id: int,
        planta_id: int,
        *,
        cuil: str,
        nombre: str,
        tipo_alta: str,
    ) -> Optional[dict]:
        """CUIL visible, nombre y tipo de identidad de una fila de Alta
        (``cuil_clave`` lo mantiene la FK del preliminar)."""
        return self._one(
            """
            UPDATE public.preperiodo_planta pl
            SET
                cuil = %s,
                nombre_snapshot = %s,
                tipo_alta = %s,
                actualizado_en = now()
            FROM public.preperiodos pp
            WHERE pl.id = %s
              AND pl.preperiodo_id = %s
              AND pl.origen = 'alta'
              AND pp.id = pl.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND pp.estado = 'borrador'
            RETURNING pl.id, pl.cuil_clave, pl.tipo_alta
            """,
            (
                cuil,
                nombre or None,
                tipo_alta,
                int(planta_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    def update_designacion_estimada(
        self,
        preperiodo_id: int,
        planta_id: int,
        *,
        cargo: str,
        dedicacion: str,
        horas: float,
        tipo_designacion: str,
    ) -> Optional[dict]:
        """Designación estimada de un Alta (también descartada: conserva sus
        datos). Solo en borrador."""
        return self._one(
            """
            UPDATE public.preperiodo_planta_designaciones pd
            SET
                cargo_proyectado = %s,
                dedicacion_proyectada = %s,
                horas_proyectadas = %s,
                tipo_designacion_proyectado = %s,
                actualizado_en = now()
            FROM public.preperiodo_planta pl, public.preperiodos pp
            WHERE pd.planta_id = %s
              AND pd.origen = 'estimada'
              AND pl.id = pd.planta_id
              AND pl.preperiodo_id = %s
              AND pp.id = pl.preperiodo_id
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND pp.activo = true
              AND pp.estado = 'borrador'
            RETURNING pd.id
            """,
            (
                cargo,
                dedicacion,
                horas,
                tipo_designacion,
                int(planta_id),
                int(preperiodo_id),
                self.institution_id,
                self.department_id,
            ),
        )

    # ------------------------------------------------------------------
    # Docencia proyectada (Bloque 4)
    # ------------------------------------------------------------------

    def lock_preperiodo_editable(self, preperiodo_id: int) -> Optional[dict]:
        """Bloquea la fila del Preperiodo si sigue activo en borrador: las
        escrituras de docencia quedan serializadas con cualquier cambio de
        estado concurrente."""
        return self._one(
            """
            SELECT id, anio_objetivo, semestre_objetivo, planta_generada_en
            FROM public.preperiodos
            WHERE id = %s
              AND institucion_id = %s
              AND departamento_id = %s
              AND activo = true
              AND estado = 'borrador'
            FOR UPDATE
            """,
            (int(preperiodo_id), self.institution_id, self.department_id),
        )

    def comision_real(self, comision_id: int) -> Optional[dict]:
        """Comisión real del departamento (procedencia histórica)."""
        return self._one(
            """
            SELECT c.id, c.periodo_id, c.nombre_comision, p.nombre AS periodo
            FROM public.comisiones c
            LEFT JOIN public.periodos p
              ON p.id = c.periodo_id
            WHERE c.id = %s
              AND c.institucion_id = %s
              AND c.departamento_id = %s
            """,
            (int(comision_id), self.institution_id, self.department_id),
        )

    def comisiones_reales(self, ids: list[int]) -> list[dict]:
        if not ids:
            return []
        return self._all(
            """
            SELECT c.id, c.nombre_comision, c.turno, c.sede, c.modalidad,
                   p.nombre AS periodo
            FROM public.comisiones c
            LEFT JOIN public.periodos p
              ON p.id = c.periodo_id
            WHERE c.id = ANY(%s)
              AND c.institucion_id = %s
              AND c.departamento_id = %s
            """,
            ([int(i) for i in ids], self.institution_id, self.department_id),
        )

    def materias_carga_semanal(self, ids: list[int]) -> dict[int, Any]:
        if not ids:
            return {}
        rows = self._all(
            """
            SELECT id, carga_semanal
            FROM public.materias
            WHERE id = ANY(%s)
              AND institucion_id = %s
            """,
            ([int(i) for i in ids], self.institution_id),
        )
        return {int(r["id"]): r["carga_semanal"] for r in rows}

    def _del_preperiodo(self, sql: str, preperiodo_id: int) -> list[dict]:
        return self._all(sql, (int(preperiodo_id), self.institution_id, self.department_id))

    _SCOPE_COMISION = """
            JOIN public.preperiodo_comisiones pc
              ON pc.id = {alias}.preperiodo_comision_id
            JOIN public.preperiodos pp
              ON pp.id = pc.preperiodo_id
            WHERE pc.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
    """

    def referencias(self, preperiodo_id: int) -> list[dict]:
        return self._del_preperiodo(
            "SELECT r.* FROM public.preperiodo_comision_referencias r"
            + self._SCOPE_COMISION.format(alias="r"),
            preperiodo_id,
        )

    def referencia_docentes(self, preperiodo_id: int) -> list[dict]:
        return self._del_preperiodo(
            "SELECT d.* FROM public.preperiodo_referencia_docentes d"
            + self._SCOPE_COMISION.format(alias="d")
            + " ORDER BY d.id",
            preperiodo_id,
        )

    def horarios(self, preperiodo_id: int) -> list[dict]:
        return self._del_preperiodo(
            "SELECT h.* FROM public.preperiodo_horarios h"
            + self._SCOPE_COMISION.format(alias="h")
            + " ORDER BY h.preperiodo_comision_id, h.dia, h.hora_inicio, h.id",
            preperiodo_id,
        )

    def asignaciones(self, preperiodo_id: int) -> list[dict]:
        return self._del_preperiodo(
            "SELECT a.* FROM public.preperiodo_asignaciones a"
            + self._SCOPE_COMISION.format(alias="a")
            + " ORDER BY a.preperiodo_comision_id, a.id",
            preperiodo_id,
        )

    def horarios_asignacion(self, preperiodo_id: int) -> list[dict]:
        return self._all(
            """
            SELECT ha.*, a.preperiodo_comision_id
            FROM public.preperiodo_horarios_asignacion ha
            JOIN public.preperiodo_asignaciones a
              ON a.id = ha.asignacion_id
            JOIN public.preperiodos pp
              ON pp.id = a.preperiodo_id
            WHERE a.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            ORDER BY ha.asignacion_id, ha.dia, ha.hora_inicio, ha.id
            """,
            (int(preperiodo_id), self.institution_id, self.department_id),
        )

    def upsert_referencia(
        self,
        preperiodo_comision_id: int,
        *,
        metodo: str,
        comision_historica_id: Optional[int],
        candidatos: int,
        correlation_id: Optional[str],
    ) -> None:
        """Crea la referencia o actualiza una SIN antecedente (ninguna /
        ambigua). Una referencia establecida nunca se reemplaza."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.preperiodo_comision_referencias (
                    preperiodo_comision_id, metodo, comision_historica_id,
                    candidatos, correlation_id
                )
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (preperiodo_comision_id) DO UPDATE
                SET metodo = EXCLUDED.metodo,
                    comision_historica_id = EXCLUDED.comision_historica_id,
                    candidatos = EXCLUDED.candidatos,
                    correlation_id = EXCLUDED.correlation_id,
                    actualizado_en = now()
                WHERE preperiodo_comision_referencias.metodo IN ('ninguna', 'ambigua')
                """,
                (
                    int(preperiodo_comision_id),
                    metodo,
                    comision_historica_id,
                    int(candidatos),
                    correlation_id,
                ),
            )

    def marcar_referencia(
        self,
        preperiodo_comision_id: int,
        *,
        horarios: bool = False,
        docentes: bool = False,
    ) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                UPDATE public.preperiodo_comision_referencias
                SET horarios_importados = horarios_importados OR %s,
                    docentes_importados = docentes_importados OR %s,
                    actualizado_en = now()
                WHERE preperiodo_comision_id = %s
                """,
                (bool(horarios), bool(docentes), int(preperiodo_comision_id)),
            )

    def insert_referencia_docente(self, preperiodo_comision_id: int, row: dict) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.preperiodo_referencia_docentes (
                    preperiodo_comision_id, cuil, cuil_clave, nombre, rol,
                    horas, asignacion_origen_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (preperiodo_comision_id, cuil_clave) DO NOTHING
                """,
                (
                    int(preperiodo_comision_id),
                    row.get("cuil"),
                    row["cuil_clave"],
                    row.get("nombre"),
                    row.get("rol"),
                    row.get("horas"),
                    row.get("asignacion_origen_id"),
                ),
            )

    def insert_horario(
        self,
        preperiodo_comision_id: int,
        *,
        dia: str,
        hora_inicio: str,
        hora_fin: str,
        horas: float,
        origen: str,
        horario_origen_id: Optional[int] = None,
        conflicto_ignorar: bool = False,
    ) -> Optional[dict]:
        """``conflicto_ignorar``: la importación histórica no duplica franjas
        (idempotente); el alta manual sí informa el duplicado."""
        sufijo = (
            " ON CONFLICT (preperiodo_comision_id, dia, hora_inicio, hora_fin) DO NOTHING"
            if conflicto_ignorar
            else ""
        )
        return self._one(
            """
            INSERT INTO public.preperiodo_horarios (
                preperiodo_comision_id, dia, hora_inicio, hora_fin, horas,
                origen, horario_origen_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """
            + sufijo
            + " RETURNING id",
            (
                int(preperiodo_comision_id),
                dia,
                hora_inicio,
                hora_fin,
                horas,
                origen,
                horario_origen_id,
            ),
        )

    def insert_horario_asignacion(
        self,
        asignacion_id: int,
        *,
        dia: str,
        hora_inicio: str,
        hora_fin: str,
        horas: float,
        origen: str,
        horario_origen_id: Optional[int] = None,
        conflicto_ignorar: bool = False,
    ) -> Optional[dict]:
        sufijo = (
            " ON CONFLICT (asignacion_id, dia, hora_inicio, hora_fin) DO NOTHING"
            if conflicto_ignorar
            else ""
        )
        return self._one(
            """
            INSERT INTO public.preperiodo_horarios_asignacion (
                asignacion_id, dia, hora_inicio, hora_fin, horas, origen,
                horario_origen_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """
            + sufijo
            + " RETURNING id",
            (
                int(asignacion_id),
                dia,
                hora_inicio,
                hora_fin,
                horas,
                origen,
                horario_origen_id,
            ),
        )

    def _tabla_horario(self, personalizado: bool) -> tuple[str, str]:
        if personalizado:
            return (
                "public.preperiodo_horarios_asignacion",
                """
                JOIN public.preperiodo_asignaciones a ON a.id = h.asignacion_id
                JOIN public.preperiodos pp ON pp.id = a.preperiodo_id
                WHERE h.id = %s AND a.preperiodo_id = %s
                """,
            )
        return (
            "public.preperiodo_horarios",
            """
            JOIN public.preperiodo_comisiones pc ON pc.id = h.preperiodo_comision_id
            JOIN public.preperiodos pp ON pp.id = pc.preperiodo_id
            WHERE h.id = %s AND pc.preperiodo_id = %s
            """,
        )

    def horario(self, preperiodo_id: int, horario_id: int, personalizado: bool) -> Optional[dict]:
        tabla, join = self._tabla_horario(personalizado)
        return self._one(
            f"SELECT h.* FROM {tabla} h {join}"
            " AND pp.institucion_id = %s AND pp.departamento_id = %s",
            (int(horario_id), int(preperiodo_id), self.institution_id, self.department_id),
        )

    def update_horario(
        self,
        horario_id: int,
        personalizado: bool,
        *,
        dia: str,
        hora_inicio: str,
        hora_fin: str,
        horas: float,
    ) -> Optional[dict]:
        """Editar un horario lo convierte en decisión del usuario
        (origen = manual); la procedencia histórica se conserva."""
        tabla = (
            "public.preperiodo_horarios_asignacion"
            if personalizado
            else "public.preperiodo_horarios"
        )
        return self._one(
            f"""
            UPDATE {tabla}
            SET dia = %s, hora_inicio = %s, hora_fin = %s, horas = %s,
                origen = 'manual', actualizado_en = now()
            WHERE id = %s
            RETURNING id
            """,
            (dia, hora_inicio, hora_fin, horas, int(horario_id)),
        )

    def delete_horario(self, horario_id: int, personalizado: bool) -> int:
        tabla = (
            "public.preperiodo_horarios_asignacion"
            if personalizado
            else "public.preperiodo_horarios"
        )
        with self.conn.cursor() as cur:
            cur.execute(f"DELETE FROM {tabla} WHERE id = %s", (int(horario_id),))
            return int(cur.rowcount or 0)

    def asignacion(self, preperiodo_id: int, asignacion_id: int) -> Optional[dict]:
        return self._one(
            """
            SELECT a.*, pl.en_planta, pl.origen AS planta_origen, pl.tipo_alta
            FROM public.preperiodo_asignaciones a
            JOIN public.preperiodo_planta pl
              ON pl.id = a.planta_id
            JOIN public.preperiodos pp
              ON pp.id = a.preperiodo_id
            WHERE a.id = %s
              AND a.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            """,
            (int(asignacion_id), int(preperiodo_id), self.institution_id, self.department_id),
        )

    def asignacion_por_par(self, preperiodo_comision_id: int, planta_id: int) -> Optional[dict]:
        return self._one(
            """
            SELECT *
            FROM public.preperiodo_asignaciones
            WHERE preperiodo_comision_id = %s
              AND planta_id = %s
            """,
            (int(preperiodo_comision_id), int(planta_id)),
        )

    def insert_asignacion(
        self,
        preperiodo_id: int,
        preperiodo_comision_id: int,
        planta_id: int,
        *,
        origen: str,
        asignacion_origen_id: Optional[int] = None,
        rol_elegido: Optional[str] = None,
        conflicto_ignorar: bool = False,
    ) -> Optional[dict]:
        sufijo = (
            " ON CONFLICT (preperiodo_comision_id, planta_id) DO NOTHING"
            if conflicto_ignorar
            else ""
        )
        return self._one(
            """
            INSERT INTO public.preperiodo_asignaciones (
                preperiodo_id, preperiodo_comision_id, planta_id, origen,
                asignacion_origen_id, rol_elegido
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            """
            + sufijo
            + " RETURNING id",
            (
                int(preperiodo_id),
                int(preperiodo_comision_id),
                int(planta_id),
                origen,
                asignacion_origen_id,
                rol_elegido,
            ),
        )

    def set_quitada(self, asignacion_id: int, *, actual: bool, nuevo: bool) -> Optional[dict]:
        return self._one(
            """
            UPDATE public.preperiodo_asignaciones
            SET quitada = %s,
                quitada_en = CASE WHEN %s THEN now() ELSE NULL END,
                actualizado_en = now()
            WHERE id = %s
              AND quitada = %s
            RETURNING id
            """,
            (bool(nuevo), bool(nuevo), int(asignacion_id), bool(actual)),
        )

    def set_rol_elegido(self, asignacion_id: int, rol: Optional[str]) -> Optional[dict]:
        return self._one(
            """
            UPDATE public.preperiodo_asignaciones
            SET rol_elegido = %s, actualizado_en = now()
            WHERE id = %s
            RETURNING id
            """,
            (rol, int(asignacion_id)),
        )

    # --- Recalculo del antecedente por cambio academico -----------------

    def referencia_historial(self, preperiodo_id: int) -> list[dict]:
        return self._del_preperiodo(
            "SELECT r.* FROM public.preperiodo_referencia_historial r"
            + self._SCOPE_COMISION.format(alias="r")
            + " ORDER BY r.preperiodo_comision_id, r.id",
            preperiodo_id,
        )

    def insert_referencia_historial(
        self,
        preperiodo_comision_id: int,
        referencia: dict,
        *,
        docentes: list[dict],
        horarios_retirados: int,
        asignaciones_retiradas: int,
        correlation_id: Optional[str],
    ) -> None:
        foto = [
            {
                "cuil": d.get("cuil"),
                "cuil_clave": d.get("cuil_clave"),
                "nombre": d.get("nombre"),
                "rol": d.get("rol"),
                "horas": float(d["horas"]) if d.get("horas") is not None else None,
                "asignacion_origen_id": (
                    int(d["asignacion_origen_id"])
                    if d.get("asignacion_origen_id") is not None
                    else None
                ),
            }
            for d in docentes
        ]
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.preperiodo_referencia_historial (
                    preperiodo_comision_id, motivo, metodo,
                    comision_historica_id, candidatos, docentes,
                    horarios_retirados, asignaciones_retiradas, generada_en,
                    correlation_id
                )
                VALUES (%s, 'cambio_academico', %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    int(preperiodo_comision_id),
                    referencia["metodo"],
                    referencia.get("comision_historica_id"),
                    int(referencia.get("candidatos") or 0),
                    Json(foto),
                    int(horarios_retirados),
                    int(asignaciones_retiradas),
                    referencia.get("generada_en"),
                    correlation_id,
                ),
            )

    def reemplazar_referencia(
        self,
        preperiodo_comision_id: int,
        *,
        metodo: str,
        comision_historica_id: Optional[int],
        candidatos: int,
        correlation_id: Optional[str],
    ) -> None:
        """Reemplazo EXPLICITO del antecedente (cambio academico): a
        diferencia de ``upsert_referencia``, pisa una referencia establecida
        y vuelve a habilitar la importacion de horarios y docentes."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                UPDATE public.preperiodo_comision_referencias
                SET metodo = %s,
                    comision_historica_id = %s,
                    candidatos = %s,
                    horarios_importados = false,
                    docentes_importados = false,
                    correlation_id = %s,
                    generada_en = now(),
                    actualizado_en = now()
                WHERE preperiodo_comision_id = %s
                """,
                (
                    metodo,
                    comision_historica_id,
                    int(candidatos),
                    correlation_id,
                    int(preperiodo_comision_id),
                ),
            )

    def delete_referencia_docentes(self, preperiodo_comision_id: int) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "DELETE FROM public.preperiodo_referencia_docentes"
                " WHERE preperiodo_comision_id = %s",
                (int(preperiodo_comision_id),),
            )

    def delete_horarios_historicos(self, preperiodo_comision_id: int) -> int:
        """Retira solo los horarios estimados AUTOMATICOS (copiados del
        antecedente y nunca editados). Los manuales se conservan."""
        with self.conn.cursor() as cur:
            cur.execute(
                "DELETE FROM public.preperiodo_horarios"
                " WHERE preperiodo_comision_id = %s AND origen = 'historico'",
                (int(preperiodo_comision_id),),
            )
            return int(cur.rowcount or 0)

    def cantidad_horarios(self, preperiodo_comision_id: int) -> int:
        fila = self._one(
            "SELECT COUNT(*) AS n FROM public.preperiodo_horarios"
            " WHERE preperiodo_comision_id = %s",
            (int(preperiodo_comision_id),),
        )
        return int(fila["n"]) if fila else 0

    def delete_asignaciones_automaticas(self, preperiodo_comision_id: int) -> int:
        """Retira solo las propuestas historicas que siguen siendo
        AUTOMATICAS: origen historico, nunca quitadas, sin rol elegido y
        sin horarios personalizados editados por el usuario. Una
        asignacion manual o con cualquier decision del usuario se conserva
        (una quitada sigue quitada)."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM public.preperiodo_asignaciones a
                WHERE a.preperiodo_comision_id = %s
                  AND a.origen = 'historico'
                  AND a.quitada = false
                  AND a.rol_elegido IS NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM public.preperiodo_horarios_asignacion ha
                      WHERE ha.asignacion_id = a.id
                        AND ha.origen = 'manual'
                  )
                """,
                (int(preperiodo_comision_id),),
            )
            return int(cur.rowcount or 0)

    # --- Investigacion / Extension vigentes (Bloque 6, solo lectura) ------

    _TABLAS_PROYECTO = {
        "investigacion": ("proyectos_investigacion", "investigacion_docente"),
        "extension": ("proyectos_extension", "extension_docente"),
    }

    def participaciones_origen(self, tipo: str, periodo_id: int) -> list[dict]:
        """Participaciones ACTIVAS del departamento en el período de origen,
        con las columnas que usa la renovación certificada
        (``copiar_investigacion_vigente_periodo`` /
        ``copiar_extension_vigente_periodo``). Una fila por participación: el
        nombre del docente se toma con LATERAL ... LIMIT 1 para que una ficha
        repetida no duplique la participación."""
        proyectos, asignaciones = self._TABLAS_PROYECTO[tipo]
        return self._all(
            f"""
            SELECT
                i.id,
                i.proyecto_id,
                i.cuil,
                regexp_replace(COALESCE(i.cuil, ''), '[^0-9]', '', 'g') AS cuil_clave,
                COALESCE(doc.docente, i.cuil) AS docente,
                COALESCE(i.rol, '') AS rol,
                i.horas_asignadas,
                i.anio_llamado,
                pr.fecha_inicio,
                pr.fecha_fin,
                COALESCE(pr.estado, 'Activo') AS estado_proyecto,
                COALESCE(pr.periodo_ejecucion, i.periodo_ejecucion, '') AS periodo_proyecto,
                COALESCE(NULLIF(pr.nombre_proyecto, ''), i.nombre_proyecto, '') AS nombre_proyecto,
                COALESCE(NULLIF(pr.codigo_proyecto, ''), i.codigo_proyecto, '') AS codigo_proyecto
            FROM public.{asignaciones} i
            LEFT JOIN public.{proyectos} pr
              ON pr.id = i.proyecto_id
             AND pr.institucion_id = i.institucion_id
            LEFT JOIN LATERAL (
                SELECT CASE
                           WHEN d.apellido IS NOT NULL AND d.nombres IS NOT NULL
                               THEN d.apellido || ', ' || d.nombres
                           ELSE d.nombre
                       END AS docente
                FROM public.docentes d
                WHERE d.institucion_id = i.institucion_id
                  AND d.departamento_id = i.departamento_id
                  AND d.cuil = i.cuil
                ORDER BY d.id
                LIMIT 1
            ) doc ON true
            WHERE i.periodo_id = %s
              AND i.institucion_id = %s
              AND i.departamento_id = %s
              AND COALESCE(i.estado_asignacion, 'Activa') = 'Activa'
            ORDER BY i.id
            """,
            (int(periodo_id), self.institution_id, self.department_id),
        )

    def proyectos_oficiales(self, tipo: str, ids: list[int]) -> list[dict]:
        """Proyectos oficiales de la institución: los creados por el
        departamento y los indicados (con participaciones locales)."""
        proyectos, _ = self._TABLAS_PROYECTO[tipo]
        return self._all(
            f"""
            SELECT
                pr.id,
                pr.nombre_proyecto,
                COALESCE(pr.codigo_proyecto, '') AS codigo_proyecto,
                COALESCE(pr.instituto_proyecto, '') AS instituto_proyecto,
                pr.anio_llamado,
                pr.fecha_inicio,
                pr.fecha_fin,
                COALESCE(pr.periodo_ejecucion, '') AS periodo_ejecucion,
                COALESCE(pr.estado, 'Activo') AS estado,
                pr.departamento_id AS departamento_creador_id,
                COALESCE(dep.nombre, '') AS departamento_creador
            FROM public.{proyectos} pr
            LEFT JOIN public.departamentos dep
              ON dep.id = pr.departamento_id
            WHERE pr.institucion_id = %s
              AND (pr.departamento_id = %s OR pr.id = ANY(%s))
            ORDER BY pr.nombre_proyecto, pr.id
            """,
            (self.institution_id, self.department_id, [int(i) for i in ids]),
        )

    def periodo_anterior_a(self, anio: int, semestre: int) -> Optional[dict]:
        """Período institucional inmediatamente ANTERIOR a (anio, semestre),
        con la regla certificada ``get_periodo_anterior_cronologico``
        (``anio < A OR (anio = A AND semestre < S)``, ``ORDER BY anio DESC,
        semestre DESC, id DESC``) en el ámbito del departamento. Estable
        respecto del objetivo: un período posterior nunca se elige."""
        return self._one(
            """
            SELECT id, nombre, anio, semestre, fecha_inicio, fecha_fin, estado
            FROM public.periodos
            WHERE institucion_id = %s
              AND departamento_id = %s
              AND ((anio < %s) OR (anio = %s AND semestre < %s))
            ORDER BY anio DESC, semestre DESC, id DESC
            LIMIT 1
            """,
            (self.institution_id, self.department_id, int(anio), int(anio), int(semestre)),
        )

    # --- Proyectos estimados (Bloque 7) -------------------------------

    _PROY_COLS = """
                pe.id, pe.preperiodo_id, pe.tipo, pe.nombre, pe.observaciones,
                pe.descartado, pe.descartado_en, pe.creado_en, pe.actualizado_en,
                pe.resolucion, pe.resolucion_modo, pe.resuelto_en,
                pe.proyecto_investigacion_id, pe.proyecto_extension_id, pe.vinculo_proyecto_id,
                pe.formalizacion_pendiente
    """

    def proyectos_estimados(self, preperiodo_id: int, tipo: Optional[str] = None) -> list[dict]:
        return self._all(
            f"""
            SELECT {self._PROY_COLS}
            FROM public.preperiodo_proyectos_estimados pe
            JOIN public.preperiodos pp ON pp.id = pe.preperiodo_id
            WHERE pe.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
              AND (%s::text IS NULL OR pe.tipo = %s::text)
            ORDER BY LOWER(pe.nombre), pe.id
            """,
            (int(preperiodo_id), self.institution_id, self.department_id, tipo, tipo),
        )

    def proyecto_estimado(self, preperiodo_id: int, proyecto_id: int,
                          *, for_update: bool = False) -> Optional[dict]:
        return self._one(
            f"""
            SELECT {self._PROY_COLS}
            FROM public.preperiodo_proyectos_estimados pe
            JOIN public.preperiodos pp ON pp.id = pe.preperiodo_id
            WHERE pe.id = %s
              AND pe.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            {"FOR UPDATE OF pe" if for_update else ""}
            """,
            (int(proyecto_id), int(preperiodo_id), self.institution_id, self.department_id),
        )

    def insert_proyecto_estimado(self, preperiodo_id: int, tipo: str, nombre: str,
                                 observaciones: str) -> dict:
        return self._one(
            """
            INSERT INTO public.preperiodo_proyectos_estimados
                (preperiodo_id, tipo, nombre, observaciones)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (int(preperiodo_id), tipo, nombre, observaciones),
        )

    def update_proyecto_estimado(self, proyecto_id: int, nombre: str, observaciones: str) -> Optional[dict]:
        return self._one(
            """
            UPDATE public.preperiodo_proyectos_estimados
            SET nombre = %s, observaciones = %s, actualizado_en = now()
            WHERE id = %s AND NOT descartado
            RETURNING id
            """,
            (nombre, observaciones, int(proyecto_id)),
        )

    def set_proyecto_descartado(self, proyecto_id: int, *, actual: bool, nuevo: bool) -> Optional[dict]:
        return self._one(
            """
            UPDATE public.preperiodo_proyectos_estimados
            SET descartado = %s,
                descartado_en = CASE WHEN %s THEN now() ELSE NULL END,
                actualizado_en = now()
            WHERE id = %s AND descartado = %s
            RETURNING id
            """,
            (nuevo, nuevo, int(proyecto_id), actual),
        )

    def set_resolucion(self, proyecto_id: int, *, actual: str, nueva: str, modo: Optional[str] = None,
                       proyecto_oficial_id: Optional[int] = None, tipo: Optional[str] = None) -> Optional[dict]:
        """Cambio de resolución con guarda optimista sobre el estado actual.
        Con ``proyecto_oficial_id`` se escribe la FK de la tabla oficial del
        TIPO (la otra queda NULL) y el id de trazabilidad."""
        inv = proyecto_oficial_id if tipo == "investigacion" else None
        ext = proyecto_oficial_id if tipo == "extension" else None
        return self._one(
            """
            UPDATE public.preperiodo_proyectos_estimados
            SET resolucion = %s,
                resolucion_modo = %s,
                resuelto_en = CASE WHEN %s = 'pendiente' THEN NULL ELSE now() END,
                proyecto_investigacion_id = %s,
                proyecto_extension_id = %s,
                vinculo_proyecto_id = %s,
                formalizacion_pendiente = NULL,
                actualizado_en = now()
            WHERE id = %s AND resolucion = %s
            RETURNING id
            """,
            (nueva, modo, nueva, inv, ext, proyecto_oficial_id, int(proyecto_id), actual),
        )

    def set_formalizacion_pendiente(self, proyecto_id: int, intento: Optional[dict], *,
                                    habia: bool) -> Optional[dict]:
        """Registra (``intento``) o limpia (``None``) la formalización en curso,
        con guarda optimista sobre su presencia actual."""
        return self._one(
            """
            UPDATE public.preperiodo_proyectos_estimados
            SET formalizacion_pendiente = %s,
                actualizado_en = now()
            WHERE id = %s AND resolucion = 'pendiente'
              AND (formalizacion_pendiente IS NOT NULL) = %s
            RETURNING id
            """,
            (Json(intento) if intento is not None else None, int(proyecto_id), bool(habia)),
        )

    def proyecto_oficial_por_identidad(self, tipo: str, codigo: str, nombre: str,
                                       inicio: Any, fin: Any) -> Optional[int]:
        """Id del proyecto oficial que el writer certificado de alta
        consideraría "el mismo" (su propia regla de duplicado: código, o nombre
        + fechas si no hay código). Usa las consultas del módulo oficial."""
        from extension import repository as XQ
        from investigacion import repository as IQ
        q = IQ if tipo == "investigacion" else XQ
        with self.conn.cursor() as cur:
            if str(codigo or "").strip():
                cur.execute(q.DUP_CODIGO_SQL, [str(codigo).strip(), self.institution_id])
            else:
                cur.execute(q.DUP_NOMBRE_FECHAS_SQL,
                            [str(nombre or "").strip(), str(inicio), str(fin), self.institution_id])
            fila = cur.fetchone()
        if not fila:
            return None
        return int(fila["id"] if isinstance(fila, dict) else fila[0])

    def integridad(self, preperiodo_id: int) -> dict[str, list[dict]]:
        """Verificación ESTRUCTURAL (Bloque 10, solo lectura): datos que las
        restricciones deberían impedir pero que pueden venir de datos antiguos
        o de migraciones. Cada lista vacía = sin hallazgos."""
        pid = int(preperiodo_id)
        out: dict[str, list[dict]] = {}
        out["identidad_invalida"] = self._all(
            """
            SELECT pl.id AS planta_id, COALESCE(pl.nombre_snapshot, '') AS nombre
            FROM public.preperiodo_planta pl
            WHERE pl.preperiodo_id = %s AND COALESCE(pl.tipo_alta, '') <> 'nuevo'
              AND COALESCE(pl.cuil_clave, '') !~ '^[0-9]{11}$'
            ORDER BY pl.id
            """,
            (pid,),
        )
        out["ficha_inexistente"] = self._all(
            """
            SELECT pl.id AS planta_id, COALESCE(pl.nombre_snapshot, '') AS nombre, pl.cuil
            FROM public.preperiodo_planta pl
            JOIN public.preperiodos pp ON pp.id = pl.preperiodo_id
            WHERE pl.preperiodo_id = %s AND COALESCE(pl.tipo_alta, '') <> 'nuevo'
              AND pl.cuil_clave ~ '^[0-9]{11}$'
              AND NOT EXISTS (
                  SELECT 1 FROM public.docentes d
                  WHERE d.institucion_id = pp.institucion_id
                    AND regexp_replace(COALESCE(d.cuil, ''), '[^0-9]', '', 'g') = pl.cuil_clave)
            ORDER BY pl.id
            """,
            (pid,),
        )
        out["preliminar_inconsistente"] = self._all(
            """
            SELECT pl.id AS planta_id, COALESCE(pl.nombre_snapshot, '') AS nombre
            FROM public.preperiodo_planta pl
            LEFT JOIN public.preperiodo_docentes_preliminares pre ON pre.id = pl.preliminar_id
            WHERE pl.preperiodo_id = %s
              AND ((pl.tipo_alta = 'nuevo' AND pl.preliminar_id IS NULL)
                   OR (pl.preliminar_id IS NOT NULL
                       AND (pre.id IS NULL OR pre.preperiodo_id <> pl.preperiodo_id
                            OR pre.cuil_clave IS DISTINCT FROM pl.cuil_clave)))
            ORDER BY pl.id
            """,
            (pid,),
        )
        out["asignacion_cruzada"] = self._all(
            """
            SELECT a.id AS asignacion_id
            FROM public.preperiodo_asignaciones a
            LEFT JOIN public.preperiodo_planta pl ON pl.id = a.planta_id
            LEFT JOIN public.preperiodo_comisiones c ON c.id = a.preperiodo_comision_id
            WHERE a.preperiodo_id = %s
              AND (pl.preperiodo_id IS DISTINCT FROM a.preperiodo_id
                   OR c.preperiodo_id IS DISTINCT FROM a.preperiodo_id)
            ORDER BY a.id
            """,
            (pid,),
        )
        out["participante_cruzado"] = self._all(
            """
            SELECT x.id AS participante_id
            FROM public.preperiodo_proyecto_participantes x
            LEFT JOIN public.preperiodo_planta pl ON pl.id = x.planta_id
            LEFT JOIN public.preperiodo_proyectos_estimados pe ON pe.id = x.proyecto_estimado_id
            WHERE x.preperiodo_id = %s
              AND (pl.preperiodo_id IS DISTINCT FROM x.preperiodo_id
                   OR pe.preperiodo_id IS DISTINCT FROM x.preperiodo_id)
            ORDER BY x.id
            """,
            (pid,),
        )
        out["constraint_no_validada"] = self._all(
            """
            SELECT conrelid::regclass::text AS tabla, conname AS restriccion
            FROM pg_constraint
            WHERE NOT convalidated
              AND (conrelid::regclass::text LIKE 'preperiodo%%' OR conrelid::regclass::text LIKE 'public.preperiodo%%')
            ORDER BY 1, 2
            """,
        )
        return out

    def proyecto_oficial(self, tipo: str, proyecto_id: int) -> Optional[dict]:
        """Proyecto oficial del TIPO en la institución (catálogo institucional:
        un proyecto oficial está disponible para todos los departamentos)."""
        proyectos, _ = self._TABLAS_PROYECTO[tipo]
        return self._one(
            f"""
            SELECT pr.id, pr.nombre_proyecto, COALESCE(pr.codigo_proyecto, '') AS codigo_proyecto,
                   COALESCE(pr.instituto_proyecto, '') AS instituto_proyecto, pr.anio_llamado,
                   pr.fecha_inicio, pr.fecha_fin, COALESCE(pr.estado, 'Activo') AS estado,
                   pr.departamento_id AS departamento_creador_id,
                   COALESCE(dep.nombre, '') AS departamento_creador
            FROM public.{proyectos} pr
            LEFT JOIN public.departamentos dep ON dep.id = pr.departamento_id
            WHERE pr.id = %s AND pr.institucion_id = %s
            """,
            (int(proyecto_id), self.institution_id),
        )

    def proyectos_oficiales_por_id(self, tipo: str, ids: list[int]) -> dict[int, dict]:
        if not ids:
            return {}
        proyectos, _ = self._TABLAS_PROYECTO[tipo]
        filas = self._all(
            f"""
            SELECT pr.id, pr.nombre_proyecto, COALESCE(pr.codigo_proyecto, '') AS codigo_proyecto,
                   COALESCE(pr.instituto_proyecto, '') AS instituto_proyecto, pr.anio_llamado,
                   pr.fecha_inicio, pr.fecha_fin, COALESCE(pr.estado, 'Activo') AS estado,
                   COALESCE(dep.nombre, '') AS departamento_creador
            FROM public.{proyectos} pr
            LEFT JOIN public.departamentos dep ON dep.id = pr.departamento_id
            WHERE pr.institucion_id = %s AND pr.id = ANY(%s)
            """,
            (self.institution_id, [int(i) for i in ids]),
        )
        return {int(f["id"]): f for f in filas}

    def buscar_proyectos_oficiales(self, tipo: str, texto: str, limite: int = 30) -> list[dict]:
        """Búsqueda EXPLÍCITA por código o nombre en el catálogo oficial del
        TIPO de la institución (nunca autovincula)."""
        proyectos, _ = self._TABLAS_PROYECTO[tipo]
        patron = "%" + texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return self._all(
            f"""
            SELECT pr.id, pr.nombre_proyecto, COALESCE(pr.codigo_proyecto, '') AS codigo_proyecto,
                   COALESCE(pr.instituto_proyecto, '') AS instituto_proyecto, pr.anio_llamado,
                   pr.fecha_inicio, pr.fecha_fin, COALESCE(pr.estado, 'Activo') AS estado,
                   COALESCE(dep.nombre, '') AS departamento_creador
            FROM public.{proyectos} pr
            LEFT JOIN public.departamentos dep ON dep.id = pr.departamento_id
            WHERE pr.institucion_id = %s
              AND (COALESCE(pr.codigo_proyecto, '') ILIKE %s OR COALESCE(pr.nombre_proyecto, '') ILIKE %s)
            ORDER BY (UPPER(TRIM(COALESCE(pr.codigo_proyecto, ''))) = UPPER(TRIM(%s))) DESC,
                     pr.nombre_proyecto, pr.id
            LIMIT %s
            """,
            (self.institution_id, patron, patron, texto, int(limite)),
        )

    def actos_proyectos(self, tipo: str, ids: list[int]) -> dict[int, list[dict]]:
        """Actos del repositorio de Resoluciones y respaldos vinculados a esos
        proyectos (vínculo certificado ``documentos_respaldo_proyectos``)."""
        if not ids:
            return {}
        filas = self._all(
            """
            SELECT l.proyecto_id, d.id, d.tipo_documento, COALESCE(d.numero, '') AS numero, d.fecha,
                   COALESCE(NULLIF(TRIM(d.dependencia_nombre), ''), '') AS dependencia_emisora,
                   COALESCE(d.titulo, '') AS titulo
            FROM public.documentos_respaldo_proyectos l
            JOIN public.documentos_respaldo d ON d.id = l.documento_id AND d.institucion_id = l.institucion_id
            WHERE l.institucion_id = %s AND l.departamento_id = %s
              AND LOWER(TRIM(l.proyecto_tipo)) = %s AND l.proyecto_id = ANY(%s)
            ORDER BY d.fecha DESC NULLS LAST, d.id DESC
            """,
            (self.institution_id, self.department_id, tipo, [int(i) for i in ids]),
        )
        out: dict[int, list[dict]] = {}
        for f in filas:
            out.setdefault(int(f.pop("proyecto_id")), []).append(f)
        return out

    def periodo_real_objetivo(self, anio: int, semestre: int) -> Optional[dict]:
        """Período REAL del departamento para el objetivo (puede no existir)."""
        return self._one(
            """
            SELECT id, nombre, anio, semestre, estado
            FROM public.periodos
            WHERE institucion_id = %s AND departamento_id = %s AND anio = %s AND semestre = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            (self.institution_id, self.department_id, int(anio), int(semestre)),
        )

    def horas_oficiales_proyectos(self, tipo: str, ids: list[int], periodo_id: int) -> dict[tuple[int, str], float]:
        """Horas OFICIALES activas por (proyecto, clave CUIL) en el período real
        del departamento (solo para mostrar "Oficial" junto a lo planificado)."""
        if not ids:
            return {}
        _, asignaciones = self._TABLAS_PROYECTO[tipo]
        filas = self._all(
            f"""
            SELECT proyecto_id, regexp_replace(COALESCE(cuil, ''), '[^0-9]', '', 'g') AS cuil_clave,
                   SUM(COALESCE(horas_asignadas, 0)) AS horas
            FROM public.{asignaciones}
            WHERE institucion_id = %s AND departamento_id = %s AND periodo_id = %s
              AND proyecto_id = ANY(%s) AND COALESCE(estado_asignacion, 'Activa') = 'Activa'
            GROUP BY 1, 2
            """,
            (self.institution_id, self.department_id, int(periodo_id), [int(i) for i in ids]),
        )
        return {(int(f["proyecto_id"]), f["cuil_clave"]): round(float(f["horas"] or 0), 2) for f in filas}

    _PART_COLS = """
                pa.id, pa.preperiodo_id, pa.proyecto_estimado_id, pa.planta_id,
                pa.horas_estimadas, pa.quitada, pa.quitada_en, pa.creado_en,
                pe.tipo, pe.nombre AS proyecto_nombre, pe.descartado AS proyecto_descartado,
                pl.en_planta, pl.origen AS planta_origen, pl.tipo_alta,
                pl.cuil, pl.nombre_snapshot, pl.departamento_origen_nombre
    """

    def participantes_estimados(self, preperiodo_id: int) -> list[dict]:
        return self._all(
            f"""
            SELECT {self._PART_COLS}
            FROM public.preperiodo_proyecto_participantes pa
            JOIN public.preperiodo_proyectos_estimados pe
              ON pe.id = pa.proyecto_estimado_id AND pe.preperiodo_id = pa.preperiodo_id
            JOIN public.preperiodo_planta pl
              ON pl.id = pa.planta_id AND pl.preperiodo_id = pa.preperiodo_id
            JOIN public.preperiodos pp ON pp.id = pa.preperiodo_id
            WHERE pa.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            ORDER BY LOWER(COALESCE(pl.nombre_snapshot, '')), pa.id
            """,
            (int(preperiodo_id), self.institution_id, self.department_id),
        )

    def participante_estimado(self, preperiodo_id: int, participante_id: int,
                              *, for_update: bool = False) -> Optional[dict]:
        return self._one(
            f"""
            SELECT {self._PART_COLS}
            FROM public.preperiodo_proyecto_participantes pa
            JOIN public.preperiodo_proyectos_estimados pe
              ON pe.id = pa.proyecto_estimado_id AND pe.preperiodo_id = pa.preperiodo_id
            JOIN public.preperiodo_planta pl
              ON pl.id = pa.planta_id AND pl.preperiodo_id = pa.preperiodo_id
            JOIN public.preperiodos pp ON pp.id = pa.preperiodo_id
            WHERE pa.id = %s
              AND pa.preperiodo_id = %s
              AND pp.institucion_id = %s
              AND pp.departamento_id = %s
            {"FOR UPDATE OF pa" if for_update else ""}
            """,
            (int(participante_id), int(preperiodo_id), self.institution_id, self.department_id),
        )

    def participante_por_par(self, proyecto_id: int, planta_id: int) -> Optional[dict]:
        return self._one(
            """
            SELECT id, quitada
            FROM public.preperiodo_proyecto_participantes
            WHERE proyecto_estimado_id = %s AND planta_id = %s
            """,
            (int(proyecto_id), int(planta_id)),
        )

    def insert_participante_estimado(self, preperiodo_id: int, proyecto_id: int, planta_id: int,
                                     horas: float) -> dict:
        return self._one(
            """
            INSERT INTO public.preperiodo_proyecto_participantes
                (preperiodo_id, proyecto_estimado_id, planta_id, horas_estimadas)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (int(preperiodo_id), int(proyecto_id), int(planta_id), horas),
        )

    def update_horas_participante(self, participante_id: int, horas: float) -> Optional[dict]:
        return self._one(
            """
            UPDATE public.preperiodo_proyecto_participantes
            SET horas_estimadas = %s, actualizado_en = now()
            WHERE id = %s
            RETURNING id
            """,
            (horas, int(participante_id)),
        )

    def set_participante_quitado(self, participante_id: int, *, actual: bool, nuevo: bool) -> Optional[dict]:
        return self._one(
            """
            UPDATE public.preperiodo_proyecto_participantes
            SET quitada = %s,
                quitada_en = CASE WHEN %s THEN now() ELSE NULL END,
                actualizado_en = now()
            WHERE id = %s AND quitada = %s
            RETURNING id
            """,
            (nuevo, nuevo, int(participante_id), actual),
        )


    # --- Consolidación institucional (Bloque 8, solo lectura) ----------

    def preperiodos_mismo_objetivo(self, anio: int, semestre: int) -> list[dict]:
        """Preperíodos de la MISMA institución con el mismo objetivo, de
        cualquier departamento (la capa institucional filtra los relevantes).
        Solo datos de identificación: nada administrativo extra."""
        return self._all(
            """
            SELECT pp.id, pp.departamento_id, COALESCE(dep.nombre, '') AS departamento,
                   pp.anio_objetivo, pp.semestre_objetivo, pp.estado, pp.activo,
                   pp.planta_generada_en
            FROM public.preperiodos pp
            LEFT JOIN public.departamentos dep
              ON dep.id = pp.departamento_id
            WHERE pp.institucion_id = %s
              AND pp.anio_objetivo = %s
              AND pp.semestre_objetivo = %s
            ORDER BY pp.departamento_id, pp.id
            """,
            (self.institution_id, int(anio), int(semestre)),
        )

    def departamentos_institucion(self) -> dict[int, str]:
        return {
            int(r["id"]): r["nombre"] or ""
            for r in self._all(
                "SELECT id, nombre FROM public.departamentos WHERE institucion_id = %s",
                (self.institution_id,),
            )
        }

    def participaciones_institucionales(self, tipo: str, claves: list[str], periodo_id: int) -> list[dict]:
        """Participaciones ACTIVAS de esos CUIL en el período equivalente al
        de origen, en TODOS los departamentos (como la rama
        ``todos_departamentos`` certificada), con las columnas que usa la
        renovación certificada. Una fila por participación."""
        if not claves:
            return []
        proyectos, asignaciones = self._TABLAS_PROYECTO[tipo]
        return self._all(
            f"""
            WITH pr AS (
                SELECT id, institucion_id, nombre, anio, semestre
                FROM public.periodos
                WHERE id = %s AND institucion_id = %s
                LIMIT 1
            )
            SELECT
                i.id,
                i.proyecto_id,
                i.cuil,
                regexp_replace(COALESCE(i.cuil, ''), '[^0-9]', '', 'g') AS cuil_clave,
                i.departamento_id,
                COALESCE(i.rol, '') AS rol,
                i.horas_asignadas,
                i.anio_llamado,
                p2.fecha_inicio,
                p2.fecha_fin,
                COALESCE(p2.estado, 'Activo') AS estado_proyecto,
                COALESCE(p2.periodo_ejecucion, i.periodo_ejecucion, '') AS periodo_proyecto,
                COALESCE(NULLIF(p2.nombre_proyecto, ''), i.nombre_proyecto, '') AS nombre_proyecto,
                COALESCE(NULLIF(p2.codigo_proyecto, ''), i.codigo_proyecto, '') AS codigo_proyecto
            FROM public.{asignaciones} i
            JOIN public.periodos p
              ON p.id = i.periodo_id
             AND p.departamento_id IS NOT DISTINCT FROM i.departamento_id
            JOIN pr
              ON {condicion_periodo_equivalente_sql('p', 'pr')}
            LEFT JOIN public.{proyectos} p2
              ON p2.id = i.proyecto_id
             AND p2.institucion_id = i.institucion_id
            WHERE i.institucion_id = %s
              AND COALESCE(i.estado_asignacion, 'Activa') = 'Activa'
              AND regexp_replace(COALESCE(i.cuil, ''), '[^0-9]', '', 'g') = ANY(%s)
            ORDER BY i.id
            """,
            (int(periodo_id), self.institution_id, self.institution_id, list(claves)),
        )
