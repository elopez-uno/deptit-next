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
  // Planta docente: período real cuya planta activa se congeló como base.
  periodo_base_planta_id?: number | null;
  planta_generada_en?: string | null;
  periodo_base_planta_nombre?: string | null;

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
    planta_base: PlantaBaseGenerada;
  };

// ------------------------------------------------------------------
// Planta docente
// ------------------------------------------------------------------

/** Derivado en el backend (nunca lo elige el usuario). */
export type MovimientoPlanta =
  | "renovacion"
  | "baja"
  | "alta"
  | "alta_descartada";

export type PlantaBaseGenerada =
  | {
      generada: true;
      periodo: PeriodoReferencia | null;
      docentes: number;
      designaciones: number;
    }
  | { generada: false };

export type DesignacionPlanta = {
  id: number;
  origen: "base" | "estimada";
  designacion_id: number | null;
  cargo: string;
  dedicacion: string;
  horas: number;
  tipo_designacion: string;
  ad_honorem: string;
  funcion_no_docente: boolean;
  texto_funcion_no_docente: string;
  numero_resolucion: string;
  fecha_desde: string;
  fecha_fin_real: string;
  cambio_proyectado: boolean;
  /** Valores de la foto (solo designaciones de la base). */
  foto: {
    cargo: string;
    dedicacion: string;
    horas: number;
    tipo_designacion: string;
  } | null;
  vence_antes_objetivo: boolean;
};

export type DocentePlanta = {
  id: number;
  cuil: string;
  cuil_clave: string;
  nombre: string;
  origen: "base" | "alta";
  en_planta: boolean;
  tipo_alta: "existente" | "prestamo" | "nuevo" | null;
  departamento_origen: string;
  /** "preliminar": persona aún inexistente en la base maestra. */
  identidad: "institucional" | "preliminar";
  /** Datos del preliminar (también si ya fue vinculado a un docente real). */
  preliminar: {
    id: number;
    apellido: string;
    nombres: string;
    email: string;
    observaciones: string;
    vinculado: boolean;
  } | null;
  /** Solo preliminares sin vincular. */
  cuil_en_base_maestra?: boolean;
  homonimos?: HomonimoPlanta[];
  avisos?: string[];
  movimiento: MovimientoPlanta;
  cargos: string[];
  horas_docencia: number;
  horas_docencia_foto: number;
  horas_funcion_no_docente: number;
  solo_funcion_no_docente: boolean;
  vence_antes_objetivo: boolean;
  observaciones: string;
  designaciones: DesignacionPlanta[];
};

export type ResumenPlanta = {
  base: number;
  renovaciones: number;
  bajas: number;
  altas: number;
  altas_descartadas: number;
  proyectada: number;
  preliminares: number;
  horas_docencia_base: number;
  horas_docencia_proyectada: number;
};

export type AdvertenciaPlanta = {
  codigo: string;
  mensaje: string;
  cantidad: number | null;
};

export type PlantaPreperiodo = {
  preperiodo: Preperiodo;
  periodo_objetivo: {
    anio: number;
    semestre: number;
    fecha_inicio: string;
    fecha_fin: string;
  };
  generada: boolean;
  periodo_base: PeriodoReferencia | null;
  resumen: ResumenPlanta;
  docentes: DocentePlanta[];
  diferencias_vigente: {
    periodo: PeriodoReferencia | null;
    nuevos: { cuil: string; nombre: string }[];
    sin_designacion_activa: { id: number; cuil: string; nombre: string }[];
  };
  advertencias: AdvertenciaPlanta[];
  permisos: { puede_generar: boolean; puede_editar: boolean };
  catalogos: CatalogosDesignacion;
};

export type CatalogosDesignacion = {
  cargos: string[];
  dedicaciones: string[];
  tipos_designacion: string[];
  horas_por_dedicacion: Record<string, number>;
};

export type CandidatoPlanta = {
  cuil: string;
  cuil_clave: string;
  nombre: string;
  fichas: {
    departamento: string;
    estado: string;
    tipo_docente: string;
    local: boolean;
  }[];
  designaciones_vigentes: {
    departamento: string;
    cargo: string;
    dedicacion: string;
    horas: number;
    local: boolean;
  }[];
  existente: { puede: boolean; motivo: string | null };
  prestamo: {
    puede: boolean;
    motivo: string | null;
    origenes: { id: number; nombre: string }[];
  };
  advertencias: string[];
  en_planta: { planta_id: number; movimiento: MovimientoPlanta } | null;
};

export type CandidatosPlantaResult = {
  candidatos: CandidatoPlanta[];
  total: number;
  limitado: boolean;
  minimo: number;
};

export type AltaPlantaBody =
  | {
      cuil: string;
      modalidad: "existente";
      cargo: string;
      dedicacion: string;
      tipo_designacion: string;
      observaciones?: string;
    }
  | {
      cuil: string;
      modalidad: "prestamo";
      origen_prestamo_id: number;
      observaciones?: string;
    };

export type MovimientoPlantaResult = {
  preperiodo_id: number;
  planta_id: number;
  movimiento: MovimientoPlanta;
};

export type HomonimoPlanta = {
  nombre: string;
  cuil: string;
  origen: "base_maestra" | "preliminar";
};

/** Docente nuevo: CUIL obligatorio; las horas se derivan de la dedicación. */
export type PreliminarBody = {
  apellido: string;
  nombres: string;
  cuil: string;
  email: string;
  observaciones: string;
  cargo: string;
  dedicacion: string;
  tipo_designacion: string;
};

export type VerificarPreliminarResult =
  | {
      valido: true;
      cuil: string;
      horas: number;
      homonimos: HomonimoPlanta[];
      advertencias: string[];
    }
  | { valido: false; bloqueo: { codigo: string; mensaje: string } };

export type PreliminarResult = {
  preperiodo_id: number;
  planta_id: number;
  preliminar_id: number;
  homonimos: HomonimoPlanta[];
  advertencias: string[];
};

// ------------------------------------------------------------------
// Docencia proyectada
// ------------------------------------------------------------------

export type FranjaEstimada = {
  id: number;
  dia: string;
  hora_inicio: string;
  hora_fin: string;
  horas: number;
  origen: "historico" | "manual";
};

export type EstadoAsignacion = "activa" | "quitada" | "inactiva_fuera_de_planta";

export type AsignacionDocencia = {
  id: number;
  planta_id: number;
  nombre: string;
  cuil: string;
  movimiento: MovimientoPlanta | null;
  identidad: "institucional" | "preliminar" | null;
  tipo_alta: "existente" | "prestamo" | "nuevo" | null;
  estado: EstadoAsignacion;
  origen: "historico" | "manual";
  rol: string;
  rol_modo: "unico" | "elegido" | "jerarquia" | "sin_rol";
  roles_posibles: string[];
  horas: number;
  horas_derivadas: number;
  horas_fuente: "horario_personalizado" | "horario_comision" | "carga_semanal" | "sin_dato";
  horarios_personalizados: FranjaEstimada[];
};

/** Antecedente histórico reemplazado por un cambio académico de la comisión. */
/* ------------------------------------------------------------------ */
/* Carga docente proyectada (Bloque 5): DERIVADA en cada lectura.      */
/* ------------------------------------------------------------------ */

export type EstadoCarga =
  | "sin_carga"
  | "con_disponibilidad"
  | "capacidad_completa"
  | "sobrecarga";

export type DesignacionCapacidad = {
  id: number;
  origen: "base" | "estimada" | "prestamo" | "oficial";
  fuente: "foto" | "proyectada" | "estimada" | "departamento_origen" | "referencia_oficial";
  departamento: string;
  cargo: string;
  dedicacion: string;
  tipo_designacion: string;
  horas: number;
  cambio_proyectado: boolean;
  funcion_no_docente: boolean;
  aporta: boolean;
  motivo: "docente" | "funcion_no_docente" | "duplicada" | "cargo_no_valido" | "sin_horas";
};

export type ComisionCarga = {
  comision_id: number;
  asignacion_id: number;
  comision: string;
  materias: string;
  rol: string;
  horas: number;
  fuente: AsignacionDocencia["horas_fuente"];
  docentes_activos: number;
  porcentaje_aplicado: number;
  no_lectivas: number;
};

export type TipoProyecto = "investigacion" | "extension";

/** Participación oficial vigente que computa en la carga de un docente. */
export type ParticipacionCarga = {
  tipo: TipoProyecto;
  proyecto_id: number | null;
  participacion_id: number;
  codigo: string;
  nombre: string;
  rol: string;
  horas: number;
};

/** Participación activa en un proyecto ESTIMADO que computa en la carga. */
export type ParticipacionEstimadaCarga = {
  tipo: TipoProyecto;
  proyecto_estimado_id: number;
  participante_id: number;
  nombre: string;
  horas: number;
  /** Horas cargadas en el módulo oficial (período real), si existen: no reemplazan a las planificadas. */
  horas_oficiales: number | null;
  resolucion: ResolucionEstado;
};

/** Investigación / Extensión: vigente (Bloque 6) + estimada (Bloque 7). */
export type ComponenteProyectos = {
  horas: number;
  estado: "incorporado";
  vigente: { horas: number; detalle: ParticipacionCarga[] };
  estimada: { horas: number; detalle: ParticipacionEstimadaCarga[] };
};

export type EstadoParticipanteEstimado = "activa" | "quitada" | "fuera_de_planta";

export type ParticipanteEstimado = {
  participante_id: number;
  planta_id: number;
  nombre: string;
  cuil: string;
  movimiento: MovimientoPlanta;
  tipo_alta: string | null;
  departamento_origen: string;
  horas_estimadas: number;
  horas_oficiales: number | null;
  estado: EstadoParticipanteEstimado;
  computa: boolean;
};

export type ResolucionEstado = "pendiente" | "aprobado" | "no_aprobado";

export type ProyectoOficialResumen = {
  id: number;
  codigo: string;
  nombre: string;
  instituto: string;
  anio_llamado: number | null;
  fecha_inicio: string;
  fecha_fin: string;
  estado: string;
  departamento_creador: string;
};

export type ActoResumen = { id: number; etiqueta: string; fecha: string; titulo: string };

/** Resolución del proyecto estimado (Bloque 9), separada del descarte de planificación. */
export type ResolucionProyecto = {
  estado: ResolucionEstado;
  modo: "vinculado" | "formalizado" | null;
  resuelto_en: string | null;
  vinculo_proyecto_id: number | null;
  vinculo_integro: boolean | null;
  proyecto_oficial: ProyectoOficialResumen | null;
  actos: { id: number; etiqueta: string; fecha: string; titulo: string }[];
  participantes_estado: "planificadas_pendientes_materializacion" | "periodo_real_existe_sin_materializar" | null;
  participantes_mensaje: string | null;
  periodo_real: { id: number; nombre: string; estado: string } | null;
  inconsistencias: string[];
  /** Formalización en curso (no atómica: los writers oficiales confirman por separado). */
  formalizacion_pendiente: {
    estado: "iniciada_sin_proyecto_oficial" | "pendiente_de_vinculacion";
    mensaje: string;
    iniciada_en: string | null;
    datos: DatosFormalizacion;
    proyecto_oficial: ProyectoOficialResumen | null;
  } | null;
};

export type DatosFormalizacion = {
  nombre: string;
  codigo: string;
  instituto: string;
  anio_llamado: number | null;
  fecha_inicio: string;
  fecha_fin: string;
  estado: string;
  observaciones: string;
  documento_id: number | null;
};

export type ProyectoEstimado = {
  id: number;
  tipo: TipoProyecto;
  nombre: string;
  observaciones: string;
  descartado: boolean;
  resolucion: ResolucionProyecto;
  participantes: ParticipanteEstimado[];
  horas_computables: number;
  advertencias: string[];
};

export type CandidatoProyecto = {
  planta_id: number;
  nombre: string;
  cuil: string;
  movimiento: MovimientoPlanta;
  tipo_alta: string | null;
  departamento_origen: string;
};

export type ProyectosEstimados = {
  preperiodo_id: number;
  tipo: TipoProyecto;
  editable: boolean;
  planta_generada: boolean;
  proyectos: ProyectoEstimado[];
  resumen: {
    proyectos: number;
    descartados: number;
    participaciones_activas: number;
    horas_computables: number;
    resoluciones: Record<ResolucionEstado, number>;
    vinculos_rotos: number;
    formalizaciones_en_curso: number;
  };
  candidatos: CandidatoProyecto[];
  formalizacion: {
    puede_vincular: boolean;
    puede_crear_oficial: boolean;
    puede_vincular_acto: boolean;
    estados_alta: string[];
    actos: ActoResumen[];
  };
};

export type SituacionParticipante = "en_planta" | "fuera_de_planta" | "no_en_planta";

export type ParticipanteProyecto = {
  participacion_id: number;
  cuil: string;
  nombre: string;
  rol: string;
  horas: number;
  planta_id: number | null;
  movimiento: MovimientoPlanta | null;
  situacion: SituacionParticipante;
  computa: boolean;
};

export type ProyectoVigente = {
  id: number | null;
  tipo: TipoProyecto;
  codigo: string;
  nombre: string;
  instituto: string;
  departamento_creador: string;
  estado: string;
  situacion: string;
  fecha_inicio: string;
  fecha_fin: string;
  vigencia: string;
  anio_llamado: string;
  resoluciones: string;
  participantes: ParticipanteProyecto[];
  horas_total: number;
  horas_computables: number;
  advertencias: string[];
};

export type ProyectosVigentes = {
  preperiodo_id: number;
  tipo: TipoProyecto;
  planta_generada: boolean;
  periodo_origen: { id: number; nombre: string } | null;
  periodo_objetivo: { anio: number; fecha_inicio: string; fecha_fin: string };
  aviso_origen: string | null;
  proyectos: ProyectoVigente[];
  resumen: {
    proyectos: number;
    participaciones: number;
    fuera_de_planta: number;
    horas_computables: number;
    duplicadas_descartadas: number;
  };
};

export type FuenteInstitucional = "preperiodo" | "referencia_oficial" | "ambigua";

export type AporteDepartamento = {
  departamento_id: number;
  departamento: string;
  fuente: FuenteInstitucional;
  preperiodo: { id: number; anio: number; semestre: number; estado: string } | null;
  presencia: string | null;
  incompleta: boolean;
  motivos: string[];
  designaciones: DesignacionCapacidad[];
  docencia: {
    frente_comision: number;
    no_lectivas: number;
    total: number;
    horas_sin_horario: number;
    comisiones: { comision: string; materias: string; horas: number; fuente: string }[];
  } | null;
  investigacion: ComponenteProyectos | null;
  extension: ComponenteProyectos | null;
  total: number;
  /** Solo un Preperíodo relevante suma a la carga institucional proyectada. */
  incluido_en_proyectada: boolean;
};

export type ConflictoInterdepartamental = {
  dia: string;
  involucra_local: boolean;
  a: { hora_inicio: string; hora_fin: string; comision: string; materias: string; departamento: string; preperiodo_id: number | null; local: boolean };
  b: { hora_inicio: string; hora_fin: string; comision: string; materias: string; departamento: string; preperiodo_id: number | null; local: boolean };
};

export type CargaInstitucional = {
  capacidad: { horas: number; designaciones: DesignacionCapacidad[] };
  capacidad_local: number;
  carga_local: number;
  carga_otros_proyectada: number;
  carga_otros_referencia: number;
  docencia: {
    frente_comision: number;
    suma_por_departamento: number;
    horas_superpuestas: number;
    horas_sin_horario: number;
    no_lectivas: number;
    total: number;
  };
  investigacion: { horas: number; vigente: number; estimada: number };
  extension: { horas: number; vigente: number; estimada: number };
  carga: number;
  carga_proyectada: number;
  /** Departamentos sin Preperíodo: I/E vigentes conocidas, NO incluidas en la carga proyectada. */
  referencia_oficial: { investigacion: number; extension: number; horas: number; departamentos: string[] };
  capacidad_plenamente_proyectada: boolean;
  saldo: number;
  disponible: number;
  exceso: number;
  utilizacion: number | null;
  estado: EstadoCarga;
  estado_etiqueta: string;
  otros_departamentos: AporteDepartamento[];
  conflictos: ConflictoInterdepartamental[];
  incompleta: boolean;
  indicadores: string[];
  advertencias: string[];
};

export type CargaDocente = {
  planta_id: number;
  nombre: string;
  cuil: string;
  identidad: "preliminar" | "institucional" | null;
  movimiento: MovimientoPlanta;
  tipo_alta: string | null;
  departamento_origen: string;
  capacidad: { horas: number; designaciones: DesignacionCapacidad[] };
  docencia: {
    /** Horas únicas entre comisiones con horario + horas sin horario (carga semanal). */
    frente_comision: number;
    /** Suma visual de las horas de cada comisión (puede superar el total). */
    suma_por_comision: number;
    horas_superpuestas: number;
    horas_con_horario_unicas: number;
    horas_sin_horario: number;
    no_lectivas: number;
    total: number;
    porcentaje_no_lectivas: number;
    comisiones: ComisionCarga[];
  };
  investigacion: ComponenteProyectos;
  extension: ComponenteProyectos;
  /** Informativas: NO consumen dedicación ni integran el total. */
  actividades_especiales: { computa: false; estado: string; detalle: unknown[] };
  /** Bloque 8: capa institucional (otros departamentos, capacidad consolidada y conflictos). */
  institucional?: CargaInstitucional;
  carga_computable: number;
  saldo: number;
  disponible: number;
  exceso: number;
  utilizacion: number | null;
  estado: EstadoCarga;
  estado_etiqueta: string;
  advertencias: { codigo: string; mensaje: string }[];
};

/** Validación integral (Bloque 10): derivada, solo lectura; la usará la rama de Aprobación. */
export type ValidacionItem = {
  codigo: string;
  modulo: "planta" | "docencia" | "carga" | "institucional" | "proyectos";
  mensaje: string;
  cantidad: number;
  detalle: Record<string, unknown>[];
};

export type ValidacionesPreperiodo = {
  preperiodo_id: number;
  preperiodo_estado: string;
  planta_generada: boolean;
  estado: "integro" | "con_advertencias" | "con_bloqueos";
  tecnicamente_integro: boolean;
  bloqueos: ValidacionItem[];
  advertencias: ValidacionItem[];
  informacion: Record<string, Record<string, unknown>>;
  resumen: Record<string, { bloqueos: number; advertencias: number }>;
};

export type CargaPreperiodo = {
  preperiodo_id: number;
  planta_generada: boolean;
  docentes: CargaDocente[];
  resumen: {
    docentes: number;
    capacidad: number;
    frente_comision: number;
    no_lectivas: number;
    investigacion: number;
    extension: number;
    carga_computable: number;
    exceso: number;
    porcentaje_no_lectivas: number;
    estados: Record<EstadoCarga, number>;
    con_advertencias: number;
    institucional: { sobrecarga: number; con_otros_departamentos: number; conflictos: number; incompletas: number };
  };
  componentes: { investigacion: string; extension: string; estimados: string; institucional: string };
  periodo_origen_proyectos: { id: number; nombre: string } | null;
  otros_preperiodos: {
    departamento_id: number;
    departamento: string;
    ambigua: boolean;
    preperiodos: { id: number; estado: string }[];
  }[];
};

export type AntecedenteAnterior = {
  metodo: "origen" | "conceptual" | "ninguna" | "ambigua";
  motivo: "cambio_academico";
  comision_historica: { id: number; nombre: string; periodo: string } | null;
  docentes: number;
  horarios_retirados: number;
  asignaciones_retiradas: number;
  reemplazada_en: string | null;
};

export type ComisionDocencia = {
  id: number;
  nombre_comision: string;
  turno: string;
  sede: string;
  modalidad: string;
  materia_especifica: string;
  materias: { codigo: string; asignatura: string; carrera: string }[];
  referencia: {
    metodo: "origen" | "conceptual" | "ninguna" | "ambigua" | null;
    candidatos: number;
    comision_historica: { id: number; nombre: string; periodo: string } | null;
    horarios_importados: boolean;
    anteriores: AntecedenteAnterior[];
  };
  horarios: FranjaEstimada[];
  carga_semanal: number | null;
  asignaciones: AsignacionDocencia[];
  historicos: {
    nombre: string;
    cuil: string;
    rol: string;
    horas: number | null;
    situacion:
      | "no_disponible"
      | "disponible_sin_asignar"
      | EstadoAsignacion;
    movimiento: MovimientoPlanta | null;
  }[];
  cobertura: {
    cubierta: boolean;
    docentes_activos: number;
    historicos_no_disponibles: number;
  };
  avisos: string[];
};

export type DocenciaPreperiodo = {
  preperiodo_id: number;
  planta_generada: boolean;
  comisiones: ComisionDocencia[];
  resumen: {
    comisiones: number;
    cubiertas: number;
    sin_cobertura: number;
    sin_horario: number;
    con_carga_semanal: number;
    historicos_no_disponibles: number;
    superposiciones: number;
    pendientes_referencia: number;
  };
  superposiciones: {
    planta_id: number;
    nombre: string;
    dia: string;
    comision_a: number;
    comision_a_nombre: string;
    horario_a: string;
    comision_b: number;
    comision_b_nombre: string;
    horario_b: string;
  }[];
  permisos: { puede_editar: boolean; puede_asignar: boolean };
  catalogos: { dias: string[] };
};

export type HorarioBody = {
  preperiodo_comision_id?: number;
  asignacion_id?: number;
  horario_id?: number;
  personalizado?: boolean;
  dia: string;
  hora_inicio: string;
  hora_fin: string;
};

export type DesignacionPlantaBody = {
  cargo: string;
  dedicacion: string;
  tipo_designacion: string;
};

export type GenerarPlantaResult = {
  preperiodo_id: number;
  planta_base: PlantaBaseGenerada;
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

  planta: (preperiodoId: number) =>
    post<PlantaPreperiodo>("/planta", {
      preperiodo_id: preperiodoId,
    }),

  generarPlanta: (preperiodoId: number) =>
    post<GenerarPlantaResult>("/planta/generar", {
      preperiodo_id: preperiodoId,
    }),

  candidatosPlanta: (preperiodoId: number, texto: string) =>
    post<CandidatosPlantaResult>("/planta/candidatos", {
      preperiodo_id: preperiodoId,
      texto,
    }),

  altaPlanta: (preperiodoId: number, body: AltaPlantaBody) =>
    post<MovimientoPlantaResult>("/planta/alta", {
      ...body,
      preperiodo_id: preperiodoId,
    }),

  // El movimiento resultante lo deriva el backend:
  // base -> Baja estimada; alta -> Alta descartada (y a la inversa).
  quitarDePlanta: (preperiodoId: number, plantaId: number) =>
    post<MovimientoPlantaResult>("/planta/quitar", {
      preperiodo_id: preperiodoId,
      planta_id: plantaId,
    }),

  reincorporarAPlanta: (preperiodoId: number, plantaId: number) =>
    post<MovimientoPlantaResult>("/planta/reincorporar", {
      preperiodo_id: preperiodoId,
      planta_id: plantaId,
    }),

  verificarPreliminar: (
    preperiodoId: number,
    body: PreliminarBody,
    plantaId?: number
  ) =>
    post<VerificarPreliminarResult>("/planta/preliminar/verificar", {
      ...body,
      preperiodo_id: preperiodoId,
      planta_id: plantaId ?? null,
    }),

  crearPreliminar: (preperiodoId: number, body: PreliminarBody) =>
    post<PreliminarResult>("/planta/preliminar/crear", {
      ...body,
      preperiodo_id: preperiodoId,
    }),

  actualizarPreliminar: (
    preperiodoId: number,
    plantaId: number,
    body: PreliminarBody
  ) =>
    post<PreliminarResult>("/planta/preliminar/actualizar", {
      ...body,
      preperiodo_id: preperiodoId,
      planta_id: plantaId,
    }),

  vincularPreliminar: (preperiodoId: number, plantaId: number) =>
    post<{ planta_id: number; advertencias: string[] }>(
      "/planta/preliminar/vincular",
      { preperiodo_id: preperiodoId, planta_id: plantaId }
    ),

  docencia: (preperiodoId: number) =>
    post<DocenciaPreperiodo>("/docencia", { preperiodo_id: preperiodoId }),

  carga: (preperiodoId: number) =>
    post<CargaPreperiodo>("/carga", { preperiodo_id: preperiodoId }),

  validaciones: (preperiodoId: number) =>
    post<ValidacionesPreperiodo>("/validaciones", { preperiodo_id: preperiodoId }),

  proyectosVigentes: (preperiodoId: number, tipo: TipoProyecto) =>
    post<ProyectosVigentes>("/proyectos-vigentes", { preperiodo_id: preperiodoId, tipo }),

  proyectosEstimados: (preperiodoId: number, tipo: TipoProyecto) =>
    post<ProyectosEstimados>("/proyectos-estimados", { preperiodo_id: preperiodoId, tipo }),

  crearProyectoEstimado: (preperiodoId: number, tipo: TipoProyecto, nombre: string, observaciones: string) =>
    post<{ proyecto_estimado_id: number }>("/proyectos-estimados/crear", {
      preperiodo_id: preperiodoId,
      tipo,
      nombre,
      observaciones,
    }),

  actualizarProyectoEstimado: (preperiodoId: number, proyectoId: number, nombre: string, observaciones: string) =>
    post<{ proyecto_estimado_id: number }>("/proyectos-estimados/actualizar", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
      nombre,
      observaciones,
    }),

  descartarProyectoEstimado: (preperiodoId: number, proyectoId: number) =>
    post<{ descartado: boolean }>("/proyectos-estimados/descartar", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
    }),

  restaurarProyectoEstimado: (preperiodoId: number, proyectoId: number) =>
    post<{ descartado: boolean }>("/proyectos-estimados/restaurar", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
    }),

  asignarParticipanteEstimado: (preperiodoId: number, proyectoId: number, plantaId: number, horas: number) =>
    post<{ participante_id: number }>("/proyectos-estimados/participante/asignar", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
      planta_id: plantaId,
      horas_estimadas: horas,
    }),

  horasParticipanteEstimado: (preperiodoId: number, participanteId: number, horas: number) =>
    post<{ horas_estimadas: number }>("/proyectos-estimados/participante/horas", {
      preperiodo_id: preperiodoId,
      participante_id: participanteId,
      horas_estimadas: horas,
    }),

  quitarParticipanteEstimado: (preperiodoId: number, participanteId: number) =>
    post<{ estado: EstadoParticipanteEstimado }>("/proyectos-estimados/participante/quitar", {
      preperiodo_id: preperiodoId,
      participante_id: participanteId,
    }),

  restaurarParticipanteEstimado: (preperiodoId: number, participanteId: number) =>
    post<{ estado: EstadoParticipanteEstimado }>("/proyectos-estimados/participante/restaurar", {
      preperiodo_id: preperiodoId,
      participante_id: participanteId,
    }),

  noAprobarProyectoEstimado: (preperiodoId: number, proyectoId: number) =>
    post<{ resolucion: ResolucionEstado }>("/proyectos-estimados/no-aprobar", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
    }),

  reabrirResolucionEstimado: (preperiodoId: number, proyectoId: number) =>
    post<{ resolucion: ResolucionEstado }>("/proyectos-estimados/reabrir", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
    }),

  buscarProyectosOficiales: (preperiodoId: number, tipo: TipoProyecto, texto: string) =>
    post<{ tipo: TipoProyecto; resultados: (ProyectoOficialResumen & { vinculado_a_estimado: number | null })[] }>(
      "/proyectos-estimados/oficiales/buscar",
      { preperiodo_id: preperiodoId, tipo, texto }
    ),

  vincularProyectoOficial: (preperiodoId: number, proyectoId: number, proyectoOficialId: number) =>
    post<{ proyecto_oficial_id: number }>("/proyectos-estimados/vincular", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
      proyecto_oficial_id: proyectoOficialId,
    }),

  formalizarProyectoEstimado: (
    preperiodoId: number,
    proyectoId: number,
    tipo: TipoProyecto,
    datos: DatosFormalizacion
  ) =>
    post<{ proyecto_oficial_id: number }>("/proyectos-estimados/formalizar", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
      tipo,
      ...datos,
    }),

  reintentarFormalizacion: (preperiodoId: number, proyectoId: number) =>
    post<{ proyecto_oficial_id: number }>("/proyectos-estimados/formalizar/reintentar", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
    }),

  cancelarFormalizacion: (preperiodoId: number, proyectoId: number) =>
    post<{ formalizacion_pendiente: null }>("/proyectos-estimados/formalizar/cancelar", {
      preperiodo_id: preperiodoId,
      proyecto_estimado_id: proyectoId,
    }),

  generarDocencia: (preperiodoId: number) =>
    post<{ referencias: number; horarios: number; asignaciones: number; ambiguas: number }>(
      "/docencia/generar",
      { preperiodo_id: preperiodoId }
    ),

  asignarDocente: (
    preperiodoId: number,
    preperiodoComisionId: number,
    plantaId: number,
    rol = ""
  ) =>
    post<{ asignacion_id: number }>("/docencia/asignar", {
      preperiodo_id: preperiodoId,
      preperiodo_comision_id: preperiodoComisionId,
      planta_id: plantaId,
      rol,
    }),

  quitarAsignacion: (preperiodoId: number, asignacionId: number) =>
    post<{ estado: EstadoAsignacion }>("/docencia/asignacion/quitar", {
      preperiodo_id: preperiodoId,
      asignacion_id: asignacionId,
    }),

  restaurarAsignacion: (preperiodoId: number, asignacionId: number) =>
    post<{ estado: EstadoAsignacion }>("/docencia/asignacion/restaurar", {
      preperiodo_id: preperiodoId,
      asignacion_id: asignacionId,
    }),

  rolAsignacion: (preperiodoId: number, asignacionId: number, rol: string) =>
    post<{ rol: string }>("/docencia/asignacion/rol", {
      preperiodo_id: preperiodoId,
      asignacion_id: asignacionId,
      rol,
    }),

  crearHorario: (preperiodoId: number, body: HorarioBody) =>
    post<{ horario_id: number }>("/docencia/horario/crear", {
      ...body,
      preperiodo_id: preperiodoId,
    }),

  actualizarHorario: (preperiodoId: number, body: HorarioBody) =>
    post<{ horario_id: number }>("/docencia/horario/actualizar", {
      ...body,
      preperiodo_id: preperiodoId,
    }),

  eliminarHorario: (
    preperiodoId: number,
    horarioId: number,
    personalizado = false
  ) =>
    post<{ eliminado: boolean }>("/docencia/horario/eliminar", {
      preperiodo_id: preperiodoId,
      horario_id: horarioId,
      personalizado,
    }),

  actualizarDesignacionPlanta: (
    preperiodoId: number,
    plantaDesignacionId: number,
    body: DesignacionPlantaBody
  ) =>
    post<{ cambio_proyectado: boolean }>(
      "/planta/designacion/actualizar",
      {
        ...body,
        preperiodo_id: preperiodoId,
        planta_designacion_id: plantaDesignacionId,
      }
    ),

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