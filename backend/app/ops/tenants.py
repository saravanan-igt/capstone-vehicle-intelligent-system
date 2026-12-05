"""Production bootstrap for the vendor's own operators (demo seeding is disabled in production):

    python -m app.ops.tenants bootstrap-platform-admin --email ops@vendor.com --name "Ops Admin" \
        --issuer https://login.vendor.com --subject <idp-sub>
    python -m app.ops.tenants list

Lenders are then provisioned from the dashboard (Platform > Lenders) or POST /v1/platform/tenants.
Uses DATABASE_ADMIN_URL, falling back to DATABASE_URL."""

import argparse
import json
import re
import sys

from sqlalchemy import func, select

from app.infrastructure.db import session_scope
from app.infrastructure.models import Membership, Tenant, User, UserIdentity, new_id
from app.ops.identities import _factory
from app.seed.seed import PLATFORM_TENANT


def bootstrap_platform_admin(email: str, name: str, issuer: str | None, subject: str | None) -> dict[str, str]:
    clean = email.strip().lower()
    with session_scope(_factory()) as s:
        if s.get(Tenant, PLATFORM_TENANT) is None:
            s.add(Tenant(id=PLATFORM_TENANT, name="Platform operations", kind="platform",
                         default_product="platform", currency="INR", jurisdiction="IN"))
            s.flush()
        user = s.scalar(select(User).where(func.lower(User.email) == clean))
        if user is None:
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20] or "ops"
            user = User(id=f"u-{slug}-{new_id()[:6]}", email=clean, display_name=name)
            s.add(user)
            s.flush()
        if s.scalar(select(Membership.id).where(Membership.user_id == user.id, Membership.tenant_id == PLATFORM_TENANT,
                                                Membership.role == "platform_admin")) is None:
            s.add(Membership(user_id=user.id, tenant_id=PLATFORM_TENANT, role="platform_admin"))
        if issuer and subject and s.scalar(select(UserIdentity.id).where(
                UserIdentity.issuer == issuer.rstrip("/"), UserIdentity.subject == subject)) is None:
            s.add(UserIdentity(issuer=issuer.rstrip("/"), subject=subject, user_id=user.id))
        return {"user_id": user.id, "email": user.email, "tenant_id": PLATFORM_TENANT}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.ops.tenants")
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap-platform-admin")
    b.add_argument("--email", required=True)
    b.add_argument("--name", required=True)
    b.add_argument("--issuer")
    b.add_argument("--subject")
    sub.add_parser("list")
    args = parser.parse_args(argv)
    if args.cmd == "bootstrap-platform-admin":
        print(json.dumps(bootstrap_platform_admin(args.email, args.name, args.issuer, args.subject)))
    else:
        with session_scope(_factory()) as s:
            print(json.dumps([{"id": t.id, "name": t.name, "kind": t.kind, "status": t.status}
                              for t in s.scalars(select(Tenant).order_by(Tenant.created_at))]))


if __name__ == "__main__":
    main(sys.argv[1:])
