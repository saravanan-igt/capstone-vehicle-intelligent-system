import { cookies } from "next/headers";
import { NextRequest, NextResponse } from "next/server";

import { accessTokenFor, AUTH_MODE, SESSION_COOKIE } from "@/lib/server/oidc";

// Backend-for-frontend proxy: the browser never holds backend credentials or tokens; identity comes from an
// HttpOnly session cookie (OIDC session id, or the dev demo cookie when AUTH_MODE=dev).
const BACKEND = process.env.BACKEND_URL ?? "http://localhost:8000";
const SECRET = process.env.DEV_BFF_SHARED_SECRET ?? "local-dev-only";
const ALLOWED_PATH = /^v1(\/[A-Za-z0-9_\-.]+)*$/;
const FORWARD_HEADERS = [
  "content-type",
  "idempotency-key",
  "if-match",
  "x-correlation-id",
  "x-filename",
  "x-doc-type",
];
const MAX_BODY_BYTES = 10 * 1024 * 1024 + 64 * 1024;
// Lender model-training datasets may be larger than document uploads.
const DATASET_PATH = /^v1\/models\/datasets$/;
const MAX_DATASET_BYTES = 50 * 1024 * 1024;
const STREAM_PATH = /^v1\/events\/stream$/;
// In-request OCR/extraction of scanned policies can take minutes.
const SLOW_PATH =
  /^v1\/policy-documents(\/[A-Za-z0-9]+\/(transcribe|extract))?$/;

type Ctx = { params: Promise<{ path: string[] }> };

function error(status: number, code: string, message: string) {
  return NextResponse.json(
    { error: { code, message, correlation_id: null, details: null } },
    { status },
  );
}

async function forward(req: NextRequest, ctx: Ctx): Promise<NextResponse> {
  const { path } = await ctx.params;
  const joined = path.join("/");
  if (!ALLOWED_PATH.test(joined))
    return error(404, "NOT_FOUND", "Unknown API path");

  if (req.method !== "GET") {
    const origin = req.headers.get("origin");
    const host = req.headers.get("host");
    const sameOrigin =
      origin !== null && host !== null && new URL(origin).host === host;
    if (!sameOrigin || req.headers.get("x-requested-with") !== "vla") {
      return error(403, "CSRF_REJECTED", "Cross-site request rejected");
    }
  }

  const jar = await cookies();
  let headers: Headers;
  if (AUTH_MODE === "oidc") {
    const sid = jar.get(SESSION_COOKIE)?.value;
    const token = sid ? await accessTokenFor(sid).catch(() => null) : null;
    if (!token) return error(401, "UNAUTHENTICATED", "Sign in required");
    headers = new Headers({ Authorization: `Bearer ${token}` });
  } else {
    const user = jar.get("vla_user")?.value;
    if (!user) return error(401, "UNAUTHENTICATED", "Sign in required");
    headers = new Headers({ "X-Dev-User": user, "X-Dev-Secret": SECRET });
  }
  const tenant = jar.get("vla_tenant")?.value;
  if (tenant) headers.set("X-Tenant-Id", tenant);
  for (const name of FORWARD_HEADERS) {
    const value = req.headers.get(name);
    if (value) headers.set(name, value);
  }

  let upstream: Response;
  let body: ArrayBuffer | undefined;
  if (req.method !== "GET") {
    const limit = DATASET_PATH.test(joined) ? MAX_DATASET_BYTES : MAX_BODY_BYTES;
    const length = Number(req.headers.get("content-length") ?? "0");
    if (length > limit)
      return error(413, "PAYLOAD_TOO_LARGE", "The upload is too large");
    body = await req.arrayBuffer();
    if (body.byteLength > limit)
      return error(413, "PAYLOAD_TOO_LARGE", "The upload is too large");
  }
  const streaming = req.method === "GET" && STREAM_PATH.test(joined);
  const slow = req.method === "POST" && SLOW_PATH.test(joined);
  try {
    upstream = await fetch(`${BACKEND}/${joined}${req.nextUrl.search}`, {
      method: req.method,
      headers,
      body,
      cache: "no-store",
      // Event streams live until the browser disconnects; everything else is bounded.
      signal: streaming
        ? req.signal
        : AbortSignal.timeout(slow ? 180_000 : 30_000),
    });
  } catch {
    return error(
      502,
      "BACKEND_UNAVAILABLE",
      "The lending service is unavailable. Please retry.",
    );
  }
  if (streaming && upstream.ok && upstream.body) {
    return new NextResponse(upstream.body, {
      status: 200,
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "X-Content-Type-Options": "nosniff",
      },
    });
  }
  const out = new NextResponse(await upstream.arrayBuffer(), {
    status: upstream.status,
  });
  for (const name of [
    "content-type",
    "content-disposition",
    "x-correlation-id",
    "idempotent-replayed",
  ]) {
    const value = upstream.headers.get(name);
    if (value) out.headers.set(name, value);
  }
  out.headers.set("Cache-Control", "no-store");
  out.headers.set("X-Content-Type-Options", "nosniff");
  return out;
}

export const dynamic = "force-dynamic";
export const GET = forward;
export const POST = forward;
export const PATCH = forward;
export const PUT = forward;
export const DELETE = forward;
