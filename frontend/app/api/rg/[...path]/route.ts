/**
 * Server-side proxy to the FastAPI backend (`/api/rg/*`). It adds the user's Keycloak
 * access token to each request, so the token never reaches the browser.
 */
import { auth } from "@/auth";
import { getAccessToken } from "@/app/lib/session";

const BACKEND = process.env.BACKEND_URL ?? "http://localhost:8000";

/** Forward one request to the backend with the user's token added. */
async function proxy(req: Request, path: string[]) {
  const session = await auth();
  const token = getAccessToken(session);

  const url = new URL(req.url);
  const target = `${BACKEND}/${path.join("/")}${url.search}`;

  const headers = new Headers();
  const ct = req.headers.get("content-type");
  if (ct) headers.set("content-type", ct);
  if (token) headers.set("authorization", `Bearer ${token}`);

  const init: RequestInit = { method: req.method, headers };
  if (!["GET", "HEAD"].includes(req.method)) {
    init.body = await req.arrayBuffer();
  }

  const res = await fetch(target, init);
  const body = await res.arrayBuffer();
  return new Response(body, {
    status: res.status,
    headers: {
      "content-type": res.headers.get("content-type") ?? "application/json",
    },
  });
}

type Ctx = { params: Promise<{ path: string[] }> };
/** Each HTTP method simply forwards to proxy(). */
export async function GET(req: Request, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export async function POST(req: Request, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export async function PUT(req: Request, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export async function PATCH(req: Request, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export async function DELETE(req: Request, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
