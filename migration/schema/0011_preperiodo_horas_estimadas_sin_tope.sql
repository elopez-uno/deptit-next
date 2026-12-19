-- DEPTIT NEXT
-- Preperiodo: horas estimadas de proyectos SIN tope arbitrario (correccion
-- del Bloque 7).
--
-- Las validaciones certificadas de alta/edicion de participaciones en
-- Investigacion y Extension (validar_horas_v187) solo bloquean horas
-- negativas; el rango 0..100 existe unicamente en la importacion masiva
-- desde Excel. Por eso horas_estimadas deja de tener el tope 100 y el
-- limite tecnico de numeric(6,2):
--   * valor finito y > 0 (en PostgreSQL 'NaN' e 'Infinity' son mayores que
--     cualquier numero: "< 'Infinity'" excluye ambos);
--   * precision: 2 decimales, como round(horas, 2) del sistema oficial
--     (el servicio redondea antes de guardar).
-- La sobrecarga respecto de la capacidad se advierte en Carga, no bloquea.
--
-- Incremental e idempotente. ASCII. No modifica tablas oficiales.

ALTER TABLE public.preperiodo_proyecto_participantes
    DROP CONSTRAINT IF EXISTS preperiodo_proyecto_participantes_horas_check;

ALTER TABLE public.preperiodo_proyecto_participantes
    ALTER COLUMN horas_estimadas TYPE numeric;

ALTER TABLE public.preperiodo_proyecto_participantes
    ADD CONSTRAINT preperiodo_proyecto_participantes_horas_check
        CHECK (horas_estimadas > 0 AND horas_estimadas < 'Infinity'::numeric);
