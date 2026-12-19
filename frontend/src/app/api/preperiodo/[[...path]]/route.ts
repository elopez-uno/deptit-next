import { NextRequest } from "next/server";
import { forwardToBackend } from "@/lib/backend-proxy";

// Proxy del módulo Preperíodo. Solo las operaciones migradas; cualquier otra ruta -> 404.
// Sin parámetros en la URL: los identificadores viajan en el cuerpo de un POST (el proxy
// nunca reenvía query strings). El ámbito institucional/departamental lo resuelve FastAPI
// desde la sesión.
const ALLOWED = {
  "": ["GET", "POST"],
  detalle: ["POST"],
  "materias/buscar": ["POST"],
  "materias/abrir": ["POST"],
  "comisiones/crear": ["POST"],
  "comisiones/actualizar": ["POST"],
  "comisiones/eliminar": ["POST"],
  "oferta/actualizar": ["POST"],
  planta: ["POST"],
  "planta/generar": ["POST"],
  "planta/candidatos": ["POST"],
  "planta/alta": ["POST"],
  "planta/quitar": ["POST"],
  "planta/reincorporar": ["POST"],
  "planta/designacion/actualizar": ["POST"],
  "planta/preliminar/verificar": ["POST"],
  "planta/preliminar/crear": ["POST"],
  "planta/preliminar/actualizar": ["POST"],
  "planta/preliminar/vincular": ["POST"],
  docencia: ["POST"],
  carga: ["POST"],
  validaciones: ["POST"],
  "proyectos-vigentes": ["POST"],
  "proyectos-estimados": ["POST"],
  "proyectos-estimados/crear": ["POST"],
  "proyectos-estimados/actualizar": ["POST"],
  "proyectos-estimados/descartar": ["POST"],
  "proyectos-estimados/restaurar": ["POST"],
  "proyectos-estimados/participante/asignar": ["POST"],
  "proyectos-estimados/participante/horas": ["POST"],
  "proyectos-estimados/participante/quitar": ["POST"],
  "proyectos-estimados/participante/restaurar": ["POST"],
  "proyectos-estimados/no-aprobar": ["POST"],
  "proyectos-estimados/reabrir": ["POST"],
  "proyectos-estimados/oficiales/buscar": ["POST"],
  "proyectos-estimados/vincular": ["POST"],
  "proyectos-estimados/formalizar": ["POST"],
  "proyectos-estimados/formalizar/reintentar": ["POST"],
  "proyectos-estimados/formalizar/cancelar": ["POST"],
  "docencia/generar": ["POST"],
  "docencia/asignar": ["POST"],
  "docencia/asignacion/quitar": ["POST"],
  "docencia/asignacion/restaurar": ["POST"],
  "docencia/asignacion/rol": ["POST"],
  "docencia/horario/crear": ["POST"],
  "docencia/horario/actualizar": ["POST"],
  "docencia/horario/eliminar": ["POST"],
} as const;

async function forward(
  request: NextRequest,
  ctx: RouteContext<"/api/preperiodo/[[...path]]">
) {
  const { path } = await ctx.params;
  return forwardToBackend(request, "preperiodo", path, ALLOWED);
}

export { forward as GET, forward as POST };
