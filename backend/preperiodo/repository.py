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
                pp.estado,
                pp.activo,
                pp.observaciones,
                pp.creado_en,
                pp.actualizado_en,

                pb.nombre AS periodo_base_oferta_nombre,
                pb.anio AS periodo_base_oferta_anio,
                pb.semestre AS periodo_base_oferta_semestre,

                (
                    SELECT COUNT(*)
                    FROM public.preperiodo_oferta po
                    WHERE po.preperiodo_id = pp.id
                ) AS lineas_oferta

            FROM public.preperiodos pp

            LEFT JOIN public.periodos pb
              ON pb.id = pp.periodo_base_oferta_id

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
                pp.estado,
                pp.activo,
                pp.observaciones,
                pp.creado_en,
                pp.actualizado_en,

                pb.nombre AS periodo_base_oferta_nombre,
                pb.anio AS periodo_base_oferta_anio,
                pb.semestre AS periodo_base_oferta_semestre

            FROM public.preperiodos pp

            LEFT JOIN public.periodos pb
              ON pb.id = pp.periodo_base_oferta_id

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