"use client";

import { Fragment, useEffect, useState } from "react";
import { Spinner } from "@/components/brand";
import { ApiError } from "@/lib/auth";
import {
  type ParticipanteProyecto,
  type ProyectosVigentes,
  type TipoProyecto,
  preperiodoApi,
} from "@/lib/preperiodo";

// Investigación / Extensión vigentes en el período objetivo: CONSULTA de los
// proyectos oficiales. No se copian proyectos ni se editan desde acá, y no hay
// botones de sincronización: todo se deriva en cada lectura.

const TITULOS: Record<TipoProyecto, string> = {
  investigacion: "Proyectos oficiales vigentes de Investigación",
  extension: "Proyectos oficiales vigentes de Extensión",
};

const SITUACIONES: Record<ParticipanteProyecto["situacion"], { texto: string; clase: string }> = {
  en_planta: { texto: "En la planta proyectada", clase: "text-emerald-800" },
  fuera_de_planta: { texto: "No disponible en la planta proyectada", clase: "text-amber-800" },
  no_en_planta: { texto: "No disponible en la planta proyectada", clase: "text-amber-800" },
};

const MOVIMIENTOS: Record<string, string> = {
  renovacion: "Renovación",
  alta: "Alta",
  baja: "Baja",
  alta_descartada: "Alta descartada",
};

function horas(value: number) {
  return `${value.toLocaleString("es-AR", { maximumFractionDigits: 2 })} hs`;
}

function fecha(value: string) {
  if (!value) return "—";
  const [a, m, d] = value.split("-");
  return `${d}/${m}/${a}`;
}

export function ProyectosVigentesPanel({
  preperiodoId,
  tipo,
  onError,
}: {
  preperiodoId: number;
  tipo: TipoProyecto;
  onError: (err: unknown) => ApiError;
}) {
  const [estado, setEstado] = useState<{ data?: ProyectosVigentes; error?: string } | null>(null);
  const [abierto, setAbierto] = useState<string | null>(null);

  useEffect(() => {
    let vigente = true;
    preperiodoApi.proyectosVigentes(preperiodoId, tipo).then(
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
  }, [preperiodoId, tipo, onError]);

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
        {estado.error ?? "No se pudieron leer los proyectos vigentes."}
      </div>
    );
  }

  const data = estado.data;
  const r = data.resumen;
  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="font-semibold text-slate-900">{TITULOS[tipo]}</h2>
        <p className="mt-1 text-xs font-medium uppercase tracking-wide text-slate-400">
          Proyectos oficiales · solo lectura
        </p>
        <p className="mt-1 text-sm text-slate-500">
          Proyectos oficiales vigentes entre el {fecha(data.periodo_objetivo.fecha_inicio)} y el{" "}
          {fecha(data.periodo_objetivo.fecha_fin)} (período objetivo). Las participaciones son las activas de{" "}
          {data.periodo_origen ? data.periodo_origen.nombre : "el último período"} que continúan porque el proyecto
          sigue vigente, como en la renovación al abrir el período. Es una consulta: los proyectos se administran en
          su módulo y acá se reflejan solos.
        </p>
        {data.aviso_origen && (
          <p className="mt-2 text-xs font-medium text-amber-700">{data.aviso_origen}</p>
        )}
        {!data.planta_generada && (
          <p className="mt-2 text-xs font-medium text-amber-700">
            La planta proyectada todavía no se generó: ningún participante computa horas.
          </p>
        )}
        <div className="mt-3 flex flex-wrap gap-4 text-sm text-slate-700">
          <span>Proyectos: {r.proyectos}</span>
          <span>Participaciones: {r.participaciones}</span>
          <span>Horas computables: {horas(r.horas_computables)}</span>
          {r.fuera_de_planta > 0 && (
            <span className="text-amber-800">Fuera de la planta proyectada: {r.fuera_de_planta}</span>
          )}
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
        <table className="min-w-full text-sm">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-4 py-3 text-left">Proyecto</th>
              <th className="px-4 py-3 text-left">Vigencia</th>
              <th className="px-4 py-3 text-left">Estado</th>
              <th className="px-4 py-3 text-left">Resoluciones</th>
              <th className="px-4 py-3 text-right">Participantes</th>
              <th className="px-4 py-3 text-right">Horas computables</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.proyectos.map((p, i) => {
              const clave = `${p.id ?? "x"}-${i}`;
              return (
                <Fragment key={clave}>
                  <tr
                    className="cursor-pointer hover:bg-slate-50"
                    onClick={() => setAbierto(abierto === clave ? null : clave)}
                    aria-expanded={abierto === clave}
                  >
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-900">{p.nombre || "Proyecto sin nombre"}</div>
                      <div className="text-xs text-slate-500">
                        {[p.codigo, p.instituto, p.departamento_creador].filter(Boolean).join(" · ") || "—"}
                        {p.id !== null ? ` · id ${p.id}` : ""}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-slate-700">
                      {p.vigencia || "—"}
                      {p.anio_llamado && <div className="text-xs text-slate-500">Llamado {p.anio_llamado}</div>}
                    </td>
                    <td className="px-4 py-3 text-slate-700">
                      {p.estado}
                      {p.situacion && p.situacion !== p.estado && (
                        <div className="text-xs text-slate-500">{p.situacion}</div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-600">{p.resoluciones || "—"}</td>
                    <td className="px-4 py-3 text-right">
                      {p.participantes.length}
                      {p.advertencias.length > 0 && (
                        <div className="text-xs text-amber-800">{p.advertencias.length} advertencia(s)</div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right font-medium">
                      {horas(p.horas_computables)}
                      {p.horas_total !== p.horas_computables && (
                        <div className="text-xs font-normal text-slate-500">de {horas(p.horas_total)}</div>
                      )}
                    </td>
                  </tr>
                  {abierto === clave && (
                    <tr>
                      <td colSpan={6} className="bg-slate-50 px-4 py-4">
                        <ul className="space-y-1 text-sm">
                          {p.participantes.map((x) => (
                            <li key={x.participacion_id}>
                              <span className="font-medium text-slate-900">{x.nombre}</span>
                              <span className="text-xs text-slate-500"> · {x.cuil}</span>
                              {x.rol ? ` · ${x.rol}` : ""} · {horas(x.horas)}
                              <span className={`ml-2 text-xs ${SITUACIONES[x.situacion].clase}`}>
                                {SITUACIONES[x.situacion].texto}
                                {x.movimiento ? ` (${MOVIMIENTOS[x.movimiento] ?? x.movimiento})` : ""}
                                {x.computa ? "" : ": sus horas no se computan"}
                              </span>
                            </li>
                          ))}
                          {p.participantes.length === 0 && (
                            <li className="text-slate-500">Sin participaciones vigentes del departamento.</li>
                          )}
                        </ul>
                        {p.advertencias.length > 0 && (
                          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-amber-900">
                            {p.advertencias.map((a, j) => (
                              <li key={j}>{a}</li>
                            ))}
                          </ul>
                        )}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
            {data.proyectos.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-6 text-center text-slate-500">
                  No hay proyectos vigentes en el período objetivo.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
