# Preperíodo — Planta, Docencia, Carga y Proyectos (rama `feat-preperiodo-planta`)

Notas técnicas internas. Las reglas de negocio confirmadas (D1–D8, bloques 1–10) están en los
docstrings de cada módulo; acá va solo el mapa para orientarse.

## Módulos

| Archivo | Rol |
|---|---|
| `service.py` | Casos de uso. Cada writer: decisión B10 → transacción → SUCCESS auditado en la misma transacción. Las lecturas no auditan. |
| `repository.py` | SQL acotado por `preperiodos.institucion_id` / `departamento_id`. `integridad()` = verificación estructural de solo lectura. |
| `carga.py` | Motor PURO de carga local por docente (frente a comisión en horas únicas, fallback de carga semanal, saldo, avisos). |
| `institucional.py` | Consolidación institucional PURA (otros Preperíodos de la institución; referencia oficial fuera del total proyectado). |
| `proyectos_vigentes.py` | Proyección PURA de proyectos oficiales vigentes (participaciones del período anterior cronológico). |
| `proyectos_estimados.py` | Reglas PURAS de proyectos estimados, participantes y resolución (pendiente / aprobado / no aprobado / formalización en curso). |
| `validaciones.py` | Validación integral DERIVADA (bloqueos / advertencias / información). No persiste ni audita; consume la salida de los demás módulos sin reglas propias. |
| `identidad_cuil.py` | Extensión Preperíodo de la corrección de CUIL v168 (se invoca desde `docentes/identidad.migrar_referencias`). |

## Principios

- **Nada derivado se persiste.** Cargas, saldos, coberturas, conflictos, estados de validación y
  consolidaciones se calculan en cada lectura. Columnas que parecen derivadas y no lo son:
  `preperiodo_horarios*.horas` y `preperiodo_planta_designaciones.horas_proyectadas` (copias de
  las horas certificadas de la franja / designación en el momento de planificar),
  `preperiodo_oferta.capacidad_comision` y `preperiodo_comision_materias.carga_total_snapshot`
  (datos de planificación / foto del catálogo de la rama base).
- **Writers** solo en `audit.NEXT_WRITER_NAMES` (prefijo `preperiodo.`); `audit.WRITER_NAMES`
  (catálogo certificado) no se toca. Errores de negocio sin evento; DENIED/FAILED al
  `audit_store`; metadata solo por la allowlist de `audit.check_metadata`.
- **Rutas:** todas `POST` con ids en el cuerpo (sin path params, E5-A) y listadas en el `ALLOWED`
  estático del proxy `frontend/src/app/api/preperiodo/[[...path]]/route.ts`.
- **Permisos:** escritura = `usuario_departamento` / `superadmin` sobre el Preperíodo de su
  departamento; `coordinador_institucional` y `solo_lectura` leen. Los ids ajenos responden
  NOT_FOUND (no se revela existencia).

## Identidad (CUIL)

`preperiodo_planta`, `preperiodo_docentes_preliminares` y `preperiodo_referencia_docentes`
guardan CUIL. La corrección institucional (writer certificado v168) los acompaña en la MISMA
transacción, por institución:

- planta con identidad institucional (base, alta existente, preliminar ya vinculado): sí;
- preliminar NO vinculado (`tipo_alta = 'nuevo'`): no (es otra persona hasta que se vincule);
- referencia histórica de comisión: sí, con el mismo dedupe que v168;
- `preperiodo_referencia_historial` (traza) y todo lo que cuelga de `planta_id`: no cambia;
- destino ya presente en la planta del mismo Preperíodo: `IdentidadError`, no se fusionan personas.

Cualquier remanente suma a `remanentes` y la corrección completa revierte (`RemanentesError`).
`TABLAS_CUIL_V168` no cambia.

## Formalización de proyectos estimados (D6, no atómica)

`formalizar` registra el intento (`formalizacion_pendiente`) → alta oficial por el SERVICIO
oficial (su propio `_op`, auditoría y COMMIT) → vínculo del acto → vínculo del estimado. Cada paso
es reintentable; la identidad oficial es la regla de duplicados certificada (código, o nombre +
fechas). Si el alta oficial detecta un duplicado creado mientras tanto, no se crea otro: el
intento queda en `pendiente_de_vinculacion` y "Reintentar vinculación" lo vincula una sola vez.
Los helpers privados del servicio oficial (`_text`, `_anio`, `_fecha`) se usan en un único punto
(`PreperiodoService._datos_formalizacion`).

## Migraciones

`migration/schema/0005` … `0012`, en orden, idempotentes y ASCII. Se aplican como el owner
(`SET ROLE deptit_next_owner`); los default privileges del owner otorgan DML a la app y SELECT a
backup. Verificado: cadena sobre la base previa a la rama, repetible, con la misma huella
(columnas, constraints, índices, FKs) que dev.

## Deudas registradas (fuera de esta rama)

`feat-preperiodo-aprobacion`: resolución final de pendientes; requisitos para aprobar/cerrar
(consumir `validaciones`: `tecnicamente_integro`); materialización / control de participantes
cuando exista el período real; pase al período real; preliminares que requieren formalización
institucional; validación final de proyectos.

Dominio oficial: flujo de anulación / corrección de formalizaciones oficiales.
