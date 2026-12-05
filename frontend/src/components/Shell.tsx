"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, type ReactNode } from "react";

import { Icon, type IconName } from "@/components/Icon";
import { Logo } from "@/components/Logo";
import { useApi, useLiveStream } from "@/lib/api";
import type { LiveState, Me } from "@/lib/types";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);

const LiveSyncContext = createContext<{
  state: LiveState | null;
  version: number;
  mode?: "connecting" | "live" | "polling";
}>({
  state: null,
  version: 0,
});
export const useLiveSync = () => useContext(LiveSyncContext);

type NavItem = { href: string; label: string; icon: IconName; perm?: string };
const NAV: { section: string; items: NavItem[] }[] = [
  {
    section: "Lending",
    items: [
      { href: "/", label: "Dashboard", icon: "dashboard" },
      {
        href: "/advisor",
        label: "AI Financing Copilot",
        icon: "sparkle",
        perm: "vehicle:read",
      },
      {
        href: "/leads",
        label: "Widget Leads & CRM",
        icon: "bag",
        perm: "application:read_all",
      },
      {
        href: "/applications/new",
        label: "New Application",
        icon: "form",
        perm: "application:create",
      },
      { href: "/applications", label: "Applications", icon: "list", perm: "application:read_all" },
    ],
  },
  {
    section: "Catalogue",
    items: [
      {
        href: "/vehicles",
        label: "Vehicles",
        icon: "car",
        perm: "vehicle:read",
      },
    ],
  },
  {
    section: "Risk & policy",
    items: [
      {
        href: "/policies",
        label: "Policies",
        icon: "policy",
        perm: "policy:read",
      },
      { href: "/models", label: "Risk models", icon: "sparkle", perm: "model:read" },
    ],
  },
  {
    section: "Administration",
    items: [
      { href: "/admin/settings", label: "Lender settings", icon: "settings", perm: "tenant:manage" },
      { href: "/admin/staff", label: "Staff & roles", icon: "coin", perm: "tenant:manage" },
      { href: "/admin/integrations", label: "Integrations", icon: "puzzle", perm: "tenant:manage" },
      { href: "/admin/privacy", label: "Privacy requests", icon: "doc", perm: "privacy:manage" },
      { href: "/audit", label: "Audit Log", icon: "audit", perm: "audit:read" },
    ],
  },
  {
    section: "Platform",
    items: [{ href: "/platform", label: "Lenders", icon: "globe", perm: "platform:manage" }],
  },
];

function isActive(pathname: string, href: string) {
  if (href === "/") return pathname === "/";
  if (href === "/applications")
    return (
      pathname === "/applications" || /^\/applications\/(?!new)/.test(pathname)
    );
  return pathname.startsWith(href);
}

export function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { data: me } = useApi<Me>("v1/me");
  const live = useLiveStream<LiveState>(
    me && me.tenant.kind !== "platform" ? "v1/events/stream" : null,
    "v1/live-state",
  );

  async function logout() {
    const res = await fetch("/api/auth/logout", {
      method: "POST",
      headers: { "X-Requested-With": "vla" },
    }).catch(() => null);
    const body = (await res?.json().catch(() => null)) as {
      redirect?: string;
    } | null;
    // The IdP logout URL (OIDC) ends the provider session too; dev mode returns /login.
    if (body?.redirect && /^(https?:\/\/|\/)/.test(body.redirect))
      window.location.assign(body.redirect);
    else router.push("/login");
  }

  const perms = new Set(me?.permissions ?? []);
  const initials = (me?.display_name ?? "?")
    .split(" ")
    .map((p) => p[0])
    .join("")
    .slice(0, 2);

  return (
    <MeContext.Provider value={me}>
      <LiveSyncContext.Provider value={live}>
        <a href="#main" className="sr-only">
          Skip to content
        </a>
      <div className="shell">
        <aside className="sidebar" aria-label="Primary">
          <Logo />
          <nav>
            {NAV.map((group) => {
              const items = group.items.filter(
                (i) => !i.perm || perms.has(i.perm),
              );
              if (items.length === 0) return null;
              return (
                <div key={group.section}>
                  <div className="nav-section">{group.section}</div>
                  {items.map((item) => (
                    <Link
                      key={item.href}
                      href={item.href}
                      className={`nav-link${isActive(pathname, item.href) ? " active" : ""}`}
                      aria-current={
                        isActive(pathname, item.href) ? "page" : undefined
                      }
                    >
                      <Icon name={item.icon} />
                      {item.label}
                      <Icon name="chevron" className="chev" />
                    </Link>
                  ))}
                </div>
              );
            })}
          </nav>
        </aside>
        <div className="main">
          <header className="topbar">
            <div className="menu" aria-hidden="true">
              <span>
                <Icon name="menu" width={14} />
                Lending <Icon name="down" width={12} />
              </span>
              <span>
                <Icon name="settings" width={14} />
                Settings <Icon name="down" width={12} />
              </span>
            </div>
            <div className="search">
              <label htmlFor="global-search" className="sr-only">
                Search vehicles
              </label>
              <input
                id="global-search"
                placeholder="Search vehicles"
                onKeyDown={(e) => {
                  if (e.key === "Enter")
                    router.push(
                      `/vehicles?make=${encodeURIComponent(e.currentTarget.value)}`,
                    );
                }}
              />
              <Icon name="search" />
            </div>
            <div className="topbar-right">
              <span
                className={`badge ${live.mode === "live" ? "green" : live.mode === "polling" ? "orange" : "grey"}`}
                title="Updates are pushed from the lending service as they happen"
              >
                ● {live.mode === "polling" ? "SYNC (polling)" : live.mode === "live" ? "LIVE" : "CONNECTING"}
              </span>
              {live.state && live.state.pending_officer_review > 0 && (
                <Link
                  href="/applications"
                  className="badge orange"
                  title="Customer applications awaiting officer action"
                >
                  {live.state.pending_officer_review} awaiting review
                </Link>
              )}
              <Link
                href="/applications"
                className="icon-btn"
                title="Applications queue"
                aria-label="Applications queue"
              >
                <Icon name="bell" width={18} />
                {(live.state?.pending_officer_review ?? 0) > 0 && (
                  <span className="dot" />
                )}
              </Link>
              <span className="icon-btn" aria-hidden="true">
                <Icon name="mail" width={18} />
              </span>
              <span className="small" aria-hidden="true">
                <Icon name="globe" width={14} /> English
              </span>
              <div className="user-menu">
                <span className="avatar" aria-hidden="true">
                  {initials}
                </span>
                <span className="who">
                  <strong>{me?.display_name ?? "…"}</strong>
                  <small>
                    {me
                      ? `${me.tenant.name ?? me.tenant.id} · ${me.roles.join(", ")}`
                      : ""}
                  </small>
                </span>
                <button
                  className="icon-btn"
                  onClick={logout}
                  title="Sign out"
                  aria-label="Sign out"
                >
                  <Icon name="logout" width={18} />
                </button>
              </div>
            </div>
          </header>
          <main
            id="main"
            style={{ display: "flex", flexDirection: "column", flex: 1 }}
          >
            {children}
          </main>
          <footer className="footer">
            © Vehicle Loan Advisor | Capstone demonstration · indicative results
            only | 2026
          </footer>
        </div>
      </div>
      </LiveSyncContext.Provider>
    </MeContext.Provider>
  );
}
