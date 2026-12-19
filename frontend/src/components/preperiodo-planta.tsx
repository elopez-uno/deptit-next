"use client";

import { Fragment, useEffect, useMemo, useState } from "react";
import { Spinner } from "@/components/brand";
import { CargaPanel } from "@/components/preperiodo-carga";
import { DocenciaPanel } from "@/components/preperiodo-docencia";
import { ApiError } from "@/lib/auth";
import {
  type CandidatoPlanta,
  type CandidatosPlantaResult,
  type CatalogosDesignacion,
  type DesignacionPlanta,
  type DocentePlanta,
  type MovimientoPlanta,
  type PlantaPreperiodo,
  type PreliminarBody,
  type VerificarPreliminarResult,
  preperiodoApi,
} from "@/lib/preperiodo";

// Planta docente del Preperíodo.
// El movimiento de cada docente lo deriva el backend: el usuario nunca
// elige si alguien es Alta, Baja o Renovación. "Quitar" y "Reincorporar"
// son las únicas acciones; el resultado (Baja, Alta descartada, etc.) se
// calcula a partir del origen de la fila.

const MOVIMIENTOS: Record<
  MovimientoPlanta,
  { label: string; className: string }
> = {
  renovacion: {
    label: "Renovación estimada",
    className: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  alta: {
    label: "Alta estimada",
    className: "border-sky-200 bg-sky-50 text-sky-800",
  },
  baja: {
    label: "Baja estimada",
    className: "border-rose-200 bg-rose-50 text-rose-800",
  },
  alta_descartada: {
    label: "Alta descartada",
    className: "border-slate-200 bg-slate-50 text-slate-600",
  },
};

type Estado =
  | { id: number; data: PlantaPreperiodo; error?: undefined }
  | { id: number; data?: undefined; error: string };

type Aviso = { tone: "success" | "error"; text: string } | null;

type Acciones = {
  editable: boolean;
  ocupado: boolean;
  /** Convierte el error (y maneja la sesión vencida). */
  onError: (err: unknown) => ApiError;
  ejecutar: (
    accion: () => Promise<{ movimiento?: MovimientoPlanta } | unknown>,
    exito: (r: { movimiento?: MovimientoPlanta }) => string
  ) => Promise<boolean>;
};

const inputClass =
  "rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-brand-500 disabled:bg-slate-100";

function horas(value: number) {
  return `${value.toLocaleString("es-AR", { maximumFractionDigits: 2 })} hs`;
}

function fecha(value: string | null | undefined) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(value ?? "");
  return m ? `${m[3]}/${m[2]}/${m[1]}` : value || "—";
}

function normalizar(value: string) {
  return value
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase();
}

export function PlantaDocente({
  preperiodoId,
  onError,
}: {
  preperiodoId: number;
  onError: (err: unknown) => ApiError;
}) {
  const [estado, setEstado] = useState<Estado | null>(null);
  const [version, setVersion] = useState(0);
  const [ocupado, setOcupado] = useState(false);
  const [aviso, setAviso] = useState<Aviso>(null);
  const [texto, setTexto] = useState("");
  const [movimiento, setMovimiento] = useState<"" | MovimientoPlanta>("");
  const [verDescartadas, setVerDescartadas] = useState(false);
  const [abierto, setAbierto] = useState<number | null>(null);
  const [vista, setVista] = useState<"planta" | "docencia" | "carga">("planta");

  useEffect(() => {
    let vigente = true;

    preperiodoApi.planta(preperiodoId).then(
      (data) => {
        if (vigente) setEstado({ id: preperiodoId, data });
      },
      (err) => {
        if (vigente) {
          setEstado({ id: preperiodoId, error: onError(err).message });
        }
      }
    );

    return () => {
      vigente = false;
    };
  }, [preperiodoId, version, onError]);

  const data = estado?.id === preperiodoId ? estado.data : undefined;
  const error = estado?.id === preperiodoId ? estado.error : undefined;

  const visibles = useMemo(() => {
    if (!data) return [];
    const q = normalizar(texto.trim());
    const digitos = q.replace(/\D/g, "");
    return data.docentes.filter(
      (d) =>
        (movimiento
          ? d.movimiento === movimiento
          : verDescartadas || d.movimiento !== "alta_descartada") &&
        (!q ||
          normalizar(d.nombre).includes(q) ||
          (digitos !== "" && d.cuil_clave.includes(digitos)))
    );
  }, [data, texto, movimiento, verDescartadas]);

  const acciones: Acciones = {
    editable: Boolean(data?.permisos.puede_editar),
    ocupado,
    onError,
    async ejecutar(accion, exito) {
      setOcupado(true);
      setAviso(null);
      try {
        const r = (await accion()) as { movimiento?: MovimientoPlanta };
        setAviso({ tone: "success", text: exito(r ?? {}) });
        setVersion((v) => v + 1);
        return true;
      } catch (err) {
        setAviso({ tone: "error", text: onError(err).message });
        return false;
      } finally {
        setOcupado(false);
      }
    },
  };

  async function generar() {
    await acciones.ejecutar(
      () => preperiodoApi.generarPlanta(preperiodoId),
      () => "Planta base generada con los docentes de designación vigente."
    );
  }

  if (error) {
    return (
      <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
        {error}
      </div>
    );
  }

  if (!data) {
    return (
      <div className="flex justify-center py-12">
        <Spinner />
      </div>
    );
  }

  const r = data.resumen;
  const dif = data.diferencias_vigente;

  return (
    <div className="space-y-5">
      {aviso && (
        <div
          role="status"
          className={`rounded-xl border px-4 py-3 text-sm ${
            aviso.tone === "success"
              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
              : "border-red-200 bg-red-50 text-red-800"
          }`}
        >
          {aviso.text}
        </div>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-slate-900">Planta docente</h2>
            <p className="mt-1 max-w-3xl text-sm text-slate-500">
              La planta base se compone automáticamente con los docentes que
              tenían una designación vigente al generarse, y queda congelada.
              El sistema deriva el movimiento de cada docente (Renovación, Alta
              o Baja estimada).
            </p>
          </div>

          {data.permisos.puede_generar && (
            <button
              type="button"
              disabled={ocupado}
              onClick={() => void generar()}
              className="inline-flex items-center gap-2 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {ocupado && <Spinner />}
              Generar planta base
            </button>
          )}
        </div>

        <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <Dato
            label="Período objetivo"
            value={`${data.periodo_objetivo.anio}-${data.periodo_objetivo.semestre} (${fecha(
              data.periodo_objetivo.fecha_inicio
            )} al ${fecha(data.periodo_objetivo.fecha_fin)})`}
          />
          <Dato
            label="Período base de la planta"
            value={data.periodo_base?.nombre ?? "Sin generar"}
          />
          <Dato
            label="Generada"
            value={
              data.preperiodo.planta_generada_en
                ? new Date(
                    data.preperiodo.planta_generada_en
                  ).toLocaleString("es-AR")
                : "—"
            }
          />
        </dl>
      </div>

      {data.generada && (
        <div
          role="tablist"
          aria-label="Secciones de la planta docente"
          className="flex gap-1 overflow-x-auto border-b border-slate-200"
        >
          {([
            ["planta", "Planta"],
            ["docencia", "Docencia"],
            ["carga", "Carga"],
          ] as const).map(([k, label]) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={vista === k}
              onClick={() => setVista(k)}
              className={`-mb-px shrink-0 border-b-2 px-3 py-2 text-sm transition ${
                vista === k
                  ? "border-brand-600 font-medium text-brand-800"
                  : "border-transparent text-slate-500 hover:text-slate-800"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      )}

      {vista === "carga" && data.generada ? (
        // Se monta en cada visita: la carga se relee (derivada) sin recalcular nada.
        <CargaPanel preperiodoId={preperiodoId} onError={onError} />
      ) : vista === "docencia" && data.generada ? (
        <DocenciaPanel
          preperiodoId={preperiodoId}
          planta={data.docentes}
          onError={onError}
          version={version}
          onCambio={() => undefined}
        />
      ) : (
      <>

      {data.generada && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <Tarjeta
            label="Planta base"
            value={r.base}
            detalle={`Docencia designada: ${horas(r.horas_docencia_base)}`}
          />
          <Tarjeta label="Renovaciones estimadas" value={r.renovaciones} />
          <Tarjeta
            label="Altas estimadas"
            value={r.altas}
            detalle={
              r.altas_descartadas
                ? `${r.altas_descartadas} descartada/s`
                : undefined
            }
          />
          <Tarjeta label="Bajas estimadas" value={r.bajas} />
          <Tarjeta
            label="Planta proyectada"
            value={r.proyectada}
            detalle={`Docencia designada: ${horas(r.horas_docencia_proyectada)}`}
          />
        </div>
      )}

      {data.advertencias.length > 0 && (
        <ul className="space-y-2">
          {data.advertencias.map((a) => (
            <li
              key={a.codigo}
              className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
            >
              {a.mensaje}
              {a.cantidad !== null && (
                <span className="ml-1 font-semibold">({a.cantidad})</span>
              )}
            </li>
          ))}
        </ul>
      )}

      {acciones.editable && (
        <AgregarDocente
          preperiodoId={preperiodoId}
          catalogos={data.catalogos}
          acciones={acciones}
          onError={onError}
        />
      )}

      {acciones.editable && (
        <details className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <summary className="cursor-pointer font-semibold text-slate-900">
            Agregar docente nuevo
          </summary>
          <p className="mt-2 max-w-3xl text-sm text-slate-500">
            Para una persona que todavía no existe en la base maestra de la
            institución. Queda como docente preliminar solo dentro de este
            Preperíodo: no se crea ficha, designación ni legajo reales. El CUIL
            es obligatorio y las horas se derivan de la dedicación.
          </p>
          <PreliminarForm
            preperiodoId={preperiodoId}
            catalogos={data.catalogos}
            acciones={acciones}
          />
        </details>
      )}

      {data.generada && (
        <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="flex flex-wrap items-end gap-3 border-b border-slate-200 px-5 py-4">
            <label className="text-sm text-slate-700">
              <span className="mb-1 block font-medium">Buscar docente</span>
              <input
                value={texto}
                onChange={(e) => setTexto(e.target.value)}
                placeholder="Nombre o CUIL"
                className={`w-64 ${inputClass}`}
              />
            </label>
            <label className="text-sm text-slate-700">
              <span className="mb-1 block font-medium">Movimiento</span>
              <select
                value={movimiento}
                onChange={(e) =>
                  setMovimiento(e.target.value as "" | MovimientoPlanta)
                }
                className={inputClass}
              >
                <option value="">Todos</option>
                {(Object.keys(MOVIMIENTOS) as MovimientoPlanta[]).map((k) => (
                  <option key={k} value={k}>
                    {MOVIMIENTOS[k].label}
                  </option>
                ))}
              </select>
            </label>
            {r.altas_descartadas > 0 && !movimiento && (
              <label className="flex items-center gap-2 pb-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={verDescartadas}
                  onChange={(e) => setVerDescartadas(e.target.checked)}
                />
                Mostrar altas descartadas ({r.altas_descartadas})
              </label>
            )}
            <span className="pb-2 text-sm text-slate-500">
              {visibles.length} de {data.docentes.length} docente/s
            </span>
          </div>

          {data.docentes.length === 0 ? (
            <p className="px-5 py-8 text-center text-sm text-slate-500">
              El período base no tenía docentes con designación vigente.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[980px] text-left text-sm">
                <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-4 py-3">Docente</th>
                    <th className="px-4 py-3">CUIL</th>
                    <th className="px-4 py-3">Cargo/s</th>
                    <th className="px-4 py-3 text-right">Docencia</th>
                    <th className="px-4 py-3 text-right">Función no docente</th>
                    <th className="px-4 py-3">Movimiento</th>
                    <th className="px-4 py-3" />
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {visibles.map((d) => (
                    <FilaDocente
                      key={d.id}
                      preperiodoId={preperiodoId}
                      docente={d}
                      catalogos={data.catalogos}
                      acciones={acciones}
                      abierto={abierto === d.id}
                      onToggle={() =>
                        setAbierto((v) => (v === d.id ? null : d.id))
                      }
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {data.generada &&
        dif.periodo &&
        (dif.nuevos.length > 0 || dif.sin_designacion_activa.length > 0) && (
          <details className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <summary className="cursor-pointer font-semibold text-slate-900">
              Diferencias con la planta vigente ({dif.periodo.nombre})
            </summary>
            <p className="mt-2 text-sm text-slate-500">
              La base es una foto. Estas diferencias se calculan contra las
              designaciones vigentes de hoy y no modifican la planta.
            </p>
            <div className="mt-4 grid gap-4 md:grid-cols-2">
              <ListaSimple
                titulo="Con designación vigente hoy, fuera de la planta"
                filas={dif.nuevos.map((x) => `${x.nombre} · ${x.cuil}`)}
              />
              <ListaSimple
                titulo="En la planta base, hoy sin designación vigente"
                filas={dif.sin_designacion_activa.map(
                  (x) => `${x.nombre} · ${x.cuil}`
                )}
              />
            </div>
          </details>
        )}
      </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------
// Agregar docente existente (Alta propia o en préstamo)
// ------------------------------------------------------------------

function AgregarDocente({
  preperiodoId,
  catalogos,
  acciones,
  onError,
}: {
  preperiodoId: number;
  catalogos: CatalogosDesignacion;
  acciones: Acciones;
  onError: (err: unknown) => ApiError;
}) {
  const [consulta, setConsulta] = useState("");
  const [buscando, setBuscando] = useState(false);
  const [resultado, setResultado] = useState<CandidatosPlantaResult | null>(
    null
  );
  const [errorBusqueda, setErrorBusqueda] = useState<string | null>(null);

  async function buscar() {
    setBuscando(true);
    setErrorBusqueda(null);
    try {
      setResultado(
        await preperiodoApi.candidatosPlanta(preperiodoId, consulta)
      );
    } catch (err) {
      setErrorBusqueda(onError(err).message);
    } finally {
      setBuscando(false);
    }
  }

  async function trasEscritura(ok: boolean) {
    if (ok && resultado) await buscar();
  }

  return (
    <details className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <summary className="cursor-pointer font-semibold text-slate-900">
        Agregar docente existente
      </summary>
      <p className="mt-2 max-w-3xl text-sm text-slate-500">
        Buscá en la base maestra de la institución. Un docente propio requiere
        su designación estimada; uno prestado debe cumplir las reglas de
        préstamo de DEPTIT (ficha activa y designación docente vigente en otro
        departamento, y sin ficha propia en este).
      </p>

      <form
        className="mt-4 flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          void buscar();
        }}
      >
        <label className="text-sm text-slate-700">
          <span className="mb-1 block font-medium">Nombre, CUIL o legajo</span>
          <input
            value={consulta}
            onChange={(e) => setConsulta(e.target.value)}
            className={`w-72 ${inputClass}`}
          />
        </label>
        <button
          type="submit"
          disabled={buscando || consulta.trim().length < 3}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {buscando && <Spinner />}
          Buscar
        </button>
      </form>

      {errorBusqueda && (
        <p className="mt-3 text-sm text-red-700">{errorBusqueda}</p>
      )}

      {resultado && (
        <div className="mt-4 space-y-3">
          {resultado.candidatos.length === 0 ? (
            <p className="text-sm text-slate-500">
              No se encontraron docentes.
            </p>
          ) : (
            resultado.candidatos.map((c) => (
              <Candidato
                key={c.cuil_clave}
                preperiodoId={preperiodoId}
                candidato={c}
                catalogos={catalogos}
                acciones={acciones}
                onEscrito={trasEscritura}
              />
            ))
          )}
          {resultado.limitado && (
            <p className="text-xs text-slate-500">
              Se muestran {resultado.candidatos.length} de {resultado.total}{" "}
              coincidencias. Refiná la búsqueda.
            </p>
          )}
        </div>
      )}
    </details>
  );
}

function Candidato({
  preperiodoId,
  candidato: c,
  catalogos,
  acciones,
  onEscrito,
}: {
  preperiodoId: number;
  candidato: CandidatoPlanta;
  catalogos: CatalogosDesignacion;
  acciones: Acciones;
  onEscrito: (ok: boolean) => Promise<void>;
}) {
  const [modo, setModo] = useState<"" | "existente" | "prestamo">("");
  const [cargo, setCargo] = useState("");
  const [dedicacion, setDedicacion] = useState("");
  const [tipo, setTipo] = useState("");
  const [origen, setOrigen] = useState<number | "">(
    c.prestamo.origenes.length === 1 ? c.prestamo.origenes[0].id : ""
  );

  async function confirmar() {
    const ok = await acciones.ejecutar(
      () =>
        modo === "existente"
          ? preperiodoApi.altaPlanta(preperiodoId, {
              cuil: c.cuil,
              modalidad: "existente",
              cargo,
              dedicacion,
              tipo_designacion: tipo,
            })
          : preperiodoApi.altaPlanta(preperiodoId, {
              cuil: c.cuil,
              modalidad: "prestamo",
              origen_prestamo_id: Number(origen),
            }),
      () => `${c.nombre}: Alta estimada registrada.`
    );
    if (ok) setModo("");
    await onEscrito(ok);
  }

  async function reincorporar(plantaId: number) {
    const ok = await acciones.ejecutar(
      () => preperiodoApi.reincorporarAPlanta(preperiodoId, plantaId),
      (r) =>
        `${c.nombre}: ${MOVIMIENTOS[r.movimiento ?? "renovacion"].label}.`
    );
    await onEscrito(ok);
  }

  const puedeConfirmar =
    modo === "existente"
      ? Boolean(cargo && dedicacion && tipo)
      : modo === "prestamo" && origen !== "";

  return (
    <div className="rounded-lg border border-slate-200 p-4 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="font-medium text-slate-900">
            {c.nombre}{" "}
            <span className="font-normal text-slate-500">· {c.cuil}</span>
          </div>
          <div className="mt-1 text-xs text-slate-500">
            Fichas:{" "}
            {c.fichas
              .map(
                (f) =>
                  `${f.departamento} (${f.tipo_docente}, ${f.estado})${
                    f.local ? " · este departamento" : ""
                  }`
              )
              .join(" / ") || "—"}
          </div>
          <div className="mt-1 text-xs text-slate-500">
            Designación vigente:{" "}
            {c.designaciones_vigentes
              .map(
                (d) =>
                  `${d.departamento}: ${d.cargo} · ${d.dedicacion} · ${horas(
                    d.horas
                  )}`
              )
              .join(" / ") || "ninguna"}
          </div>
          {c.advertencias.map((a) => (
            <div key={a} className="mt-1 text-xs text-amber-700">
              {a}
            </div>
          ))}
        </div>

        <div className="flex flex-wrap gap-2">
          {c.en_planta ? (
            <>
              <Marca className={MOVIMIENTOS[c.en_planta.movimiento].className}>
                {MOVIMIENTOS[c.en_planta.movimiento].label}
              </Marca>
              {(c.en_planta.movimiento === "baja" ||
                c.en_planta.movimiento === "alta_descartada") && (
                <BotonSecundario
                  disabled={acciones.ocupado}
                  onClick={() => void reincorporar(c.en_planta!.planta_id)}
                >
                  {c.en_planta.movimiento === "baja"
                    ? "Restituir"
                    : "Restaurar alta"}
                </BotonSecundario>
              )}
            </>
          ) : (
            <>
              <BotonSecundario
                disabled={!c.existente.puede || acciones.ocupado}
                title={c.existente.motivo ?? undefined}
                onClick={() => setModo(modo === "existente" ? "" : "existente")}
              >
                Alta propia
              </BotonSecundario>
              <BotonSecundario
                disabled={!c.prestamo.puede || acciones.ocupado}
                title={c.prestamo.motivo ?? undefined}
                onClick={() => setModo(modo === "prestamo" ? "" : "prestamo")}
              >
                Alta en préstamo
              </BotonSecundario>
            </>
          )}
        </div>
      </div>

      {!c.en_planta && !c.prestamo.puede && c.prestamo.motivo && (
        <p className="mt-2 text-xs text-slate-500">
          Préstamo no disponible: {c.prestamo.motivo}
        </p>
      )}

      {modo === "existente" && (
        <div className="mt-3 flex flex-wrap items-end gap-3 rounded-lg bg-slate-50 p-3">
          <SelectCatalogo
            label="Cargo"
            value={cargo}
            opciones={catalogos.cargos}
            onChange={setCargo}
          />
          <SelectCatalogo
            label="Dedicación"
            value={dedicacion}
            opciones={catalogos.dedicaciones}
            etiqueta={(v) =>
              `${v} (${catalogos.horas_por_dedicacion[v] ?? 0} hs)`
            }
            onChange={setDedicacion}
          />
          <SelectCatalogo
            label="Tipo de designación"
            value={tipo}
            opciones={catalogos.tipos_designacion}
            onChange={setTipo}
          />
          <BotonPrimario
            disabled={!puedeConfirmar || acciones.ocupado}
            onClick={() => void confirmar()}
          >
            Confirmar Alta estimada
          </BotonPrimario>
        </div>
      )}

      {modo === "prestamo" && (
        <div className="mt-3 flex flex-wrap items-end gap-3 rounded-lg bg-slate-50 p-3">
          <label className="text-sm text-slate-700">
            <span className="mb-1 block font-medium">
              Departamento de origen
            </span>
            <select
              value={origen}
              onChange={(e) =>
                setOrigen(e.target.value ? Number(e.target.value) : "")
              }
              className={inputClass}
            >
              <option value="">Seleccioná…</option>
              {c.prestamo.origenes.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.nombre}
                </option>
              ))}
            </select>
          </label>
          <BotonPrimario
            disabled={!puedeConfirmar || acciones.ocupado}
            onClick={() => void confirmar()}
          >
            Confirmar Alta en préstamo
          </BotonPrimario>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------
// Fila de la planta
// ------------------------------------------------------------------

function FilaDocente({
  preperiodoId,
  docente: d,
  catalogos,
  acciones,
  abierto,
  onToggle,
}: {
  preperiodoId: number;
  docente: DocentePlanta;
  catalogos: CatalogosDesignacion;
  acciones: Acciones;
  abierto: boolean;
  onToggle: () => void;
}) {
  const mov = MOVIMIENTOS[d.movimiento];
  const conCambio = d.designaciones.some((x) => x.cambio_proyectado);
  const [editandoPre, setEditandoPre] = useState(false);
  const esPreliminar = d.identidad === "preliminar";

  async function vincular() {
    await acciones.ejecutar(
      () => preperiodoApi.vincularPreliminar(preperiodoId, d.id),
      () =>
        `${d.nombre}: vinculado con el docente de la base maestra (misma fila de la planta).`
    );
  }

  async function alternar() {
    await acciones.ejecutar(
      () =>
        d.en_planta
          ? preperiodoApi.quitarDePlanta(preperiodoId, d.id)
          : preperiodoApi.reincorporarAPlanta(preperiodoId, d.id),
      (r) => `${d.nombre}: ${MOVIMIENTOS[r.movimiento ?? d.movimiento].label}.`
    );
  }

  return (
    <Fragment>
      <tr className={d.en_planta ? "" : "text-slate-400"}>
        <td className="px-4 py-3 font-medium text-slate-900">
          {d.nombre}
          <div className="mt-1 flex flex-wrap gap-1">
            {d.identidad === "preliminar" && (
              <Marca className="border-orange-200 bg-orange-50 text-orange-800">
                Docente preliminar
              </Marca>
            )}
            {d.preliminar?.vinculado && (
              <Marca className="border-slate-200 bg-slate-50 text-slate-700">
                Vinculado (era preliminar)
              </Marca>
            )}
            {d.tipo_alta === "prestamo" && (
              <Marca className="border-violet-200 bg-violet-50 text-violet-800">
                Préstamo desde {d.departamento_origen || "otro departamento"}
              </Marca>
            )}
            {conCambio && (
              <Marca className="border-sky-200 bg-sky-50 text-sky-800">
                Cambio de designación proyectado
              </Marca>
            )}
            {d.vence_antes_objetivo && (
              <Marca className="border-amber-200 bg-amber-50 text-amber-800">
                Concursada vence antes del objetivo
              </Marca>
            )}
            {d.solo_funcion_no_docente && (
              <Marca className="border-slate-200 bg-slate-50 text-slate-600">
                Solo función no docente
              </Marca>
            )}
          </div>
          {(d.avisos ?? []).map((a) => (
            <div key={a} className="mt-1 text-xs font-normal text-amber-700">
              {a}
            </div>
          ))}
          {(d.homonimos ?? []).length > 0 && (
            <div className="mt-1 text-xs font-normal text-slate-500">
              Nombre similar:{" "}
              {(d.homonimos ?? [])
                .map(
                  (h) =>
                    `${h.nombre} (${h.cuil}, ${
                      h.origen === "preliminar" ? "preliminar" : "base maestra"
                    })`
                )
                .join(" / ")}
            </div>
          )}
        </td>
        <td className="whitespace-nowrap px-4 py-3 text-slate-600">{d.cuil}</td>
        <td className="px-4 py-3 text-slate-700">
          {d.cargos.join(" / ") || "—"}
        </td>
        <td className="whitespace-nowrap px-4 py-3 text-right text-slate-700">
          {horas(d.horas_docencia)}
          {d.origen === "base" && d.horas_docencia !== d.horas_docencia_foto && (
            <div className="text-xs text-slate-500">
              base {horas(d.horas_docencia_foto)}
            </div>
          )}
        </td>
        <td className="whitespace-nowrap px-4 py-3 text-right text-slate-700">
          {d.horas_funcion_no_docente ? horas(d.horas_funcion_no_docente) : "—"}
        </td>
        <td className="px-4 py-3">
          <Marca className={mov.className}>{mov.label}</Marca>
        </td>
        <td className="whitespace-nowrap px-4 py-3 text-right">
          <div className="flex justify-end gap-3">
            {acciones.editable && esPreliminar && d.cuil_en_base_maestra && (
              <button
                type="button"
                disabled={acciones.ocupado}
                onClick={() => void vincular()}
                className="text-sm font-medium text-brand-700 hover:text-brand-900 disabled:opacity-50"
              >
                Vincular con docente existente
              </button>
            )}
            {acciones.editable && esPreliminar && (
              <button
                type="button"
                onClick={() => setEditandoPre((v) => !v)}
                className="text-sm font-medium text-brand-700 hover:text-brand-900"
              >
                {editandoPre ? "Cerrar edición" : "Editar datos"}
              </button>
            )}
            {acciones.editable && (
              <button
                type="button"
                disabled={acciones.ocupado}
                onClick={() => void alternar()}
                className="text-sm font-medium text-brand-700 hover:text-brand-900 disabled:opacity-50"
              >
                {d.en_planta
                  ? "Quitar de la planta"
                  : d.origen === "base"
                    ? "Restituir"
                    : "Restaurar alta"}
              </button>
            )}
            <button
              type="button"
              onClick={onToggle}
              aria-expanded={abierto}
              className="text-sm font-medium text-slate-600 hover:text-slate-900"
            >
              {abierto ? "Ocultar" : "Designaciones"}
            </button>
          </div>
        </td>
      </tr>
      {editandoPre && esPreliminar && d.preliminar && (
        <tr className="bg-orange-50/40">
          <td colSpan={7} className="px-4 py-3">
            <PreliminarForm
              preperiodoId={preperiodoId}
              catalogos={catalogos}
              acciones={acciones}
              plantaId={d.id}
              inicial={{
                apellido: d.preliminar.apellido,
                nombres: d.preliminar.nombres,
                cuil: d.cuil,
                email: d.preliminar.email,
                observaciones: d.preliminar.observaciones,
                cargo: d.designaciones[0]?.cargo ?? "",
                dedicacion: d.designaciones[0]?.dedicacion ?? "",
                tipo_designacion: d.designaciones[0]?.tipo_designacion ?? "",
              }}
              onGuardado={() => setEditandoPre(false)}
            />
          </td>
        </tr>
      )}
      {abierto && (
        <tr className="bg-slate-50">
          <td colSpan={7} className="px-4 py-3">
            {d.designaciones.length === 0 ? (
              <p className="text-xs text-slate-500">
                Sin designación en este departamento
                {d.tipo_alta === "prestamo"
                  ? ": su designación es la del departamento de origen."
                  : "."}
              </p>
            ) : (
              <div className="space-y-2">
                {d.designaciones.map((x) => (
                  <Designacion
                    key={x.id}
                    preperiodoId={preperiodoId}
                    designacion={x}
                    catalogos={catalogos}
                    editable={acciones.editable && d.en_planta}
                    acciones={acciones}
                  />
                ))}
              </div>
            )}
          </td>
        </tr>
      )}
    </Fragment>
  );
}

function Designacion({
  preperiodoId,
  designacion: x,
  catalogos,
  editable,
  acciones,
}: {
  preperiodoId: number;
  designacion: DesignacionPlanta;
  catalogos: CatalogosDesignacion;
  editable: boolean;
  acciones: Acciones;
}) {
  const [editando, setEditando] = useState(false);
  // "" = sin cambio respecto de la foto (o valor fuera de catálogo).
  const inicial = (valor: string, opciones: string[]) =>
    opciones.includes(valor) ? valor : "";
  const [cargo, setCargo] = useState(inicial(x.cargo, catalogos.cargos));
  const [dedicacion, setDedicacion] = useState(
    inicial(x.dedicacion, catalogos.dedicaciones)
  );
  const [tipo, setTipo] = useState(
    inicial(x.tipo_designacion, catalogos.tipos_designacion)
  );

  async function guardar(body: {
    cargo: string;
    dedicacion: string;
    tipo_designacion: string;
  }) {
    const ok = await acciones.ejecutar(
      () => preperiodoApi.actualizarDesignacionPlanta(preperiodoId, x.id, body),
      () =>
        x.origen === "estimada"
          ? "Designación estimada actualizada."
          : "Cambio proyectado guardado. El docente sigue como Renovación estimada."
    );
    if (ok) setEditando(false);
  }

  const estimada = x.origen === "estimada";

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs text-slate-700">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <span className="font-medium text-slate-900">
            {x.cargo || "—"} · {x.dedicacion || "—"} · {horas(x.horas)}
          </span>{" "}
          · {x.tipo_designacion || "—"}
          {estimada && (
            <span className="ml-1 text-sky-700">(designación estimada)</span>
          )}
          {x.funcion_no_docente && (
            <span className="ml-1 text-slate-500">
              (función no docente
              {x.texto_funcion_no_docente
                ? `: ${x.texto_funcion_no_docente}`
                : ""}
              )
            </span>
          )}
          {!estimada && (
            <span className="ml-2 text-slate-500">
              Desde {fecha(x.fecha_desde)} · Fin{" "}
              <span
                className={
                  x.vence_antes_objetivo ? "font-semibold text-amber-700" : ""
                }
              >
                {fecha(x.fecha_fin_real)}
              </span>
              {x.numero_resolucion ? ` · Res. ${x.numero_resolucion}` : ""}
            </span>
          )}
          {x.cambio_proyectado && x.foto && (
            <div className="mt-1 text-sky-800">
              Foto: {x.foto.cargo} · {x.foto.dedicacion} ·{" "}
              {horas(x.foto.horas)} · {x.foto.tipo_designacion}
            </div>
          )}
        </div>
        {editable && (
          <div className="flex gap-3">
            {x.cambio_proyectado && (
              <button
                type="button"
                disabled={acciones.ocupado}
                onClick={() =>
                  void guardar({ cargo: "", dedicacion: "", tipo_designacion: "" })
                }
                className="font-medium text-slate-600 hover:text-slate-900 disabled:opacity-50"
              >
                Deshacer cambio
              </button>
            )}
            <button
              type="button"
              onClick={() => setEditando((v) => !v)}
              className="font-medium text-brand-700 hover:text-brand-900"
            >
              {editando
                ? "Cancelar"
                : estimada
                  ? "Editar designación estimada"
                  : "Proyectar cambio"}
            </button>
          </div>
        )}
      </div>

      {editando && (
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <SelectCatalogo
            label="Cargo"
            value={cargo}
            opciones={catalogos.cargos}
            actual={estimada ? undefined : x.foto?.cargo}
            onChange={setCargo}
          />
          <SelectCatalogo
            label="Dedicación"
            value={dedicacion}
            opciones={catalogos.dedicaciones}
            actual={estimada ? undefined : x.foto?.dedicacion}
            etiqueta={(v) =>
              `${v} (${catalogos.horas_por_dedicacion[v] ?? 0} hs)`
            }
            onChange={setDedicacion}
          />
          <SelectCatalogo
            label="Tipo de designación"
            value={tipo}
            opciones={catalogos.tipos_designacion}
            actual={estimada ? undefined : x.foto?.tipo_designacion}
            onChange={setTipo}
          />
          <BotonPrimario
            disabled={
              acciones.ocupado || (estimada && !(cargo && dedicacion && tipo))
            }
            onClick={() =>
              void guardar({ cargo, dedicacion, tipo_designacion: tipo })
            }
          >
            Guardar
          </BotonPrimario>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------
// Docente nuevo (preliminar): alta y edición
// ------------------------------------------------------------------

const PRELIMINAR_VACIO: PreliminarBody = {
  apellido: "",
  nombres: "",
  cuil: "",
  email: "",
  observaciones: "",
  cargo: "",
  dedicacion: "",
  tipo_designacion: "",
};

function PreliminarForm({
  preperiodoId,
  catalogos,
  acciones,
  plantaId,
  inicial,
  onGuardado,
}: {
  preperiodoId: number;
  catalogos: CatalogosDesignacion;
  acciones: Acciones;
  /** Si se indica, edita ese preliminar; si no, crea uno nuevo. */
  plantaId?: number;
  inicial?: PreliminarBody;
  onGuardado?: () => void;
}) {
  const [form, setForm] = useState<PreliminarBody>(inicial ?? PRELIMINAR_VACIO);
  const [verificacion, setVerificacion] = useState<{
    datos: string;
    resultado: VerificarPreliminarResult;
  } | null>(null);
  const [verificando, setVerificando] = useState(false);
  const [errorVerificar, setErrorVerificar] = useState<string | null>(null);

  const datos = JSON.stringify(form);
  // La confirmación exige una verificación válida de EXACTAMENTE estos datos.
  const vigente = verificacion?.datos === datos ? verificacion.resultado : null;
  const completo =
    form.apellido.trim() !== "" &&
    form.nombres.trim() !== "" &&
    form.cuil.trim() !== "" &&
    form.cargo !== "" &&
    form.dedicacion !== "" &&
    form.tipo_designacion !== "";

  function campo<K extends keyof PreliminarBody>(k: K, v: PreliminarBody[K]) {
    setForm((f) => ({ ...f, [k]: v }));
  }

  async function verificar() {
    setVerificando(true);
    setErrorVerificar(null);
    try {
      const resultado = await preperiodoApi.verificarPreliminar(
        preperiodoId,
        form,
        plantaId
      );
      setVerificacion({ datos, resultado });
    } catch (err) {
      setErrorVerificar(acciones.onError(err).message);
    } finally {
      setVerificando(false);
    }
  }

  async function confirmar() {
    const ok = await acciones.ejecutar(
      () =>
        plantaId === undefined
          ? preperiodoApi.crearPreliminar(preperiodoId, form)
          : preperiodoApi.actualizarPreliminar(preperiodoId, plantaId, form),
      () =>
        plantaId === undefined
          ? `${form.apellido}, ${form.nombres}: docente preliminar incorporado como Alta estimada.`
          : `${form.apellido}, ${form.nombres}: datos del docente preliminar actualizados.`
    );
    if (ok) {
      setVerificacion(null);
      if (plantaId === undefined) setForm(PRELIMINAR_VACIO);
      onGuardado?.();
    }
  }

  const texto = (k: "apellido" | "nombres" | "cuil" | "email" | "observaciones",
    label: string, ancho = "w-56") => (
    <label className="text-sm text-slate-700">
      <span className="mb-1 block font-medium">{label}</span>
      <input
        value={form[k]}
        onChange={(e) => campo(k, e.target.value)}
        className={`${ancho} ${inputClass}`}
      />
    </label>
  );

  return (
    <div className="mt-4 space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        {texto("apellido", "Apellido *")}
        {texto("nombres", "Nombres *")}
        {texto("cuil", "CUIL *", "w-44")}
        {texto("email", "Email")}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <SelectCatalogo
          label="Cargo estimado *"
          value={form.cargo}
          opciones={catalogos.cargos}
          onChange={(v) => campo("cargo", v)}
        />
        <SelectCatalogo
          label="Dedicación estimada *"
          value={form.dedicacion}
          opciones={catalogos.dedicaciones}
          etiqueta={(v) => `${v} (${catalogos.horas_por_dedicacion[v] ?? 0} hs)`}
          onChange={(v) => campo("dedicacion", v)}
        />
        <SelectCatalogo
          label="Tipo de designación estimada *"
          value={form.tipo_designacion}
          opciones={catalogos.tipos_designacion}
          onChange={(v) => campo("tipo_designacion", v)}
        />
        {texto("observaciones", "Observaciones", "w-72")}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <BotonSecundario
          disabled={!completo || verificando || acciones.ocupado}
          onClick={() => void verificar()}
        >
          {verificando ? "Verificando…" : "Verificar CUIL y datos"}
        </BotonSecundario>
        <BotonPrimario
          disabled={!vigente?.valido || acciones.ocupado}
          onClick={() => void confirmar()}
        >
          {plantaId === undefined ? "Confirmar docente nuevo" : "Guardar cambios"}
        </BotonPrimario>
        {!vigente && completo && (
          <span className="text-xs text-slate-500">
            Verificá los datos antes de confirmar.
          </span>
        )}
      </div>

      {errorVerificar && <p className="text-sm text-red-700">{errorVerificar}</p>}

      {vigente && !vigente.valido && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
          {vigente.bloqueo.mensaje}
        </div>
      )}

      {vigente?.valido && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-900">
          CUIL {vigente.cuil} disponible · {horas(vigente.horas)} según la
          dedicación.
          {vigente.advertencias.map((a) => (
            <div key={a} className="mt-1 text-amber-800">
              {a}
            </div>
          ))}
          {vigente.homonimos.length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-xs text-slate-700">
              {vigente.homonimos.map((h) => (
                <li key={`${h.origen}-${h.cuil}`}>
                  {h.nombre} · {h.cuil} ·{" "}
                  {h.origen === "preliminar"
                    ? "docente preliminar de este Preperíodo"
                    : "base maestra"}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------
// Piezas de interfaz
// ------------------------------------------------------------------

function SelectCatalogo({
  label,
  value,
  opciones,
  onChange,
  actual,
  etiqueta = (v) => v,
}: {
  label: string;
  value: string;
  opciones: string[];
  onChange: (v: string) => void;
  /** Valor de la foto: la opción vacía significa "sin cambio". */
  actual?: string;
  etiqueta?: (v: string) => string;
}) {
  return (
    <label className="text-sm text-slate-700">
      <span className="mb-1 block font-medium">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={inputClass}
      >
        <option value="">
          {actual !== undefined
            ? `Sin cambio (${actual || "—"})`
            : "Seleccioná…"}
        </option>
        {opciones.map((o) => (
          <option key={o} value={o}>
            {etiqueta(o)}
          </option>
        ))}
      </select>
    </label>
  );
}

function BotonPrimario({
  children,
  disabled,
  onClick,
}: {
  children: React.ReactNode;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
    >
      {children}
    </button>
  );
}

function BotonSecundario({
  children,
  disabled,
  title,
  onClick,
}: {
  children: React.ReactNode;
  disabled?: boolean;
  title?: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      title={title}
      onClick={onClick}
      className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
    >
      {children}
    </button>
  );
}

function Dato({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-1 font-medium text-slate-900">{value}</dd>
    </div>
  );
}

function Tarjeta({
  label,
  value,
  detalle,
}: {
  label: string;
  value: number;
  detalle?: string;
}) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="text-xs uppercase tracking-wide text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold text-slate-900">{value}</div>
      {detalle && <div className="mt-1 text-xs text-slate-500">{detalle}</div>}
    </div>
  );
}

function Marca({
  className,
  children,
}: {
  className: string;
  children: React.ReactNode;
}) {
  return (
    <span
      className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-medium ${className}`}
    >
      {children}
    </span>
  );
}

function ListaSimple({ titulo, filas }: { titulo: string; filas: string[] }) {
  return (
    <div>
      <h3 className="text-sm font-medium text-slate-800">
        {titulo} ({filas.length})
      </h3>
      {filas.length === 0 ? (
        <p className="mt-1 text-sm text-slate-500">Ninguno.</p>
      ) : (
        <ul className="mt-2 max-h-64 space-y-1 overflow-y-auto text-sm text-slate-700">
          {filas.map((f) => (
            <li key={f}>{f}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
