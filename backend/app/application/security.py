from dataclasses import dataclass

from app.application.errors import forbidden

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "applicant": frozenset({"application:create", "application:read_own", "vehicle:read", "policy:read"}),
    "loan_officer": frozenset({
        "application:create", "application:read_all", "application:review", "contract:manage",
        "vehicle:read", "vehicle:write", "policy:read", "audit:read", "model:read",
    }),
    "policy_admin": frozenset({
        "policy:read", "policy:write", "policy:publish", "policy_document:read",
        "vehicle:read", "vehicle:write", "audit:read", "model:read", "model:train",
    }),
    "tenant_admin": frozenset({
        "application:read_all", "application:review", "policy:read", "policy_document:read",
        "vehicle:read", "vehicle:write", "audit:read", "tenant:manage", "privacy:manage", "model:read",
    }),
    # Independent model-risk reviewer (maker-checker): approves or rejects models trained by others.
    "model_risk_officer": frozenset({"model:read", "model:approve", "audit:read", "policy:read"}),
    # Vendor operations staff: provision and suspend lender tenants. Holds no access to lender data.
    "platform_admin": frozenset({"platform:manage"}),
}
STAFF_ROLES = frozenset(ROLE_PERMISSIONS) - {"applicant", "platform_admin"}


@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str
    display_name: str
    tenant_id: str  # derived from verified membership, never trusted from the client alone
    roles: frozenset[str]
    available_tenants: tuple[str, ...]
    auth_method: str = "staff"  # staff (dev/oidc) | customer_session

    @property
    def is_customer(self) -> bool:
        return self.auth_method == "customer_session"

    @property
    def permissions(self) -> frozenset[str]:
        perms: set[str] = set()
        for role in self.roles:
            perms |= ROLE_PERMISSIONS.get(role, frozenset())
        return frozenset(perms)

    def has(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, permission: str) -> None:
        if not self.has(permission):
            raise forbidden(f"Missing permission '{permission}'")

    def can_read_application(self, applicant_user_id: str) -> bool:
        return self.has("application:read_all") or (
            self.has("application:read_own") and applicant_user_id == self.user_id
        )
