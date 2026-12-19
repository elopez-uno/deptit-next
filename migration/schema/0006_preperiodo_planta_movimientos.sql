-- DEPTIT NEXT
-- Preperiodo: movimientos de la planta (Bloque 2 de feat-preperiodo-planta).
--
-- Altas estimadas de docentes existentes (propias o en prestamo) y
-- designacion estimada de las Altas propias. El movimiento sigue siendo
-- derivado (origen + en_planta): no se agrega ninguna columna de tipo de
-- movimiento. Una Alta quitada de la planta NO se borra: queda como
-- "Alta descartada" (origen = 'alta', en_planta = false) y puede
-- restaurarse sin crear una identidad nueva.
--
-- Incremental e idempotente. No modifica tablas oficiales.


-- ---------------------------------------------------------------------
-- preperiodo_planta: departamento de origen de las Altas en prestamo
-- ---------------------------------------------------------------------

ALTER TABLE public.preperiodo_planta
    ADD COLUMN IF NOT EXISTS departamento_origen_id bigint;

ALTER TABLE public.preperiodo_planta
    ADD COLUMN IF NOT EXISTS departamento_origen_nombre text;


DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodo_planta_departamento_origen_id_fkey'
          AND conrelid = 'public.preperiodo_planta'::regclass
    ) THEN
        ALTER TABLE public.preperiodo_planta
            ADD CONSTRAINT preperiodo_planta_departamento_origen_id_fkey
            FOREIGN KEY (departamento_origen_id)
            REFERENCES public.departamentos(id)
            ON DELETE SET NULL;
    END IF;
END
$$;


-- Solo una Alta en prestamo tiene departamento de origen.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodo_planta_origen_prestamo_check'
          AND conrelid = 'public.preperiodo_planta'::regclass
    ) THEN
        ALTER TABLE public.preperiodo_planta
            ADD CONSTRAINT preperiodo_planta_origen_prestamo_check
            CHECK (
                COALESCE(tipo_alta, '') = 'prestamo'
                OR (
                    departamento_origen_id IS NULL
                    AND departamento_origen_nombre IS NULL
                )
            );
    END IF;
END
$$;


COMMENT ON COLUMN public.preperiodo_planta.departamento_origen_id IS
    'Departamento de origen de una Alta en prestamo (tipo_alta = prestamo).';

COMMENT ON COLUMN public.preperiodo_planta.departamento_origen_nombre IS
    'Nombre del departamento de origen al registrar el prestamo (foto).';


-- ---------------------------------------------------------------------
-- preperiodo_planta_designaciones: la designacion estimada de una Alta
-- propia guarda sus valores en las columnas *_proyectado(a).
-- ---------------------------------------------------------------------

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodo_planta_designaciones_estimada_valores_check'
          AND conrelid = 'public.preperiodo_planta_designaciones'::regclass
    ) THEN
        ALTER TABLE public.preperiodo_planta_designaciones
            ADD CONSTRAINT preperiodo_planta_designaciones_estimada_valores_check
            CHECK (
                origen <> 'estimada'
                OR (
                    cargo_proyectado IS NOT NULL
                    AND dedicacion_proyectada IS NOT NULL
                    AND horas_proyectadas IS NOT NULL
                    AND tipo_designacion_proyectado IS NOT NULL
                    AND cargo IS NULL
                    AND dedicacion IS NULL
                    AND horas IS NULL
                    AND tipo_designacion IS NULL
                )
            );
    END IF;
END
$$;
