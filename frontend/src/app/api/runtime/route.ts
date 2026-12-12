import { NextResponse } from "next/server";

const BACKEND = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url);
  const endpoint = searchParams.get("stack") === "1" ? "/v1/ai/stack-status" : "/v1/runtime/config";
  try {
    const res = await fetch(`${BACKEND}${endpoint}`, { cache: "no-store" });
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch {
    return NextResponse.json(
      { error: { code: "BACKEND_UNREACHABLE", message: "Backend API is unreachable" } },
      { status: 502 },
    );
  }
}
