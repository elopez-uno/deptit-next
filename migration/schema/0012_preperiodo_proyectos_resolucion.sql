-- 0012: Preperiodo - resolucion y formalizacion de proyectos estimados (Bloque 9).
--
-- Solo decisiones NO derivables:
--   resolucion          pendiente | aprobado | no_aprobado (separada de "descartado",
--                       que es una decision de planificacion).
--   resolucion_modo     vinculado (proyecto oficial existente) | formalizado (creado
--                       con el writer oficial desde el Preperiodo). Solo si aprobado.
--   resuelto_en         momento de la resolucion (NULL si pendiente).
--   proyecto_investigacion_id / proyecto_extension_id
--                       vinculo con la fila oficial, una columna por tabla oficial
--                       (sin FK polimorfica): el tipo del estimado fija cual puede
--                       usarse. ON DELETE SET NULL: el borrado oficial (fisico, sin
--                       FKs entrantes) no se bloquea.
--   vinculo_proyecto_id id oficial vinculado (trazabilidad): si la fila oficial se
--                       elimina, la FK queda NULL y este id permite mostrar el
--                       "vinculo roto" en vez de un id silenciosamente invalido.
--   formalizacion_pendiente
--                       intento de formalizacion EN CURSO (datos oficiales que el
--                       usuario confirmo). Los writers oficiales certificados NO son
--                       atomicos (D6/E7: cada uno confirma su propio COMMIT), asi que
--                       la formalizacion es: 1) registrar el intento, 2) alta oficial
--                       con el servicio oficial, 3) vincular el estimado. Si 2 o 3
--                       fallan, el intento queda registrado y es reintentable sin
--                       duplicar (la identidad oficial es codigo, o nombre + fechas).
--                       NULL = sin formalizacion en curso. Solo con resolucion
--                       pendiente y proyecto no descartado.
-- No se copian datos del proyecto oficial: se leen desde su tabla.
-- Idempotente; ASCII.

ALTER TABLE public.preperiodo_proyectos_estimados
    ADD COLUMN IF NOT EXISTS resolucion text NOT NULL DEFAULT 'pendiente',
    ADD COLUMN IF NOT EXISTS resolucion_modo text,
    ADD COLUMN IF NOT EXISTS resuelto_en timestamp with time zone,
    ADD COLUMN IF NOT EXISTS proyecto_investigacion_id bigint,
    ADD COLUMN IF NOT EXISTS proyecto_extension_id bigint,
    ADD COLUMN IF NOT EXISTS vinculo_proyecto_id bigint,
    ADD COLUMN IF NOT EXISTS formalizacion_pendiente jsonb;

ALTER TABLE public.preperiodo_proyectos_estimados
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_resolucion_check,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_resolucion_modo_check,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_resuelto_en_check,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_vinculo_check,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_vinculo_tipo_check,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_vinculo_fk_check,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_aprobado_descartado_check,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_formalizacion_check,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_proy_inv_fkey,
    DROP CONSTRAINT IF EXISTS preperiodo_proyectos_estimados_proy_ext_fkey;

ALTER TABLE public.preperiodo_proyectos_estimados
    ADD CONSTRAINT preperiodo_proyectos_estimados_resolucion_check
        CHECK (resolucion IN ('pendiente', 'aprobado', 'no_aprobado')),
    ADD CONSTRAINT preperiodo_proyectos_estimados_resolucion_modo_check
        CHECK ((resolucion = 'aprobado') = (resolucion_modo IS NOT NULL)
               AND (resolucion_modo IS NULL OR resolucion_modo IN ('vinculado', 'formalizado'))),
    ADD CONSTRAINT preperiodo_proyectos_estimados_resuelto_en_check
        CHECK ((resolucion = 'pendiente') = (resuelto_en IS NULL)),
    -- Aprobado <=> hay vinculo oficial (trazabilidad); pendiente / no aprobado sin vinculo.
    ADD CONSTRAINT preperiodo_proyectos_estimados_vinculo_check
        CHECK ((resolucion = 'aprobado') = (vinculo_proyecto_id IS NOT NULL)),
    -- Investigacion solo con proyectos_investigacion; Extension solo con proyectos_extension.
    ADD CONSTRAINT preperiodo_proyectos_estimados_vinculo_tipo_check
        CHECK ((tipo = 'investigacion' AND proyecto_extension_id IS NULL)
               OR (tipo = 'extension' AND proyecto_investigacion_id IS NULL)),
    -- La FK viva coincide con el id de trazabilidad (o quedo NULL por borrado oficial).
    ADD CONSTRAINT preperiodo_proyectos_estimados_vinculo_fk_check
        CHECK ((proyecto_investigacion_id IS NULL OR proyecto_investigacion_id = vinculo_proyecto_id)
               AND (proyecto_extension_id IS NULL OR proyecto_extension_id = vinculo_proyecto_id)),
    -- Un proyecto descartado en la planificacion no puede estar aprobado.
    ADD CONSTRAINT preperiodo_proyectos_estimados_aprobado_descartado_check
        CHECK (NOT (descartado AND resolucion = 'aprobado')),
    -- Formalizacion en curso: solo pendiente, no descartado, y un objeto JSON.
    ADD CONSTRAINT preperiodo_proyectos_estimados_formalizacion_check
        CHECK (formalizacion_pendiente IS NULL
               OR (resolucion = 'pendiente' AND NOT descartado
                   AND jsonb_typeof(formalizacion_pendiente) = 'object')),
    ADD CONSTRAINT preperiodo_proyectos_estimados_proy_inv_fkey
        FOREIGN KEY (proyecto_investigacion_id) REFERENCES public.proyectos_investigacion (id) ON DELETE SET NULL,
    ADD CONSTRAINT preperiodo_proyectos_estimados_proy_ext_fkey
        FOREIGN KEY (proyecto_extension_id) REFERENCES public.proyectos_extension (id) ON DELETE SET NULL;

-- Un proyecto oficial se vincula a lo sumo a un estimado por Preperiodo.
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_proy_est_vinculo_inv
    ON public.preperiodo_proyectos_estimados (preperiodo_id, proyecto_investigacion_id)
    WHERE proyecto_investigacion_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_preperiodo_proy_est_vinculo_ext
    ON public.preperiodo_proyectos_estimados (preperiodo_id, proyecto_extension_id)
    WHERE proyecto_extension_id IS NOT NULL;
