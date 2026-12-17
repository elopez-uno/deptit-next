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

export type ModoInicioPreperiodo =
  | "vacio"
  | "mismo_cuatrimestre_anterior";

export type Preperiodo = {
  id: number;
  institucion_id: number;
  departamento_id: number;
  anio_objetivo: number;
  semestre_objetivo: number;

  modo_inicio: ModoInicioPreperiodo;
  periodo_base_oferta_id: number | null;

  estado: string;
  activo: boolean;
  observaciones: string | null;

  creado_en: string | null;
  actualizado_en: string | null;

  periodo_base_oferta_nombre: string | null;
  periodo_base_oferta_anio: number | null;
  periodo_base_oferta_semestre: number | null;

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
  /**
   * Derivado por el backend: cantidad de comisiones planificadas reales
   * cuya materia PRINCIPAL pertenece al mismo grupo conceptual oficial que
   * esta línea (y, si es OE, con la misma opción específica). Un mismo
   * código + nombre en grupos distintos (p. ej. TSO por carrera) NO suma
   * entre sí. No es editable.
   */
  comisiones_planificadas: number;
  /** Líneas de oferta del mismo grupo conceptual (y opción, si es OE). */
  lineas_misma_materia: number;
  /**
   * Carrera/s de esta línea, sin duplicados (puede ser una o varias).
   * Derivadas de la materia de la línea: planes que integran esa materia
   * conceptual o, en Optativas/Electivas, planes donde la opción
   * específica está habilitada.
   */
  carreras: string[];
  carreras_fuente: "plan_de_estudios" | "opcion_curricular" | null;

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

  preperiodos: Preperiodo[];

  permisos: PreperiodoPermisos;
};

// ------------------------------------------------------------------
// Comisiones planificadas (lectura)
// ------------------------------------------------------------------

/** Vínculo materia/carrera de una comisión planificada. */
export type ComisionPlanificadaMateria = {
  id: number;
  preperiodo_comision_id: number;
  materia_id: number | null;

  carrera_id_snapshot: number | null;
  carrera_snapshot: string | null;
  escuela_snapshot: string | null;
  plan_version_snapshot: string | null;
  anio_snapshot: string | number | null;
  cuatrimestre_snapshot: string | number | null;
  dictado_snapshot: string | null;
  carga_semanal_snapshot: string | number | null;
  carga_total_snapshot: string | number | null;
  codigo_snapshot: string | null;
  asignatura_snapshot: string | null;

  origen: string | null;
};

export type ComisionPlanificada = {
  id: number;
  preperiodo_id: number;
  materia_id: number | null;

  nombre_comision: string;
  turno: string | null;
  sede: string | null;
  modalidad: string | null;

  /** Nombre de la opción curricular concreta (solo OE). */
  materia_especifica: string | null;
  opcion_curricular_id: number | null;

  origen: string | null;
  periodo_origen_id: number | null;
  comision_origen_id: number | null;
  observaciones: string | null;

  creado_en: string | null;
  actualizado_en: string | null;

  codigo_principal: string | null;
  asignatura_principal: string | null;

  periodo_origen_nombre: string | null;
  periodo_origen_anio: number | null;
  periodo_origen_semestre: number | null;

  materias: ComisionPlanificadaMateria[];
};

/** Catálogos oficiales de Comisiones (turno / sede / modalidad). */
export type CatalogosComision = {
  turnos: string[];
  sedes: string[];
  modalidades: string[];
};

export type PreperiodoDetail = {
  preperiodo: Preperiodo;
  oferta: OfertaPreperiodo[];
  comisiones: ComisionPlanificada[];
  /** Comisiones cuya materia principal no tiene línea de oferta. */
  comisiones_sin_oferta: number;
  catalogos: CatalogosComision;
};

export type CrearPreperiodoBody = {
  anio_objetivo: number;
  semestre_objetivo: number;
  modo_inicio: ModoInicioPreperiodo;
  observaciones: string;
};

export type CrearPreperiodoResult =
  PreperiodoDetail & {
    modo_inicio: ModoInicioPreperiodo;
    comisiones_copiadas: number;
    periodo_base_oferta: PeriodoReferencia | null;
  };

// ------------------------------------------------------------------
// Búsqueda de materias
// ------------------------------------------------------------------

/** Cadena vacía equivale a "sin filtro" ("Todos"/"Todas"). */
export type BuscarMateriasFiltros = {
  codigo: string;
  nombre: string;
  cuatrimestre: string;
  escuela: string;
  carrera: string;
};

export type MateriaEncontrada = {
  materia_id: number;
  codigo: string | null;
  asignatura: string | null;
  carrera: string | null;
  escuela: string | null;
  plan_version: string | null;
  anio: string | number | null;
  cuatrimestre: string | number | null;
  carga_semanal: string | number | null;
  carga_total: string | number | null;
  comparticion_modo: string | null;
  comparticion_grupo: string | null;
  cantidad_carreras: number | null;
  cantidad_escuelas: number | null;
};

export type BuscarMateriasResult = {
  preperiodo_id: number;
  /** Primer elemento: "Todos". */
  cuatrimestres: string[];
  /** Primer elemento: "Todas". */
  escuelas: string[];
  /** Primer elemento: "Todas". Depende de la escuela filtrada. */
  carreras: string[];
  cantidad: number;
  materias: MateriaEncontrada[];
};

// ------------------------------------------------------------------
// Apertura de materia planificada (composición de la comisión)
// ------------------------------------------------------------------

export type AbrirMateriaBody = {
  materia_id: number;
  /** Multicódigo: ids de materias adicionales. Vacío para OE. */
  adicionales: number[];
  /** Solo OE: opción curricular concreta. */
  opcion_curricular_id: number | null;
};

export type MateriaPlanificadaInfo = {
  materia_id: number;
  codigo: string;
  asignatura: string;
  carrera: string | null;
  escuela: string | null;
  plan_version: string | null;
  anio: string | number | null;
  cuatrimestre: string | number | null;
  carga_semanal: string | number | null;
};

/** Materia que puede sumarse como código adicional (multicódigo). */
export type AdicionalDisponible = {
  etiqueta: string;
  materia_id: number;
};

/** Opción curricular habilitada para una Optativa/Electiva. */
export type OpcionCurricular = {
  id: number;
  tipo: string | null;
  codigo: string | null;
  nombre: string | null;
  escuela_oferente: string | null;
  estado: string | null;
  cantidad_planes: number | null;
  materia_ids_habilitados: unknown;
};

/** Materia conceptual seleccionada (principal + adicionales). */
export type MateriaSeleccionada = {
  materia_id: number;
  codigo: string;
  asignatura: string;
  carrera: string;
  escuela: string;
  plan_version: string;
};

/** Vínculo materia/carrera que se generaría al guardar. */
export type VinculoPreview = {
  materia_id: number | null;
  carrera_id_snapshot: number | null;
  carrera_snapshot: string | null;
  escuela_snapshot: string | null;
  plan_version_snapshot: string | null;
  anio_snapshot: string | number | null;
  cuatrimestre_snapshot: string | number | null;
  dictado_snapshot: string | null;
  carga_semanal_snapshot: string | number | null;
  carga_total_snapshot: string | number | null;
  codigo_snapshot: string | null;
  asignatura_snapshot: string | null;
};

export type AbrirMateriaResult = {
  preperiodo_id: number;
  materia: MateriaPlanificadaInfo;

  /** Optativa/Electiva: no admite adicionales; requiere opción curricular. */
  es_oe: boolean;
  tipo_espacio: string;

  /** Vacío cuando es_oe. */
  adicionales_disponibles: AdicionalDisponible[];
  adicionales_seleccionados: number[];

  /** Vacío cuando no es_oe. */
  opciones_curriculares: OpcionCurricular[];
  opcion_curricular_id: number | null;
  materia_especifica: string | null;

  seleccion: MateriaSeleccionada[];
  /** Vacío para OE sin opción curricular elegida. */
  vinculos_preview: VinculoPreview[];

  /** Más de una materia conceptual seleccionada. */
  es_multicodigo: boolean;
  /** Más de un vínculo materia/carrera. */
  es_compartida: boolean;
};

// ------------------------------------------------------------------
// Comisiones planificadas (escritura)
// ------------------------------------------------------------------

/** Body común de crear y modificar comisión planificada. */
export type GuardarComisionBody = AbrirMateriaBody & {
  nombre_comision: string;
  turno: string;
  sede: string;
  modalidad: string;
  observaciones: string;
};

/**
 * Body de modificar comisión.
 * - recomponer: true  → recompone composición y reemplaza vínculos.
 * - recomponer: false → solo datos no académicos; materia_id y
 *   opcion_curricular_id deben ser los guardados y adicionales vacío.
 */
export type ActualizarComisionBody = Omit<
  GuardarComisionBody,
  "materia_id"
> & {
  materia_id: number | null;
  recomponer: boolean;
};

export type GuardarComisionResult = {
  preperiodo_id: number;
  comision: ComisionPlanificada;
};

export type EliminarComisionResult = {
  preperiodo_id: number;
  preperiodo_comision_id: number;
  eliminada: true;
};

export type ActualizarOfertaBody = {
  matricula_estimada: number | null;
  capacidad_comision: number | null;
  ofertar: boolean;
  observaciones: string;
};

export type ActualizarOfertaResult = {
  preperiodo_id: number;
  oferta: OfertaPreperiodo[];
  comisiones_sin_oferta: number;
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

// Todas las consultas con parámetros y las escrituras viajan por POST con los
// identificadores en el cuerpo: ninguna ruta lleva parámetros en la URL
// (estándar del proyecto; el proxy nunca reenvía query strings).
function post<T>(path: string, body: object): Promise<T> {
  return call<T>(path, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export const preperiodoApi = {
  overview: () =>
    call<PreperiodoOverview>(""),

  detail: (preperiodoId: number) =>
    post<PreperiodoDetail>("/detalle", {
      preperiodo_id: preperiodoId,
    }),

  create: (body: CrearPreperiodoBody) =>
    post<CrearPreperiodoResult>("", body),

  buscarMaterias: (
    preperiodoId: number,
    filtros: BuscarMateriasFiltros
  ) =>
    post<BuscarMateriasResult>("/materias/buscar", {
      ...filtros,
      preperiodo_id: preperiodoId,
    }),

  abrirMateria: (
    preperiodoId: number,
    body: AbrirMateriaBody
  ) =>
    post<AbrirMateriaResult>("/materias/abrir", {
      ...body,
      preperiodo_id: preperiodoId,
    }),

  crearComision: (
    preperiodoId: number,
    body: GuardarComisionBody
  ) =>
    post<GuardarComisionResult>("/comisiones/crear", {
      ...body,
      preperiodo_id: preperiodoId,
    }),

  actualizarComision: (
    preperiodoId: number,
    preperiodoComisionId: number,
    body: ActualizarComisionBody
  ) =>
    post<GuardarComisionResult>("/comisiones/actualizar", {
      ...body,
      preperiodo_id: preperiodoId,
      preperiodo_comision_id: preperiodoComisionId,
    }),

  eliminarComision: (
    preperiodoId: number,
    preperiodoComisionId: number
  ) =>
    post<EliminarComisionResult>("/comisiones/eliminar", {
      preperiodo_id: preperiodoId,
      preperiodo_comision_id: preperiodoComisionId,
    }),

  updateOffer: (
    ofertaId: number,
    body: ActualizarOfertaBody
  ) =>
    post<ActualizarOfertaResult>("/oferta/actualizar", {
      ...body,
      oferta_id: ofertaId,
    }),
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