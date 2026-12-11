"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Spinner } from "@/components/brand";
import { ApiError } from "@/lib/auth";
import {
  type ActualizarOfertaBody,
  type OfertaPreperiodo,
  type PreperiodoDetail,
  type PreperiodoOverview,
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

type OfertaDraft = {
  matricula_estimada: string;
  capacidad_comision: string;
  comisiones_planificadas: string;
  ofertar: boolean;
  observaciones: string;
};

const toneClasses = {
  success: "border-emerald-200 bg-emerald-50 text-emerald-800",
  warning: "border-amber-200 bg-amber-50 text-amber-800",
  error: "border-red-200 bg-red-50 text-red-700",
  info: "border-brand-100 bg-brand-50 text-brand-800",
} as const;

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
    comisiones_planificadas: String(
      row.comisiones_planificadas ?? 0
    ),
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

  const [referencia, setReferencia] =
    useState("");

  const [observacionesCrear, setObservacionesCrear] =
    useState("");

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

  const activeReference = useMemo(
    () =>
      overview?.periodos_referencia.find(
        (item) =>
          item.id ===
          detail?.preperiodo
            .periodo_referencia_id
      ) ?? null,
    [
      overview?.periodos_referencia,
      detail?.preperiodo
        .periodo_referencia_id,
    ]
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

      const referenceId =
        referencia === ""
          ? null
          : requiredInteger(
              referencia,
              "El período de referencia"
            );

      setCreating(true);

      const created =
        await preperiodoApi.create({
          anio_objetivo: targetYear,
          semestre_objetivo:
            targetSemester,
          periodo_referencia_id:
            referenceId,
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
          referenceId === null
            ? "Preperíodo creado. No se seleccionó un período de referencia, por lo que la oferta inicial está vacía."
            : `Preperíodo creado con ${created.oferta.length} líneas de oferta inicial.`,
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

        comisiones_planificadas:
          requiredInteger(
            draft.comisiones_planificadas,
            "Las comisiones planificadas"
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

      applyDetail({
        preperiodo: detail.preperiodo,
        oferta: result.oferta,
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
            El período objetivo puede ser futuro. El período de referencia se utiliza para cargar la matrícula histórica y la oferta inicial.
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
                Período de referencia
              </span>

              <select
                value={referencia}
                onChange={(event) =>
                  setReferencia(
                    event.target.value
                  )
                }
                className="w-full rounded-lg border border-slate-300 px-3 py-2 outline-none focus:border-brand-500"
              >
                <option value="">
                  Sin período de referencia
                </option>

                {overview.periodos_referencia.map(
                  (item) => (
                    <option
                      key={item.id}
                      value={item.id}
                    >
                      {periodoReferenciaLabel(
                        item
                      )}
                    </option>
                  )
                )}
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
              label="Referencia"
              value={
                activeReference
                  ? periodoReferenciaLabel(
                      activeReference
                    )
                  : detail.preperiodo
                        .periodo_referencia_nombre ??
                    "Sin referencia"
              }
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

          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="border-b border-slate-200 px-5 py-4">
              <h2 className="font-semibold text-slate-900">
                Oferta y demanda
              </h2>

              <p className="mt-1 text-sm text-slate-500">
                La matrícula histórica proviene del período de referencia. La proyección docente y su cobertura se completarán en la etapa de Planta.
              </p>
            </div>

            {detail.oferta.length === 0 ? (
              <div className="px-6 py-12 text-center text-sm text-slate-500">
                No hay líneas de oferta cargadas.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-[1500px] w-full text-left text-sm">
                  <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
                    <tr>
                      <Th>Código</Th>
                      <Th>Asignatura</Th>
                      <Th>Opción específica</Th>
                      <Th>Matrícula histórica</Th>
                      <Th>Matrícula estimada</Th>
                      <Th>Capacidad</Th>
                      <Th>Comisiones sugeridas</Th>
                      <Th>Comisiones planificadas</Th>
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

                            <Td>
                              <NumberInput
                                value={
                                  draft.comisiones_planificadas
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
                                      comisiones_planificadas:
                                        value,
                                    }
                                  )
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
    </section>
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