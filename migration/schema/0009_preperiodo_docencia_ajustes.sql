-- DEPTIT NEXT
-- Preperiodo: ajustes de la docencia proyectada (correcciones al Bloque 4
-- de feat-preperiodo-planta).
--
--   1. Franjas que cruzan la medianoche. Preperiodo sigue la regla oficial
--      de Comisiones (calcular_horas_desde_texto: si el fin es anterior al
--      inicio, la franja termina al dia siguiente). Solo se rechaza una
--      franja de cero horas (fin igual al inicio), como en Comisiones.
--   2. Historial de antecedentes historicos. Cuando cambia la composicion
--      academica de una comision planificada, el antecedente se recalcula;
--      el antecedente reemplazado queda registrado aca (trazabilidad), con
--      la foto de sus docentes historicos.
--
-- Incremental e idempotente. ASCII. No modifica tablas oficiales.


-- ---------------------------------------------------------------------
-- 1. Franjas que cruzan la medianoche
-- ---------------------------------------------------------------------

ALTER TABLE public.preperiodo_horarios
    DROP CONSTRAINT IF EXISTS preperiodo_horarios_hora_check;

ALTER TABLE public.preperiodo_horarios
    ADD CONSTRAINT preperiodo_horarios_hora_check
    CHECK (
        hora_inicio ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
        AND hora_fin ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
        AND hora_fin <> hora_inicio
    );

ALTER TABLE public.preperiodo_horarios_asignacion
    DROP CONSTRAINT IF EXISTS preperiodo_horarios_asignacion_hora_check;

ALTER TABLE public.preperiodo_horarios_asignacion
    ADD CONSTRAINT preperiodo_horarios_asignacion_hora_check
    CHECK (
        hora_inicio ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
        AND hora_fin ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
        AND hora_fin <> hora_inicio
    );


-- ---------------------------------------------------------------------
-- 2. Historial de antecedentes reemplazados
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_referencia_historial_id_seq
    AS bigint START WITH 1 INCREMENT BY 1 NO MINVALUE NO MAXVALUE CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_referencia_historial (
    id bigint
        DEFAULT nextval('public.preperiodo_referencia_historial_id_seq'::regclass)
        NOT NULL,
    preperiodo_comision_id bigint NOT NULL,
    motivo text NOT NULL,
    metodo text NOT NULL,
    comision_historica_id bigint,
    candidatos integer DEFAULT 0 NOT NULL,
    docentes jsonb DEFAULT '[]'::jsonb NOT NULL,
    horarios_retirados integer DEFAULT 0 NOT NULL,
    asignaciones_retiradas integer DEFAULT 0 NOT NULL,
    generada_en timestamp with time zone,
    correlation_id text,
    reemplazada_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_referencia_historial_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_referencia_historial_comision_fkey
        FOREIGN KEY (preperiodo_comision_id)
        REFERENCES public.preperiodo_comisiones(id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_referencia_historial_historica_fkey
        FOREIGN KEY (comision_historica_id)
        REFERENCES public.comisiones(id)
        ON DELETE SET NULL,
    CONSTRAINT preperiodo_referencia_historial_motivo_check
        CHECK (motivo IN ('cambio_academico')),
    CONSTRAINT preperiodo_referencia_historial_metodo_check
        CHECK (metodo IN ('origen', 'conceptual', 'ninguna', 'ambigua')),
    CONSTRAINT preperiodo_referencia_historial_conteos_check
        CHECK (
            candidatos >= 0
            AND horarios_retirados >= 0
            AND asignaciones_retiradas >= 0
        )
);

ALTER SEQUENCE public.preperiodo_referencia_historial_id_seq
    OWNED BY public.preperiodo_referencia_historial.id;

CREATE INDEX IF NOT EXISTS ix_preperiodo_referencia_historial_comision
    ON public.preperiodo_referencia_historial (preperiodo_comision_id);

COMMENT ON TABLE public.preperiodo_referencia_historial IS
    'Antecedentes historicos reemplazados por un cambio de composicion academica de la comision planificada (trazabilidad).';
