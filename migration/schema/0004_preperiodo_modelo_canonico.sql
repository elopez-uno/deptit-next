-- DEPTIT NEXT
-- Preperiodo: semantica canonica del punto de partida.
--
-- Se separa explicitamente:
--   1. como se inicializo la oferta academica prevista;
--   2. que periodo real se uso como base de esa oferta.
--
-- periodo_referencia_id queda temporalmente como campo LEGACY.
-- No debe utilizarse para la futura planta docente ni como fuente
-- canonica de la oferta planificada.
--
-- preperiodo_oferta permanece como contexto de demanda.
-- Las comisiones concretas planificadas viven en
-- preperiodo_comisiones / preperiodo_comision_materias.

ALTER TABLE public.preperiodos
    ADD COLUMN IF NOT EXISTS modo_inicio text;

ALTER TABLE public.preperiodos
    ADD COLUMN IF NOT EXISTS periodo_base_oferta_id bigint;


-- Los registros creados antes de este modelo no se reinterpretan
-- automaticamente. Se consideran inicialmente "vacio" para no
-- atribuirles una base historica posiblemente incorrecta.
UPDATE public.preperiodos
SET modo_inicio = 'vacio'
WHERE modo_inicio IS NULL
   OR BTRIM(modo_inicio) = '';


ALTER TABLE public.preperiodos
    ALTER COLUMN modo_inicio SET DEFAULT 'vacio';

ALTER TABLE public.preperiodos
    ALTER COLUMN modo_inicio SET NOT NULL;


DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodos_modo_inicio_check'
          AND conrelid = 'public.preperiodos'::regclass
    ) THEN
        ALTER TABLE public.preperiodos
            ADD CONSTRAINT preperiodos_modo_inicio_check
            CHECK (
                modo_inicio IN (
                    'vacio',
                    'mismo_cuatrimestre_anterior'
                )
            );
    END IF;
END
$$;


DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodos_periodo_base_oferta_id_fkey'
          AND conrelid = 'public.preperiodos'::regclass
    ) THEN
        ALTER TABLE public.preperiodos
            ADD CONSTRAINT preperiodos_periodo_base_oferta_id_fkey
            FOREIGN KEY (periodo_base_oferta_id)
            REFERENCES public.periodos(id)
            ON DELETE RESTRICT;
    END IF;
END
$$;


DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodos_modo_base_oferta_check'
          AND conrelid = 'public.preperiodos'::regclass
    ) THEN
        ALTER TABLE public.preperiodos
            ADD CONSTRAINT preperiodos_modo_base_oferta_check
            CHECK (
                (
                    modo_inicio = 'vacio'
                    AND periodo_base_oferta_id IS NULL
                )
                OR
                (
                    modo_inicio = 'mismo_cuatrimestre_anterior'
                    AND periodo_base_oferta_id IS NOT NULL
                )
            );
    END IF;
END
$$;


CREATE INDEX IF NOT EXISTS ix_preperiodos_periodo_base_oferta_id
    ON public.preperiodos (periodo_base_oferta_id);


COMMENT ON COLUMN public.preperiodos.modo_inicio IS
    'Modo canonico de inicializacion de la oferta: vacio o mismo_cuatrimestre_anterior.';

COMMENT ON COLUMN public.preperiodos.periodo_base_oferta_id IS
    'Periodo real utilizado exclusivamente como base de la oferta academica prevista.';

COMMENT ON COLUMN public.preperiodos.periodo_referencia_id IS
    'LEGACY. Campo ambiguo del modelo inicial. No usar como fuente canonica de oferta ni de planta docente.';

COMMENT ON TABLE public.preperiodo_oferta IS
    'Contexto de demanda del Preperiodo. No representa las comisiones concretas planificadas.';

COMMENT ON COLUMN public.preperiodo_oferta.comisiones_planificadas IS
    'LEGACY. No es fuente de verdad; la cantidad real se deriva de preperiodo_comisiones.';

COMMENT ON COLUMN public.preperiodo_oferta.docentes_proyectados IS
    'LEGACY. No es fuente de verdad; se derivara de las asignaciones docentes planificadas.';

COMMENT ON COLUMN public.preperiodo_oferta.ofertar IS
    'LEGACY. La existencia de oferta concreta se representa mediante preperiodo_comisiones.';

COMMENT ON COLUMN public.preperiodo_oferta.capacidad_comision IS
    'Dato contextual/estimativo de demanda; no define por si mismo la oferta concreta.';