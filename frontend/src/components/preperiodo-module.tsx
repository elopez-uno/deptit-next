"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Spinner } from "@/components/brand";
import { PlantaDocente } from "@/components/preperiodo-planta";
import { ProyectosVigentesPanel } from "@/components/preperiodo-proyectos";
import { ProyectosEstimadosPanel } from "@/components/preperiodo-proyectos-estimados";
import { ApiError } from "@/lib/auth";
import {
  type AbrirMateriaBody,
  type AbrirMateriaResult,
  type ActualizarComisionBody,
  type ActualizarOfertaBody,
  type BuscarMateriasFiltros,
  type BuscarMateriasResult,
  type CatalogosComision,
  type ComisionPlanificada,
  type GuardarComisionBody,
  type GuardarComisionResult,
  type MateriaEncontrada,
  type ModoInicioPreperiodo,
  type OfertaPreperiodo,
  type OpcionCurricular,
  type Preperiodo,
  type PreperiodoDetail,
  type PreperiodoOverview,
  type VinculoPreview,
  periodoReferenciaLabel,
  preperiodoApi,
  preperiodoLabel,
} from "@/lib/preperiodo";

type Feedback =
  | {
      tone: "success" | "warning" | "error" | "info";
      text: string;
    }
  | null;

// comisiones_planificadas no es editable: lo deriva el backend
// a partir de las comisiones planificadas reales.
type OfertaDraft = {
  matricula_estimada: string;
  capacidad_comision: string;
  ofertar: boolean;
  observaciones: string;
};

const toneClasses = {
  success: "border-emerald-200 bg-emerald-50 text-emerald-800",
  warning: "border-amber-200 bg-amber-50 text-amber-800",
  error: "border-red-200 bg-red-50 text-red-700",
  info: "border-brand-100 bg-brand-50 text-brand-800",
} as const;

type PestanaDetalle = "oferta" | "planta" | "investigacion" | "extension";

const PESTANAS_DETALLE: {
  key: PestanaDetalle;
  label: string;
}[] = [
  { key: "oferta", label: "Oferta y comisiones" },
  { key: "planta", label: "Planta docente" },
  { key: "investigacion", label: "Investigación" },
  { key: "extension", label: "Extensión" },
];

function draftFrom(row: OfertaPreperiodo): OfertaDraft {
  return {
    matricula_estimada:
      row.matricula_estimada === null
        ? ""
        : String(row.matricula_estimada),
    capacidad_comision:
      row.capacidad_comision === null
        ? ""
        : String(row.capacidad_comision),
    ofertar: row.ofertar,
    observaciones: row.observaciones ?? "",
  };
}

function nullableInteger(
  value: string,
  field: string
): number | null {
  const text = value.trim();

  if (text === "") return null;

  const parsed = Number(text);

  if (
    !Number.isInteger(parsed) ||
    parsed < 0
  ) {
    throw new ApiError(
      422,
      "INVALID_VALUE",
      `${field} debe ser un número entero mayor o igual a 0.`
    );
  }

  return parsed;
}

function requiredInteger(
  value: string,
  field: string
): number {
  const parsed = nullableInteger(
    value,
    field
  );

  if (parsed === null) {
    throw new ApiError(
      422,
      "INVALID_VALUE",
      `${field} es obligatorio.`
    );
  }

  return parsed;
}

const MODOS_INICIO: {
  value: ModoInicioPreperiodo;
  label: string;
}[] = [
  {
    value: "vacio",
    label: "Desde cero (vacío)",
  },
  {
    value: "mismo_cuatrimestre_anterior",
    label: "Mismo cuatrimestre del año anterior",
  },
];

function periodoBaseLabel(
  value: Preperiodo
): string {
  if (value.periodo_base_oferta_id === null) {
    return "Sin base (inicio vacío)";
  }

  if (value.periodo_base_oferta_nombre) {
    return value.periodo_base_oferta_nombre;
  }

  const periodo = [
    value.periodo_base_oferta_anio,
    value.periodo_base_oferta_semestre
      ? `${value.periodo_base_oferta_semestre}° cuatrimestre`
      : null,
  ]
    .filter(Boolean)
    .join(" - ");

  return (
    periodo ||
    `Período ${value.periodo_base_oferta_id}`
  );
}

function plural(
  count: number,
  singular: string,
  pluralForm: string
): string {
  return `${count} ${count === 1 ? singular : pluralForm}`;
}

export function PreperiodoModule({
  onAuthError,
}: {
  onAuthError: (e: unknown) => void;
}) {
  const [overview, setOverview] =
    useState<PreperiodoOverview | null>(null);

  const [detail, setDetail] =
    useState<PreperiodoDetail | null>(null);

  const [drafts, setDrafts] =
    useState<Record<number, OfertaDraft>>({});

  const [loading, setLoading] =
    useState(true);

  const [loadingDetail, setLoadingDetail] =
    useState(false);

  const [loadError, setLoadError] =
    useState<ApiError | null>(null);

  const [feedback, setFeedback] =
    useState<Feedback>(null);

  const [busyRow, setBusyRow] =
    useState<number | null>(null);

  const [creating, setCreating] =
    useState(false);

  const [anio, setAnio] = useState(
    String(new Date().getFullYear())
  );

  const [semestre, setSemestre] =
    useState("1");

  const [modoInicio, setModoInicio] =
    useState<ModoInicioPreperiodo>("vacio");

  const [observacionesCrear, setObservacionesCrear] =
    useState("");

  const [tab, setTab] =
    useState<PestanaDetalle>("oferta");

  const handleError = useCallback(
    (err: unknown): ApiError => {
      if (
        err instanceof ApiError &&
        err.status === 401
      ) {
        onAuthError(err);
      }

      return err instanceof ApiError
        ? err
        : new ApiError(
            0,
            "ERROR",
            "No se pudo completar la operación."
          );
    },
    [onAuthError]
  );

  const applyDetail = useCallback(
    (value: PreperiodoDetail) => {
      setDetail(value);

      const next: Record<
        number,
        OfertaDraft
      > = {};

      for (const row of value.oferta) {
        next[row.id] = draftFrom(row);
      }

      setDrafts(next);
    },
    []
  );

  // Relee el detalle tras crear/modificar/eliminar
  // comisiones. Conserva los borradores de oferta
  // que el usuario todavía no guardó.
  const refreshDetail = useCallback(
    async (id: number) => {
      const value =
        await preperiodoApi.detail(id);

      setDetail(value);

      setDrafts((current) => {
        const next: Record<
          number,
          OfertaDraft
        > = {};

        for (const row of value.oferta) {
          next[row.id] =
            current[row.id] ??
            draftFrom(row);
        }

        return next;
      });
    },
    []
  );

  const loadDetail = useCallback(
    async (id: number) => {
      setLoadingDetail(true);
      setFeedback(null);

      try {
        const value =
          await preperiodoApi.detail(id);

        applyDetail(value);
      } catch (err) {
        const apiError = handleError(err);

        setFeedback({
          tone: "error",
          text: apiError.message,
        });
      } finally {
        setLoadingDetail(false);
      }
    },
    [applyDetail, handleError]
  );

  const loadOverview = useCallback(
    async () => {
      setLoading(true);
      setLoadError(null);

      try {
        const value =
          await preperiodoApi.overview();

        setOverview(value);

        if (value.preperiodos.length === 0) {
          setDetail(null);
          setDrafts({});
          return;
        }

        const selected =
          value.preperiodos.find(
            (item) => item.activo
          ) ?? value.preperiodos[0];

        const detailValue =
          await preperiodoApi.detail(
            selected.id
          );

        applyDetail(detailValue);
      } catch (err) {
        const apiError = handleError(err);
        setLoadError(apiError);
      } finally {
        setLoading(false);
      }
    },
    [applyDetail, handleError]
  );

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const currentId =
    detail?.preperiodo.id ?? null;

  const puedeEscribir =
    overview?.permisos.puede_escribir ??
    false;

  const editable =
    Boolean(
      puedeEscribir &&
        detail?.preperiodo.activo &&
        detail?.preperiodo.estado ===
          "borrador"
    );

  async function createPreperiodo() {
    setFeedback(null);

    try {
      const targetYear =
        requiredInteger(
          anio,
          "El año objetivo"
        );

      const targetSemester =
        requiredInteger(
          semestre,
          "El cuatrimestre"
        );

      if (
        targetSemester !== 1 &&
        targetSemester !== 2
      ) {
        throw new ApiError(
          422,
          "INVALID_SEMESTER",
          "El cuatrimestre debe ser 1 o 2."
        );
      }

      setCreating(true);

      const created =
        await preperiodoApi.create({
          anio_objetivo: targetYear,
          semestre_objetivo:
            targetSemester,
          modo_inicio: modoInicio,
          observaciones:
            observacionesCrear.trim(),
        });

      applyDetail(created);

      const refreshed =
        await preperiodoApi.overview();

      setOverview(refreshed);

      setObservacionesCrear("");

      setFeedback({
        tone: "success",
        text:
          created.modo_inicio === "vacio" ||
          created.periodo_base_oferta === null
            ? "Preperíodo creado desde cero. No hay comisiones ni oferta inicial cargadas."
            : `Preperíodo creado tomando como base ${periodoReferenciaLabel(
                created.periodo_base_oferta
              )}: se copiaron ${plural(
                created.comisiones_copiadas,
                "comisión",
                "comisiones"
              )} y se cargaron ${plural(
                created.oferta.length,
                "línea de oferta",
                "líneas de oferta"
              )}.`,
      });
    } catch (err) {
      const apiError = handleError(err);

      setFeedback({
        tone: "error",
        text: apiError.message,
      });
    } finally {
      setCreating(false);
    }
  }

  async function saveOffer(
    row: OfertaPreperiodo
  ) {
    const draft = drafts[row.id];

    if (!draft) return;

    setFeedback(null);

    try {
      const body: ActualizarOfertaBody = {
        matricula_estimada:
          nullableInteger(
            draft.matricula_estimada,
            "La matrícula estimada"
          ),

        capacidad_comision:
          nullableInteger(
            draft.capacidad_comision,
            "La capacidad por comisión"
          ),

        ofertar: draft.ofertar,

        observaciones:
          draft.observaciones.trim(),
      };

      setBusyRow(row.id);

      const result =
        await preperiodoApi.updateOffer(
          row.id,
          body
        );

      if (!detail) return;

      // Conserva preperiodo y comisiones; solo se
      // reemplaza la oferta devuelta por el backend.
      applyDetail({
        ...detail,
        oferta: result.oferta,
        comisiones_sin_oferta:
          result.comisiones_sin_oferta,
      });

      setFeedback({
        tone: "success",
        text: `Se actualizó ${row.codigo ?? row.asignatura ?? "la asignatura"}.`,
      });
    } catch (err) {
      const apiError = handleError(err);

      setFeedback({
        tone: "error",
        text: apiError.message,
      });
    } finally {
      setBusyRow(null);
    }
  }

  function patchDraft(
    id: number,
    patch: Partial<OfertaDraft>
  ) {
    setDrafts((current) => ({
      ...current,
      [id]: {
        ...current[id],
        ...patch,
      },
    }));
  }

  if (loading) {
    return (
      <div className="flex min-h-[18rem] items-center justify-center">
        <Spinner />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="rounded-xl border border-red-200 bg-red-50 p-5">
        <p className="font-medium text-red-800">
          No se pudo cargar Preperíodo
        </p>

        <p className="mt-1 text-sm text-red-700">
          {loadError.message}
        </p>

        <button
          type="button"
          onClick={() => void loadOverview()}
          className="mt-4 rounded-lg border border-red-300 bg-white px-4 py-2 text-sm font-medium text-red-700 hover:bg-red-100"
        >
          Reintentar
        </button>
      </div>
    );
  }

  if (!overview) return null;

  return (
    <section className="space-y-6">
      <div>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-brand-950">
              Preperíodo
            </h1>

            <p className="mt-1 text-sm text-slate-500">
              Planificación preliminar de oferta y demanda antes de convertirla en información oficial.
            </p>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm text-slate-600">
            <span className="font-medium text-slate-900">
              {overview.contexto.departamento.nombre}
            </span>
          </div>
        </div>
      </div>

      {feedback && (
        <div
          role="status"
          className={`rounded-xl border px-4 py-3 text-sm ${toneClasses[feedback.tone]}`}
        >
          {feedback.text}
        </div>
      )}

      {puedeEscribir && (
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="font-semibold text-slate-900">
            Crear Preperíodo
          </h2>

          <p className="mt-1 text-sm text-slate-500">
            El período objetivo puede ser futuro. Podés empezar desde cero o tomar como base el mismo cuatrimestre del año anterior: en ese caso se copian sus comisiones y se carga su matrícula histórica como oferta inicial.
          </p>

          <div className="mt-4 grid gap-4 md:grid-cols-4">
            <label className="text-sm text-slate-700">
              <span className="mb-1 block font-medium">
                Año objetivo
              </span>

              <input
                type="number"
                min="2000"
                max="2200"
                value={anio}
                onChange={(event) =>
                  setAnio(event.target.value)
                }
                className="w-full rounded-lg border border-slate-300 px-3 py-2 outline-none focus:border-brand-500"
              />
            </label>

            <label className="text-sm text-slate-700">
              <span className="mb-1 block font-medium">
                Cuatrimestre
              </span>

              <select
                value={semestre}
                onChange={(event) =>
                  setSemestre(
                    event.target.value
                  )
                }
                className="w-full rounded-lg border border-slate-300 px-3 py-2 outline-none focus:border-brand-500"
              >
                <option value="1">
                  1° cuatrimestre
                </option>
                <option value="2">
                  2° cuatrimestre
                </option>
              </select>
            </label>

            <label className="text-sm text-slate-700 md:col-span-2">
              <span className="mb-1 block font-medium">
                Punto de partida
              </span>

              <select
                value={modoInicio}
                onChange={(event) =>
                  setModoInicio(
                    event.target
                      .value as ModoInicioPreperiodo
                  )
                }
                className="w-full rounded-lg border border-slate-300 px-3 py-2 outline-none focus:border-brand-500"
              >
                {MODOS_INICIO.map((item) => (
                  <option
                    key={item.value}
                    value={item.value}
                  >
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <label className="mt-4 block text-sm text-slate-700">
            <span className="mb-1 block font-medium">
              Observaciones
            </span>

            <textarea
              value={observacionesCrear}
              onChange={(event) =>
                setObservacionesCrear(
                  event.target.value
                )
              }
              rows={2}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 outline-none focus:border-brand-500"
            />
          </label>

          <div className="mt-4">
            <button
              type="button"
              disabled={creating}
              onClick={() =>
                void createPreperiodo()
              }
              className="inline-flex items-center gap-2 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {creating && <Spinner />}
              Crear Preperíodo
            </button>
          </div>
        </div>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-semibold text-slate-900">
              Preperíodos registrados
            </h2>

            <p className="mt-1 text-sm text-slate-500">
              Solo puede existir uno activo por departamento y período objetivo.
            </p>
          </div>

          {overview.preperiodos.length > 0 && (
            <select
              value={currentId ?? ""}
              disabled={loadingDetail}
              onChange={(event) =>
                void loadDetail(
                  Number(event.target.value)
                )
              }
              className="min-w-64 rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-brand-500"
            >
              {overview.preperiodos.map(
                (item) => (
                  <option
                    key={item.id}
                    value={item.id}
                  >
                    {preperiodoLabel(item)}
                    {item.activo
                      ? " · Activo"
                      : ""}
                    {" · "}
                    {item.estado}
                  </option>
                )
              )}
            </select>
          )}
        </div>

        {overview.preperiodos.length === 0 && (
          <div className="mt-5 rounded-xl border border-dashed border-slate-300 px-6 py-10 text-center text-sm text-slate-500">
            Todavía no hay Preperíodos registrados para este departamento.
          </div>
        )}
      </div>

      {loadingDetail && (
        <div className="flex justify-center py-12">
          <Spinner />
        </div>
      )}

      {!loadingDetail && detail && (
        <>
          <div className="grid gap-4 md:grid-cols-4">
            <SummaryCard
              label="Período objetivo"
              value={preperiodoLabel(
                detail.preperiodo
              )}
            />

            <SummaryCard
              label="Base de oferta"
              value={periodoBaseLabel(
                detail.preperiodo
              )}
            />

            <SummaryCard
              label="Estado"
              value={
                detail.preperiodo.estado
              }
            />

            <SummaryCard
              label="Líneas de oferta"
              value={String(
                detail.oferta.length
              )}
            />
          </div>

          {!editable && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
              Este Preperíodo está disponible en modo de consulta. Las modificaciones requieren un Preperíodo activo en estado borrador y permisos de escritura.
            </div>
          )}

          <div
            role="tablist"
            aria-label="Pestañas del Preperíodo"
            className="flex gap-1 overflow-x-auto border-b border-slate-200"
          >
            {PESTANAS_DETALLE.map((t) => (
              <button
                key={t.key}
                type="button"
                role="tab"
                aria-selected={tab === t.key}
                onClick={() => setTab(t.key)}
                className={`-mb-px shrink-0 border-b-2 px-3 py-2 text-sm transition ${
                  tab === t.key
                    ? "border-brand-600 font-medium text-brand-800"
                    : "border-transparent text-slate-500 hover:text-slate-800"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          {tab === "planta" && (
            <PlantaDocente
              key={detail.preperiodo.id}
              preperiodoId={
                detail.preperiodo.id
              }
              onError={handleError}
            />
          )}

          {(tab === "investigacion" || tab === "extension") && (
            <div className="space-y-8">
              <ProyectosVigentesPanel
                key={`${detail.preperiodo.id}-${tab}-vigentes`}
                preperiodoId={detail.preperiodo.id}
                tipo={tab}
                onError={handleError}
              />
              <ProyectosEstimadosPanel
                key={`${detail.preperiodo.id}-${tab}-estimados`}
                preperiodoId={detail.preperiodo.id}
                tipo={tab}
                onError={handleError}
              />
            </div>
          )}

          {tab === "oferta" && (
          <>
          <ComisionesPlanificadas
            key={detail.preperiodo.id}
            preperiodoId={
              detail.preperiodo.id
            }
            comisiones={detail.comisiones}
            catalogos={detail.catalogos}
            editable={editable}
            onRefresh={refreshDetail}
            onError={handleError}
          />

          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="border-b border-slate-200 px-5 py-4">
              <h2 className="font-semibold text-slate-900">
                Oferta y demanda
              </h2>

              <p className="mt-1 text-sm text-slate-500">
                La matrícula histórica proviene del período base de oferta, cuando el Preperíodo se inició desde el mismo cuatrimestre del año anterior. La proyección docente y su cobertura se completarán en la etapa de Planta.
              </p>

              <p className="mt-1 text-xs text-slate-500">
                &quot;Comisiones planificadas&quot; se calcula con las comisiones creadas arriba: cada comisión cuenta una vez en la línea de su materia principal (y de su opción específica, si es Optativa/Electiva). Las materias adicionales de una comisión multicódigo no suman en sus propias líneas.
              </p>

              {detail.comisiones_sin_oferta > 0 && (
                <p className="mt-2 text-xs font-medium text-amber-700">
                  {plural(
                    detail.comisiones_sin_oferta,
                    "comisión planificada no tiene",
                    "comisiones planificadas no tienen"
                  )}{" "}
                  línea de oferta para su materia principal.
                </p>
              )}
            </div>

            {detail.oferta.length === 0 ? (
              <div className="px-6 py-12 text-center text-sm text-slate-500">
                No hay líneas de oferta cargadas.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-[1700px] w-full text-left text-sm">
                  <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
                    <tr>
                      <Th>Código</Th>
                      <Th>Asignatura</Th>
                      <Th>Opción específica</Th>
                      <Th>Carrera/s</Th>
                      <Th>Matrícula histórica</Th>
                      <Th>Matrícula estimada</Th>
                      <Th>Capacidad</Th>
                      <Th>Comisiones sugeridas</Th>
                      <Th>Comisiones planificadas</Th>
                      <Th>Diferencia</Th>
                      <Th>Docentes proyectados</Th>
                      <Th>Cobertura</Th>
                      <Th>Alumnos / comisión</Th>
                      <Th>Ofertar</Th>
                      <Th>Observaciones</Th>
                      <Th />
                    </tr>
                  </thead>

                  <tbody className="divide-y divide-slate-100">
                    {detail.oferta.map(
                      (row) => {
                        const draft =
                          drafts[row.id] ??
                          draftFrom(row);

                        return (
                          <tr
                            key={row.id}
                            className={
                              draft.ofertar
                                ? "bg-white"
                                : "bg-slate-50 opacity-70"
                            }
                          >
                            <Td>
                              {row.codigo ?? "—"}
                            </Td>

                            <Td>
                              <div className="max-w-72 whitespace-normal font-medium text-slate-900">
                                {row.asignatura ??
                                  "—"}
                              </div>
                            </Td>

                            <Td>
                              <div className="max-w-56 whitespace-normal">
                                {row.materia_especifica ??
                                  "—"}
                              </div>
                            </Td>

                            <Td>
                              <CarrerasLinea
                                carreras={row.carreras}
                                fuente={
                                  row.carreras_fuente
                                }
                              />
                            </Td>

                            <Td align="right">
                              {row.matricula_historica ??
                                "—"}
                            </Td>

                            <Td>
                              <NumberInput
                                value={
                                  draft.matricula_estimada
                                }
                                disabled={
                                  !editable
                                }
                                onChange={(
                                  value
                                ) =>
                                  patchDraft(
                                    row.id,
                                    {
                                      matricula_estimada:
                                        value,
                                    }
                                  )
                                }
                              />
                            </Td>

                            <Td>
                              <NumberInput
                                value={
                                  draft.capacidad_comision
                                }
                                disabled={
                                  !editable
                                }
                                onChange={(
                                  value
                                ) =>
                                  patchDraft(
                                    row.id,
                                    {
                                      capacidad_comision:
                                        value,
                                    }
                                  )
                                }
                              />
                            </Td>

                            <Td align="right">
                              {row.comisiones_sugeridas ??
                                "—"}
                            </Td>

                            <Td align="right">
                              <span className="font-medium text-slate-900">
                                {
                                  row.comisiones_planificadas
                                }
                              </span>

                              {row.lineas_misma_materia >
                                1 && (
                                <div className="text-[11px] font-normal text-slate-400">
                                  misma materia en{" "}
                                  {
                                    row.lineas_misma_materia
                                  }{" "}
                                  líneas
                                </div>
                              )}
                            </Td>

                            <Td>
                              <DiferenciaComisiones
                                sugeridas={
                                  row.comisiones_sugeridas
                                }
                                planificadas={
                                  row.comisiones_planificadas
                                }
                              />
                            </Td>

                            <Td align="right">
                              {
                                row.docentes_proyectados
                              }
                            </Td>

                            <Td>
                              <span
                                className={
                                  row.cobertura ===
                                  "Cubierta"
                                    ? "rounded-full bg-emerald-50 px-2 py-1 text-xs font-medium text-emerald-700"
                                    : "rounded-full bg-amber-50 px-2 py-1 text-xs font-medium text-amber-700"
                                }
                              >
                                {
                                  row.cobertura
                                }
                              </span>
                            </Td>

                            <Td align="right">
                              {row.alumnos_por_comision ??
                                "—"}
                            </Td>

                            <Td>
                              <input
                                type="checkbox"
                                checked={
                                  draft.ofertar
                                }
                                disabled={
                                  !editable
                                }
                                onChange={(
                                  event
                                ) =>
                                  patchDraft(
                                    row.id,
                                    {
                                      ofertar:
                                        event
                                          .target
                                          .checked,
                                    }
                                  )
                                }
                                className="h-4 w-4 accent-brand-600"
                              />
                            </Td>

                            <Td>
                              <input
                                type="text"
                                value={
                                  draft.observaciones
                                }
                                disabled={
                                  !editable
                                }
                                onChange={(
                                  event
                                ) =>
                                  patchDraft(
                                    row.id,
                                    {
                                      observaciones:
                                        event
                                          .target
                                          .value,
                                    }
                                  )
                                }
                                className="w-56 rounded-md border border-slate-300 px-2 py-1.5 disabled:bg-slate-100"
                              />
                            </Td>

                            <Td>
                              {editable && (
                                <button
                                  type="button"
                                  disabled={
                                    busyRow ===
                                    row.id
                                  }
                                  onClick={() =>
                                    void saveOffer(
                                      row
                                    )
                                  }
                                  className="inline-flex items-center gap-2 rounded-md border border-brand-200 bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-800 hover:bg-brand-100 disabled:opacity-50"
                                >
                                  {busyRow ===
                                    row.id && (
                                    <Spinner />
                                  )}
                                  Guardar
                                </button>
                              )}
                            </Td>
                          </tr>
                        );
                      }
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          </>
          )}
        </>
      )}
    </section>
  );
}

// ------------------------------------------------------------------
// Comisiones planificadas
// ------------------------------------------------------------------

type ComisionForm = {
  nombre_comision: string;
  turno: string;
  sede: string;
  modalidad: string;
  observaciones: string;
};

type ModoEditor =
  | { kind: "crear" }
  | {
      kind: "editar";
      comision: ComisionPlanificada;
    };

type TipoComision =
  | "oe"
  | "multicodigo"
  | "compartida"
  | "normal";

type VinculoSnapshot = Pick<
  VinculoPreview,
  | "materia_id"
  | "codigo_snapshot"
  | "asignatura_snapshot"
  | "carrera_snapshot"
  | "plan_version_snapshot"
  | "anio_snapshot"
  | "cuatrimestre_snapshot"
>;

const FORM_VACIO: ComisionForm = {
  nombre_comision: "",
  turno: "",
  sede: "",
  modalidad: "",
  observaciones: "",
};

const FILTROS_VACIOS: BuscarMateriasFiltros = {
  codigo: "",
  nombre: "",
  cuatrimestre: "",
  escuela: "",
  carrera: "",
};

// Límites de renderizado: la búsqueda y los adicionales
// pueden devolver miles de materias.
const MAX_MATERIAS_VISIBLES = 100;
const MIN_CARACTERES_ADICIONAL = 2;
const MAX_ADICIONALES_VISIBLES = 30;

const inputClass =
  "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-brand-500 disabled:bg-slate-100";

function normalizarBusqueda(value: string) {
  return value
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .trim();
}

// Ajusta un valor guardado al ítem equivalente del catálogo
// ("Tarde" -> "tarde"). Si no hay equivalente se conserva.
function valorDeCatalogo(
  value: string | null,
  options: string[]
): string {
  const text = (value ?? "").trim();

  if (!text) return "";

  const norm = normalizarBusqueda(text);

  return (
    options.find(
      (option) => normalizarBusqueda(option) === norm
    ) ?? text
  );
}

function textoOGuion(
  value: string | number | null | undefined
) {
  if (value === null || value === undefined) {
    return "—";
  }

  const text = String(value).trim();

  return text === "" ? "—" : text;
}

function idsDeVinculos(
  rows: { materia_id: number | null }[]
): Set<number> {
  const ids = new Set<number>();

  for (const row of rows) {
    if (row.materia_id !== null) {
      ids.add(row.materia_id);
    }
  }

  return ids;
}

function mismosIds(
  a: Set<number>,
  b: Set<number>
) {
  if (a.size !== b.size) return false;

  for (const id of a) {
    if (!b.has(id)) return false;
  }

  return true;
}

function vinculoTitulo(v: VinculoSnapshot) {
  return (
    [v.codigo_snapshot, v.asignatura_snapshot]
      .map((part) => (part ?? "").trim())
      .filter(Boolean)
      .join(" · ") ||
    `Materia #${v.materia_id ?? "—"}`
  );
}

function vinculoDetalle(v: VinculoSnapshot) {
  const plan = (v.plan_version_snapshot ?? "").trim();
  const anio = String(v.anio_snapshot ?? "").trim();
  const cuat = String(
    v.cuatrimestre_snapshot ?? ""
  ).trim();

  return [
    (v.carrera_snapshot ?? "").trim(),
    plan ? `Plan ${plan}` : "",
    anio ? `Año ${anio}` : "",
    cuat ? `Cuat. ${cuat}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

function cantidadCodigos(
  rows: VinculoSnapshot[]
) {
  return new Set(
    rows
      .map((row) =>
        (row.codigo_snapshot ?? "")
          .trim()
          .toUpperCase()
      )
      .filter(Boolean)
  ).size;
}

// Solo usa datos que provee el backend: opción curricular,
// origen de los vínculos (manual/edición) y cantidad de vínculos.
function tipoComision(
  c: ComisionPlanificada
): TipoComision {
  if (
    c.opcion_curricular_id !== null ||
    Boolean(c.materia_especifica)
  ) {
    return "oe";
  }

  if (
    c.materias.some((m) =>
      (m.origen ?? "").includes("multicodigo")
    )
  ) {
    return "multicodigo";
  }

  if (c.materias.length > 1) {
    return "compartida";
  }

  return "normal";
}

const tipoComisionInfo: Record<
  TipoComision,
  { label: string; className: string }
> = {
  oe: {
    label: "Optativa/Electiva",
    className: "bg-violet-50 text-violet-700",
  },
  multicodigo: {
    label: "Multicódigo",
    className: "bg-sky-50 text-sky-700",
  },
  compartida: {
    label: "Compartida",
    className: "bg-amber-50 text-amber-700",
  },
  normal: {
    label: "Normal",
    className: "bg-slate-100 text-slate-600",
  },
};

function origenLabel(c: ComisionPlanificada) {
  if (c.origen === "manual") return "Manual";

  if (c.origen === "periodo_anterior") {
    return c.periodo_origen_nombre
      ? `Período anterior: ${c.periodo_origen_nombre}`
      : "Período anterior";
  }

  return textoOGuion(c.origen);
}

function opcionCurricularLabel(
  o: OpcionCurricular
) {
  const nombre =
    o.codigo && o.nombre
      ? `${o.codigo} - ${o.nombre}`
      : o.nombre ?? o.codigo ?? `Opción ${o.id}`;

  return [nombre, o.escuela_oferente, o.estado]
    .map((part) => (part ?? "").trim())
    .filter(Boolean)
    .join(" · ");
}

function ComisionesPlanificadas({
  preperiodoId,
  comisiones,
  catalogos,
  editable,
  onRefresh,
  onError,
}: {
  preperiodoId: number;
  comisiones: ComisionPlanificada[];
  catalogos: CatalogosComision;
  editable: boolean;
  onRefresh: (preperiodoId: number) => Promise<void>;
  onError: (err: unknown) => ApiError;
}) {
  const [feedback, setFeedback] =
    useState<Feedback>(null);

  // Buscador de materias
  const [filtros, setFiltros] =
    useState<BuscarMateriasFiltros>(
      FILTROS_VACIOS
    );

  const [busqueda, setBusqueda] =
    useState<BuscarMateriasResult | null>(null);

  const [buscando, setBuscando] =
    useState(false);

  const busquedaSeq = useRef(0);
  const cargaInicial = useRef(false);

  // Composición y formulario
  const [modo, setModo] = useState<ModoEditor>({
    kind: "crear",
  });

  const [composicion, setComposicion] =
    useState<AbrirMateriaBody | null>(null);

  const [apertura, setApertura] =
    useState<AbrirMateriaResult | null>(null);

  const [componiendo, setComponiendo] =
    useState(false);

  const [errorEdicion, setErrorEdicion] =
    useState<string | null>(null);

  const [confirmaReemplazo, setConfirmaReemplazo] =
    useState(false);

  // Edición: false = solo datos no académicos (se guarda con
  // recomponer=false y los vínculos se conservan intactos).
  // Pasa a true cuando el usuario cambia adicionales u opción.
  const [composicionModificada, setComposicionModificada] =
    useState(false);

  const [queryAdicional, setQueryAdicional] =
    useState("");

  const [form, setForm] =
    useState<ComisionForm>(FORM_VACIO);

  const [guardando, setGuardando] =
    useState(false);

  // Eliminación
  const [confirmarEliminarId, setConfirmarEliminarId] =
    useState<number | null>(null);

  const [eliminandoId, setEliminandoId] =
    useState<number | null>(null);

  const editorRef =
    useRef<HTMLDivElement>(null);

  const ocupado =
    componiendo ||
    guardando ||
    eliminandoId !== null;

  const buscar = useCallback(
    async (next: BuscarMateriasFiltros) => {
      const seq = ++busquedaSeq.current;

      setBuscando(true);

      try {
        const result =
          await preperiodoApi.buscarMaterias(
            preperiodoId,
            next
          );

        if (seq === busquedaSeq.current) {
          setBusqueda(result);
        }
      } catch (err) {
        if (seq === busquedaSeq.current) {
          setFeedback({
            tone: "error",
            text: onError(err).message,
          });
        }
      } finally {
        if (seq === busquedaSeq.current) {
          setBuscando(false);
        }
      }
    },
    [preperiodoId, onError]
  );

  // Una única búsqueda inicial para poblar los filtros.
  // No selecciona ninguna materia.
  useEffect(() => {
    if (!editable || cargaInicial.current) {
      return;
    }

    cargaInicial.current = true;
    void buscar(FILTROS_VACIOS);
  }, [editable, buscar]);

  useEffect(() => {
    if (modo.kind === "editar") {
      editorRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    }
  }, [modo]);

  const vinculosGuardados = useMemo(
    () =>
      modo.kind === "editar"
        ? idsDeVinculos(modo.comision.materias)
        : null,
    [modo]
  );

  // En edición: ¿guardar mantiene exactamente los
  // vínculos actuales de la comisión?
  const coincideConGuardado = useMemo(() => {
    if (!vinculosGuardados || !apertura) {
      return null;
    }

    return mismosIds(
      vinculosGuardados,
      idsDeVinculos(apertura.vinculos_preview)
    );
  }, [vinculosGuardados, apertura]);

  const adicionalesIndex = useMemo(
    () =>
      (apertura?.adicionales_disponibles ?? []).map(
        (item) => ({
          item,
          norm: normalizarBusqueda(item.etiqueta),
        })
      ),
    [apertura]
  );

  const etiquetasAdicionales = useMemo(() => {
    const map = new Map<number, string>();

    for (const item of apertura?.adicionales_disponibles ??
      []) {
      map.set(item.materia_id, item.etiqueta);
    }

    return map;
  }, [apertura]);

  const resultadosAdicionales = useMemo(() => {
    const query = normalizarBusqueda(queryAdicional);

    if (query.length < MIN_CARACTERES_ADICIONAL) {
      return { items: [], total: 0 };
    }

    const terms = query
      .split(/\s+/)
      .filter(Boolean);

    const seleccionados = new Set(
      composicion?.adicionales ?? []
    );

    const matches = adicionalesIndex.filter(
      ({ item, norm }) =>
        !seleccionados.has(item.materia_id) &&
        terms.every((term) => norm.includes(term))
    );

    return {
      items: matches
        .slice(0, MAX_ADICIONALES_VISIBLES)
        .map((match) => match.item),
      total: matches.length,
    };
  }, [
    queryAdicional,
    adicionalesIndex,
    composicion,
  ]);

  function etiquetaAdicional(id: number) {
    const etiqueta = etiquetasAdicionales.get(id);

    if (etiqueta) return etiqueta;

    const item = apertura?.seleccion.find(
      (s) => s.materia_id === id
    );

    if (item) {
      return [item.codigo, item.asignatura]
        .filter(Boolean)
        .join(" - ");
    }

    return `Materia #${id}`;
  }

  function cambiarFiltroSelect(
    campo: "cuatrimestre" | "escuela" | "carrera",
    valor: string
  ) {
    // Las carreras disponibles dependen de la escuela.
    const next: BuscarMateriasFiltros = {
      ...filtros,
      [campo]: valor,
      ...(campo === "escuela"
        ? { carrera: "" }
        : {}),
    };

    setFiltros(next);
    void buscar(next);
  }

  async function aplicarComposicion(
    next: AbrirMateriaBody
  ): Promise<boolean> {
    setComponiendo(true);
    setFeedback(null);

    try {
      const result =
        await preperiodoApi.abrirMateria(
          preperiodoId,
          next
        );

      setComposicion({
        materia_id: next.materia_id,
        adicionales:
          result.adicionales_seleccionados,
        opcion_curricular_id:
          result.opcion_curricular_id,
      });

      setApertura(result);
      setConfirmaReemplazo(false);

      // Solo los cambios del usuario pasan por acá (la
      // reconstrucción de edición usa la API directamente).
      if (modo.kind === "editar") {
        setComposicionModificada(true);
      }

      return true;
    } catch (err) {
      // Se conserva la composición anterior.
      setFeedback({
        tone: "error",
        text: onError(err).message,
      });

      return false;
    } finally {
      setComponiendo(false);
    }
  }

  function limpiarEditor() {
    setModo({ kind: "crear" });
    setComposicion(null);
    setApertura(null);
    setErrorEdicion(null);
    setConfirmaReemplazo(false);
    setComposicionModificada(false);
    setQueryAdicional("");
    setForm(FORM_VACIO);
  }

  async function seleccionarMateria(
    materia: MateriaEncontrada
  ) {
    setModo({ kind: "crear" });
    setErrorEdicion(null);
    setQueryAdicional("");
    setComposicion(null);
    setApertura(null);

    const ok = await aplicarComposicion({
      materia_id: materia.materia_id,
      adicionales: [],
      opcion_curricular_id: null,
    });

    if (ok) {
      editorRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    }
  }

  async function agregarAdicional(id: number) {
    if (!composicion) return;

    const ok = await aplicarComposicion({
      ...composicion,
      adicionales: [
        ...composicion.adicionales,
        id,
      ],
    });

    // Evita que quede "Sin coincidencias" por haber elegido
    // la única coincidencia.
    if (ok) {
      setQueryAdicional("");
    }
  }

  function quitarAdicional(id: number) {
    if (!composicion) return;

    void aplicarComposicion({
      ...composicion,
      adicionales: composicion.adicionales.filter(
        (value) => value !== id
      ),
    });
  }

  function elegirOpcion(value: string) {
    if (!composicion) return;

    void aplicarComposicion({
      ...composicion,
      opcion_curricular_id:
        value === "" ? null : Number(value),
    });
  }

  function iniciarEdicion(c: ComisionPlanificada) {
    setFeedback(null);
    setConfirmarEliminarId(null);
    setModo({ kind: "editar", comision: c });

    setForm({
      nombre_comision: c.nombre_comision ?? "",
      turno: valorDeCatalogo(c.turno, catalogos.turnos),
      sede: valorDeCatalogo(c.sede, catalogos.sedes),
      modalidad: valorDeCatalogo(
        c.modalidad,
        catalogos.modalidades
      ),
      observaciones: c.observaciones ?? "",
    });

    void reconstruirComposicion(c);
  }

  // El backend no persiste los adicionales: guarda la
  // materia principal canónica y los vínculos expandidos
  // por plan/carrera. Se derivan los adicionales a partir
  // de los vínculos guardados que figuran como adicionales
  // disponibles. La reconstrucción solo se usa para MOSTRAR
  // la composición y como punto de partida si el usuario la
  // cambia; si no la cambia se guarda con recomponer=false
  // y los vínculos guardados se conservan exactamente.
  async function reconstruirComposicion(
    c: ComisionPlanificada
  ) {
    setComposicion(null);
    setApertura(null);
    setErrorEdicion(null);
    setConfirmaReemplazo(false);
    setComposicionModificada(false);
    setQueryAdicional("");

    if (c.materia_id === null) {
      setErrorEdicion(
        "La comisión no tiene una materia principal registrada, por lo que no se puede mostrar ni cambiar su composición académica."
      );
      return;
    }

    setComponiendo(true);

    try {
      const base: AbrirMateriaBody = {
        materia_id: c.materia_id,
        adicionales: [],
        opcion_curricular_id:
          c.opcion_curricular_id,
      };

      let result =
        await preperiodoApi.abrirMateria(
          preperiodoId,
          base
        );

      if (!result.es_oe) {
        const disponibles = new Set(
          result.adicionales_disponibles.map(
            (item) => item.materia_id
          )
        );

        const derivados: number[] = [];

        for (const m of c.materias) {
          if (
            m.materia_id !== null &&
            m.materia_id !== c.materia_id &&
            disponibles.has(m.materia_id) &&
            !derivados.includes(m.materia_id)
          ) {
            derivados.push(m.materia_id);
          }
        }

        if (derivados.length > 0) {
          result =
            await preperiodoApi.abrirMateria(
              preperiodoId,
              {
                ...base,
                adicionales: derivados,
              }
            );
        }
      }

      setComposicion({
        materia_id: c.materia_id,
        adicionales:
          result.adicionales_seleccionados,
        opcion_curricular_id:
          result.opcion_curricular_id,
      });

      setApertura(result);
    } catch (err) {
      setErrorEdicion(
        `No se pudo reconstruir la composición académica de esta comisión: ${
          onError(err).message
        }`
      );
    } finally {
      setComponiendo(false);
    }
  }

  async function guardar() {
    if (!form.nombre_comision.trim()) {
      setFeedback({
        tone: "error",
        text: "Ingresá un nombre para la comisión.",
      });
      return;
    }

    const datos = {
      nombre_comision: form.nombre_comision.trim(),
      turno: form.turno.trim(),
      sede: form.sede.trim(),
      modalidad: form.modalidad.trim(),
      observaciones: form.observaciones.trim(),
    };

    let accion: () => Promise<GuardarComisionResult>;

    if (
      modo.kind === "editar" &&
      !composicionModificada
    ) {
      // Edición NO académica: el backend no toca materia,
      // opción curricular ni vínculos.
      const comision = modo.comision;

      const body: ActualizarComisionBody = {
        ...datos,
        materia_id: comision.materia_id,
        adicionales: [],
        opcion_curricular_id:
          comision.opcion_curricular_id,
        recomponer: false,
      };

      accion = () =>
        preperiodoApi.actualizarComision(
          preperiodoId,
          comision.id,
          body
        );
    } else {
      if (!composicion || !apertura) {
        setFeedback({
          tone: "error",
          text: "Seleccioná una materia.",
        });
        return;
      }

      if (
        apertura.es_oe &&
        composicion.opcion_curricular_id === null
      ) {
        setFeedback({
          tone: "error",
          text: "Seleccioná la opción curricular concreta para la Optativa/Electiva.",
        });
        return;
      }

      if (
        modo.kind === "editar" &&
        coincideConGuardado === false &&
        !confirmaReemplazo
      ) {
        setFeedback({
          tone: "warning",
          text: "Confirmá que querés reemplazar los vínculos guardados por los del preview.",
        });
        return;
      }

      const body: GuardarComisionBody = {
        ...datos,
        materia_id: composicion.materia_id,
        adicionales: composicion.adicionales,
        opcion_curricular_id:
          composicion.opcion_curricular_id,
      };

      if (modo.kind === "editar") {
        const comision = modo.comision;

        accion = () =>
          preperiodoApi.actualizarComision(
            preperiodoId,
            comision.id,
            { ...body, recomponer: true }
          );
      } else {
        accion = () =>
          preperiodoApi.crearComision(
            preperiodoId,
            body
          );
      }
    }

    setGuardando(true);
    setFeedback(null);

    try {
      const result = await accion();

      const nombre =
        result.comision.nombre_comision;

      let texto: string;

      if (modo.kind === "editar") {
        texto = `Se actualizó la comisión ${nombre}.`;
        limpiarEditor();
      } else {
        texto = `Se creó la comisión ${nombre}. Podés crear otra con la misma composición o cerrar la materia.`;
        setForm((current) => ({
          ...current,
          nombre_comision: "",
          observaciones: "",
        }));
      }

      try {
        await onRefresh(preperiodoId);

        setFeedback({
          tone: "success",
          text: texto,
        });
      } catch (err) {
        setFeedback({
          tone: "warning",
          text: `${texto} No se pudo actualizar el listado: ${
            onError(err).message
          }`,
        });
      }
    } catch (err) {
      setFeedback({
        tone: "error",
        text: onError(err).message,
      });
    } finally {
      setGuardando(false);
    }
  }

  async function eliminar(
    c: ComisionPlanificada
  ) {
    setEliminandoId(c.id);
    setFeedback(null);

    try {
      await preperiodoApi.eliminarComision(
        preperiodoId,
        c.id
      );

      setConfirmarEliminarId(null);

      if (
        modo.kind === "editar" &&
        modo.comision.id === c.id
      ) {
        limpiarEditor();
      }

      const texto = `Se eliminó la comisión ${c.nombre_comision}.`;

      try {
        await onRefresh(preperiodoId);

        setFeedback({
          tone: "success",
          text: texto,
        });
      } catch (err) {
        setFeedback({
          tone: "warning",
          text: `${texto} No se pudo actualizar el listado: ${
            onError(err).message
          }`,
        });
      }
    } catch (err) {
      setFeedback({
        tone: "error",
        text: onError(err).message,
      });
    } finally {
      setEliminandoId(null);
    }
  }

  const mostrarEditor =
    modo.kind === "editar" ||
    composicion !== null ||
    componiendo;

  const materiasVisibles =
    busqueda?.materias.slice(
      0,
      MAX_MATERIAS_VISIBLES
    ) ?? [];

  return (
    <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="border-b border-slate-200 px-5 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="font-semibold text-slate-900">
            Comisiones planificadas
          </h2>

          <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-600">
            {plural(
              comisiones.length,
              "comisión",
              "comisiones"
            )}
          </span>
        </div>

        <p className="mt-1 text-sm text-slate-500">
          Buscá una materia, configurá su composición (materias adicionales u opción curricular) y cargá los datos de la comisión.
        </p>
      </div>

      {feedback && (
        <div className="px-5 pt-4">
          <div
            role="status"
            className={`rounded-xl border px-4 py-3 text-sm ${toneClasses[feedback.tone]}`}
          >
            {feedback.text}
          </div>
        </div>
      )}

      {editable && (
        <div className="space-y-5 border-b border-slate-200 p-5">
          {/* 1. Buscador */}
          <div className="rounded-lg border border-slate-200 p-4">
            <h3 className="text-sm font-semibold text-slate-900">
              1. Buscar materia
            </h3>

            <form
              onSubmit={(event) => {
                event.preventDefault();
                void buscar(filtros);
              }}
              className="mt-3 grid gap-3 md:grid-cols-6"
            >
              <label className="text-sm text-slate-700">
                <span className="mb-1 block font-medium">
                  Código
                </span>

                <input
                  type="text"
                  value={filtros.codigo}
                  onChange={(event) =>
                    setFiltros({
                      ...filtros,
                      codigo: event.target.value,
                    })
                  }
                  className={inputClass}
                />
              </label>

              <label className="text-sm text-slate-700 md:col-span-2">
                <span className="mb-1 block font-medium">
                  Nombre
                </span>

                <input
                  type="text"
                  value={filtros.nombre}
                  onChange={(event) =>
                    setFiltros({
                      ...filtros,
                      nombre: event.target.value,
                    })
                  }
                  className={inputClass}
                />
              </label>

              <FiltroSelect
                label="Cuatrimestre"
                value={filtros.cuatrimestre}
                options={busqueda?.cuatrimestres}
                fallback="Todos"
                disabled={buscando}
                onChange={(value) =>
                  cambiarFiltroSelect(
                    "cuatrimestre",
                    value
                  )
                }
              />

              <FiltroSelect
                label="Unidad académica"
                value={filtros.escuela}
                options={busqueda?.escuelas}
                fallback="Todas"
                disabled={buscando}
                onChange={(value) =>
                  cambiarFiltroSelect(
                    "escuela",
                    value
                  )
                }
              />

              <FiltroSelect
                label="Carrera"
                value={filtros.carrera}
                options={busqueda?.carreras}
                fallback="Todas"
                disabled={buscando}
                onChange={(value) =>
                  cambiarFiltroSelect(
                    "carrera",
                    value
                  )
                }
              />

              <div className="flex flex-wrap items-center gap-2 md:col-span-6">
                <button
                  type="submit"
                  disabled={buscando}
                  className="inline-flex items-center gap-2 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {buscando && <Spinner />}
                  Buscar
                </button>

                <button
                  type="button"
                  disabled={buscando}
                  onClick={() => {
                    setFiltros(FILTROS_VACIOS);
                    void buscar(FILTROS_VACIOS);
                  }}
                  className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  Limpiar filtros
                </button>
              </div>
            </form>

            {busqueda && (
              <div className="mt-4">
                <p className="text-xs text-slate-500">
                  {plural(
                    busqueda.cantidad,
                    "materia encontrada",
                    "materias encontradas"
                  )}
                  {busqueda.cantidad >
                  MAX_MATERIAS_VISIBLES
                    ? ` · se muestran las primeras ${MAX_MATERIAS_VISIBLES}; refiná los filtros para acotar.`
                    : ""}
                  {modo.kind === "editar"
                    ? " · Terminá o cancelá la edición para seleccionar otra materia."
                    : ""}
                </p>

                {materiasVisibles.length === 0 ? (
                  <div className="mt-2 rounded-lg border border-dashed border-slate-300 px-4 py-6 text-center text-sm text-slate-500">
                    No hay materias que coincidan con los filtros.
                  </div>
                ) : (
                  <div className="mt-2 max-h-96 overflow-auto rounded-lg border border-slate-200">
                    <table className="w-full min-w-[900px] text-left text-sm">
                      <thead className="sticky top-0 border-b border-slate-200 bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
                        <tr>
                          <Th>Código</Th>
                          <Th>Asignatura</Th>
                          <Th>Carrera</Th>
                          <Th>Unidad académica</Th>
                          <Th>Año</Th>
                          <Th>Cuat.</Th>
                          <Th>Carga sem.</Th>
                          <Th />
                        </tr>
                      </thead>

                      <tbody className="divide-y divide-slate-100">
                        {materiasVisibles.map(
                          (materia) => {
                            const seleccionada =
                              modo.kind ===
                                "crear" &&
                              composicion?.materia_id ===
                                materia.materia_id;

                            const carreras =
                              materia.cantidad_carreras ??
                              0;

                            const escuelas =
                              materia.cantidad_escuelas ??
                              0;

                            return (
                              <tr
                                key={
                                  materia.materia_id
                                }
                                className={
                                  seleccionada
                                    ? "bg-brand-50"
                                    : "bg-white"
                                }
                              >
                                <Td>
                                  {textoOGuion(
                                    materia.codigo
                                  )}
                                </Td>

                                <Td>
                                  <div className="max-w-72 whitespace-normal font-medium text-slate-900">
                                    {textoOGuion(
                                      materia.asignatura
                                    )}
                                  </div>

                                  {(carreras > 1 ||
                                    escuelas > 1) && (
                                    <div className="mt-1 flex flex-wrap gap-1">
                                      {carreras >
                                        1 && (
                                        <Badge className="bg-amber-50 text-amber-700">
                                          {carreras}{" "}
                                          carreras
                                        </Badge>
                                      )}

                                      {escuelas >
                                        1 && (
                                        <Badge className="bg-amber-50 text-amber-700">
                                          {escuelas}{" "}
                                          unidades académicas
                                        </Badge>
                                      )}
                                    </div>
                                  )}
                                </Td>

                                <Td>
                                  <div className="max-w-64 whitespace-normal text-xs">
                                    {textoOGuion(
                                      materia.carrera
                                    )}
                                  </div>
                                </Td>

                                <Td>
                                  <div className="max-w-56 whitespace-normal text-xs">
                                    {textoOGuion(
                                      materia.escuela
                                    )}
                                  </div>
                                </Td>

                                <Td>
                                  {textoOGuion(
                                    materia.anio
                                  )}
                                </Td>

                                <Td>
                                  {textoOGuion(
                                    materia.cuatrimestre
                                  )}
                                </Td>

                                <Td align="right">
                                  {textoOGuion(
                                    materia.carga_semanal
                                  )}
                                </Td>

                                <Td>
                                  <button
                                    type="button"
                                    disabled={
                                      ocupado ||
                                      modo.kind ===
                                        "editar"
                                    }
                                    onClick={() =>
                                      void seleccionarMateria(
                                        materia
                                      )
                                    }
                                    className="rounded-md border border-brand-200 bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-800 hover:bg-brand-100 disabled:opacity-50"
                                  >
                                    {seleccionada
                                      ? "Seleccionada"
                                      : "Seleccionar"}
                                  </button>
                                </Td>
                              </tr>
                            );
                          }
                        )}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* 2-3. Composición + formulario */}
          {mostrarEditor && (
            <div
              ref={editorRef}
              className="scroll-mt-4 rounded-lg border border-brand-200 bg-slate-50 p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">
                    {modo.kind === "editar"
                      ? `Editando comisión ${modo.comision.nombre_comision}`
                      : "2. Composición académica"}
                  </h3>

                  {modo.kind === "editar" && (
                    <p className="mt-1 text-xs text-slate-500">
                      Si solo cambiás nombre, turno, sede, modalidad u observaciones, la composición académica y sus vínculos se conservan sin cambios. La composición se recompone únicamente si modificás materias adicionales u opción curricular.
                    </p>
                  )}
                </div>

                <button
                  type="button"
                  disabled={guardando}
                  onClick={limpiarEditor}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  {modo.kind === "editar"
                    ? "Cancelar edición"
                    : "Cerrar materia"}
                </button>
              </div>

              {componiendo && !apertura && (
                <div className="flex items-center gap-2 py-6 text-sm text-slate-500">
                  <Spinner />
                  Cargando composición…
                </div>
              )}

              {errorEdicion && (
                <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
                  <p>{errorEdicion}</p>

                  {modo.kind === "editar" && (
                    <p className="mt-1">
                      Podés modificar igualmente los datos de la comisión: la composición académica y sus{" "}
                      {modo.comision.materias.length}{" "}
                      vínculos guardados se conservan sin cambios.
                    </p>
                  )}
                </div>
              )}

              {apertura && composicion && (
                <div className="mt-3 space-y-4">
                  {/* Materia principal */}
                  <div className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
                          Materia principal
                        </div>

                        <div className="mt-0.5 font-semibold text-slate-900">
                          {[
                            apertura.materia.codigo,
                            apertura.materia.asignatura,
                          ]
                            .filter(Boolean)
                            .join(" - ")}
                        </div>

                        <div className="mt-1 text-xs text-slate-500">
                          {[
                            apertura.materia.carrera,
                            apertura.materia.escuela,
                            apertura.materia.plan_version
                              ? `Plan ${apertura.materia.plan_version}`
                              : null,
                            apertura.materia.anio !==
                              null &&
                            apertura.materia.anio !==
                              ""
                              ? `Año ${apertura.materia.anio}`
                              : null,
                            apertura.materia
                              .cuatrimestre !==
                              null &&
                            apertura.materia
                              .cuatrimestre !== ""
                              ? `Cuat. ${apertura.materia.cuatrimestre}`
                              : null,
                            apertura.materia
                              .carga_semanal !==
                              null &&
                            apertura.materia
                              .carga_semanal !== ""
                              ? `${apertura.materia.carga_semanal} h/sem`
                              : null,
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-1">
                        {componiendo && <Spinner />}

                        {apertura.es_oe && (
                          <Badge className="bg-violet-50 text-violet-700">
                            {apertura.tipo_espacio ||
                              "Optativa/Electiva"}
                          </Badge>
                        )}

                        {apertura.es_multicodigo && (
                          <Badge className="bg-sky-50 text-sky-700">
                            Multicódigo
                          </Badge>
                        )}

                        {apertura.es_compartida && (
                          <Badge className="bg-amber-50 text-amber-700">
                            Compartida
                          </Badge>
                        )}
                      </div>
                    </div>
                  </div>

                  {apertura.es_oe ? (
                    /* OE: opción curricular, sin adicionales */
                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                      <h4 className="text-sm font-semibold text-slate-900">
                        Opción curricular
                      </h4>

                      <p className="mt-1 text-xs text-slate-500">
                        Las Optativas/Electivas no admiten materias adicionales. Elegí la opción curricular concreta que se dicta en esta comisión.
                      </p>

                      {apertura.opciones_curriculares
                        .length === 0 ? (
                        <div className="mt-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
                          No hay opciones curriculares habilitadas para esta materia.
                        </div>
                      ) : (
                        <select
                          value={
                            composicion.opcion_curricular_id ??
                            ""
                          }
                          disabled={componiendo}
                          onChange={(event) =>
                            elegirOpcion(
                              event.target.value
                            )
                          }
                          className={`mt-2 ${inputClass}`}
                        >
                          <option value="">
                            Seleccioná una opción curricular
                          </option>

                          {apertura.opciones_curriculares.map(
                            (opcion) => (
                              <option
                                key={opcion.id}
                                value={opcion.id}
                              >
                                {opcionCurricularLabel(
                                  opcion
                                )}
                              </option>
                            )
                          )}
                        </select>
                      )}

                      {apertura.materia_especifica && (
                        <p className="mt-2 text-sm text-slate-700">
                          <span className="text-slate-500">
                            Materia específica:
                          </span>{" "}
                          <span className="font-medium">
                            {
                              apertura.materia_especifica
                            }
                          </span>
                        </p>
                      )}

                      {composicion.opcion_curricular_id ===
                        null && (
                        <p className="mt-2 text-xs font-medium text-amber-700">
                          Elegí una opción curricular para poder guardar la comisión.
                        </p>
                      )}
                    </div>
                  ) : (
                    /* Normal / multicódigo: adicionales */
                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                      <h4 className="text-sm font-semibold text-slate-900">
                        Materias adicionales (multicódigo)
                      </h4>

                      <p className="mt-1 text-xs text-slate-500">
                        Opcional. Sumá otros códigos que se dictan en la misma comisión; pueden ser de otras carreras. El sistema valida qué combinaciones están permitidas.
                      </p>

                      {composicion.adicionales.length >
                        0 && (
                        <ul className="mt-2 flex flex-wrap gap-2">
                          {composicion.adicionales.map(
                            (id) => (
                              <li
                                key={id}
                                className="inline-flex max-w-full items-center gap-2 rounded-full border border-sky-200 bg-sky-50 py-1 pl-3 pr-1 text-xs text-sky-800"
                              >
                                <span className="truncate">
                                  {etiquetaAdicional(
                                    id
                                  )}
                                </span>

                                <button
                                  type="button"
                                  disabled={
                                    componiendo
                                  }
                                  onClick={() =>
                                    quitarAdicional(
                                      id
                                    )
                                  }
                                  aria-label="Quitar materia adicional"
                                  className="rounded-full px-2 py-0.5 font-semibold hover:bg-sky-100 disabled:opacity-50"
                                >
                                  ×
                                </button>
                              </li>
                            )
                          )}
                        </ul>
                      )}

                      <input
                        type="search"
                        value={queryAdicional}
                        disabled={componiendo}
                        onChange={(event) =>
                          setQueryAdicional(
                            event.target.value
                          )
                        }
                        placeholder={`Buscar por código, nombre o carrera (mín. ${MIN_CARACTERES_ADICIONAL} caracteres)`}
                        className={`mt-3 ${inputClass}`}
                      />

                      {normalizarBusqueda(
                        queryAdicional
                      ).length <
                      MIN_CARACTERES_ADICIONAL ? (
                        <p className="mt-2 text-xs text-slate-500">
                          {plural(
                            apertura
                              .adicionales_disponibles
                              .length,
                            "materia disponible",
                            "materias disponibles"
                          )}{" "}
                          para combinar. Escribí al menos{" "}
                          {MIN_CARACTERES_ADICIONAL}{" "}
                          caracteres para buscar.
                        </p>
                      ) : resultadosAdicionales.total ===
                        0 ? (
                        <p className="mt-2 text-xs text-slate-500">
                          Sin coincidencias.
                        </p>
                      ) : (
                        <>
                          <ul className="mt-2 max-h-64 divide-y divide-slate-100 overflow-auto rounded-md border border-slate-200">
                            {resultadosAdicionales.items.map(
                              (item) => (
                                <li
                                  key={
                                    item.materia_id
                                  }
                                  className="flex items-start justify-between gap-3 px-3 py-2 text-xs"
                                >
                                  <span className="text-slate-700">
                                    {item.etiqueta}
                                  </span>

                                  <button
                                    type="button"
                                    disabled={
                                      componiendo
                                    }
                                    onClick={() =>
                                      void agregarAdicional(
                                        item.materia_id
                                      )
                                    }
                                    className="shrink-0 rounded-md border border-brand-200 bg-brand-50 px-2 py-1 font-semibold text-brand-800 hover:bg-brand-100 disabled:opacity-50"
                                  >
                                    Agregar
                                  </button>
                                </li>
                              )
                            )}
                          </ul>

                          {resultadosAdicionales.total >
                            MAX_ADICIONALES_VISIBLES && (
                            <p className="mt-1 text-xs text-slate-500">
                              Mostrando {MAX_ADICIONALES_VISIBLES} de{" "}
                              {resultadosAdicionales.total}{" "}
                              coincidencias; refiná la búsqueda.
                            </p>
                          )}
                        </>
                      )}
                    </div>
                  )}

                  {apertura.seleccion.length > 1 && (
                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                      <h4 className="text-sm font-semibold text-slate-900">
                        Materias de la comisión
                      </h4>

                      <ul className="mt-2 space-y-1 text-xs">
                        {apertura.seleccion.map(
                          (item, index) => (
                            <li
                              key={item.materia_id}
                              className="text-slate-700"
                            >
                              <span className="font-medium">
                                {[
                                  item.codigo,
                                  item.asignatura,
                                ]
                                  .filter(Boolean)
                                  .join(" - ")}
                              </span>

                              {index === 0 && (
                                <span className="ml-2 text-slate-500">
                                  (principal)
                                </span>
                              )}

                              {(item.carrera ||
                                item.plan_version) && (
                                <span className="text-slate-500">
                                  {" "}
                                  —{" "}
                                  {[
                                    item.carrera,
                                    item.plan_version
                                      ? `Plan ${item.plan_version}`
                                      : "",
                                  ]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </span>
                              )}
                            </li>
                          )
                        )}
                      </ul>
                    </div>
                  )}

                  {/* Vínculos: guardados (edición de datos) o preview */}
                  {modo.kind === "editar" &&
                  !composicionModificada ? (
                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                      <h4 className="text-sm font-semibold text-slate-900">
                        Vínculos guardados (
                        {modo.comision.materias.length}) · se conservan sin cambios
                      </h4>

                      {modo.comision.materias.length >
                      0 ? (
                        <VinculosLista
                          rows={modo.comision.materias}
                        />
                      ) : (
                        <p className="mt-1 text-xs text-slate-500">
                          La comisión no tiene vínculos guardados.
                        </p>
                      )}

                      {coincideConGuardado === false && (
                        <p className="mt-2 text-xs text-slate-500">
                          La composición vigente de esta materia generaría{" "}
                          {
                            idsDeVinculos(
                              apertura.vinculos_preview
                            ).size
                          }{" "}
                          vínculos. No se aplica salvo que cambies la composición.
                        </p>
                      )}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                      <h4 className="text-sm font-semibold text-slate-900">
                        Vínculos materia/carrera que se guardarán (
                        {apertura.vinculos_preview.length})
                      </h4>

                      {apertura.vinculos_preview
                        .length === 0 ? (
                        <p className="mt-1 text-xs text-slate-500">
                          {apertura.es_oe
                            ? "Se mostrarán al elegir la opción curricular."
                            : "La composición no generó vínculos."}
                        </p>
                      ) : (
                        <VinculosLista
                          rows={
                            apertura.vinculos_preview
                          }
                        />
                      )}
                    </div>
                  )}

                  {modo.kind === "editar" &&
                    composicionModificada && (
                      <div>
                        <button
                          type="button"
                          disabled={
                            componiendo || guardando
                          }
                          onClick={() =>
                            void reconstruirComposicion(
                              modo.comision
                            )
                          }
                          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                        >
                          Restaurar composición guardada
                        </button>
                      </div>
                    )}

                  {modo.kind === "editar" &&
                    composicionModificada &&
                    coincideConGuardado === true && (
                      <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
                        La composición coincide con los{" "}
                        {vinculosGuardados?.size ?? 0}{" "}
                        vínculos guardados. Guardar mantiene la misma composición académica.
                      </div>
                    )}

                  {modo.kind === "editar" &&
                    composicionModificada &&
                    coincideConGuardado === false && (
                      <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
                        <p>
                          Cambiaste la composición académica: no coincide con los vínculos guardados (guardados:{" "}
                          {vinculosGuardados?.size ?? 0}
                          , a guardar:{" "}
                          {
                            idsDeVinculos(
                              apertura.vinculos_preview
                            ).size
                          }
                          ). Al guardar, se reemplazan todos los vínculos por los del preview.
                        </p>

                        <label className="mt-2 flex items-center gap-2 font-medium">
                          <input
                            type="checkbox"
                            checked={
                              confirmaReemplazo
                            }
                            onChange={(event) =>
                              setConfirmaReemplazo(
                                event.target.checked
                              )
                            }
                            className="h-4 w-4 accent-brand-600"
                          />
                          Entiendo que se reemplazarán los vínculos guardados.
                        </label>
                      </div>
                    )}
                </div>
              )}

              {/* 3. Datos de la comisión: también disponible en edición
                  aunque no se pueda reconstruir la composición. */}
              {((apertura && composicion) ||
                (modo.kind === "editar" &&
                  !componiendo)) && (
                <div className="mt-4">
                  <div className="rounded-lg border border-slate-200 bg-white p-3">
                    <h4 className="text-sm font-semibold text-slate-900">
                      {modo.kind === "editar"
                        ? "Datos de la comisión"
                        : "3. Datos de la comisión"}
                    </h4>

                    <div className="mt-3 grid gap-3 md:grid-cols-4">
                      <CampoTexto
                        label="Nombre de comisión *"
                        value={form.nombre_comision}
                        onChange={(value) =>
                          setForm({
                            ...form,
                            nombre_comision: value,
                          })
                        }
                      />

                      <CampoSelect
                        label="Turno"
                        value={form.turno}
                        options={catalogos.turnos}
                        onChange={(value) =>
                          setForm({
                            ...form,
                            turno: value,
                          })
                        }
                      />

                      <CampoSelect
                        label="Sede"
                        value={form.sede}
                        options={catalogos.sedes}
                        onChange={(value) =>
                          setForm({
                            ...form,
                            sede: value,
                          })
                        }
                      />

                      <CampoSelect
                        label="Modalidad"
                        value={form.modalidad}
                        options={catalogos.modalidades}
                        onChange={(value) =>
                          setForm({
                            ...form,
                            modalidad: value,
                          })
                        }
                      />
                    </div>

                    <label className="mt-3 block text-sm text-slate-700">
                      <span className="mb-1 block font-medium">
                        Observaciones
                      </span>

                      <textarea
                        value={form.observaciones}
                        rows={2}
                        onChange={(event) =>
                          setForm({
                            ...form,
                            observaciones:
                              event.target.value,
                          })
                        }
                        className={inputClass}
                      />
                    </label>

                    <div className="mt-4 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={
                          componiendo || guardando
                        }
                        onClick={() =>
                          void guardar()
                        }
                        className="inline-flex items-center gap-2 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {guardando && <Spinner />}
                        {modo.kind === "editar"
                          ? "Guardar cambios"
                          : "Crear comisión"}
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Listado */}
      <div className="p-5">
        <h3 className="text-sm font-semibold text-slate-900">
          Comisiones del Preperíodo
        </h3>

        {comisiones.length === 0 ? (
          <div className="mt-3 rounded-xl border border-dashed border-slate-300 px-6 py-10 text-center text-sm text-slate-500">
            Todavía no hay comisiones planificadas.
          </div>
        ) : (
          <div className="mt-3 grid gap-3 lg:grid-cols-2">
            {comisiones.map((c) => {
              const tipo =
                tipoComisionInfo[tipoComision(c)];

              const enEdicion =
                modo.kind === "editar" &&
                modo.comision.id === c.id;

              const codigos = cantidadCodigos(
                c.materias
              );

              return (
                <article
                  key={c.id}
                  className={`rounded-lg border p-4 ${
                    enEdicion
                      ? "border-brand-400 ring-1 ring-brand-200"
                      : "border-slate-200"
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-slate-500">
                        {c.codigo_principal ??
                          "Sin código"}
                      </div>

                      <div className="font-semibold text-slate-900">
                        {c.asignatura_principal ??
                          "Materia sin identificar"}
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-1">
                      <Badge
                        className={tipo.className}
                      >
                        {tipo.label}
                      </Badge>

                      <Badge className="bg-slate-100 text-slate-600">
                        {origenLabel(c)}
                      </Badge>
                    </div>
                  </div>

                  <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
                    <Dato
                      label="Comisión"
                      value={c.nombre_comision}
                    />
                    <Dato
                      label="Turno"
                      value={c.turno}
                    />
                    <Dato
                      label="Sede"
                      value={c.sede}
                    />
                    <Dato
                      label="Modalidad"
                      value={c.modalidad}
                    />
                  </dl>

                  {c.materia_especifica && (
                    <p className="mt-2 text-sm text-slate-700">
                      <span className="text-slate-500">
                        Opción curricular:
                      </span>{" "}
                      {c.materia_especifica}
                    </p>
                  )}

                  {c.observaciones && (
                    <p className="mt-2 whitespace-pre-line text-sm text-slate-600">
                      {c.observaciones}
                    </p>
                  )}

                  {c.materias.length > 0 ? (
                    <details className="mt-3">
                      <summary className="cursor-pointer text-xs font-medium text-brand-700">
                        {plural(
                          c.materias.length,
                          "vínculo materia/carrera",
                          "vínculos materia/carrera"
                        )}
                        {codigos > 1
                          ? ` · ${codigos} códigos`
                          : ""}
                      </summary>

                      <VinculosLista
                        rows={c.materias}
                      />
                    </details>
                  ) : (
                    <p className="mt-3 text-xs text-amber-700">
                      Sin vínculos materia/carrera.
                    </p>
                  )}

                  {editable && (
                    <div className="mt-3 border-t border-slate-100 pt-3">
                      {confirmarEliminarId ===
                      c.id ? (
                        <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
                          <p>
                            ¿Eliminar la comisión{" "}
                            <strong>
                              {c.nombre_comision}
                            </strong>{" "}
                            de{" "}
                            {c.codigo_principal ??
                              c.asignatura_principal ??
                              "esta materia"}
                            ? Esta acción no se puede deshacer.
                          </p>

                          <div className="mt-2 flex flex-wrap gap-2">
                            <button
                              type="button"
                              disabled={ocupado}
                              onClick={() =>
                                void eliminar(c)
                              }
                              className="inline-flex items-center gap-2 rounded-md bg-red-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-700 disabled:opacity-50"
                            >
                              {eliminandoId ===
                                c.id && <Spinner />}
                              Sí, eliminar
                            </button>

                            <button
                              type="button"
                              disabled={
                                eliminandoId ===
                                c.id
                              }
                              onClick={() =>
                                setConfirmarEliminarId(
                                  null
                                )
                              }
                              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                            >
                              Cancelar
                            </button>
                          </div>
                        </div>
                      ) : (
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={ocupado}
                            onClick={() =>
                              void iniciarEdicion(c)
                            }
                            className="rounded-md border border-brand-200 bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-800 hover:bg-brand-100 disabled:opacity-50"
                          >
                            Editar
                          </button>

                          <button
                            type="button"
                            disabled={ocupado}
                            onClick={() =>
                              setConfirmarEliminarId(
                                c.id
                              )
                            }
                            className="rounded-md border border-red-200 bg-white px-3 py-1.5 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50"
                          >
                            Eliminar
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

function FiltroSelect({
  label,
  value,
  options,
  fallback,
  disabled,
  onChange,
}: {
  label: string;
  value: string;
  options: string[] | undefined;
  fallback: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  // El primer elemento que devuelve el backend es
  // "Todos"/"Todas" y equivale a "sin filtro" ("").
  const items =
    options && options.length > 0
      ? options
      : [fallback];

  return (
    <label className="text-sm text-slate-700">
      <span className="mb-1 block font-medium">
        {label}
      </span>

      <select
        value={value}
        disabled={disabled}
        onChange={(event) =>
          onChange(event.target.value)
        }
        className={inputClass}
      >
        {items.map((item, index) => (
          <option
            key={`${index}-${item}`}
            value={index === 0 ? "" : item}
          >
            {item}
          </option>
        ))}
      </select>
    </label>
  );
}

function CampoSelect({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: string[];
  onChange: (value: string) => void;
}) {
  // Un valor guardado fuera del catálogo (dato histórico o
  // cargado antes como texto libre) se muestra tal cual para
  // no perderlo ni reemplazarlo en silencio.
  const fueraDeCatalogo =
    value !== "" && !options.includes(value);

  return (
    <label className="text-sm text-slate-700">
      <span className="mb-1 block font-medium">
        {label}
      </span>

      <select
        value={value}
        onChange={(event) =>
          onChange(event.target.value)
        }
        className={inputClass}
      >
        <option value="">Seleccionar...</option>

        {options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}

        {fueraDeCatalogo && (
          <option value={value}>
            {value} (valor actual, fuera de catálogo)
          </option>
        )}
      </select>
    </label>
  );
}

function CampoTexto({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="text-sm text-slate-700">
      <span className="mb-1 block font-medium">
        {label}
      </span>

      <input
        type="text"
        value={value}
        onChange={(event) =>
          onChange(event.target.value)
        }
        className={inputClass}
      />
    </label>
  );
}

function VinculosLista({
  rows,
}: {
  rows: VinculoSnapshot[];
}) {
  return (
    <ul className="mt-2 max-h-56 divide-y divide-slate-100 overflow-auto rounded-md border border-slate-200 bg-white text-xs">
      {rows.map((row, index) => {
        const detalle = vinculoDetalle(row);

        return (
          <li
            key={`${row.materia_id ?? "x"}-${index}`}
            className="px-3 py-1.5"
          >
            <span className="font-medium text-slate-800">
              {vinculoTitulo(row)}
            </span>

            {detalle && (
              <span className="text-slate-500">
                {" "}
                — {detalle}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function Dato({
  label,
  value,
}: {
  label: string;
  value: string | null;
}) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-slate-500">
        {label}
      </dt>

      <dd className="truncate font-medium text-slate-800">
        {textoOGuion(value)}
      </dd>
    </div>
  );
}

function Badge({
  className,
  children,
}: {
  className: string;
  children: React.ReactNode;
}) {
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-xs font-medium ${className}`}
    >
      {children}
    </span>
  );
}

// Hasta 3 carreras visibles; el resto se despliega para no
// agrandar la fila.
const MAX_CARRERAS_VISIBLES = 3;

function CarrerasLinea({
  carreras,
  fuente,
}: {
  carreras: string[];
  fuente: OfertaPreperiodo["carreras_fuente"];
}) {
  if (carreras.length === 0) {
    return <span className="text-slate-400">—</span>;
  }

  const visibles = carreras.slice(0, MAX_CARRERAS_VISIBLES);
  const resto = carreras.slice(MAX_CARRERAS_VISIBLES);

  return (
    <div
      className="max-w-64 whitespace-normal text-xs"
      title={
        fuente === "opcion_curricular"
          ? "Carreras donde la opción específica está habilitada"
          : "Carreras de los planes que integran esta materia"
      }
    >
      <ul className="space-y-0.5">
        {visibles.map((carrera) => (
          <li key={carrera} className="leading-snug">
            {carrera}
          </li>
        ))}
      </ul>

      {resto.length > 0 && (
        <details className="mt-0.5">
          <summary className="cursor-pointer text-brand-700">
            +{resto.length} más
          </summary>

          <ul className="mt-0.5 space-y-0.5">
            {resto.map((carrera) => (
              <li key={carrera} className="leading-snug">
                {carrera}
              </li>
            ))}
          </ul>
        </details>
      )}

      {carreras.length > 1 && (
        <div className="mt-0.5 text-[11px] text-slate-400">
          {carreras.length} carreras
        </div>
      )}
    </div>
  );
}

function DiferenciaComisiones({
  sugeridas,
  planificadas,
}: {
  sugeridas: number | null;
  planificadas: number;
}) {
  if (sugeridas === null) {
    return <span className="text-slate-400">—</span>;
  }

  const diferencia = planificadas - sugeridas;

  if (diferencia === 0) {
    return (
      <Badge className="bg-emerald-50 text-emerald-700">
        Coincide
      </Badge>
    );
  }

  return diferencia < 0 ? (
    <Badge className="bg-amber-50 text-amber-700">
      Faltan {-diferencia}
    </Badge>
  ) : (
    <Badge className="bg-sky-50 text-sky-700">
      Sobran {diferencia}
    </Badge>
  );
}

function SummaryCard({
  label,
  value,
}: {
  label: string;
  value: string;
}) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
        {label}
      </div>

      <div className="mt-1 text-base font-semibold text-slate-900">
        {value}
      </div>
    </div>
  );
}

function NumberInput({
  value,
  disabled,
  onChange,
}: {
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <input
      type="number"
      min="0"
      step="1"
      value={value}
      disabled={disabled}
      onChange={(event) =>
        onChange(event.target.value)
      }
      className="w-24 rounded-md border border-slate-300 px-2 py-1.5 text-right disabled:bg-slate-100"
    />
  );
}

function Th({
  children,
}: {
  children?: React.ReactNode;
}) {
  return (
    <th className="whitespace-nowrap px-3 py-3 font-medium">
      {children}
    </th>
  );
}

function Td({
  children,
  align = "left",
}: {
  children: React.ReactNode;
  align?: "left" | "right";
}) {
  return (
    <td
      className={`whitespace-nowrap px-3 py-2 text-slate-700 ${
        align === "right"
          ? "text-right"
          : ""
      }`}
    >
      {children}
    </td>
  );
}