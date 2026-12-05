"use client";

import { useCallback, useEffect, useState } from "react";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly details: unknown,
    public readonly correlationId: string | null,
  ) {
    super(message);
  }
}

type Options = {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  json?: unknown;
  file?: File;
  body?: Blob | string;
  contentType?: string;
  headers?: Record<string, string>;
};

export async function api<T>(path: string, opts: Options = {}): Promise<T> {
  const res = await fetch(`/api/bff/${path.replace(/^\//, "")}`, {
    method: opts.method ?? "GET",
    headers: {
      "X-Requested-With": "vla",
      ...(opts.json !== undefined
        ? { "Content-Type": "application/json" }
        : {}),
      ...(opts.file
        ? {
            "Content-Type": opts.file.type,
            "X-Filename": encodeURIComponent(opts.file.name),
          }
        : {}),
      ...(opts.contentType ? { "Content-Type": opts.contentType } : {}),
      ...opts.headers,
    },
    body:
      opts.file ??
      opts.body ??
      (opts.json !== undefined ? JSON.stringify(opts.json) : undefined),
    cache: "no-store",
    credentials: "same-origin",
  });
  const text = await res.text();
  const body: unknown = text ? JSON.parse(text) : null;
  if (!res.ok) {
    const err = (
      body as {
        error?: {
          code?: string;
          message?: string;
          details?: unknown;
          correlation_id?: string;
        };
      }
    )?.error;
    throw new ApiError(
      res.status,
      err?.code ?? "HTTP_ERROR",
      err?.message ?? `Request failed (${res.status})`,
      err?.details,
      err?.correlation_id ?? null,
    );
  }
  return body as T;
}

export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState<boolean>(path !== null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    api<T>(path)
      .then((d) => {
        if (!cancelled) setData(d);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 401) {
          window.location.href = "/login";
          return;
        }
        setError(
          e instanceof ApiError
            ? e
            : new ApiError(0, "NETWORK", "Network error", null, null),
        );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [path, nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  return { data, error, loading, reload, setData };
}

export function useLivePoll<T>(path: string | null, intervalMs = 4000) {
  const [state, setState] = useState<T | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!path) return;
    let cancelled = false;
    let lastSig = "";

    async function tick() {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      try {
        const next = await api<T>(path!);
        if (cancelled) return;
        const sig = JSON.stringify(next);
        if (sig !== lastSig) {
          const isInitial = lastSig === "";
          lastSig = sig;
          setState(next);
          if (!isInitial) setVersion((v) => v + 1);
        }
      } catch {
        // Ignore transient network hiccups during background polling.
      }
    }

    void tick();
    const timer = setInterval(() => void tick(), intervalMs);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [path, intervalMs]);

  return { state, version };
}

/**
 * Live updates over Server-Sent Events (pushed by the API when the caller's state changes). If the stream cannot be
 * kept open (proxy without streaming support, repeated errors), it falls back to polling `fallbackPath`.
 */
export function useLiveStream<T>(
  streamPath: string | null,
  fallbackPath: string,
  fallbackIntervalMs = 10_000,
) {
  const [state, setState] = useState<T | null>(null);
  const [version, setVersion] = useState(0);
  const [mode, setMode] = useState<"connecting" | "live" | "polling">(
    "connecting",
  );

  useEffect(() => {
    if (!streamPath) return;
    let cancelled = false;
    let lastSig = "";
    let failures = 0;
    let timer: ReturnType<typeof setInterval> | null = null;
    let source: EventSource | null = null;

    function apply(next: T) {
      const sig = JSON.stringify(next);
      if (sig === lastSig) return;
      const isInitial = lastSig === "";
      lastSig = sig;
      setState(next);
      if (!isInitial) setVersion((v) => v + 1);
    }

    function startPolling() {
      setMode("polling");
      const tick = () =>
        api<T>(fallbackPath)
          .then((d) => !cancelled && apply(d))
          .catch(() => undefined);
      void tick();
      timer = setInterval(tick, fallbackIntervalMs);
    }

    if (typeof EventSource === "undefined") {
      startPolling();
    } else {
      source = new EventSource(`/api/bff/${streamPath}`);
      source.addEventListener("state", (e) => {
        failures = 0;
        setMode("live");
        try {
          apply(JSON.parse((e as MessageEvent).data) as T);
        } catch {
          // ignore malformed frames
        }
      });
      source.onerror = () => {
        failures += 1;
        // EventSource reconnects by itself; give up on streaming after repeated failures.
        if (failures >= 3 && source) {
          source.close();
          source = null;
          if (!cancelled && timer === null) startPolling();
        }
      };
    }
    return () => {
      cancelled = true;
      source?.close();
      if (timer) clearInterval(timer);
    };
  }, [streamPath, fallbackPath, fallbackIntervalMs]);

  return { state, version, mode };
}
