-- DEPTIT NEXT
-- Preperiodo: proyectos ESTIMADOS de Investigacion y Extension (Bloque 7
-- de feat-preperiodo-planta).
--
-- Hipotesis de planificacion del periodo objetivo: NO son proyectos
-- oficiales y nunca se escriben en proyectos_investigacion /
-- proyectos_extension ni en sus tablas de participantes.
--
-- Reglas del modelo:
--   * Una estructura comun discriminada por tipo ('investigacion' /
--     'extension'). La institucion y el departamento salen del Preperiodo
--     (preperiodos.institucion_id / departamento_id), como en las demas
--     tablas preperiodo_*: no se repiten aca.
--   * Participantes por planta_id (sobreviven a la vinculacion de un
--     preliminar), sin copia del CUIL. FKs compuestas con preperiodo_id:
--     un participante no puede mezclar proyecto y docente de Preperiodos
--     distintos.
--   * Solo se guardan decisiones del usuario: proyecto, nombre,
--     observaciones, descarte, participantes, horas estimadas y "quitada".
--     Activa = proyecto no descartado + docente en planta + no quitada: la
--     inactividad por Baja / Alta descartada se deriva de
--     preperiodo_planta.en_planta. No se guardan cargas, capacidad ni
--     totales.
--   * "descartado" es una decision de PLANIFICACION; la resolucion formal
--     (aprobado / no aprobado / formalizado) queda para el Bloque 9 como un
--     dato aparte.
--
-- Incremental e idempotente. ASCII. No modifica tablas oficiales.


-- ---------------------------------------------------------------------
-- Proyectos estimados
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_proyectos_estimados_id_seq
    AS bigint START WITH 1 INCREMENT BY 1 NO MINVALUE NO MAXVALUE CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_proyectos_estimados (
    id bigint
        DEFAULT nextval('public.preperiodo_proyectos_estimados_id_seq'::regclass)
        NOT NULL,
    preperiodo_id bigint NOT NULL,
    tipo text NOT NULL,
    nombre text NOT NULL,
    observaciones text DEFAULT '' NOT NULL,
    descartado boolean DEFAULT false NOT NULL,
    descartado_en timestamp with time zone,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_proyectos_estimados_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_proyectos_estimados_preperiodo_fkey
        FOREIGN KEY (preperiodo_id)
        REFERENCES public.preperiodos(id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_proyectos_estimados_tipo_check
        CHECK (tipo IN ('investigacion', 'extension')),
    CONSTRAINT preperiodo_proyectos_estimados_nombre_check
        CHECK (BTRIM(nombre) <> '' AND char_length(nombre) <= 300),
    CONSTRAINT preperiodo_proyectos_estimados_observaciones_check
        CHECK (char_length(observaciones) <= 2000),
    CONSTRAINT preperiodo_proyectos_estimados_descartado_check
        CHECK (descartado = (descartado_en IS NOT NULL))
);

ALTER SEQUENCE public.preperiodo_proyectos_estimados_id_seq
    OWNED BY public.preperiodo_proyectos_estimados.id;

-- Destino de la FK compuesta de participantes (id ya es unico).
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_proyectos_estimados_id_preperiodo
    ON public.preperiodo_proyectos_estimados (id, preperiodo_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_proyectos_estimados_preperiodo
    ON public.preperiodo_proyectos_estimados (preperiodo_id, tipo);

COMMENT ON COLUMN public.preperiodo_proyectos_estimados.descartado IS
    'Descartado durante la planificacion (restaurable). NO es la resolucion formal del proyecto (Bloque 9).';


-- ---------------------------------------------------------------------
-- Participantes estimados (planta <-> proyecto estimado)
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_proyecto_participantes_id_seq
    AS bigint START WITH 1 INCREMENT BY 1 NO MINVALUE NO MAXVALUE CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_proyecto_participantes (
    id bigint
        DEFAULT nextval('public.preperiodo_proyecto_participantes_id_seq'::regclass)
        NOT NULL,
    preperiodo_id bigint NOT NULL,
    proyecto_estimado_id bigint NOT NULL,
    planta_id bigint NOT NULL,
    horas_estimadas numeric(6, 2) NOT NULL,
    quitada boolean DEFAULT false NOT NULL,
    quitada_en timestamp with time zone,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_proyecto_participantes_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_proyecto_participantes_proyecto_fkey
        FOREIGN KEY (proyecto_estimado_id, preperiodo_id)
        REFERENCES public.preperiodo_proyectos_estimados(id, preperiodo_id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_proyecto_participantes_planta_fkey
        FOREIGN KEY (planta_id, preperiodo_id)
        REFERENCES public.preperiodo_planta(id, preperiodo_id)
        ON DELETE CASCADE,
    -- Horas semanales estimadas: > 0 y dentro del rango institucional de
    -- horas de una participacion en proyectos (0..100 de la carga masiva).
    CONSTRAINT preperiodo_proyecto_participantes_horas_check
        CHECK (horas_estimadas > 0 AND horas_estimadas <= 100),
    CONSTRAINT preperiodo_proyecto_participantes_quitada_check
        CHECK (quitada = (quitada_en IS NOT NULL))
);

ALTER SEQUENCE public.preperiodo_proyecto_participantes_id_seq
    OWNED BY public.preperiodo_proyecto_participantes.id;

-- Un docente una sola vez por proyecto estimado (restaurar no duplica).
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_proyecto_participantes_par
    ON public.preperiodo_proyecto_participantes (proyecto_estimado_id, planta_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_proyecto_participantes_planta
    ON public.preperiodo_proyecto_participantes (planta_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_proyecto_participantes_preperiodo
    ON public.preperiodo_proyecto_participantes (preperiodo_id);

COMMENT ON COLUMN public.preperiodo_proyecto_participantes.quitada IS
    'Quitada manualmente por el usuario. La inactividad por Baja NO se guarda: se deriva de preperiodo_planta.en_planta.';
