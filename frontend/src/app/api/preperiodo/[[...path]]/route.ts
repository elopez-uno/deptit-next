import { NextRequest } from "next/server";
import {
  type Allowlist,
  forwardToBackend,
} from "@/lib/backend-proxy";

// Proxy del modulo Preperiodo.
// El ambito institucional/departamental siempre lo resuelve FastAPI desde la sesion.
// Solo se habilitan las rutas migradas en esta rama.
async function forward(
  request: NextRequest,
  ctx: RouteContext<"/api/preperiodo/[[...path]]">
) {
  const { path } = await ctx.params;

  const parts = path ?? [];
  const route = parts.join("/");
  const method = request.method.toUpperCase();

  const rootAllowed =
    route === "" &&
    (method === "GET" || method === "POST");

  const detailAllowed =
    /^\d+$/.test(route) &&
    method === "GET";

  const offerAllowed =
    /^oferta\/\d+$/.test(route) &&
    method === "PUT";

  if (!rootAllowed && !detailAllowed && !offerAllowed) {
    const denied: Allowlist = {};

    return forwardToBackend(
      request,
      "preperiodo",
      path,
      denied
    );
  }

  const allowed: Allowlist = {
    [route]: [method],
  };

  return forwardToBackend(
    request,
    "preperiodo",
    path,
    allowed
  );
}

export {
  forward as GET,
  forward as POST,
  forward as PUT,
};