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
} as const;

async function forward(
  request: NextRequest,
  ctx: RouteContext<"/api/preperiodo/[[...path]]">
) {
  const { path } = await ctx.params;
  return forwardToBackend(request, "preperiodo", path, ALLOWED);
}

export { forward as GET, forward as POST };
