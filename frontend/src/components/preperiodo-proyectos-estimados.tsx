"use client";

import { type FormEvent, useEffect, useState } from "react";
import { Spinner } from "@/components/brand";
import { ApiError } from "@/lib/auth";
import {
  type CandidatoProyecto,
  type DatosFormalizacion,
  type ParticipanteEstimado,
  type ProyectoOficialResumen,
  type ProyectoEstimado,
  type ProyectosEstimados,
  type TipoProyecto,
  preperiodoApi,
} from "@/lib/preperiodo";

// Proyectos ESTIMADOS del Preperíodo: hipótesis de planificación, separadas de
// los proyectos oficiales. Solo la acción explícita "Formalizar" crea un proyecto
// oficial (con el alta oficial certificada). La carga se deriva sola.

const TITULOS: Record<TipoProyecto, string> = {
  investigacion: "Proyectos estimados de Investigación",
  extension: "Proyectos estimados de Extensión",
};

const MOVIMIENTOS: Record<string, string> = {
  renovacion: "Renovación",
  alta: "Alta",
  baja: "Baja",
  alta_descartada: "Alta descartada",
};

const ESTADOS: Record<ParticipanteEstimado["estado"], { texto: string; clase: string }> = {
  activa: { texto: "Activa", clase: "text-emerald-800" },
  quitada: { texto: "Quitada manualmente", clase: "text-slate-500" },
  fuera_de_planta: { texto: "Inactiva: fuera de la planta proyectada", clase: "text-amber-800" },
};

const RESOLUCIONES: Record<ProyectoEstimado["resolucion"]["estado"], { texto: string; clase: string }> = {
  pendiente: { texto: "Resolución pendiente", clase: "border-slate-300 bg-white text-slate-700" },
  aprobado: { texto: "Aprobado", clase: "border-emerald-200 bg-emerald-50 text-emerald-800" },
  no_aprobado: { texto: "No aprobado", clase: "border-rose-200 bg-rose-50 text-rose-800" },
};

const BOTON =
  "rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50";
const BOTON_PRIMARIO =
  "rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50";
const INPUT =
  "rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-brand-500";

function horas(value: number) {
  return `${value.toLocaleString("es-AR", { maximumFractionDigits: 2 })} hs`;
}

function normalizar(value: string) {
  return value.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

function tipoDocente(c: { movimiento: string; tipo_alta: string | null; departamento_origen: string }) {
  if (c.tipo_alta === "nuevo") return "Preliminar";
  if (c.tipo_alta === "prestamo") return `Préstamo${c.departamento_origen ? ` · ${c.departamento_origen}` : ""}`;
  return MOVIMIENTOS[c.movimiento] ?? c.movimiento;
}

function numero(value: string): number | null {
  const n = Math.round(Number(value.trim().replace(",", ".")) * 100) / 100;
  return value.trim() !== "" && Number.isFinite(n) && n > 0 ? n : null;
}

type Accion = (fn: () => Promise<unknown>) => Promise<boolean>;

export function ProyectosEstimadosPanel({
  preperiodoId,
  tipo,
  onError,
}: {
  preperiodoId: number;
  tipo: TipoProyecto;
  onError: (err: unknown) => ApiError;
}) {
  const [estado, setEstado] = useState<{ data?: ProyectosEstimados; error?: string } | null>(null);
  const [version, setVersion] = useState(0);
  const [verDescartados, setVerDescartados] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ocupado, setOcupado] = useState(false);
  const [nombre, setNombre] = useState("");
  const [observaciones, setObservaciones] = useState("");
  const [creando, setCreando] = useState(false);

  useEffect(() => {
    let vigente = true;
    preperiodoApi.proyectosEstimados(preperiodoId, tipo).then(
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
  }, [preperiodoId, tipo, onError, version]);

  const accion: Accion = async (fn) => {
    setOcupado(true);
    setError(null);
    try {
      await fn();
      setVersion((v) => v + 1);
      return true;
    } catch (err) {
      setError(onError(err).message);
      // Una formalización puede quedar a medio camino (pasos oficiales con
      // COMMIT propio): se relee el estado real también ante un error.
      setVersion((v) => v + 1);
      return false;
    } finally {
      setOcupado(false);
    }
  };

  if (estado === null) {
    return (
      <div className="flex justify-center py-10">
        <Spinner />
      </div>
    );
  }
  if (estado.error || !estado.data) {
    return (
      <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
        {estado.error ?? "No se pudieron leer los proyectos estimados."}
      </div>
    );
  }

  const data = estado.data;
  const visibles = data.proyectos.filter((p) => verDescartados || !p.descartado);

  async function crear(e: FormEvent) {
    e.preventDefault();
    const ok = await accion(() => preperiodoApi.crearProyectoEstimado(preperiodoId, tipo, nombre, observaciones));
    if (ok) {
      setNombre("");
      setObservaciones("");
      setCreando(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold text-slate-900">{TITULOS[tipo]}</h2>
            <p className="mt-1 text-xs font-medium uppercase tracking-wide text-slate-400">
              Planificación del Preperíodo · no son proyectos oficiales
            </p>
            <p className="mt-1 text-sm text-slate-500">
              Proyectos nuevos que todavía no existen oficialmente. Sus participantes salen de la planta proyectada
              y sus horas estimadas computan en la carga del docente. Cada uno se resuelve explícitamente: no
              aprobado, vinculado a un proyecto oficial existente o formalizado como nuevo proyecto oficial.
            </p>
          </div>
          {data.editable && !creando && (
            <button type="button" className={BOTON_PRIMARIO} onClick={() => setCreando(true)}>
              Agregar proyecto estimado
            </button>
          )}
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-4 text-sm text-slate-700">
          <span>Proyectos: {data.resumen.proyectos}</span>
          <span>Participaciones activas: {data.resumen.participaciones_activas}</span>
          <span>Horas computables: {horas(data.resumen.horas_computables)}</span>
          <span>
            Pendientes {data.resumen.resoluciones.pendiente} · Aprobados {data.resumen.resoluciones.aprobado} · No
            aprobados {data.resumen.resoluciones.no_aprobado}
          </span>
          {data.resumen.vinculos_rotos > 0 && (
            <span className="text-rose-700">Vínculos rotos: {data.resumen.vinculos_rotos}</span>
          )}
          {data.resumen.descartados > 0 && (
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={verDescartados} onChange={(e) => setVerDescartados(e.target.checked)} />
              Ver descartados ({data.resumen.descartados})
            </label>
          )}
        </div>
        {!data.editable && (
          <p className="mt-2 text-xs font-medium text-slate-500">
            El Preperíodo no está en borrador: los proyectos estimados son de solo lectura.
          </p>
        )}
        {creando && (
          <form onSubmit={crear} className="mt-4 grid gap-2 sm:max-w-xl">
            <label className="text-sm text-slate-700">
              Nombre provisorio
              <input
                className={`${INPUT} mt-1 w-full`}
                value={nombre}
                maxLength={300}
                onChange={(e) => setNombre(e.target.value)}
                required
              />
            </label>
            <label className="text-sm text-slate-700">
              Observaciones (opcional)
              <textarea
                className={`${INPUT} mt-1 w-full`}
                value={observaciones}
                maxLength={2000}
                rows={2}
                onChange={(e) => setObservaciones(e.target.value)}
              />
            </label>
            <div className="flex gap-2">
              <button type="submit" className={BOTON_PRIMARIO} disabled={ocupado || !nombre.trim()}>
                Crear proyecto estimado
              </button>
              <button type="button" className={BOTON} onClick={() => setCreando(false)}>
                Cancelar
              </button>
            </div>
          </form>
        )}
        {error && (
          <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</div>
        )}
      </div>

      {visibles.map((p) => (
        <ProyectoCard
          key={p.id}
          proyecto={p}
          data={data}
          preperiodoId={preperiodoId}
          ocupado={ocupado}
          accion={accion}
        />
      ))}
      {visibles.length === 0 && (
        <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
          No hay proyectos estimados.
        </div>
      )}
    </div>
  );
}

function ProyectoCard({
  proyecto: p,
  data,
  preperiodoId,
  ocupado,
  accion,
}: {
  proyecto: ProyectoEstimado;
  data: ProyectosEstimados;
  preperiodoId: number;
  ocupado: boolean;
  accion: Accion;
}) {
  const editable = data.editable && !p.descartado;
  const [editando, setEditando] = useState(false);
  const [nombre, setNombre] = useState(p.nombre);
  const [observaciones, setObservaciones] = useState(p.observaciones);

  async function guardar(e: FormEvent) {
    e.preventDefault();
    if (await accion(() => preperiodoApi.actualizarProyectoEstimado(preperiodoId, p.id, nombre, observaciones))) {
      setEditando(false);
    }
  }

  return (
    <div
      className={`rounded-xl border bg-white p-5 shadow-sm ${p.descartado ? "border-slate-200 opacity-70" : "border-slate-200"}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        {editando ? (
          <form onSubmit={guardar} className="grid flex-1 gap-2 sm:max-w-xl">
            <input
              aria-label="Nombre provisorio"
              className={INPUT}
              value={nombre}
              maxLength={300}
              onChange={(e) => setNombre(e.target.value)}
              required
            />
            <textarea
              aria-label="Observaciones"
              className={INPUT}
              value={observaciones}
              maxLength={2000}
              rows={2}
              onChange={(e) => setObservaciones(e.target.value)}
            />
            <div className="flex gap-2">
              <button type="submit" className={BOTON_PRIMARIO} disabled={ocupado || !nombre.trim()}>
                Guardar
              </button>
              <button
                type="button"
                className={BOTON}
                onClick={() => {
                  setNombre(p.nombre);
                  setObservaciones(p.observaciones);
                  setEditando(false);
                }}
              >
                Cancelar
              </button>
            </div>
          </form>
        ) : (
          <div>
            <div className="flex items-center gap-2">
              <h3 className="font-medium text-slate-900">{p.nombre}</h3>
              <span className="rounded-full border border-violet-200 bg-violet-50 px-2 py-0.5 text-xs text-violet-800">
                Estimado
              </span>
              <span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs text-slate-600">
                {p.descartado ? "Descartado en la planificación" : "Activo en la planificación"}
              </span>
              <span className={`rounded-full border px-2 py-0.5 text-xs ${RESOLUCIONES[p.resolucion.estado].clase}`}>
                {RESOLUCIONES[p.resolucion.estado].texto}
                {p.resolucion.modo === "formalizado" ? " · formalizado" : ""}
                {p.resolucion.modo === "vinculado" ? " · vinculado" : ""}
              </span>
            </div>
            {p.observaciones && <p className="mt-1 text-sm text-slate-600">{p.observaciones}</p>}
            <p className="mt-1 text-sm text-slate-700">Horas computables: {horas(p.horas_computables)}</p>
          </div>
        )}
        {data.editable && !editando && (
          <div className="flex gap-2">
            {!p.descartado && (
              <button type="button" className={BOTON} disabled={ocupado} onClick={() => setEditando(true)}>
                Editar
              </button>
            )}
            {p.resolucion.estado === "aprobado" || p.resolucion.formalizacion_pendiente ? null : p.descartado ? (
              <button
                type="button"
                className={BOTON}
                disabled={ocupado}
                onClick={() => accion(() => preperiodoApi.restaurarProyectoEstimado(preperiodoId, p.id))}
              >
                Restaurar proyecto
              </button>
            ) : (
              <button
                type="button"
                className={BOTON}
                disabled={ocupado}
                onClick={() => accion(() => preperiodoApi.descartarProyectoEstimado(preperiodoId, p.id))}
              >
                Descartar
              </button>
            )}
          </div>
        )}
      </div>

      <Resolucion proyecto={p} data={data} preperiodoId={preperiodoId} ocupado={ocupado} accion={accion} />

      {p.advertencias.length > 0 && (
        <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-amber-900">
          {p.advertencias.map((a, i) => (
            <li key={i}>{a}</li>
          ))}
        </ul>
      )}

      <table className="mt-3 min-w-full text-sm">
        <thead className="text-xs uppercase tracking-wide text-slate-500">
          <tr>
            <th className="py-2 text-left">Docente</th>
            <th className="py-2 text-left">Tipo</th>
            <th className="py-2 text-right">Horas planificadas</th>
            <th className="py-2 text-left">Estado</th>
            <th className="py-2" />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {p.participantes.map((x) => (
            <ParticipanteFila
              key={x.participante_id}
              x={x}
              editable={editable}
              preperiodoId={preperiodoId}
              ocupado={ocupado}
              accion={accion}
            />
          ))}
          {p.participantes.length === 0 && (
            <tr>
              <td colSpan={5} className="py-3 text-slate-500">
                Sin docentes asignados.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      {editable && data.planta_generada && (
        <AgregarParticipante proyecto={p} data={data} preperiodoId={preperiodoId} ocupado={ocupado} accion={accion} />
      )}
      {editable && !data.planta_generada && (
        <p className="mt-3 text-xs text-amber-700">Generá la planta base para asignar docentes.</p>
      )}
    </div>
  );
}

function ParticipanteFila({
  x,
  editable,
  preperiodoId,
  ocupado,
  accion,
}: {
  x: ParticipanteEstimado;
  editable: boolean;
  preperiodoId: number;
  ocupado: boolean;
  accion: Accion;
}) {
  const [valor, setValor] = useState(String(x.horas_estimadas));
  const n = numero(valor);
  const cambio = n !== null && n !== x.horas_estimadas;
  return (
    <tr className={x.computa ? "" : "text-slate-500"}>
      <td className="py-2">
        <div className="font-medium">{x.nombre}</div>
        <div className="text-xs text-slate-500">{x.cuil}</div>
      </td>
      <td className="py-2">{tipoDocente(x)}</td>
      <td className="py-2 text-right">
        {editable && x.estado !== "quitada" ? (
          <span className="inline-flex items-center gap-2">
            <input
              aria-label={`Horas estimadas de ${x.nombre}`}
              className={`${INPUT} w-20 text-right`}
              inputMode="decimal"
              value={valor}
              onChange={(e) => setValor(e.target.value)}
            />
            {cambio && (
              <button
                type="button"
                className={BOTON}
                disabled={ocupado || n === null}
                onClick={() => accion(() => preperiodoApi.horasParticipanteEstimado(preperiodoId, x.participante_id, n))}
              >
                Guardar
              </button>
            )}
          </span>
        ) : (
          horas(x.horas_estimadas)
        )}
        {x.horas_oficiales !== null && (
          <div className="text-xs text-slate-500">Oficial: {horas(x.horas_oficiales)}</div>
        )}
      </td>
      <td className={`py-2 text-xs ${ESTADOS[x.estado].clase}`}>
        {ESTADOS[x.estado].texto}
        {x.estado === "activa" && !x.computa ? " (proyecto descartado o no aprobado: no computa)" : ""}
      </td>
      <td className="py-2 text-right">
        {editable && x.estado !== "quitada" && (
          <button
            type="button"
            className={BOTON}
            disabled={ocupado}
            onClick={() => accion(() => preperiodoApi.quitarParticipanteEstimado(preperiodoId, x.participante_id))}
          >
            Quitar
          </button>
        )}
        {editable && x.estado === "quitada" && (
          <button
            type="button"
            className={BOTON}
            disabled={ocupado}
            onClick={() => accion(() => preperiodoApi.restaurarParticipanteEstimado(preperiodoId, x.participante_id))}
          >
            Restaurar
          </button>
        )}
      </td>
    </tr>
  );
}

function AgregarParticipante({
  proyecto,
  data,
  preperiodoId,
  ocupado,
  accion,
}: {
  proyecto: ProyectoEstimado;
  data: ProyectosEstimados;
  preperiodoId: number;
  ocupado: boolean;
  accion: Accion;
}) {
  const [texto, setTexto] = useState("");
  const [resultados, setResultados] = useState<CandidatoProyecto[] | null>(null);
  const [elegido, setElegido] = useState<number | null>(null);
  const [valor, setValor] = useState("");

  const enProyecto = new Map(proyecto.participantes.map((x) => [x.planta_id, x]));

  function buscar(e: FormEvent) {
    e.preventDefault();
    const q = normalizar(texto.trim());
    setElegido(null);
    setResultados(data.candidatos.filter((c) => !q || normalizar(`${c.nombre} ${c.cuil}`).includes(q)));
  }

  const n = numero(valor);
  return (
    <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3">
      <form onSubmit={buscar} className="flex flex-wrap items-center gap-2">
        <input
          aria-label="Buscar docente de la planta proyectada"
          placeholder="Docente o CUIL de la planta proyectada…"
          className={`${INPUT} w-72`}
          value={texto}
          onChange={(e) => setTexto(e.target.value)}
        />
        <button type="submit" className={BOTON}>
          Buscar
        </button>
      </form>
      {resultados !== null && (
        <ul className="mt-2 max-h-56 space-y-1 overflow-y-auto text-sm">
          {resultados.map((c) => {
            const ya = enProyecto.get(c.planta_id);
            return (
              <li key={c.planta_id} className="flex items-center gap-2">
                <label className={`flex items-center gap-2 ${ya ? "text-slate-400" : ""}`}>
                  <input
                    type="radio"
                    name={`candidato-${proyecto.id}`}
                    disabled={Boolean(ya)}
                    checked={elegido === c.planta_id}
                    onChange={() => setElegido(c.planta_id)}
                  />
                  {c.nombre} <span className="text-xs text-slate-500">{c.cuil}</span>
                  <span className="text-xs text-slate-500">· {tipoDocente(c)}</span>
                </label>
                {ya && (
                  <span className="text-xs text-slate-500">
                    {ya.estado === "quitada" ? "Quitado: restauralo en la tabla" : "Ya participa"}
                  </span>
                )}
              </li>
            );
          })}
          {resultados.length === 0 && <li className="text-slate-500">Sin docentes de la planta activa que coincidan.</li>}
        </ul>
      )}
      {elegido !== null && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
          <label className="flex items-center gap-2">
            Horas estimadas semanales
            <input
              aria-label="Horas estimadas"
              className={`${INPUT} w-20 text-right`}
              inputMode="decimal"
              value={valor}
              onChange={(e) => setValor(e.target.value)}
            />
          </label>
          <button
            type="button"
            className={BOTON_PRIMARIO}
            disabled={ocupado || n === null}
            onClick={async () => {
              if (n === null) return;
              if (await accion(() => preperiodoApi.asignarParticipanteEstimado(preperiodoId, proyecto.id, elegido, n))) {
                setElegido(null);
                setValor("");
                setResultados(null);
                setTexto("");
              }
            }}
          >
            Agregar participante
          </button>
          {valor && n === null && (
            <span className="text-xs text-rose-700">Ingresá horas mayores a 0.</span>
          )}
        </div>
      )}
    </div>
  );
}

function Resolucion({
  proyecto: p,
  data,
  preperiodoId,
  ocupado,
  accion,
}: {
  proyecto: ProyectoEstimado;
  data: ProyectosEstimados;
  preperiodoId: number;
  ocupado: boolean;
  accion: Accion;
}) {
  const [modo, setModo] = useState<"vincular" | "formalizar" | null>(null);
  const r = p.resolucion;
  const f = data.formalizacion;

  return (
    <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
      <div className="font-medium text-slate-800">Resolución</div>
      {r.estado === "pendiente" && r.formalizacion_pendiente && (
        <FormalizacionEnCurso
          proyecto={p}
          editable={data.editable}
          preperiodoId={preperiodoId}
          ocupado={ocupado}
          accion={accion}
        />
      )}
      {r.estado === "pendiente" && !r.formalizacion_pendiente && (
        <>
          <p className="mt-1 text-slate-600">
            Pendiente: sigue siendo un proyecto estimado (no existe como proyecto oficial).
          </p>
          {data.editable && (
            <div className="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                className={BOTON}
                disabled={ocupado}
                onClick={() => accion(() => preperiodoApi.noAprobarProyectoEstimado(preperiodoId, p.id))}
              >
                Resolver como no aprobado
              </button>
              <button
                type="button"
                className={BOTON}
                disabled={ocupado || p.descartado || !f.puede_vincular}
                onClick={() => setModo(modo === "vincular" ? null : "vincular")}
              >
                Vincular con proyecto oficial
              </button>
              <button
                type="button"
                className={BOTON}
                disabled={ocupado || p.descartado || !f.puede_crear_oficial}
                onClick={() => setModo(modo === "formalizar" ? null : "formalizar")}
              >
                Formalizar como nuevo proyecto oficial
              </button>
            </div>
          )}
          {data.editable && p.descartado && (
            <p className="mt-2 text-xs text-slate-500">
              Está descartado en la planificación: restauralo para aprobarlo (puede resolverse como no aprobado).
            </p>
          )}
          {data.editable && !f.puede_crear_oficial && (
            <p className="mt-2 text-xs text-amber-800">
              Tu usuario no tiene permiso para crear proyectos oficiales: la formalización requiere intervención de
              quien tenga ese permiso.
            </p>
          )}
          {modo === "vincular" && !p.descartado && (
            <VincularOficial
              proyecto={p}
              preperiodoId={preperiodoId}
              ocupado={ocupado}
              accion={accion}
              onListo={() => setModo(null)}
            />
          )}
          {modo === "formalizar" && !p.descartado && (
            <FormalizarOficial
              proyecto={p}
              data={data}
              preperiodoId={preperiodoId}
              ocupado={ocupado}
              accion={accion}
              onListo={() => setModo(null)}
            />
          )}
        </>
      )}
      {r.estado === "no_aprobado" && (
        <>
          <p className="mt-1 text-rose-800">
            No aprobado{r.resuelto_en ? ` (${r.resuelto_en.slice(0, 10)})` : ""}: se conservan participantes y horas,
            pero no computan en la carga.
          </p>
          {data.editable && (
            <button
              type="button"
              className={`${BOTON} mt-2`}
              disabled={ocupado}
              onClick={() => accion(() => preperiodoApi.reabrirResolucionEstimado(preperiodoId, p.id))}
            >
              Reabrir resolución
            </button>
          )}
        </>
      )}
      {r.estado === "aprobado" && (
        <div className="mt-1 space-y-1 text-slate-700">
          <p>
            {r.modo === "formalizado" ? "Formalizado como nuevo proyecto oficial" : "Vinculado a un proyecto oficial"}
            {r.resuelto_en ? ` (${r.resuelto_en.slice(0, 10)})` : ""}. La planificación se conserva y sigue
            computando.
          </p>
          {r.proyecto_oficial ? (
            <div className="rounded-md border border-emerald-200 bg-white p-2">
              <div className="text-xs font-medium uppercase tracking-wide text-emerald-700">Proyecto oficial</div>
              <OficialResumen p={r.proyecto_oficial} />
              <div className="text-xs text-slate-600">
                Resolución / acto:{" "}
                {r.actos.length ? r.actos.map((a) => a.etiqueta).join(" · ") : "sin acto vinculado"}
              </div>
            </div>
          ) : (
            <p className="text-rose-800">
              Vínculo roto: el proyecto oficial #{r.vinculo_proyecto_id} ya no existe en el catálogo oficial.
            </p>
          )}
          {r.participantes_mensaje && <p className="text-xs text-slate-600">{r.participantes_mensaje}</p>}
        </div>
      )}
      {r.inconsistencias.length > 0 && (
        <ul className="mt-2 list-disc pl-5 text-xs text-rose-800">
          {r.inconsistencias.map((i, k) => (
            <li key={k}>{i}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function FormalizacionEnCurso({
  proyecto: p,
  editable,
  preperiodoId,
  ocupado,
  accion,
}: {
  proyecto: ProyectoEstimado;
  editable: boolean;
  preperiodoId: number;
  ocupado: boolean;
  accion: Accion;
}) {
  const f = p.resolucion.formalizacion_pendiente;
  if (!f) return null;
  const creado = f.estado === "pendiente_de_vinculacion";
  return (
    <div className="mt-1 space-y-2">
      <p className="text-amber-800">
        {creado ? "Formalización pendiente de vinculación" : "Formalización iniciada"}
        {f.iniciada_en ? ` (${f.iniciada_en.slice(0, 10)})` : ""}. {f.mensaje}
      </p>
      <div className="rounded-md border border-amber-200 bg-white p-2 text-xs text-slate-600">
        Datos confirmados: {f.datos.codigo ? `${f.datos.codigo} · ` : ""}
        {f.datos.nombre} · {f.datos.fecha_inicio} a {f.datos.fecha_fin} · {f.datos.estado}
        {f.datos.documento_id ? " · con acto administrativo" : ""}
      </div>
      {f.proyecto_oficial && (
        <div className="rounded-md border border-emerald-200 bg-white p-2">
          <div className="text-xs font-medium uppercase tracking-wide text-emerald-700">Proyecto oficial creado</div>
          <OficialResumen p={f.proyecto_oficial} />
        </div>
      )}
      {editable && (
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={BOTON}
            disabled={ocupado}
            onClick={() => accion(() => preperiodoApi.reintentarFormalizacion(preperiodoId, p.id))}
          >
            {creado ? "Reintentar vinculación" : "Reintentar formalización"}
          </button>
          {!creado && (
            <button
              type="button"
              className={BOTON}
              disabled={ocupado}
              onClick={() => accion(() => preperiodoApi.cancelarFormalizacion(preperiodoId, p.id))}
            >
              Cancelar intento
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function OficialResumen({ p }: { p: ProyectoOficialResumen }) {
  return (
    <div>
      <div className="font-medium text-slate-900">
        {p.codigo ? `${p.codigo} · ` : ""}
        {p.nombre}
      </div>
      <div className="text-xs text-slate-500">
        {p.fecha_inicio || "—"} a {p.fecha_fin || "—"} · {p.estado}
        {p.departamento_creador ? ` · ${p.departamento_creador}` : ""}
        {p.instituto ? ` · ${p.instituto}` : ""}
      </div>
    </div>
  );
}

function VincularOficial({
  proyecto,
  preperiodoId,
  ocupado,
  accion,
  onListo,
}: {
  proyecto: ProyectoEstimado;
  preperiodoId: number;
  ocupado: boolean;
  accion: Accion;
  onListo: () => void;
}) {
  const [texto, setTexto] = useState("");
  const [resultados, setResultados] = useState<
    (ProyectoOficialResumen & { vinculado_a_estimado: number | null })[] | null
  >(null);
  const [elegido, setElegido] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function buscar(e: FormEvent) {
    e.preventDefault();
    setElegido(null);
    setError(null);
    try {
      setResultados((await preperiodoApi.buscarProyectosOficiales(preperiodoId, proyecto.tipo, texto)).resultados);
    } catch (err) {
      setResultados(null);
      setError(err instanceof Error ? err.message : "No se pudo buscar.");
    }
  }

  return (
    <div className="mt-3 rounded-md border border-slate-200 bg-white p-3">
      <form onSubmit={buscar} className="flex flex-wrap items-center gap-2">
        <input
          aria-label="Buscar proyecto oficial por código o nombre"
          placeholder={`Código o nombre del proyecto oficial de ${
            proyecto.tipo === "investigacion" ? "Investigación" : "Extensión"
          }…`}
          className={`${INPUT} w-80`}
          value={texto}
          onChange={(e) => setTexto(e.target.value)}
        />
        <button type="submit" className={BOTON} disabled={texto.trim().length < 2}>
          Buscar
        </button>
      </form>
      {error && <p className="mt-2 text-xs text-rose-700">{error}</p>}
      {resultados !== null && (
        <ul className="mt-2 max-h-64 space-y-2 overflow-y-auto">
          {resultados.map((o) => {
            const ocupadoPorOtro = o.vinculado_a_estimado !== null && o.vinculado_a_estimado !== proyecto.id;
            return (
              <li key={o.id}>
                <label className={`flex items-start gap-2 ${ocupadoPorOtro ? "text-slate-400" : ""}`}>
                  <input
                    type="radio"
                    className="mt-1"
                    name={`oficial-${proyecto.id}`}
                    disabled={ocupadoPorOtro}
                    checked={elegido === o.id}
                    onChange={() => setElegido(o.id)}
                  />
                  <span>
                    <OficialResumen p={o} />
                    {ocupadoPorOtro && <span className="text-xs">Ya vinculado a otro estimado de este Preperíodo</span>}
                  </span>
                </label>
              </li>
            );
          })}
          {resultados.length === 0 && <li className="text-slate-500">Sin proyectos oficiales que coincidan.</li>}
        </ul>
      )}
      {elegido !== null && (
        <button
          type="button"
          className={`${BOTON_PRIMARIO} mt-2`}
          disabled={ocupado}
          onClick={async () => {
            if (await accion(() => preperiodoApi.vincularProyectoOficial(preperiodoId, proyecto.id, elegido))) onListo();
          }}
        >
          Aprobar vinculando con este proyecto oficial
        </button>
      )}
    </div>
  );
}

function FormalizarOficial({
  proyecto,
  data,
  preperiodoId,
  ocupado,
  accion,
  onListo,
}: {
  proyecto: ProyectoEstimado;
  data: ProyectosEstimados;
  preperiodoId: number;
  ocupado: boolean;
  accion: Accion;
  onListo: () => void;
}) {
  const f = data.formalizacion;
  const [d, setD] = useState<DatosFormalizacion>({
    nombre: proyecto.nombre,
    codigo: "",
    instituto: "",
    anio_llamado: null,
    fecha_inicio: "",
    fecha_fin: "",
    estado: f.estados_alta[0] ?? "Activo",
    observaciones: "",
    documento_id: null,
  });
  const set = (k: keyof DatosFormalizacion, v: string | number | null) => setD((x) => ({ ...x, [k]: v }));
  const completo =
    d.nombre.trim() !== "" && d.anio_llamado !== null && d.fecha_inicio !== "" && d.fecha_fin !== "" &&
    d.fecha_fin >= d.fecha_inicio;

  async function enviar(e: FormEvent) {
    e.preventDefault();
    if (await accion(() => preperiodoApi.formalizarProyectoEstimado(preperiodoId, proyecto.id, proyecto.tipo, d))) {
      onListo();
    }
  }

  return (
    <form onSubmit={enviar} className="mt-3 grid gap-2 rounded-md border border-slate-200 bg-white p-3 sm:grid-cols-2">
      <p className="text-xs text-slate-600 sm:col-span-2">
        Se crea el proyecto oficial con el alta oficial de{" "}
        {proyecto.tipo === "investigacion" ? "Investigación" : "Extensión"} (mismas validaciones). No crea el período
        real ni participaciones oficiales: los participantes quedan planificados.
      </p>
      <label className="sm:col-span-2">
        Nombre definitivo
        <input className={`${INPUT} mt-1 w-full`} value={d.nombre} required onChange={(e) => set("nombre", e.target.value)} />
      </label>
      <label>
        Código oficial (si tiene)
        <input className={`${INPUT} mt-1 w-full`} value={d.codigo} onChange={(e) => set("codigo", e.target.value)} />
      </label>
      <label>
        Radicación externa (vacío si radica en este departamento)
        <input className={`${INPUT} mt-1 w-full`} value={d.instituto} onChange={(e) => set("instituto", e.target.value)} />
      </label>
      <label>
        Año del llamado
        <input
          className={`${INPUT} mt-1 w-full`}
          inputMode="numeric"
          required
          value={d.anio_llamado ?? ""}
          onChange={(e) => {
            const n = Number(e.target.value);
            set("anio_llamado", e.target.value.trim() && Number.isInteger(n) ? n : null);
          }}
        />
      </label>
      <label>
        Estado
        <select className={`${INPUT} mt-1 w-full`} value={d.estado} onChange={(e) => set("estado", e.target.value)}>
          {f.estados_alta.map((x) => (
            <option key={x} value={x}>
              {x}
            </option>
          ))}
        </select>
      </label>
      <label>
        Fecha de inicio
        <input type="date" className={`${INPUT} mt-1 w-full`} required value={d.fecha_inicio}
          onChange={(e) => set("fecha_inicio", e.target.value)} />
      </label>
      <label>
        Fecha de finalización
        <input type="date" className={`${INPUT} mt-1 w-full`} required value={d.fecha_fin}
          onChange={(e) => set("fecha_fin", e.target.value)} />
      </label>
      <label className="sm:col-span-2">
        Resolución / acto administrativo (repositorio de Resoluciones y respaldos)
        <select
          className={`${INPUT} mt-1 w-full`}
          value={d.documento_id ?? ""}
          disabled={!f.puede_vincular_acto}
          onChange={(e) => set("documento_id", e.target.value ? Number(e.target.value) : null)}
        >
          <option value="">Sin acto por ahora</option>
          {f.actos.map((a) => (
            <option key={a.id} value={a.id}>
              {a.etiqueta}
              {a.titulo ? ` · ${a.titulo}` : ""}
            </option>
          ))}
        </select>
      </label>
      <label className="sm:col-span-2">
        Observaciones
        <textarea className={`${INPUT} mt-1 w-full`} rows={2} value={d.observaciones}
          onChange={(e) => set("observaciones", e.target.value)} />
      </label>
      {d.fecha_inicio && d.fecha_fin && d.fecha_fin < d.fecha_inicio && (
        <p className="text-xs text-rose-700 sm:col-span-2">
          La fecha de finalización no puede ser anterior a la fecha de inicio.
        </p>
      )}
      <div className="sm:col-span-2">
        <button type="submit" className={BOTON_PRIMARIO} disabled={ocupado || !completo}>
          Formalizar y aprobar
        </button>
      </div>
    </form>
  );
}
