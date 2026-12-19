-- DEPTIT NEXT
-- Preperiodo: docentes preliminares (Bloque 3 de feat-preperiodo-planta).
--
-- Un docente preliminar es una persona que todavia NO existe en la base
-- maestra institucional (docentes) y se incorpora como Alta estimada. Vive
-- solo dentro del Preperiodo: no se crea ficha, designacion, prestamo ni
-- legajo reales.
--
-- Modelo:
--   * preperiodo_docentes_preliminares guarda la identidad preliminar
--     (CUIL obligatorio, apellido, nombres, email, observaciones).
--   * Su fila de planta (preperiodo_planta) apunta al preliminar con
--     preliminar_id (1 a 1). La designacion estimada vive en
--     preperiodo_planta_designaciones (origen = 'estimada'), igual que una
--     Alta propia de un docente existente.
--   * Identidad de la fila, sin ambiguedad:
--       tipo_alta = 'nuevo'      -> identidad PRELIMINAR (preliminar_id
--                                   obligatorio);
--       tipo_alta = 'existente'  -> identidad institucional; si ademas
--                                   tiene preliminar_id, la fila nacio como
--                                   preliminar y fue vinculada a un docente
--                                   real conservando el mismo planta_id y
--                                   todas sus relaciones.
--   * El CUIL de la fila de planta es SIEMPRE el del preliminar: FK
--     compuesta con ON UPDATE CASCADE (editar el CUIL del preliminar
--     actualiza la planta y respeta la unicidad por CUIL de la planta).
--
-- Incremental e idempotente. No modifica tablas oficiales.


-- ---------------------------------------------------------------------
-- preperiodo_docentes_preliminares
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_docentes_preliminares_id_seq
    AS bigint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_docentes_preliminares (
    id bigint
        DEFAULT nextval(
            'public.preperiodo_docentes_preliminares_id_seq'::regclass
        )
        NOT NULL,
    preperiodo_id bigint NOT NULL,
    apellido text NOT NULL,
    nombres text NOT NULL,
    cuil text NOT NULL,
    cuil_clave text NOT NULL,
    email text,
    observaciones text,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_docentes_preliminares_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_docentes_preliminares_preperiodo_id_fkey
        FOREIGN KEY (preperiodo_id)
        REFERENCES public.preperiodos(id)
        ON DELETE CASCADE,
    -- CUIL obligatorio: 11 digitos (regla K2 de Docentes). No existe
    -- "CUIL pendiente".
    CONSTRAINT preperiodo_docentes_preliminares_cuil_check
        CHECK (cuil_clave ~ '^[0-9]{11}$'),
    CONSTRAINT preperiodo_docentes_preliminares_nombre_check
        CHECK (BTRIM(apellido) <> '' AND BTRIM(nombres) <> '')
);

ALTER SEQUENCE public.preperiodo_docentes_preliminares_id_seq
    OWNED BY public.preperiodo_docentes_preliminares.id;

CREATE INDEX IF NOT EXISTS idx_preperiodo_docentes_preliminares_preperiodo
    ON public.preperiodo_docentes_preliminares (preperiodo_id);

-- Un CUIL una sola vez entre los preliminares de un Preperiodo.
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_docentes_preliminares_cuil
    ON public.preperiodo_docentes_preliminares (preperiodo_id, cuil_clave);

-- Destino de la FK compuesta desde preperiodo_planta.
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_docentes_preliminares_identidad
    ON public.preperiodo_docentes_preliminares (id, preperiodo_id, cuil_clave);

COMMENT ON TABLE public.preperiodo_docentes_preliminares IS
    'Identidad preliminar (persona aun no existente en docentes) de una Alta estimada del Preperiodo. No es una ficha oficial.';


-- ---------------------------------------------------------------------
-- preperiodo_planta: vinculo 1 a 1 con el preliminar
-- ---------------------------------------------------------------------

ALTER TABLE public.preperiodo_planta
    ADD COLUMN IF NOT EXISTS preliminar_id bigint;


DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodo_planta_preliminar_fkey'
          AND conrelid = 'public.preperiodo_planta'::regclass
    ) THEN
        ALTER TABLE public.preperiodo_planta
            ADD CONSTRAINT preperiodo_planta_preliminar_fkey
            FOREIGN KEY (preliminar_id, preperiodo_id, cuil_clave)
            REFERENCES public.preperiodo_docentes_preliminares (
                id,
                preperiodo_id,
                cuil_clave
            )
            ON UPDATE CASCADE
            -- NO ACTION (verificada al final de la sentencia): impide
            -- borrar un preliminar con fila de planta y permite la cascada
            -- desde preperiodos.
            ON DELETE NO ACTION;
    END IF;
END
$$;


-- La identidad de la fila es inequivoca:
--   'nuevo' exige preliminar; un preliminar solo puede estar en una Alta
--   'nuevo' (preliminar) o 'existente' (preliminar ya vinculado).
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodo_planta_preliminar_check'
          AND conrelid = 'public.preperiodo_planta'::regclass
    ) THEN
        ALTER TABLE public.preperiodo_planta
            ADD CONSTRAINT preperiodo_planta_preliminar_check
            CHECK (
                (
                    COALESCE(tipo_alta, '') <> 'nuevo'
                    OR preliminar_id IS NOT NULL
                )
                AND (
                    preliminar_id IS NULL
                    OR (
                        origen = 'alta'
                        AND COALESCE(tipo_alta, '') IN ('nuevo', 'existente')
                    )
                )
            );
    END IF;
END
$$;


-- Un preliminar pertenece a una sola fila de planta.
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_planta_preliminar
    ON public.preperiodo_planta (preliminar_id)
    WHERE preliminar_id IS NOT NULL;

COMMENT ON COLUMN public.preperiodo_planta.preliminar_id IS
    'Identidad preliminar de la fila (tipo_alta = nuevo) o preliminar de origen de una fila ya vinculada a un docente real (tipo_alta = existente).';
