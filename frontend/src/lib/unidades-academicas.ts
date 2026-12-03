// 6A-B3: una instituci?n puede organizarse en facultades, escuelas, institutos, departamentos, centros...: las
// etiquetas visibles son gen?ricas ("Unidad acad?mica"); las claves de los datos ("escuela", "escuelas",
// "escuela_oferente"...) son contrato de la API y no cambian. Los valores (nombres reales) se muestran tal cual.
export const ETIQUETAS_UNIDAD_ACADEMICA: Record<string, string> = {
  escuela: "Unidad acad\u00e9mica",
  escuelas: "Unidades acad\u00e9micas",
  escuela_oferente: "Unidad acad\u00e9mica oferente",
  escuela_oferente_opcion: "Unidad acad\u00e9mica oferente",
  escuelas_destino: "Unidades acad\u00e9micas destino",
  escuela_snapshot: "Unidad acad\u00e9mica",
};

/** Etiqueta visible de una columna cuya clave es el nombre crudo del dato. */
export const etiquetaColumna = (clave: string): string =>
  ETIQUETAS_UNIDAD_ACADEMICA[clave] ?? clave;

// Etiquetas humanas para claves t?cnicas que pueden aparecer en tablas.
// Solo cambia la presentaci?n: las claves internas de API/base de datos permanecen intactas.
const ETIQUETAS_TABLA: Record<string, string> = {
  id: "ID",
  cuil: "CUIL",
  dni: "DNI",
  cuit: "CUIT",
  cbu: "CBU",

  codigo: "C\u00f3digo",
  codigo_materia: "C\u00f3digo de materia",
  asignatura: "Asignatura",
  materia: "Materia",
  materia_id: "ID de materia",
  materia_especifica: "Materia espec\u00edfica",

  periodo: "Per\u00edodo",
  periodo_id: "ID de per\u00edodo",

  carrera: "Carrera",
  carrera_id: "ID de carrera",
  nombre: "Nombre",
  nombre_completo: "Nombre completo",

  titulo: "T\u00edtulo",
  titulo_posgrado: "T\u00edtulo de posgrado",
  titulo_otorga: "T\u00edtulo que otorga",

  legajo: "Legajo",
  apellido: "Apellido",
  nombres: "Nombres",
  docente: "Docente",

  email: "Correo electr\u00f3nico",
  telefono: "Tel\u00e9fono",

  tipo: "Tipo",
  tipo_docente: "Tipo de docente",
  estado: "Estado",
  observaciones: "Observaciones",
  motivo: "Motivo",

  anio: "A\u00f1o",
  cuatrimestre: "Cuatrimestre",

  antiguedad_anios: "Antig\u00fcedad (a\u00f1os)",
  nivel_posgrado_salarial: "Nivel de posgrado salarial",
  ref_legajo_fisico: "Referencia de legajo f\u00edsico",

  fecha_alta: "Fecha de alta",
  fecha_alta_periodo: "Fecha de alta del per\u00edodo",
  fecha_finalizacion_periodo: "Fecha de finalizaci\u00f3n del per\u00edodo",

  estado_operativo_periodo: "Estado operativo del per\u00edodo",
  designaciones_del_periodo: "Designaciones del per\u00edodo",
  designaciones_activas: "Designaciones activas",
  horas_activas: "Horas activas",
  horas_registradas_periodo: "Horas registradas del per\u00edodo",
  detalle_designaciones: "Detalle de designaciones",

  fila_pegada: "Fila pegada",

  alumnos_conjunto: "Alumnos del conjunto",
  cantidad_habilitaciones: "Habilitaciones",
  carreras_habilitadas: "Carreras habilitadas",
  espacios_plan: "Espacios de plan",
  plan_version: "Plan",

  "C?digo de materia": "C\u00f3digo de materia",
  "Materia espec?fica": "Materia espec\u00edfica",
};

const PALABRAS_CON_TILDE: Record<string, string> = {
  anio: "a\u00f1o",
  anios: "a\u00f1os",
  codigo: "c\u00f3digo",
  periodo: "per\u00edodo",
  titulo: "t\u00edtulo",
  antiguedad: "antig\u00fcedad",
  academica: "acad\u00e9mica",
  academico: "acad\u00e9mico",
  especifica: "espec\u00edfica",
  especifico: "espec\u00edfico",
  finalizacion: "finalizaci\u00f3n",
  observacion: "observaci\u00f3n",
  comision: "comisi\u00f3n",
  asignacion: "asignaci\u00f3n",
  numero: "n\u00famero",
  telefono: "tel\u00e9fono",
};

const SIGLAS: Record<string, string> = {
  id: "ID",
  cuil: "CUIL",
  dni: "DNI",
  cuit: "CUIT",
  cbu: "CBU",
};

export function etiquetaTabla(etiqueta: string): string {
  const raw = etiqueta.trim();

  if (!raw) return raw;

  const unidad = ETIQUETAS_UNIDAD_ACADEMICA[raw];
  if (unidad) return unidad;

  const exacta = ETIQUETAS_TABLA[raw];
  if (exacta) return exacta;

  // Un encabezado que ya viene escrito para humanos se conserva.
  if (!/^[a-z0-9_]+$/.test(raw)) return etiqueta;

  const partes = raw.split("_").map(
    (parte) =>
      SIGLAS[parte] ??
      PALABRAS_CON_TILDE[parte] ??
      parte
  );

  const texto = partes.join(" ");
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}
