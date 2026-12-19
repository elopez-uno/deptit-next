"use client";

import { useEffect, useMemo, useState } from "react";
import { Spinner } from "@/components/brand";
import { ApiError } from "@/lib/auth";
import {
  type AsignacionDocencia,
  type ComisionDocencia,
  type DocenciaPreperiodo,
  type DocentePlanta,
  type FranjaEstimada,
  preperiodoApi,
} from "@/lib/preperiodo";

// Docencia proyectada: comisiones planificadas con su referencia histórica,
// horarios estimados, docentes asignados (estado, rol y horas DERIVADOS) y
// cobertura. Nada de esto escribe en Comisiones reales.

type Accion = (
  fn: () => Promise<unknown>,
  exito: string
) => Promise<boolean>;

const inputClass =
  "rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-brand-500 disabled:bg-slate-100";

const ESTADOS: Record<AsignacionDocencia["estado"], { label: string; className: string }> = {
  activa: { label: "Activa", className: "border-emerald-200 bg-emerald-50 text-emerald-800" },
  quitada: { label: "Quitada", className: "border-slate-200 bg-slate-50 text-slate-600" },
  inactiva_fuera_de_planta: {
    label: "Inactiva (fuera de la planta)",
    className: "border-rose-200 bg-rose-50 text-rose-800",
  },
};

const FUENTES: Record<AsignacionDocencia["horas_fuente"], string> = {
  horario_personalizado: "horario personalizado",
  horario_comision: "horario de la comisión",
  carga_semanal: "carga semanal académica",
  sin_dato: "sin horario ni carga semanal",
};

const SITUACION_HISTORICO: Record<string, string> = {
  no_disponible: "No disponible en la planta proyectada",
  disponible_sin_asignar: "En la planta, sin asignar",
  activa: "Asignado",
  quitada: "Asignación quitada",
  inactiva_fuera_de_planta: "Asignación inactiva",
};

function tipoDocente(d: {
  identidad: string | null;
  tipo_alta: string | null;
  movimiento: string | null;
}) {
  if (d.identidad === "preliminar") return "Preliminar";
  if (d.tipo_alta === "prestamo") return "Préstamo";
  if (d.movimiento === "alta" || d.movimiento === "alta_descartada") return "Alta";
  if (d.movimiento === "baja") return "Baja";
  return "Renovación";
}

function horas(value: number) {
  return `${value.toLocaleString("es-AR", { maximumFractionDigits: 2 })} hs`;
}

function normalizar(value: string) {
  return value.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

export function DocenciaPanel({
  preperiodoId,
  planta,
  onError,
  version,
  onCambio,
}: {
  preperiodoId: number;
  planta: DocentePlanta[];
  onError: (err: unknown) => ApiError;
  version: number;
  onCambio: () => void;
}) {
  const [estado, setEstado] = useState<
    { id: string; data?: DocenciaPreperiodo; error?: string } | null
  >(null);
  const [recarga, setRecarga] = useState(0);
  const [ocupado, setOcupado] = useState(false);
  const [aviso, setAviso] = useState<{ tone: "success" | "error"; text: string } | null>(null);
  const [filtro, setFiltro] = useState("");
  const [soloSinCobertura, setSoloSinCobertura] = useState(false);

  const clave = `${preperiodoId}-${version}-${recarga}`;

  useEffect(() => {
    let vigente = true;
    preperiodoApi.docencia(preperiodoId).then(
      (data) => {
        if (vigente) setEstado({ id: clave, data });
      },
      (err) => {
        if (vigente) setEstado({ id: clave, error: onError(err).message });
      }
    );
    return () => {
      vigente = false;
    };
  }, [preperiodoId, clave, onError]);

  const data = estado?.data;

  const visibles = useMemo(() => {
    if (!data) return [];
    const q = normalizar(filtro.trim());
    return data.comisiones.filter(
      (c) =>
        (!soloSinCobertura || !c.cobertura.cubierta) &&
        (!q ||
          normalizar(
            `${c.nombre_comision} ${c.materias.map((m) => `${m.codigo} ${m.asignatura}`).join(" ")}`
          ).includes(q))
    );
  }, [data, filtro, soloSinCobertura]);

  const accion: Accion = async (fn, exito) => {
    setOcupado(true);
    setAviso(null);
    try {
      await fn();
      setAviso({ tone: "success", text: exito });
      setRecarga((v) => v + 1);
      onCambio();
      return true;
    } catch (err) {
      setAviso({ tone: "error", text: onError(err).message });
      return false;
    } finally {
      setOcupado(false);
    }
  };

  if (estado?.error) {
    return (
      <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
        {estado.error}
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
  const editable = data.permisos.puede_editar;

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

      <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <Tarjeta label="Comisiones" value={r.comisiones} />
        <Tarjeta label="Cubiertas" value={r.cubiertas} />
        <Tarjeta label="Sin cobertura" value={r.sin_cobertura} />
        <Tarjeta label="Sin horario estimado" value={r.sin_horario} />
        <Tarjeta label="Horas por carga semanal" value={r.con_carga_semanal} />
        <Tarjeta label="Superposiciones" value={r.superposiciones} />
      </div>

      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <label className="text-sm text-slate-700">
          <span className="mb-1 block font-medium">Buscar comisión</span>
          <input
            value={filtro}
            onChange={(e) => setFiltro(e.target.value)}
            placeholder="Materia, código o comisión"
            className={`w-72 ${inputClass}`}
          />
        </label>
        <label className="flex items-center gap-2 pb-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={soloSinCobertura}
            onChange={(e) => setSoloSinCobertura(e.target.checked)}
          />
          Solo sin cobertura
        </label>
        {editable && (
          <button
            type="button"
            disabled={ocupado}
            onClick={() =>
              void accion(
                () => preperiodoApi.generarDocencia(preperiodoId),
                "Referencias históricas faltantes generadas. Las decisiones ya tomadas no se modificaron."
              )
            }
            className="ml-auto rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Generar referencias históricas faltantes
          </button>
        )}
      </div>

      {!data.planta_generada && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          Generá la planta base para poder asignar docentes.
        </div>
      )}

      {data.superposiciones.length > 0 && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <div className="font-medium">
            Posibles superposiciones horarias del mismo docente (advertencia)
          </div>
          <ul className="mt-1 list-disc pl-5">
            {data.superposiciones.map((s, i) => (
              <li key={i}>
                {s.nombre}: {s.dia} {s.horario_a} ({s.comision_a_nombre}) y{" "}
                {s.horario_b} ({s.comision_b_nombre})
              </li>
            ))}
          </ul>
        </div>
      )}

      {visibles.length === 0 ? (
        <p className="rounded-xl border border-dashed border-slate-300 px-6 py-10 text-center text-sm text-slate-500">
          No hay comisiones planificadas para mostrar.
        </p>
      ) : (
        visibles.map((c) => (
          <Comision
            key={c.id}
            preperiodoId={preperiodoId}
            comision={c}
            dias={data.catalogos.dias}
            planta={planta}
            editable={editable}
            puedeAsignar={data.permisos.puede_asignar}
            ocupado={ocupado}
            accion={accion}
          />
        ))
      )}
    </div>
  );
}

function Comision({
  preperiodoId,
  comision: c,
  dias,
  planta,
  editable,
  puedeAsignar,
  ocupado,
  accion,
}: {
  preperiodoId: number;
  comision: ComisionDocencia;
  dias: string[];
  planta: DocentePlanta[];
  editable: boolean;
  puedeAsignar: boolean;
  ocupado: boolean;
  accion: Accion;
}) {
  const ref = c.referencia;
  const referencia =
    ref.metodo === "origen" || ref.metodo === "conceptual"
      ? `Antecedente: ${ref.comision_historica?.nombre ?? "comisión eliminada"}${
          ref.comision_historica?.periodo ? ` (${ref.comision_historica.periodo})` : ""
        }${ref.metodo === "conceptual" ? " · equivalencia conceptual" : ""}`
      : ref.metodo === "ambigua"
        ? `Antecedente ambiguo (${ref.candidatos} candidatas): no se eligió`
        : ref.metodo === "ninguna"
          ? "Sin antecedente histórico"
          : "Referencia histórica pendiente";

  return (
    <details className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <summary className="cursor-pointer list-none px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="font-semibold text-slate-900">
              {c.materias.map((m) => `${m.codigo} ${m.asignatura}`).join(" · ") || "—"}
              {c.materia_especifica ? ` · ${c.materia_especifica}` : ""}
            </div>
            <div className="mt-1 text-sm text-slate-600">
              Comisión {c.nombre_comision} · {c.turno || "—"} · {c.sede || "—"} ·{" "}
              {c.modalidad || "—"}
            </div>
            <div className="mt-1 text-xs text-slate-500">{referencia}</div>
            {ref.anteriores.length > 0 && (
              <div className="mt-1 text-xs text-slate-500">
                {ref.anteriores.map((a, i) => (
                  <div key={i}>
                    Antecedente anterior (reemplazado por cambio académico):{" "}
                    {a.comision_historica
                      ? `${a.comision_historica.nombre}${a.comision_historica.periodo ? ` (${a.comision_historica.periodo})` : ""}`
                      : a.metodo === "ambigua"
                        ? "ambiguo"
                        : "sin antecedente"}
                    {a.horarios_retirados + a.asignaciones_retiradas > 0
                      ? ` · se retiraron ${a.horarios_retirados} horario(s) y ${a.asignaciones_retiradas} propuesta(s) automáticas`
                      : ""}
                  </div>
                ))}
              </div>
            )}
          </div>
          <Marca
            className={
              c.cobertura.cubierta
                ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                : "border-amber-200 bg-amber-50 text-amber-800"
            }
          >
            {c.cobertura.cubierta
              ? `Cubierta · ${c.cobertura.docentes_activos} docente/s`
              : "Sin cobertura"}
          </Marca>
        </div>
        {c.avisos.length > 0 && (
          <ul className="mt-2 space-y-0.5 text-xs text-amber-700">
            {c.avisos.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        )}
      </summary>

      <div className="space-y-5 border-t border-slate-200 px-5 py-4">
        <section>
          <h3 className="text-sm font-semibold text-slate-800">Horario estimado</h3>
          <Franjas
            franjas={c.horarios}
            dias={dias}
            editable={editable}
            ocupado={ocupado}
            vacio="Sin horario estimado."
            onCrear={(f) =>
              accion(
                () => preperiodoApi.crearHorario(preperiodoId, { ...f, preperiodo_comision_id: c.id }),
                "Franja estimada agregada."
              )
            }
            onActualizar={(id, f) =>
              accion(
                () => preperiodoApi.actualizarHorario(preperiodoId, { ...f, horario_id: id }),
                "Franja estimada actualizada."
              )
            }
            onEliminar={(id) =>
              accion(() => preperiodoApi.eliminarHorario(preperiodoId, id), "Franja estimada eliminada.")
            }
          />
        </section>

        <section>
          <h3 className="text-sm font-semibold text-slate-800">Docentes proyectados</h3>
          {c.asignaciones.length === 0 ? (
            <p className="mt-1 text-sm text-slate-500">Sin docentes asignados.</p>
          ) : (
            <div className="mt-2 space-y-2">
              {c.asignaciones.map((a) => (
                <Asignacion
                  key={a.id}
                  preperiodoId={preperiodoId}
                  asignacion={a}
                  dias={dias}
                  editable={editable && puedeAsignar}
                  ocupado={ocupado}
                  accion={accion}
                />
              ))}
            </div>
          )}
          {editable && puedeAsignar && (
            <AsignarDocente
              planta={planta}
              asignados={new Set(c.asignaciones.map((a) => a.planta_id))}
              ocupado={ocupado}
              onAsignar={(d) =>
                accion(
                  () => preperiodoApi.asignarDocente(preperiodoId, c.id, d.id),
                  `${d.nombre} asignado/a a la comisión ${c.nombre_comision}.`
                )
              }
            />
          )}
        </section>

        {c.historicos.length > 0 && (
          <section>
            <h3 className="text-sm font-semibold text-slate-800">
              Docentes del mismo cuatrimestre del año anterior
            </h3>
            <ul className="mt-1 space-y-0.5 text-sm text-slate-700">
              {c.historicos.map((h) => (
                <li key={h.cuil}>
                  {h.nombre} · {h.rol || "—"} ·{" "}
                  <span
                    className={
                      h.situacion === "no_disponible" ? "text-amber-700" : "text-slate-500"
                    }
                  >
                    {SITUACION_HISTORICO[h.situacion] ?? h.situacion}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </details>
  );
}

function Asignacion({
  preperiodoId,
  asignacion: a,
  dias,
  editable,
  ocupado,
  accion,
}: {
  preperiodoId: number;
  asignacion: AsignacionDocencia;
  dias: string[];
  editable: boolean;
  ocupado: boolean;
  accion: Accion;
}) {
  const [personal, setPersonal] = useState(false);
  const est = ESTADOS[a.estado];
  const eligeRol = a.rol_modo !== "unico" && a.roles_posibles.length > 1;

  return (
    <div className={`rounded-lg border border-slate-200 p-3 text-sm ${a.estado === "activa" ? "" : "bg-slate-50"}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-slate-900">{a.nombre}</span>
          <Marca className="border-slate-200 bg-white text-slate-700">{tipoDocente(a)}</Marca>
          <Marca className={est.className}>{est.label}</Marca>
          {a.origen === "historico" && (
            <Marca className="border-sky-200 bg-sky-50 text-sky-800">Histórica / sugerida</Marca>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {eligeRol && editable ? (
            <select
              value={a.rol}
              disabled={ocupado}
              onChange={(e) =>
                void accion(
                  () => preperiodoApi.rolAsignacion(preperiodoId, a.id, e.target.value),
                  "Rol actualizado."
                )
              }
              className={inputClass}
              title="El docente tiene varios cargos: elegí con cuál cubre la comisión"
            >
              {a.rol_modo === "sin_rol" && <option value="">Elegí un rol…</option>}
              {a.roles_posibles.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          ) : (
            <span className="text-slate-600">{a.rol || "Sin rol derivable"}</span>
          )}
          <span className="text-slate-600" title={`Fuente: ${FUENTES[a.horas_fuente]}`}>
            {horas(a.estado === "activa" ? a.horas : a.horas_derivadas)}
            <span className="ml-1 text-xs text-slate-400">({FUENTES[a.horas_fuente]})</span>
          </span>
          {editable && a.estado !== "quitada" && (
            <button
              type="button"
              disabled={ocupado}
              onClick={() =>
                void accion(() => preperiodoApi.quitarAsignacion(preperiodoId, a.id), `${a.nombre}: asignación quitada.`)
              }
              className="font-medium text-brand-700 hover:text-brand-900 disabled:opacity-50"
            >
              Quitar
            </button>
          )}
          {editable && a.estado === "quitada" && (
            <button
              type="button"
              disabled={ocupado}
              onClick={() =>
                void accion(
                  () => preperiodoApi.restaurarAsignacion(preperiodoId, a.id),
                  `${a.nombre}: asignación restaurada.`
                )
              }
              className="font-medium text-brand-700 hover:text-brand-900 disabled:opacity-50"
            >
              Restaurar
            </button>
          )}
          <button
            type="button"
            onClick={() => setPersonal((v) => !v)}
            className="font-medium text-slate-600 hover:text-slate-900"
          >
            {personal ? "Ocultar horario personalizado" : "Horario personalizado"}
          </button>
        </div>
      </div>
      {personal && (
        <div className="mt-2">
          <p className="text-xs text-slate-500">
            Solo si este docente tiene un horario distinto del de la comisión; sin franjas propias hereda el
            horario estimado de la comisión.
          </p>
          <Franjas
            franjas={a.horarios_personalizados}
            dias={dias}
            editable={editable}
            ocupado={ocupado}
            vacio="Hereda el horario de la comisión."
            onCrear={(f) =>
              accion(
                () => preperiodoApi.crearHorario(preperiodoId, { ...f, asignacion_id: a.id }),
                "Franja personalizada agregada."
              )
            }
            onActualizar={(id, f) =>
              accion(
                () => preperiodoApi.actualizarHorario(preperiodoId, { ...f, horario_id: id, personalizado: true }),
                "Franja personalizada actualizada."
              )
            }
            onEliminar={(id) =>
              accion(() => preperiodoApi.eliminarHorario(preperiodoId, id, true), "Franja personalizada eliminada.")
            }
          />
        </div>
      )}
    </div>
  );
}

type FranjaForm = { dia: string; hora_inicio: string; hora_fin: string };

function Franjas({
  franjas,
  dias,
  editable,
  ocupado,
  vacio,
  onCrear,
  onActualizar,
  onEliminar,
}: {
  franjas: FranjaEstimada[];
  dias: string[];
  editable: boolean;
  ocupado: boolean;
  vacio: string;
  onCrear: (f: FranjaForm) => Promise<boolean>;
  onActualizar: (id: number, f: FranjaForm) => Promise<boolean>;
  onEliminar: (id: number) => Promise<boolean>;
}) {
  const [editando, setEditando] = useState<number | null>(null);

  return (
    <div className="mt-2 space-y-2">
      {franjas.length === 0 ? (
        <p className="text-sm text-slate-500">{vacio}</p>
      ) : (
        <ul className="space-y-1 text-sm text-slate-700">
          {franjas.map((f) =>
            editando === f.id ? (
              <li key={f.id}>
                <FormFranja
                  dias={dias}
                  inicial={f}
                  ocupado={ocupado}
                  etiqueta="Guardar"
                  onCancelar={() => setEditando(null)}
                  onGuardar={async (v) => {
                    if (await onActualizar(f.id, v)) setEditando(null);
                  }}
                />
              </li>
            ) : (
              <li key={f.id} className="flex flex-wrap items-center gap-3">
                <span>
                  {f.dia} {f.hora_inicio}–{f.hora_fin}
                  {f.hora_fin < f.hora_inicio ? " (termina al día siguiente)" : ""} · {horas(f.horas)}
                </span>
                <Marca
                  className={
                    f.origen === "historico"
                      ? "border-sky-200 bg-sky-50 text-sky-800"
                      : "border-slate-200 bg-slate-50 text-slate-600"
                  }
                >
                  {f.origen === "historico" ? "Del período histórico" : "Cargado / modificado"}
                </Marca>
                {editable && (
                  <>
                    <button
                      type="button"
                      onClick={() => setEditando(f.id)}
                      className="text-xs font-medium text-brand-700 hover:text-brand-900"
                    >
                      Editar
                    </button>
                    <button
                      type="button"
                      disabled={ocupado}
                      onClick={() => void onEliminar(f.id)}
                      className="text-xs font-medium text-slate-600 hover:text-slate-900 disabled:opacity-50"
                    >
                      Eliminar
                    </button>
                  </>
                )}
              </li>
            )
          )}
        </ul>
      )}
      {editable && editando === null && (
        <FormFranja
          dias={dias}
          ocupado={ocupado}
          etiqueta="Agregar franja"
          onGuardar={async (v) => {
            await onCrear(v);
          }}
        />
      )}
    </div>
  );
}

function FormFranja({
  dias,
  inicial,
  ocupado,
  etiqueta,
  onGuardar,
  onCancelar,
}: {
  dias: string[];
  inicial?: FranjaForm;
  ocupado: boolean;
  etiqueta: string;
  onGuardar: (f: FranjaForm) => Promise<void>;
  onCancelar?: () => void;
}) {
  const [f, setF] = useState<FranjaForm>(
    inicial ?? { dia: "", hora_inicio: "", hora_fin: "" }
  );
  // Regla de Comisiones: fin anterior al inicio = cruza la medianoche
  // (válido); solo se rechaza la franja de cero horas.
  const valido = f.dia !== "" && f.hora_inicio !== "" && f.hora_fin !== "" && f.hora_fin !== f.hora_inicio;

  return (
    <div className="flex flex-wrap items-end gap-2">
      <select
        aria-label="Día"
        value={f.dia}
        onChange={(e) => setF({ ...f, dia: e.target.value })}
        className={inputClass}
      >
        <option value="">Día…</option>
        {dias.map((d) => (
          <option key={d} value={d}>
            {d}
          </option>
        ))}
      </select>
      <input
        aria-label="Desde"
        type="time"
        value={f.hora_inicio}
        onChange={(e) => setF({ ...f, hora_inicio: e.target.value })}
        className={inputClass}
      />
      <input
        aria-label="Hasta"
        type="time"
        value={f.hora_fin}
        onChange={(e) => setF({ ...f, hora_fin: e.target.value })}
        className={inputClass}
      />
      <button
        type="button"
        disabled={!valido || ocupado}
        onClick={() => void onGuardar(f).then(() => !inicial && setF({ dia: "", hora_inicio: "", hora_fin: "" }))}
        className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
      >
        {etiqueta}
      </button>
      {onCancelar && (
        <button type="button" onClick={onCancelar} className="text-sm text-slate-600 hover:text-slate-900">
          Cancelar
        </button>
      )}
    </div>
  );
}

function AsignarDocente({
  planta,
  asignados,
  ocupado,
  onAsignar,
}: {
  planta: DocentePlanta[];
  asignados: Set<number>;
  ocupado: boolean;
  onAsignar: (d: DocentePlanta) => Promise<boolean>;
}) {
  const [texto, setTexto] = useState("");
  const [consulta, setConsulta] = useState<string | null>(null);

  // Candidatos: SOLO la planta proyectada activa (en_planta), sin los ya asignados.
  const candidatos = useMemo(() => {
    if (consulta === null) return [];
    const q = normalizar(consulta.trim());
    const digitos = q.replace(/\D/g, "");
    return planta
      .filter((d) => d.en_planta && !asignados.has(d.id))
      .filter(
        (d) =>
          !q || normalizar(d.nombre).includes(q) || (digitos !== "" && d.cuil_clave.includes(digitos))
      )
      .slice(0, 30);
  }, [planta, asignados, consulta]);

  return (
    <div className="mt-3 rounded-lg bg-slate-50 p-3">
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setConsulta(texto);
        }}
      >
        <label className="text-sm text-slate-700">
          <span className="mb-1 block font-medium">Asignar docente de la planta proyectada</span>
          <input
            value={texto}
            onChange={(e) => setTexto(e.target.value)}
            placeholder="Nombre o CUIL"
            className={`w-64 ${inputClass}`}
          />
        </label>
        <button
          type="submit"
          className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
        >
          Buscar
        </button>
      </form>
      {consulta !== null && (
        <ul className="mt-2 space-y-1 text-sm">
          {candidatos.length === 0 && <li className="text-slate-500">Sin docentes disponibles.</li>}
          {candidatos.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-2">
              <span className="text-slate-800">
                {d.nombre} · {d.cuil}
              </span>
              <Marca className="border-slate-200 bg-white text-slate-700">{tipoDocente(d)}</Marca>
              <span className="text-xs text-slate-500">{d.cargos.join(" / ") || "sin cargo local"}</span>
              <button
                type="button"
                disabled={ocupado}
                onClick={() => void onAsignar(d)}
                className="font-medium text-brand-700 hover:text-brand-900 disabled:opacity-50"
              >
                Asignar
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Tarjeta({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="text-xs uppercase tracking-wide text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold text-slate-900">{value}</div>
    </div>
  );
}

function Marca({ className, children }: { className: string; children: React.ReactNode }) {
  return (
    <span className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-medium ${className}`}>
      {children}
    </span>
  );
}
