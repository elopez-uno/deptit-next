import { ApiError, type Named } from "@/lib/auth";

export type PeriodoReferencia = {
  id: number;
  nombre: string | null;
  anio: number | null;
  semestre: number | null;
  fecha_inicio: string | null;
  fecha_fin: string | null;
  estado: string | null;
  observaciones: string | null;
};

export type Preperiodo = {
  id: number;
  institucion_id: number;
  departamento_id: number;
  anio_objetivo: number;
  semestre_objetivo: number;
  periodo_referencia_id: number | null;

  estado: string;
  activo: boolean;
  observaciones: string | null;

  creado_en: string | null;
  actualizado_en: string | null;

  periodo_referencia_nombre: string | null;
  periodo_referencia_anio: number | null;
  periodo_referencia_semestre: number | null;

  lineas_oferta?: number | null;
};

export type OfertaPreperiodo = {
  id: number;
  preperiodo_id: number;
  materia_id: number | null;

  codigo: string | null;
  asignatura: string | null;
  materia_especifica: string | null;

  matricula_historica: number | null;
  matricula_estimada: number | null;
  capacidad_comision: number | null;

  comisiones_sugeridas: number | null;
  comisiones_planificadas: number;

  docentes_proyectados: number;
  cobertura: string;

  alumnos_por_comision: number | null;

  ofertar: boolean;
  observaciones: string | null;

  creado_en: string | null;
  actualizado_en: string | null;
};

export type PreperiodoPermisos = {
  puede_escribir: boolean;
  es_director: boolean;
  es_superadmin: boolean;
};

export type PreperiodoOverview = {
  contexto: {
    institucion: Named;
    departamento: Named;
  };

  periodos_referencia: PeriodoReferencia[];
  preperiodos: Preperiodo[];

  permisos: PreperiodoPermisos;
};

export type PreperiodoDetail = {
  preperiodo: Preperiodo;
  oferta: OfertaPreperiodo[];
};

export type CrearPreperiodoBody = {
  anio_objetivo: number;
  semestre_objetivo: number;
  periodo_referencia_id: number | null;
  observaciones: string;
};

export type ActualizarOfertaBody = {
  matricula_estimada: number | null;
  capacidad_comision: number | null;
  comisiones_planificadas: number;
  ofertar: boolean;
  observaciones: string;
};

export type ActualizarOfertaResult = {
  preperiodo_id: number;
  oferta: OfertaPreperiodo[];
};

const UNREACHABLE =
  "No se pudo conectar con el servidor. Reintentá en unos instantes.";

async function call<T>(
  path: string,
  init?: RequestInit
): Promise<T> {
  let response: Response;

  try {
    response = await fetch(`/api/preperiodo${path}`, {
      ...init,
      cache: "no-store",
      credentials: "same-origin",
      headers: {
        "content-type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      0,
      "NETWORK",
      UNREACHABLE
    );
  }

  const data = await response
    .json()
    .catch(() => null);

  if (!response.ok) {
    throw new ApiError(
      response.status,
      data?.error?.code ?? "ERROR",
      data?.error?.message ?? UNREACHABLE
    );
  }

  return data as T;
}

export const preperiodoApi = {
  overview: () =>
    call<PreperiodoOverview>(""),

  detail: (preperiodoId: number) =>
    call<PreperiodoDetail>(
      `/${preperiodoId}`
    ),

  create: (body: CrearPreperiodoBody) =>
    call<PreperiodoDetail>("", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  updateOffer: (
    ofertaId: number,
    body: ActualizarOfertaBody
  ) =>
    call<ActualizarOfertaResult>(
      `/oferta/${ofertaId}`,
      {
        method: "PUT",
        body: JSON.stringify(body),
      }
    ),
};

export const preperiodoLabel = (
  value: Preperiodo
) =>
  `${value.anio_objetivo} - ${value.semestre_objetivo}° cuatrimestre`;

export const periodoReferenciaLabel = (
  value: PeriodoReferencia
) => {
  const periodo =
    value.nombre ??
    [
      value.anio,
      value.semestre
        ? `${value.semestre}° cuatrimestre`
        : null,
    ]
      .filter(Boolean)
      .join(" - ");

  return periodo || `Período ${value.id}`;
};