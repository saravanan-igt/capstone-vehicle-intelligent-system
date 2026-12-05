import { NextRequest, NextResponse } from "next/server";

// Public self-serve trial signup proxy (`/api/signup` -> `${BACKEND_URL}/v1/saas/signup`).
const BACKEND = (process.env.BACKEND_URL ?? "http://localhost:8000").replace(/\/$/, "");

export async function POST(req: NextRequest): Promise<NextResponse> {
  const origin = req.headers.get("origin");
  const host = req.headers.get("host");
  const sameOrigin = origin !== null && host !== null && new URL(origin).host === host;
  if (!sameOrigin || req.headers.get("x-requested-with") !== "vla") {
    return NextResponse.json(
      { error: { code: "CSRF_REJECTED", message: "Cross-site request rejected" } },
      { status: 403 },
    );
  }
  let upstream: Response;
  try {
    upstream = await fetch(`${BACKEND}/v1/saas/signup`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: await req.text(),
      cache: "no-store",
      signal: AbortSignal.timeout(20_000),
    });
  } catch {
    return NextResponse.json(
      { error: { code: "BACKEND_UNAVAILABLE", message: "Service temporarily unavailable. Please retry." } },
      { status: 502 },
    );
  }
  const out = new NextResponse(await upstream.arrayBuffer(), { status: upstream.status });
  const ct = upstream.headers.get("content-type");
  if (ct) out.headers.set("Content-Type", ct);
  out.headers.set("Cache-Control", "no-store");
  return out;
}

export const dynamic = "force-dynamic";
