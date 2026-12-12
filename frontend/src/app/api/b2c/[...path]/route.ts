import { NextRequest, NextResponse } from "next/server";

const BACKEND = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";
const COOKIE_NAME = "vla_b2c_session";

function secureCookie(): boolean {
  return process.env.INSECURE_COOKIES !== "true" && process.env.APP_ENV === "production";
}

async function proxy(req: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const joined = path.join("/");

  // Local logout endpoint clears the HttpOnly B2C cookie immediately
  if (req.method === "POST" && joined === "logout") {
    const out = NextResponse.json({ logged_out: true });
    out.cookies.set(COOKIE_NAME, "", {
      httpOnly: true,
      sameSite: "lax",
      secure: secureCookie(),
      path: "/",
      maxAge: 0,
    });
    return out;
  }

  const target = `${BACKEND}/v1/b2c/${joined}`;
  const headers: Record<string, string> = {};
  const ct = req.headers.get("content-type");
  if (ct) headers["content-type"] = ct;

  const cookieToken = req.cookies.get(COOKIE_NAME)?.value;
  const incomingAuth = req.headers.get("authorization");
  if (incomingAuth) {
    headers["authorization"] = incomingAuth;
  } else if (cookieToken) {
    headers["authorization"] = `Bearer ${cookieToken}`;
  }

  const init: RequestInit = { method: req.method, headers, cache: "no-store" };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = await req.text();
  }
  try {
    const res = await fetch(target, init);
    const text = await res.text();

    // On register/login success, set HttpOnly cookie and strip raw access_token from browser body
    if (res.ok && (joined === "register" || joined === "login")) {
      try {
        const parsed = JSON.parse(text) as { access_token?: string; customer?: unknown };
        if (parsed.access_token) {
          const out = NextResponse.json({ authenticated: true, customer: parsed.customer }, { status: res.status });
          out.cookies.set(COOKIE_NAME, parsed.access_token, {
            httpOnly: true,
            sameSite: "lax",
            secure: secureCookie(),
            path: "/",
            maxAge: 60 * 60 * 8,
          });
          return out;
        }
      } catch {
        // fall through to raw response
      }
    }

    return new NextResponse(text, {
      status: res.status,
      headers: { "content-type": res.headers.get("content-type") ?? "application/json" },
    });
  } catch {
    return NextResponse.json(
      { error: { code: "BACKEND_UNREACHABLE", message: "Backend API is unreachable" } },
      { status: 502 },
    );
  }
}

export const GET = proxy;
export const POST = proxy;
