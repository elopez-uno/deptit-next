-- DEPTIT NEXT
-- Preperiodo: comisiones planificadas y composicion de materias.
--
-- Estas tablas son exclusivamente provisionales.
-- NO modifican public.comisiones ni public.comision_materias oficiales.
--
-- preperiodo_oferta conserva la informacion de demanda por asignatura/opcion.
-- preperiodo_comisiones representa las comisiones concretas que se preve ofertar.
-- preperiodo_comision_materias conserva la composicion de cada comision,
-- incluyendo comisiones compartidas / multicodigo.

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_comisiones_id_seq
    AS bigint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


CREATE TABLE IF NOT EXISTS public.preperiodo_comisiones (
    id bigint
        DEFAULT nextval('public.preperiodo_comisiones_id_seq'::regclass)
        NOT NULL,

    preperiodo_id bigint NOT NULL,

    -- Materia representativa/principal de la comision.
    materia_id bigint,

    nombre_comision text NOT NULL,

    turno text,
    sede text,
    modalidad text,

    -- Optativas/Electivas concretas.
    materia_especifica text,
    opcion_curricular_id bigint,

    -- Trazabilidad del punto de partida.
    -- manual: creada desde el buscador dentro del Preperiodo.
    -- periodo_anterior: copiada desde el mismo cuatrimestre del ano anterior.
    origen text DEFAULT 'manual'::text NOT NULL,

    periodo_origen_id bigint,
    comision_origen_id bigint,

    observaciones text,

    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,

    CONSTRAINT preperiodo_comisiones_pkey
        PRIMARY KEY (id),

    CONSTRAINT preperiodo_comisiones_preperiodo_id_fkey
        FOREIGN KEY (preperiodo_id)
        REFERENCES public.preperiodos(id)
        ON DELETE CASCADE,

    CONSTRAINT preperiodo_comisiones_materia_id_fkey
        FOREIGN KEY (materia_id)
        REFERENCES public.materias(id)
        ON DELETE SET NULL,

    CONSTRAINT preperiodo_comisiones_opcion_curricular_id_fkey
        FOREIGN KEY (opcion_curricular_id)
        REFERENCES public.opciones_curriculares(id)
        ON DELETE SET NULL,

    CONSTRAINT preperiodo_comisiones_periodo_origen_id_fkey
        FOREIGN KEY (periodo_origen_id)
        REFERENCES public.periodos(id)
        ON DELETE SET NULL,

    CONSTRAINT preperiodo_comisiones_comision_origen_id_fkey
        FOREIGN KEY (comision_origen_id)
        REFERENCES public.comisiones(id)
        ON DELETE SET NULL,

    CONSTRAINT preperiodo_comisiones_origen_check
        CHECK (
            origen IN (
                'manual',
                'periodo_anterior'
            )
        ),

    CONSTRAINT preperiodo_comisiones_nombre_check
        CHECK (BTRIM(nombre_comision) <> '')
);


ALTER SEQUENCE public.preperiodo_comisiones_id_seq
    OWNED BY public.preperiodo_comisiones.id;


CREATE INDEX IF NOT EXISTS idx_preperiodo_comisiones_preperiodo
    ON public.preperiodo_comisiones (preperiodo_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_comisiones_materia
    ON public.preperiodo_comisiones (materia_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_comisiones_origen
    ON public.preperiodo_comisiones (
        periodo_origen_id,
        comision_origen_id
    );


CREATE SEQUENCE IF NOT EXISTS public.preperiodo_comision_materias_id_seq
    AS bigint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


CREATE TABLE IF NOT EXISTS public.preperiodo_comision_materias (
    id bigint
        DEFAULT nextval(
            'public.preperiodo_comision_materias_id_seq'::regclass
        )
        NOT NULL,

    preperiodo_comision_id bigint NOT NULL,

    materia_id bigint,

    -- Snapshot equivalente al modelo certificado de public.comision_materias.
    carrera_id_snapshot bigint,
    carrera_snapshot text,
    escuela_snapshot text,
    plan_version_snapshot text,
    anio_snapshot text,
    cuatrimestre_snapshot text,
    dictado_snapshot text,
    carga_semanal_snapshot text,
    carga_total_snapshot text,
    codigo_snapshot text,
    asignatura_snapshot text,

    origen text,

    creado_en timestamp with time zone DEFAULT now() NOT NULL,

    CONSTRAINT preperiodo_comision_materias_pkey
        PRIMARY KEY (id),

    CONSTRAINT preperiodo_comision_materias_comision_id_fkey
        FOREIGN KEY (preperiodo_comision_id)
        REFERENCES public.preperiodo_comisiones(id)
        ON DELETE CASCADE,

    CONSTRAINT preperiodo_comision_materias_materia_id_fkey
        FOREIGN KEY (materia_id)
        REFERENCES public.materias(id)
        ON DELETE SET NULL
);


ALTER SEQUENCE public.preperiodo_comision_materias_id_seq
    OWNED BY public.preperiodo_comision_materias.id;


CREATE INDEX IF NOT EXISTS idx_preperiodo_comision_materias_comision
    ON public.preperiodo_comision_materias (
        preperiodo_comision_id
    );

CREATE INDEX IF NOT EXISTS idx_preperiodo_comision_materias_materia
    ON public.preperiodo_comision_materias (
        materia_id
    );


-- Una misma aparicion concreta de materia no debe repetirse
-- dentro de la misma comision provisional.
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_comision_materia
    ON public.preperiodo_comision_materias (
        preperiodo_comision_id,
        materia_id
    );