"use client";

import { Fragment, useEffect, useMemo, useState } from "react";
import { Spinner } from "@/components/brand";
import { ApiError } from "@/lib/auth";
import {
  type AporteDepartamento,
  type CargaDocente,
  type CargaInstitucional,
  type CargaPreperiodo,
  type ComponenteProyectos,
  type DesignacionCapacidad,
  type EstadoCarga,
  preperiodoApi,
} from "@/lib/preperiodo";

// Carga docente proyectada y capacidad. Todo es DERIVADO en cada lectura:
// no hay totales guardados ni botón de recálculo.

const ESTADOS: Record<EstadoCarga, string> = {
  sin_carga: "border-slate-200 bg-slate-50 text-slate-600",
  con_disponibilidad: "border-emerald-200 bg-emerald-50 text-emerald-800",
  capacidad_completa: "border-sky-200 bg-sky-50 text-sky-800",
  sobrecarga: "border-amber-300 bg-amber-50 text-amber-900",
};

const MOVIMIENTOS: Record<string, string> = {
  renovacion: "Renovación",
  alta: "Alta",
  baja: "Baja",
  alta_descartada: "Alta descartada",
};

const FUENTES_HORAS: Record<string, string> = {
  horario_personalizado: "horario personalizado",
  horario_comision: "horario de la comisión",
  carga_semanal: "carga semanal académica (sin horario)",
  sin_dato: "sin horario ni carga semanal",
};

const FUENTES_DESIGNACION: Record<DesignacionCapacidad["fuente"], string> = {
  foto: "Foto de planta",
  proyectada: "Foto con cambio proyectado",
  estimada: "Designación estimada",
  departamento_origen: "Departamento de origen (préstamo)",
  referencia_oficial: "Designación oficial vigente (referencia)",
};

const INDICADORES: Record<string, { texto: string; clase: string }> = {
  SIN_OTROS_DEPARTAMENTOS: { texto: "Sin otros departamentos", clase: "border-slate-200 bg-slate-50 text-slate-600" },
  CARGA_EN_OTROS_DEPARTAMENTOS: {
    texto: "Carga en otros departamentos",
    clase: "border-indigo-200 bg-indigo-50 text-indigo-800",
  },
  CAPACIDAD_INSTITUCIONAL_DISPONIBLE: {
    texto: "Capacidad institucional disponible",
    clase: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  CAPACIDAD_INSTITUCIONAL_COMPLETA: {
    texto: "Capacidad institucional completa",
    clase: "border-sky-200 bg-sky-50 text-sky-800",
  },
  SOBRECARGA_INSTITUCIONAL: { texto: "Sobrecarga institucional", clase: "border-amber-300 bg-amber-50 text-amber-900" },
  SIN_CARGA_INSTITUCIONAL: { texto: "Sin carga institucional", clase: "border-slate-200 bg-slate-50 text-slate-600" },
  CONFLICTO_HORARIO_INTERDEPARTAMENTAL: {
    texto: "Conflicto horario interdepartamental",
    clase: "border-rose-200 bg-rose-50 text-rose-800",
  },
  PROYECCION_INSTITUCIONAL_INCOMPLETA: {
    texto: "Proyección institucional incompleta",
    clase: "border-slate-300 bg-white text-slate-600",
  },
  FUENTE_AMBIGUA: { texto: "Fuente ambigua", clase: "border-amber-300 bg-white text-amber-900" },
  REFERENCIA_OFICIAL_NO_INCLUIDA: {
    texto: "Referencia oficial no incluida",
    clase: "border-slate-300 bg-white text-slate-700",
  },
  CAPACIDAD_CON_REFERENCIA_OFICIAL: {
    texto: "Capacidad con referencia oficial",
    clase: "border-slate-300 bg-white text-slate-700",
  },
};

const FUENTES_INSTITUCIONALES: Record<AporteDepartamento["fuente"], string> = {
  preperiodo: "Proyección",
  referencia_oficial: "Referencia oficial",
  ambigua: "Referencia oficial (fuente ambigua)",
};

const MOTIVOS: Record<DesignacionCapacidad["motivo"], string> = {
  docente: "Aporta capacidad",
  funcion_no_docente: "Función no docente: no aporta",
  duplicada: "Duplicada: no se cuenta dos veces",
  cargo_no_valido: "Cargo fuera del catálogo: no derivable",
  sin_horas: "Sin horas derivables",
};

function horas(value: number) {
  return `${value.toLocaleString("es-AR", { maximumFractionDigits: 2 })} hs`;
}

function tipoDocente(d: CargaDocente) {
  if (d.identidad === "preliminar") return "Preliminar";
  if (d.tipo_alta === "prestamo")
    return `Préstamo${d.departamento_origen ? ` · ${d.departamento_origen}` : ""}`;
  return MOVIMIENTOS[d.movimiento] ?? d.movimiento;
}

function proyectos(c: ComponenteProyectos) {
  return horas(c.horas);
}

function normalizar(value: string) {
  return value.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

export function CargaPanel({
  preperiodoId,
  onError,
}: {
  preperiodoId: number;
  onError: (err: unknown) => ApiError;
}) {
  const [estado, setEstado] = useState<{ data?: CargaPreperiodo; error?: string } | null>(null);
  const [filtro, setFiltro] = useState("");
  const [soloAvisos, setSoloAvisos] = useState(false);
  const [abierto, setAbierto] = useState<number | null>(null);

  useEffect(() => {
    let vigente = true;
    preperiodoApi.carga(preperiodoId).then(
      (data) => {
        if (vigente) setEstado({ data });
      },
      (err) => {
        if (vigente) setEstado({ error: onError(err).message });
      }
    );
    return () => {
      vigente = false;
    };
  }, [preperiodoId, onError]);

  const data = estado?.data;
  const visibles = useMemo(() => {
    if (!data) return [];
    const q = normalizar(filtro.trim());
    return data.docentes.filter(
      (d) =>
        (!soloAvisos || d.advertencias.length > 0) &&
        (!q || normalizar(`${d.nombre} ${d.cuil}`).includes(q))
    );
  }, [data, filtro, soloAvisos]);

  if (estado === null) {
    return (
      <div className="flex justify-center py-10">
        <Spinner />
      </div>
    );
  }
  if (estado.error || !data) {
    return (
      <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
        {estado.error ?? "No se pudo leer la carga docente."}
      </div>
    );
  }

  const r = data.resumen;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Dato label="Docentes en planta" value={String(r.docentes)} />
        <Dato label="Capacidad proyectada" value={horas(r.capacidad)} />
        <Dato
          label="Docencia (frente + no lectivas)"
          value={horas(r.frente_comision + r.no_lectivas)}
          detalle={`No lectivas: ${r.porcentaje_no_lectivas.toLocaleString("es-AR")} % del departamento`}
        />
        <Dato
          label="Carga computable"
          value={horas(r.carga_computable)}
          detalle={`Investigación ${horas(r.investigacion)} · Extensión ${horas(r.extension)}`}
        />
        <Dato
          label="Sobrecarga proyectada"
          value={String(r.estados.sobrecarga)}
          detalle={r.exceso > 0 ? `Exceso total: ${horas(r.exceso)}` : undefined}
        />
      </div>

      {r.institucional && (
        <p className="text-sm text-slate-700">
          Mirada institucional: {r.institucional.con_otros_departamentos} docente(s) con presencia en otros
          departamentos · {r.institucional.sobrecarga} con sobrecarga institucional · {r.institucional.conflictos} con
          conflicto horario interdepartamental · {r.institucional.incompletas} con proyección incompleta.
        </p>
      )}

      <p className="text-xs text-slate-500">
        Carga computable = Docencia + Investigación + Extensión (cada una, parte vigente + parte estimada). Frente a comisión cuenta las
        horas únicas entre las comisiones del docente (una superposición no se cuenta dos veces) más las horas
        sin horario tomadas de la carga semanal. Investigación y Extensión suman la parte vigente (proyectos
        oficiales vigentes en el período objetivo
        {data.periodo_origen_proyectos ? `, participaciones de ${data.periodo_origen_proyectos.nombre}` : ""}) y la
        parte estimada (proyectos estimados del Preperíodo, sin horas no lectivas). Las actividades especiales no
        consumen dedicación ni integran el total. La sobrecarga y la falta de carga son advertencias: no bloquean.
      </p>

      <div className="flex flex-wrap items-center gap-3">
        <input
          aria-label="Buscar docente"
          placeholder="Buscar docente o CUIL…"
          value={filtro}
          onChange={(e) => setFiltro(e.target.value)}
          className="w-64 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-brand-500"
        />
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" checked={soloAvisos} onChange={(e) => setSoloAvisos(e.target.checked)} />
          Solo con advertencias ({r.con_advertencias})
        </label>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
        <table className="min-w-full text-sm">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-4 py-3 text-left">Docente</th>
              <th className="px-4 py-3 text-left">Movimiento</th>
              <th className="px-4 py-3 text-right">Capacidad</th>
              <th className="px-4 py-3 text-right">Frente a comisión</th>
              <th className="px-4 py-3 text-right">No lectivas</th>
              <th className="px-4 py-3 text-right">Investigación</th>
              <th className="px-4 py-3 text-right">Extensión</th>
              <th className="px-4 py-3 text-right">Total computable</th>
              <th className="px-4 py-3 text-right">Disponible / Exceso</th>
              <th className="px-4 py-3 text-left">Estado</th>
              <th className="px-4 py-3 text-left">Institucional</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {visibles.map((d) => (
              <Fragment key={d.planta_id}>
                <tr
                  className="cursor-pointer hover:bg-slate-50"
                  onClick={() => setAbierto(abierto === d.planta_id ? null : d.planta_id)}
                  aria-expanded={abierto === d.planta_id}
                >
                  <td className="px-4 py-3">
                    <div className="font-medium text-slate-900">{d.nombre}</div>
                    <div className="text-xs text-slate-500">{d.cuil}</div>
                  </td>
                  <td className="px-4 py-3 text-slate-700">{tipoDocente(d)}</td>
                  <td className="px-4 py-3 text-right">{horas(d.capacidad.horas)}</td>
                  <td className="px-4 py-3 text-right">{horas(d.docencia.frente_comision)}</td>
                  <td className="px-4 py-3 text-right">{horas(d.docencia.no_lectivas)}</td>
                  <td className="px-4 py-3 text-right">{proyectos(d.investigacion)}</td>
                  <td className="px-4 py-3 text-right">{proyectos(d.extension)}</td>
                  <td className="px-4 py-3 text-right font-medium">{horas(d.carga_computable)}</td>
                  <td className="px-4 py-3 text-right">
                    {d.exceso > 0 ? (
                      <span className="text-amber-800">Exceso {horas(d.exceso)}</span>
                    ) : (
                      <span className="text-slate-700">{horas(d.disponible)}</span>
                    )}
                    <div className="text-xs text-slate-500">
                      {d.utilizacion === null ? "Sin capacidad" : `${d.utilizacion.toLocaleString("es-AR")} %`}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <span className={`rounded-full border px-2 py-0.5 text-xs ${ESTADOS[d.estado]}`}>
                      {d.estado_etiqueta}
                    </span>
                    {d.advertencias.length > 0 && (
                      <div className="mt-1 text-xs text-amber-800">{d.advertencias.length} advertencia(s)</div>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    {d.institucional && <ResumenInstitucional i={d.institucional} />}
                  </td>
                </tr>
                {abierto === d.planta_id && (
                  <tr>
                    <td colSpan={11} className="bg-slate-50 px-4 py-4">
                      <Detalle d={d} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
            {visibles.length === 0 && (
              <tr>
                <td colSpan={11} className="px-4 py-6 text-center text-slate-500">
                  No hay docentes para mostrar.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Detalle({ d }: { d: CargaDocente }) {
  return (
    <div className="space-y-6">
      <div>
        <h3 className="mb-2 text-sm font-semibold text-slate-800">Este departamento</h3>
        <DetalleLocal d={d} />
      </div>
      {d.institucional && <DetalleInstitucional i={d.institucional} />}
    </div>
  );
}

function ResumenInstitucional({ i }: { i: CargaInstitucional }) {
  return (
    <div className="min-w-48 space-y-1 text-xs">
      <div>
        <span className="font-medium text-slate-900">{horas(i.carga)}</span>
        <span className="text-slate-500"> de {horas(i.capacidad.horas)}</span>
      </div>
      <div>
        {i.exceso > 0 ? (
          <span className="text-amber-800">Exceso {horas(i.exceso)}</span>
        ) : (
          <span className="text-slate-600">Disponible {horas(i.disponible)}</span>
        )}
      </div>
      <div className="flex flex-wrap gap-1">
        {i.indicadores
          .filter((x) => x !== "CAPACIDAD_INSTITUCIONAL_DISPONIBLE" && x !== "SIN_OTROS_DEPARTAMENTOS")
          .map((x) => (
            <span key={x} className={`rounded-full border px-2 py-0.5 ${INDICADORES[x]?.clase ?? ""}`}>
              {INDICADORES[x]?.texto ?? x}
            </span>
          ))}
      </div>
    </div>
  );
}

function DetalleInstitucional({ i }: { i: CargaInstitucional }) {
  return (
    <div className="space-y-4 border-t border-slate-200 pt-4">
      <h3 className="text-sm font-semibold text-slate-800">Mirada institucional</h3>
      <div className="flex flex-wrap gap-1 text-xs">
        {i.indicadores.map((x) => (
          <span key={x} className={`rounded-full border px-2 py-0.5 ${INDICADORES[x]?.clase ?? ""}`}>
            {INDICADORES[x]?.texto ?? x}
          </span>
        ))}
      </div>
      <p className="text-sm text-slate-700">
        Carga de este Preperíodo {horas(i.carga_local)} + otros Preperíodos {horas(i.carga_otros_proyectada)} ={" "}
        <span className="font-medium">carga institucional proyectada {horas(i.carga_proyectada)}</span> sobre
        capacidad institucional {horas(i.capacidad.horas)}
        {i.capacidad_plenamente_proyectada ? "" : " (incluye designaciones oficiales como referencia)"}:{" "}
        {i.exceso > 0 ? `exceso ${horas(i.exceso)}` : `saldo ${horas(i.saldo)}`}
        {i.utilizacion !== null ? ` (${i.utilizacion.toLocaleString("es-AR")} %)` : ""}.
      </p>
      {i.referencia_oficial.horas > 0 && (
        <p className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700">
          Referencia oficial: {horas(i.referencia_oficial.horas)} (Investigación{" "}
          {horas(i.referencia_oficial.investigacion)}, Extensión {horas(i.referencia_oficial.extension)}) de{" "}
          {i.referencia_oficial.departamentos.join(", ")} — no incluida en la carga institucional proyectada
          (departamento sin Preperíodo: no hay docencia futura proyectada).
        </p>
      )}
      <p className="text-xs text-slate-500">
        Frente a comisión institucional {horas(i.docencia.frente_comision)} en horas únicas entre departamentos
        {i.docencia.horas_superpuestas > 0
          ? ` (la suma por departamento es ${horas(i.docencia.suma_por_departamento)}: ${horas(i.docencia.horas_superpuestas)} superpuestas no se cuentan dos veces)`
          : ""}
        {i.docencia.horas_sin_horario > 0 ? `, incluye ${horas(i.docencia.horas_sin_horario)} sin horario` : ""} ·
        no lectivas {horas(i.docencia.no_lectivas)} · Investigación {horas(i.investigacion.horas)} (vigente{" "}
        {horas(i.investigacion.vigente)}, estimada {horas(i.investigacion.estimada)}) · Extensión{" "}
        {horas(i.extension.horas)} (vigente {horas(i.extension.vigente)}, estimada {horas(i.extension.estimada)}).
      </p>

      <section>
        <h4 className="text-xs font-semibold uppercase text-slate-500">Otros departamentos</h4>
        {i.otros_departamentos.length === 0 && (
          <p className="mt-1 text-sm text-slate-500">Sin presencia en otros departamentos.</p>
        )}
        <div className="mt-2 grid gap-3 lg:grid-cols-2">
          {i.otros_departamentos.map((a) => (
            <div key={a.departamento_id} className="rounded-lg border border-slate-200 bg-white p-3 text-sm">
              <div className="font-medium text-slate-900">{a.departamento}</div>
              <div className="text-xs text-slate-500">
                {FUENTES_INSTITUCIONALES[a.fuente]}
                {a.preperiodo
                  ? ` · Preperíodo #${a.preperiodo.id} (${a.preperiodo.anio}-${a.preperiodo.semestre}, ${a.preperiodo.estado})`
                  : ""}
                {a.incompleta ? " · incompleta" : ""}
              </div>
              <div className="mt-1">
                Docencia:{" "}
                {a.docencia
                  ? `${horas(a.docencia.total)} (frente ${horas(a.docencia.frente_comision)} + no lectivas ${horas(a.docencia.no_lectivas)})`
                  : "Sin proyección disponible para este departamento"}
              </div>
              <div>
                Investigación: {a.investigacion ? horas(a.investigacion.horas ?? sumaComp(a.investigacion)) : "—"} ·
                Extensión: {a.extension ? horas(a.extension.horas ?? sumaComp(a.extension)) : "—"}
              </div>
              <div className="font-medium">
                {a.incluido_en_proyectada
                  ? `Total proyectado: ${horas(a.total)}`
                  : `Referencia oficial: ${horas(a.total)} — no incluida en la carga institucional proyectada`}
              </div>
              {a.docencia && a.docencia.comisiones.length > 0 && (
                <ul className="mt-1 text-xs text-slate-600">
                  {a.docencia.comisiones.map((c, j) => (
                    <li key={j}>
                      {c.materias || "—"} · Comisión {c.comision}: {horas(c.horas)}
                    </li>
                  ))}
                </ul>
              )}
              {a.motivos.length > 0 && (
                <ul className="mt-1 list-disc pl-4 text-xs text-slate-500">
                  {a.motivos.map((m, j) => (
                    <li key={j}>{m}</li>
                  ))}
                </ul>
              )}
            </div>
          ))}
        </div>
      </section>

      <section>
        <h4 className="text-xs font-semibold uppercase text-slate-500">Capacidad institucional</h4>
        <ul className="mt-2 space-y-1 text-sm">
          {i.capacidad.designaciones.map((x, j) => (
            <li key={`${x.departamento}-${x.id}-${j}`} className={x.aporta ? "text-slate-800" : "text-slate-500"}>
              {x.departamento || "—"} · {x.cargo || "Sin cargo"} · {x.dedicacion || "—"} · {horas(x.horas)}
              <span className="ml-2 text-xs">
                ({FUENTES_DESIGNACION[x.fuente] ?? x.fuente}; {MOTIVOS[x.motivo]})
              </span>
            </li>
          ))}
          {i.capacidad.designaciones.length === 0 && <li className="text-slate-500">Sin designaciones.</li>}
        </ul>
        <div className="mt-1 text-sm font-medium">Capacidad institucional: {horas(i.capacidad.horas)}</div>
      </section>

      <section>
        <h4 className="text-xs font-semibold uppercase text-slate-500">Conflictos</h4>
        {i.conflictos.length === 0 && i.advertencias.length === 0 && (
          <p className="mt-1 text-sm text-slate-500">Sin conflictos institucionales.</p>
        )}
        <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-rose-900">
          {i.conflictos.map((c, j) => (
            <li key={j}>
              {c.dia}: {c.a.departamento} · Comisión {c.a.comision} ({c.a.hora_inicio}–{c.a.hora_fin}) se superpone con{" "}
              {c.b.departamento} · Comisión {c.b.comision} ({c.b.hora_inicio}–{c.b.hora_fin})
              {c.b.preperiodo_id ? ` · Preperíodo #${c.b.preperiodo_id}` : ""}
            </li>
          ))}
        </ul>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-amber-900">
          {i.advertencias.map((a, j) => (
            <li key={j}>{a}</li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function sumaComp(c: ComponenteProyectos) {
  return (
    c.vigente.detalle.reduce((s, p) => s + p.horas, 0) + c.estimada.detalle.reduce((s, p) => s + p.horas, 0)
  );
}

function DetalleLocal({ d }: { d: CargaDocente }) {
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <section>
        <h4 className="text-xs font-semibold uppercase text-slate-500">Designaciones que forman la capacidad</h4>
        <ul className="mt-2 space-y-1 text-sm">
          {d.capacidad.designaciones.map((x) => (
            <li key={`${x.origen}-${x.id}`} className={x.aporta ? "text-slate-800" : "text-slate-500"}>
              {x.cargo || "Sin cargo"} · {x.dedicacion || "—"} · {x.tipo_designacion || "—"} · {horas(x.horas)}
              {x.departamento ? ` · ${x.departamento}` : ""}
              <span className="ml-2 text-xs">
                ({FUENTES_DESIGNACION[x.fuente]}; {MOTIVOS[x.motivo]})
              </span>
            </li>
          ))}
          {d.capacidad.designaciones.length === 0 && (
            <li className="text-slate-500">Sin designaciones proyectadas.</li>
          )}
        </ul>
        <div className="mt-1 text-sm font-medium">Capacidad proyectada: {horas(d.capacidad.horas)}</div>
      </section>

      <section>
        <h4 className="text-xs font-semibold uppercase text-slate-500">Comisiones asignadas (activas)</h4>
        <ul className="mt-2 space-y-1 text-sm">
          {d.docencia.comisiones.map((c) => (
            <li key={c.asignacion_id}>
              {c.materias || "—"} · Comisión {c.comision}
              {c.rol ? ` · ${c.rol}` : ""}: {horas(c.horas)}
              <span className="ml-1 text-xs text-slate-500">({FUENTES_HORAS[c.fuente] ?? c.fuente})</span>
              <div className="text-xs text-slate-500">
                No lectivas: {horas(c.no_lectivas)} ({c.porcentaje_aplicado.toLocaleString("es-AR")} %
                {c.docentes_activos >= 2 ? `, mitad del porcentaje por ${c.docentes_activos} docentes activos` : ""})
              </div>
            </li>
          ))}
          {d.docencia.comisiones.length === 0 && <li className="text-slate-500">Sin comisiones activas.</li>}
        </ul>
        {d.docencia.horas_superpuestas > 0 && (
          <div className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            La suma de las comisiones es {horas(d.docencia.suma_por_comision)}, pero el total usa horas únicas:
            hay {horas(d.docencia.horas_superpuestas)} superpuestas que no se cuentan dos veces.
          </div>
        )}
        <div className="mt-1 text-sm">
          Frente a comisión {horas(d.docencia.frente_comision)}
          {d.docencia.horas_sin_horario > 0 && (
            <span className="text-xs text-slate-500">
              {" "}
              (horas únicas con horario {horas(d.docencia.horas_con_horario_unicas)} + sin horario{" "}
              {horas(d.docencia.horas_sin_horario)})
            </span>
          )}{" "}
          + no lectivas {horas(d.docencia.no_lectivas)} ={" "}
          <span className="font-medium">Docencia {horas(d.docencia.total)}</span>
        </div>
      </section>

      <ProyectosDocente titulo="Investigación" c={d.investigacion} />
      <ProyectosDocente titulo="Extensión" c={d.extension} />

      <section className="lg:col-span-2 text-sm">
        Docencia {horas(d.docencia.total)} + Investigación vigente {horas(d.investigacion.vigente.horas)} +
        Investigación estimada {horas(d.investigacion.estimada.horas)} + Extensión vigente{" "}
        {horas(d.extension.vigente.horas)} + Extensión estimada {horas(d.extension.estimada.horas)} ={" "}
        <span className="font-medium">Carga computable {horas(d.carga_computable)}</span>
      </section>

      {d.advertencias.length > 0 && (
        <section className="lg:col-span-2">
          <h4 className="text-xs font-semibold uppercase text-slate-500">Advertencias</h4>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-amber-900">
            {d.advertencias.map((a, i) => (
              <li key={`${a.codigo}-${i}`}>{a.mensaje}</li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function ProyectosDocente({ titulo, c }: { titulo: string; c: ComponenteProyectos }) {
  return (
    <section>
      <h4 className="text-xs font-semibold uppercase text-slate-500">{titulo}</h4>
      <div className="mt-2 text-xs font-medium text-slate-600">Vigente (proyectos oficiales)</div>
      <ul className="mt-1 space-y-1 text-sm">
        {c.vigente.detalle.map((p) => (
          <li key={p.participacion_id}>
            {p.codigo ? `${p.codigo} · ` : ""}
            {p.nombre || "Proyecto sin nombre"}
            {p.rol ? ` · ${p.rol}` : ""}: {horas(p.horas)}
          </li>
        ))}
        {c.vigente.detalle.length === 0 && <li className="text-slate-500">Sin participaciones vigentes.</li>}
      </ul>
      <div className="mt-2 text-xs font-medium text-slate-600">Estimada (proyectos estimados del Preperíodo)</div>
      <ul className="mt-1 space-y-1 text-sm">
        {c.estimada.detalle.map((p) => (
          <li key={p.participante_id}>
            {p.nombre || "Proyecto estimado"}
            {p.resolucion === "aprobado" ? " (aprobado)" : ""}: Planificado {horas(p.horas)}
            {p.horas_oficiales !== null && p.horas_oficiales !== undefined
              ? ` · Oficial ${horas(p.horas_oficiales)}`
              : ""}
          </li>
        ))}
        {c.estimada.detalle.length === 0 && <li className="text-slate-500">Sin participaciones estimadas.</li>}
      </ul>
      <div className="mt-1 text-sm font-medium">
        Total: {horas(c.vigente.horas)} + {horas(c.estimada.horas)} = {horas(c.horas)}
      </div>
    </section>
  );
}

function Dato({ label, value, detalle }: { label: string; value: string; detalle?: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-lg font-semibold text-slate-900">{value}</div>
      {detalle && <div className="mt-1 text-xs text-slate-500">{detalle}</div>}
    </div>
  );
}
