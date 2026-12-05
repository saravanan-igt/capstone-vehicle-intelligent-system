import { NextRequest, NextResponse } from "next/server";

// Public unauthenticated proxy for the embeddable dealer widget (`/api/widget/*` -> `${BACKEND_URL}/v1/widget/*`).
// This allows `api` to stay completely private inside Docker Compose / Kubernetes while external dealer sites
// load `embed.js` and run pre-qualifications through the public `web` ingress.
const BACKEND = (process.env.BACKEND_URL ?? "http://localhost:8000").replace(/\/$/, "");
const ALLOWED_WIDGET_PATH = /^[A-Za-z0-9_\-.]+(\/[A-Za-z0-9_\-.]+)*$/;
const MAX_BODY_BYTES = 10 * 1024 * 1024 + 64 * 1024;

type Ctx = { params: Promise<{ path: string[] }> };

function corsHeaders(origin: string | null): Record<string, string> {
  return {
    "Access-Control-Allow-Origin": origin || "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, X-Filename",
    "Cross-Origin-Resource-Policy": "cross-origin",
  };
}

export async function OPTIONS(req: NextRequest): Promise<NextResponse> {
  return new NextResponse(null, {
    status: 204,
    headers: {
      ...corsHeaders(req.headers.get("origin")),
      "Access-Control-Max-Age": "600",
    },
  });
}

async function forward(req: NextRequest, ctx: Ctx): Promise<NextResponse> {
  const { path } = await ctx.params;
  const joined = path.join("/");
  if (!ALLOWED_WIDGET_PATH.test(joined)) {
    return NextResponse.json(
      { error: { code: "NOT_FOUND", message: "Unknown widget path" } },
      { status: 404, headers: corsHeaders(req.headers.get("origin")) },
    );
  }

  const headers = new Headers();
  for (const name of ["content-type", "origin", "x-filename", "x-correlation-id"]) {
    const val = req.headers.get(name);
    if (val) headers.set(name, val);
  }

  let body: ArrayBuffer | undefined;
  if (req.method !== "GET") {
    const length = Number(req.headers.get("content-length") ?? "0");
    if (length > MAX_BODY_BYTES) {
      return NextResponse.json(
        { error: { code: "PAYLOAD_TOO_LARGE", message: "Upload exceeds 10 MB limit" } },
        { status: 413, headers: corsHeaders(req.headers.get("origin")) },
      );
    }
    body = await req.arrayBuffer();
    if (body.byteLength > MAX_BODY_BYTES) {
      return NextResponse.json(
        { error: { code: "PAYLOAD_TOO_LARGE", message: "Upload exceeds 10 MB limit" } },
        { status: 413, headers: corsHeaders(req.headers.get("origin")) },
      );
    }
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${BACKEND}/v1/widget/${joined}${req.nextUrl.search}`, {
      method: req.method,
      headers,
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(45_000),
    });
  } catch {
    return NextResponse.json(
      { error: { code: "BACKEND_UNAVAILABLE", message: "The financing service is temporarily unavailable." } },
      { status: 502, headers: corsHeaders(req.headers.get("origin")) },
    );
  }

  const out = new NextResponse(await upstream.arrayBuffer(), { status: upstream.status });
  const contentType = upstream.headers.get("content-type");
  if (contentType) out.headers.set("Content-Type", contentType);
  for (const [k, v] of Object.entries(corsHeaders(req.headers.get("origin")))) {
    out.headers.set(k, v);
  }
  out.headers.set("X-Content-Type-Options", "nosniff");
  out.headers.set("Cache-Control", joined.endsWith("embed.js") ? "public, max-age=300" : "no-store");
  return out;
}

export const dynamic = "force-dynamic";
export const GET = forward;
export const POST = forward;
