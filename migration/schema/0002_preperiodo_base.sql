-- DEPTIT NEXT
-- 0002_preperiodo_base.sql
--
-- Estructura provisional del Preperiodo.
-- No modifica periodos, comisiones ni designaciones oficiales.
-- Debe ejecutarse como owner y dentro de una unica transaccion.

CREATE SEQUENCE IF NOT EXISTS public.preperiodos_id_seq
    AS bigint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodos (
    id bigint DEFAULT nextval('public.preperiodos_id_seq'::regclass) NOT NULL,

    institucion_id bigint NOT NULL,
    departamento_id bigint NOT NULL,

    -- El periodo objetivo puede ser futuro y todavia no existir en public.periodos.
    anio_objetivo integer NOT NULL,
    semestre_objetivo integer NOT NULL,

    -- Periodo real usado como base historica.
    periodo_referencia_id bigint,

    estado text DEFAULT 'borrador'::text NOT NULL,
    activo boolean DEFAULT true NOT NULL,

    observaciones text,

    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,

    CONSTRAINT preperiodos_pkey
        PRIMARY KEY (id),

    CONSTRAINT preperiodos_institucion_id_fkey
        FOREIGN KEY (institucion_id)
        REFERENCES public.instituciones(id)
        ON DELETE CASCADE,

    CONSTRAINT preperiodos_departamento_id_fkey
        FOREIGN KEY (departamento_id)
        REFERENCES public.departamentos(id)
        ON DELETE CASCADE,

    CONSTRAINT preperiodos_periodo_referencia_id_fkey
        FOREIGN KEY (periodo_referencia_id)
        REFERENCES public.periodos(id)
        ON DELETE SET NULL,

    CONSTRAINT preperiodos_semestre_check
        CHECK (semestre_objetivo IN (1, 2)),

    CONSTRAINT preperiodos_anio_check
        CHECK (anio_objetivo BETWEEN 2000 AND 2200),

    CONSTRAINT preperiodos_estado_check
        CHECK (
            estado IN (
                'borrador',
                'listo_aprobacion',
                'aprobado',
                'cancelado'
            )
        )
);

ALTER SEQUENCE public.preperiodos_id_seq
    OWNED BY public.preperiodos.id;


CREATE INDEX IF NOT EXISTS idx_preperiodos_scope_objetivo
    ON public.preperiodos (
        institucion_id,
        departamento_id,
        anio_objetivo,
        semestre_objetivo
    );

CREATE INDEX IF NOT EXISTS idx_preperiodos_referencia
    ON public.preperiodos (periodo_referencia_id);

-- Solo puede existir un Preperiodo activo para el mismo Departamento
-- y periodo objetivo. Los anteriores pueden conservarse como historial.
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodos_scope_objetivo_activo
    ON public.preperiodos (
        institucion_id,
        departamento_id,
        anio_objetivo,
        semestre_objetivo
    )
    WHERE activo;


CREATE SEQUENCE IF NOT EXISTS public.preperiodo_oferta_id_seq
    AS bigint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_oferta (
    id bigint DEFAULT nextval('public.preperiodo_oferta_id_seq'::regclass) NOT NULL,

    preperiodo_id bigint NOT NULL,

    -- Puede quedar NULL si en el futuro se elimina la materia oficial.
    -- Los campos snapshot preservan la informacion historica.
    materia_id bigint,

    codigo_snapshot text,
    asignatura_snapshot text,
    materia_especifica text,

    -- Datos de demanda.
    matricula_historica integer,
    matricula_estimada integer,

    -- Planificacion.
    capacidad_comision integer,
    comisiones_planificadas integer DEFAULT 0 NOT NULL,
    docentes_proyectados integer DEFAULT 0 NOT NULL,
    ofertar boolean DEFAULT true NOT NULL,

    observaciones text,

    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,

    CONSTRAINT preperiodo_oferta_pkey
        PRIMARY KEY (id),

    CONSTRAINT preperiodo_oferta_preperiodo_id_fkey
        FOREIGN KEY (preperiodo_id)
        REFERENCES public.preperiodos(id)
        ON DELETE CASCADE,

    CONSTRAINT preperiodo_oferta_materia_id_fkey
        FOREIGN KEY (materia_id)
        REFERENCES public.materias(id)
        ON DELETE SET NULL,

    CONSTRAINT preperiodo_oferta_matricula_historica_check
        CHECK (matricula_historica IS NULL OR matricula_historica >= 0),

    CONSTRAINT preperiodo_oferta_matricula_estimada_check
        CHECK (matricula_estimada IS NULL OR matricula_estimada >= 0),

    CONSTRAINT preperiodo_oferta_capacidad_check
        CHECK (capacidad_comision IS NULL OR capacidad_comision > 0),

    CONSTRAINT preperiodo_oferta_comisiones_check
        CHECK (comisiones_planificadas >= 0),

    CONSTRAINT preperiodo_oferta_docentes_check
        CHECK (docentes_proyectados >= 0)
);

ALTER SEQUENCE public.preperiodo_oferta_id_seq
    OWNED BY public.preperiodo_oferta.id;


CREATE INDEX IF NOT EXISTS idx_preperiodo_oferta_preperiodo
    ON public.preperiodo_oferta (preperiodo_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_oferta_materia
    ON public.preperiodo_oferta (materia_id);

-- Una materia/opcion especifica aparece una sola vez dentro del Preperiodo.
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_oferta_linea
    ON public.preperiodo_oferta (
        preperiodo_id,
        COALESCE(materia_id, 0::bigint),
        COALESCE(materia_especifica, ''::text)
    );