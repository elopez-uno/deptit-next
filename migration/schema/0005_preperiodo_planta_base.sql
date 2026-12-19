-- DEPTIT NEXT
-- Preperiodo: planta docente base (Bloque 1 de feat-preperiodo-planta).
--
-- La planta base se compone con los docentes que tienen una designacion
-- ACTIVA en el periodo actual del departamento (ultimo periodo) en el
-- momento en que se genera. Se congela como foto porque las designaciones
-- reales cambian (cierre de periodo, renovaciones) y la propuesta debe ser
-- reproducible para la futura etapa de Aprobacion.
--
-- Lo que NO se guarda (se deriva):
--   * el movimiento (Renovacion / Baja / Alta) -> origen + en_planta;
--   * cantidades, cobertura y totales de carga.
--
-- Incremental e idempotente. No modifica tablas oficiales.


-- ---------------------------------------------------------------------
-- preperiodos: periodo usado como base de la planta y momento de la foto
-- ---------------------------------------------------------------------

ALTER TABLE public.preperiodos
    ADD COLUMN IF NOT EXISTS periodo_base_planta_id bigint;

ALTER TABLE public.preperiodos
    ADD COLUMN IF NOT EXISTS planta_generada_en timestamp with time zone;


DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'preperiodos_periodo_base_planta_id_fkey'
          AND conrelid = 'public.preperiodos'::regclass
    ) THEN
        ALTER TABLE public.preperiodos
            ADD CONSTRAINT preperiodos_periodo_base_planta_id_fkey
            FOREIGN KEY (periodo_base_planta_id)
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
        WHERE conname = 'preperiodos_planta_generada_check'
          AND conrelid = 'public.preperiodos'::regclass
    ) THEN
        ALTER TABLE public.preperiodos
            ADD CONSTRAINT preperiodos_planta_generada_check
            CHECK (
                (planta_generada_en IS NULL)
                = (periodo_base_planta_id IS NULL)
            );
    END IF;
END
$$;


CREATE INDEX IF NOT EXISTS ix_preperiodos_periodo_base_planta_id
    ON public.preperiodos (periodo_base_planta_id);


COMMENT ON COLUMN public.preperiodos.periodo_base_planta_id IS
    'Periodo real (ultimo periodo del departamento) cuyas designaciones activas formaron la planta base.';

COMMENT ON COLUMN public.preperiodos.planta_generada_en IS
    'Momento en que se genero (congelo) la planta base. NULL = planta todavia no generada.';


-- ---------------------------------------------------------------------
-- preperiodo_planta: un docente de la propuesta por fila
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_planta_id_seq
    AS bigint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_planta (
    id bigint
        DEFAULT nextval('public.preperiodo_planta_id_seq'::regclass)
        NOT NULL,
    preperiodo_id bigint NOT NULL,
    cuil text,
    cuil_clave text,
    nombre_snapshot text,
    origen text NOT NULL,
    en_planta boolean DEFAULT true NOT NULL,
    tipo_alta text,
    observaciones text,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_planta_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_planta_preperiodo_id_fkey
        FOREIGN KEY (preperiodo_id)
        REFERENCES public.preperiodos(id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_planta_origen_check
        CHECK (origen IN ('base', 'alta')),
    CONSTRAINT preperiodo_planta_tipo_alta_check
        CHECK (
            (origen = 'base' AND tipo_alta IS NULL)
            OR
            (
                origen = 'alta'
                AND tipo_alta IS NOT NULL
                AND tipo_alta IN ('existente', 'prestamo', 'nuevo')
            )
        ),
    CONSTRAINT preperiodo_planta_base_cuil_check
        CHECK (
            origen <> 'base'
            OR BTRIM(COALESCE(cuil_clave, '')) <> ''
        )
);

ALTER SEQUENCE public.preperiodo_planta_id_seq
    OWNED BY public.preperiodo_planta.id;

CREATE INDEX IF NOT EXISTS idx_preperiodo_planta_preperiodo
    ON public.preperiodo_planta (preperiodo_id);

-- Un docente aparece una sola vez en la propuesta: impide duplicarlo y
-- volver a cargar como Alta a alguien de la base (se restituye su fila).
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_planta_cuil
    ON public.preperiodo_planta (preperiodo_id, cuil_clave)
    WHERE BTRIM(COALESCE(cuil_clave, '')) <> '';

CREATE INDEX IF NOT EXISTS idx_preperiodo_planta_cuil_clave
    ON public.preperiodo_planta (cuil_clave);

COMMENT ON TABLE public.preperiodo_planta IS
    'Docentes de la planta proyectada. Movimiento derivado: base+en_planta=Renovacion, base+no en_planta=Baja, alta=Alta estimada.';

COMMENT ON COLUMN public.preperiodo_planta.en_planta IS
    'false = fuera de la planta proyectada (Baja estimada si origen=base). La fila se conserva como antecedente.';


-- ---------------------------------------------------------------------
-- preperiodo_planta_designaciones: foto de la base + cambios proyectados
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_planta_designaciones_id_seq
    AS bigint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_planta_designaciones (
    id bigint
        DEFAULT nextval(
            'public.preperiodo_planta_designaciones_id_seq'::regclass
        )
        NOT NULL,
    planta_id bigint NOT NULL,
    origen text NOT NULL,
    designacion_id bigint,

    -- Foto de la designacion real (origen = 'base'), copia textual.
    cargo text,
    dedicacion text,
    horas numeric,
    tipo_designacion text,
    ad_honorem text,
    funcion_no_docente boolean DEFAULT false NOT NULL,
    texto_funcion_no_docente text,
    numero_resolucion text,
    fecha_desde text,
    fecha_hasta text,
    fecha_hasta_prevista text,
    fecha_finalizacion_efectiva text,

    -- Cambio proyectado (D6). NULL = sin cambio respecto de la foto.
    cargo_proyectado text,
    dedicacion_proyectada text,
    horas_proyectadas numeric,
    tipo_designacion_proyectado text,

    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_planta_designaciones_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_planta_designaciones_planta_id_fkey
        FOREIGN KEY (planta_id)
        REFERENCES public.preperiodo_planta(id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_planta_designaciones_designacion_id_fkey
        FOREIGN KEY (designacion_id)
        REFERENCES public.designaciones(id)
        ON DELETE SET NULL,
    CONSTRAINT preperiodo_planta_designaciones_origen_check
        CHECK (origen IN ('base', 'estimada')),
    CONSTRAINT preperiodo_planta_designaciones_estimada_check
        CHECK (origen = 'base' OR designacion_id IS NULL),
    CONSTRAINT preperiodo_planta_designaciones_horas_check
        CHECK (
            (horas IS NULL OR horas >= 0)
            AND (horas_proyectadas IS NULL OR horas_proyectadas >= 0)
        )
);

ALTER SEQUENCE public.preperiodo_planta_designaciones_id_seq
    OWNED BY public.preperiodo_planta_designaciones.id;

CREATE INDEX IF NOT EXISTS idx_preperiodo_planta_designaciones_planta
    ON public.preperiodo_planta_designaciones (planta_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_planta_designaciones_designacion
    ON public.preperiodo_planta_designaciones (designacion_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_planta_designacion
    ON public.preperiodo_planta_designaciones (planta_id, designacion_id)
    WHERE designacion_id IS NOT NULL;

COMMENT ON TABLE public.preperiodo_planta_designaciones IS
    'Foto de las designaciones activas de la planta base (origen=base) y designaciones estimadas de Altas (origen=estimada).';

COMMENT ON COLUMN public.preperiodo_planta_designaciones.cargo_proyectado IS
    'Cambio proyectado de la Renovacion (D6). Valor efectivo = COALESCE(proyectado, foto).';
