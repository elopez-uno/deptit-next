-- DEPTIT NEXT
-- Preperiodo: docencia proyectada (Bloque 4 de feat-preperiodo-planta).
--
-- Asignacion de la planta proyectada a las comisiones planificadas,
-- referencia historica (mismo cuatrimestre del anio anterior), horarios
-- estimados y horarios estimados personalizados por asignacion.
--
-- Reglas del modelo:
--   * Las relaciones con docentes usan planta_id (sobreviven a la
--     vinculacion de un preliminar); con comisiones, preperiodo_comision_id.
--     FKs compuestas con preperiodo_id: una asignacion no puede mezclar
--     comision y docente de Preperiodos distintos.
--   * Nada se escribe en tablas reales de Comisiones. Las referencias a
--     datos historicos (comision, horario, asignacion) son solo
--     procedencia: ON DELETE SET NULL.
--   * Activa = comision existente + docente en planta + no quitada. Solo
--     "quitada" (decision del usuario) se guarda; la inactividad por Baja
--     se deriva de preperiodo_planta.en_planta.
--   * La generacion historica es idempotente: la referencia registra que
--     horarios y docentes ya se importaron, para no pisar decisiones del
--     usuario si se vuelve a ejecutar. correlation_id enlaza con el evento
--     de auditoria de la operacion que la genero.
--
-- Incremental e idempotente. ASCII (los dias con tilde van como escapes
-- Unicode U&'...'). No modifica tablas oficiales.


-- Destinos de las FKs compuestas (id ya es unico: no agrega restriccion
-- de negocio).
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_comisiones_id_preperiodo
    ON public.preperiodo_comisiones (id, preperiodo_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_planta_id_preperiodo
    ON public.preperiodo_planta (id, preperiodo_id);


-- ---------------------------------------------------------------------
-- Referencia historica de cada comision planificada
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS public.preperiodo_comision_referencias (
    preperiodo_comision_id bigint NOT NULL,
    metodo text NOT NULL,
    comision_historica_id bigint,
    candidatos integer DEFAULT 0 NOT NULL,
    horarios_importados boolean DEFAULT false NOT NULL,
    docentes_importados boolean DEFAULT false NOT NULL,
    correlation_id text,
    generada_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_comision_referencias_pkey
        PRIMARY KEY (preperiodo_comision_id),
    CONSTRAINT preperiodo_comision_referencias_comision_fkey
        FOREIGN KEY (preperiodo_comision_id)
        REFERENCES public.preperiodo_comisiones(id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_comision_referencias_historica_fkey
        FOREIGN KEY (comision_historica_id)
        REFERENCES public.comisiones(id)
        ON DELETE SET NULL,
    CONSTRAINT preperiodo_comision_referencias_metodo_check
        CHECK (metodo IN ('origen', 'conceptual', 'ninguna', 'ambigua')),
    -- Sin antecedente (o ambiguo) nunca apunta a una comision historica.
    CONSTRAINT preperiodo_comision_referencias_historica_check
        CHECK (
            metodo IN ('origen', 'conceptual')
            OR comision_historica_id IS NULL
        ),
    CONSTRAINT preperiodo_comision_referencias_candidatos_check
        CHECK (candidatos >= 0)
);

COMMENT ON TABLE public.preperiodo_comision_referencias IS
    'Comision historica equivalente (mismo cuatrimestre del anio anterior) de cada comision planificada y estado de la importacion.';


-- Docentes de la comision historica (foto: la proyeccion no depende de
-- cambios futuros del periodo historico).
CREATE SEQUENCE IF NOT EXISTS public.preperiodo_referencia_docentes_id_seq
    AS bigint START WITH 1 INCREMENT BY 1 NO MINVALUE NO MAXVALUE CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_referencia_docentes (
    id bigint
        DEFAULT nextval('public.preperiodo_referencia_docentes_id_seq'::regclass)
        NOT NULL,
    preperiodo_comision_id bigint NOT NULL,
    cuil text,
    cuil_clave text NOT NULL,
    nombre text,
    rol text,
    horas numeric,
    asignacion_origen_id bigint,
    CONSTRAINT preperiodo_referencia_docentes_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_referencia_docentes_referencia_fkey
        FOREIGN KEY (preperiodo_comision_id)
        REFERENCES public.preperiodo_comision_referencias(preperiodo_comision_id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_referencia_docentes_asignacion_fkey
        FOREIGN KEY (asignacion_origen_id)
        REFERENCES public.asignaciones_docentes_comision(id)
        ON DELETE SET NULL,
    CONSTRAINT preperiodo_referencia_docentes_clave_check
        CHECK (BTRIM(cuil_clave) <> '')
);

ALTER SEQUENCE public.preperiodo_referencia_docentes_id_seq
    OWNED BY public.preperiodo_referencia_docentes.id;

CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_referencia_docentes
    ON public.preperiodo_referencia_docentes (preperiodo_comision_id, cuil_clave);


-- ---------------------------------------------------------------------
-- Horarios estimados de la comision planificada
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_horarios_id_seq
    AS bigint START WITH 1 INCREMENT BY 1 NO MINVALUE NO MAXVALUE CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_horarios (
    id bigint
        DEFAULT nextval('public.preperiodo_horarios_id_seq'::regclass)
        NOT NULL,
    preperiodo_comision_id bigint NOT NULL,
    dia text NOT NULL,
    hora_inicio text NOT NULL,
    hora_fin text NOT NULL,
    horas numeric NOT NULL,
    origen text NOT NULL,
    horario_origen_id bigint,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_horarios_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_horarios_comision_fkey
        FOREIGN KEY (preperiodo_comision_id)
        REFERENCES public.preperiodo_comisiones(id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_horarios_origen_fkey
        FOREIGN KEY (horario_origen_id)
        REFERENCES public.horarios_comision(id)
        ON DELETE SET NULL,
    CONSTRAINT preperiodo_horarios_dia_check
        CHECK (dia IN ('Lunes', 'Martes', U&'Mi\00E9rcoles', 'Jueves',
                       'Viernes', U&'S\00E1bado', 'Domingo')),
    CONSTRAINT preperiodo_horarios_hora_check
        CHECK (
            hora_inicio ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
            AND hora_fin ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
            AND hora_fin > hora_inicio
        ),
    CONSTRAINT preperiodo_horarios_horas_check
        CHECK (horas > 0),
    CONSTRAINT preperiodo_horarios_origen_check
        CHECK (origen IN ('historico', 'manual'))
);

ALTER SEQUENCE public.preperiodo_horarios_id_seq
    OWNED BY public.preperiodo_horarios.id;

-- La misma franja exacta no se repite en una comision.
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_horarios_franja
    ON public.preperiodo_horarios (preperiodo_comision_id, dia, hora_inicio, hora_fin);


-- ---------------------------------------------------------------------
-- Asignaciones planta <-> comision planificada
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_asignaciones_id_seq
    AS bigint START WITH 1 INCREMENT BY 1 NO MINVALUE NO MAXVALUE CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_asignaciones (
    id bigint
        DEFAULT nextval('public.preperiodo_asignaciones_id_seq'::regclass)
        NOT NULL,
    preperiodo_id bigint NOT NULL,
    preperiodo_comision_id bigint NOT NULL,
    planta_id bigint NOT NULL,
    origen text NOT NULL,
    asignacion_origen_id bigint,
    quitada boolean DEFAULT false NOT NULL,
    quitada_en timestamp with time zone,
    rol_elegido text,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_asignaciones_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_asignaciones_comision_fkey
        FOREIGN KEY (preperiodo_comision_id, preperiodo_id)
        REFERENCES public.preperiodo_comisiones(id, preperiodo_id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_asignaciones_planta_fkey
        FOREIGN KEY (planta_id, preperiodo_id)
        REFERENCES public.preperiodo_planta(id, preperiodo_id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_asignaciones_origen_fkey
        FOREIGN KEY (asignacion_origen_id)
        REFERENCES public.asignaciones_docentes_comision(id)
        ON DELETE SET NULL,
    CONSTRAINT preperiodo_asignaciones_origen_check
        CHECK (origen IN ('historico', 'manual')),
    CONSTRAINT preperiodo_asignaciones_quitada_check
        CHECK (quitada = (quitada_en IS NOT NULL))
);

ALTER SEQUENCE public.preperiodo_asignaciones_id_seq
    OWNED BY public.preperiodo_asignaciones.id;

-- Una relacion docente-comision una sola vez (restaurar no duplica).
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_asignaciones_par
    ON public.preperiodo_asignaciones (preperiodo_comision_id, planta_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_asignaciones_planta
    ON public.preperiodo_asignaciones (planta_id);

CREATE INDEX IF NOT EXISTS idx_preperiodo_asignaciones_preperiodo
    ON public.preperiodo_asignaciones (preperiodo_id);

COMMENT ON COLUMN public.preperiodo_asignaciones.quitada IS
    'Quitada manualmente por el usuario. La inactividad por Baja NO se guarda: se deriva de preperiodo_planta.en_planta.';


-- ---------------------------------------------------------------------
-- Horarios estimados personalizados por asignacion
-- ---------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS public.preperiodo_horarios_asignacion_id_seq
    AS bigint START WITH 1 INCREMENT BY 1 NO MINVALUE NO MAXVALUE CACHE 1;

CREATE TABLE IF NOT EXISTS public.preperiodo_horarios_asignacion (
    id bigint
        DEFAULT nextval('public.preperiodo_horarios_asignacion_id_seq'::regclass)
        NOT NULL,
    asignacion_id bigint NOT NULL,
    dia text NOT NULL,
    hora_inicio text NOT NULL,
    hora_fin text NOT NULL,
    horas numeric NOT NULL,
    origen text NOT NULL,
    horario_origen_id bigint,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preperiodo_horarios_asignacion_pkey
        PRIMARY KEY (id),
    CONSTRAINT preperiodo_horarios_asignacion_asignacion_fkey
        FOREIGN KEY (asignacion_id)
        REFERENCES public.preperiodo_asignaciones(id)
        ON DELETE CASCADE,
    CONSTRAINT preperiodo_horarios_asignacion_origen_fkey
        FOREIGN KEY (horario_origen_id)
        REFERENCES public.horarios_asignacion_docente_comision(id)
        ON DELETE SET NULL,
    CONSTRAINT preperiodo_horarios_asignacion_dia_check
        CHECK (dia IN ('Lunes', 'Martes', U&'Mi\00E9rcoles', 'Jueves',
                       'Viernes', U&'S\00E1bado', 'Domingo')),
    CONSTRAINT preperiodo_horarios_asignacion_hora_check
        CHECK (
            hora_inicio ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
            AND hora_fin ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
            AND hora_fin > hora_inicio
        ),
    CONSTRAINT preperiodo_horarios_asignacion_horas_check
        CHECK (horas > 0),
    CONSTRAINT preperiodo_horarios_asignacion_origen_check
        CHECK (origen IN ('historico', 'manual'))
);

ALTER SEQUENCE public.preperiodo_horarios_asignacion_id_seq
    OWNED BY public.preperiodo_horarios_asignacion.id;

CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_horarios_asignacion_franja
    ON public.preperiodo_horarios_asignacion (asignacion_id, dia, hora_inicio, hora_fin);
