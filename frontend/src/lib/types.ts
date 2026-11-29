// Mirrors the FastAPI contract (backend/app/api/v1.py). Validate with `npm run typecheck` after API changes.

export type Role =
  | "applicant"
  | "loan_officer"
  | "policy_admin"
  | "tenant_admin"
  | "model_risk_officer"
  | "platform_admin";

export interface Me {
  user_id: string;
  email: string;
  display_name: string;
  tenant: { id: string; name: string | null; kind?: "lender" | "platform" | null };
  branding?: {
    brand_name: string | null;
    logo_url: string | null;
    primary_color: string | null;
  };
  auth_method?: "staff" | "customer_session";
  roles: Role[];
  permissions: string[];
  available_tenants: string[];
}

export type IncomeFrequency = "monthly" | "annual";
export type EmploymentCategory =
  | "salaried"
  | "self_employed"
  | "unemployed"
  | "retired"
  | "student"
  | "other";
export type BodyType = "hatchback" | "sedan" | "suv" | "mpv" | "coupe" | "van";
export type FuelType = "petrol" | "diesel" | "cng" | "hybrid" | "electric";

export interface ApplicantInput {
  income_amount: string | null;
  income_frequency: IncomeFrequency | null;
  credit_score: number | null;
  score_provider: string | null;
  employment_category: EmploymentCategory | null;
  employment_months: number | null;
  existing_monthly_obligations: string | null;
  active_loans: number | null;
  requested_principal: string | null;
  requested_tenure_months: number | null;
  down_payment_available: string | null;
  currency: string | null;
  jurisdiction: string | null;
  region: string | null;
  preferred_body_types: BodyType[];
  preferred_fuel_types: FuelType[];
}

export type WorkflowStatus =
  | "DRAFT"
  | "INCOMPLETE"
  | "PROCESSING"
  | "NEEDS_REVIEW"
  | "COMPLETED"
  | "FAILED";
export type ReviewStatus =
  | "SUBMITTED"
  | "MANUAL_REVIEW_REQUESTED"
  | "DOCS_REQUESTED"
  | "OFFICER_APPROVED"
  | "OFFICER_REJECTED";
export type DecisionStatus = "COMPLETED" | "INCOMPLETE" | "NEEDS_REVIEW";
export type Outcome = "APPROVED" | "REJECTED";

export interface DecisionSummary {
  id: string;
  status: DecisionStatus;
  outcome: Outcome | null;
  eligible_principal: string | null;
  evaluated_at: string;
}

export interface Application {
  id: string;
  status: WorkflowStatus;
  applicant_user_id: string;
  applicant: {
    user_id: string;
    email: string;
    display_name: string;
  } | null;
  input: ApplicantInput;
  selected_vehicle_id: string | null;
  selected_vehicle: {
    id: string;
    make: string;
    model: string;
    variant: string;
    body_type: BodyType;
    fuel_type: FuelType;
  } | null;
  review_status: ReviewStatus | null;
  customer_note: string | null;
  officer_notes: string | null;
  reviewed_by: string | null;
  reviewer_name: string | null;
  reviewed_at: string | null;
  row_version: number;
  created_at: string;
  updated_at: string;
  latest_decision?: DecisionSummary | null;
}

export interface ApplicationDocument {
  id: string;
  application_id: string;
  doc_type: "id_proof" | "income_proof" | "bank_statement" | "other";
  filename: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  status: "PENDING" | "VERIFIED" | "REJECTED";
  reviewer_note: string | null;
  uploaded_by: string;
  reviewed_by: string | null;
  created_at: string;
  reviewed_at: string | null;
}

export interface LiveState {
  tenant_id: string;
  applications_count: number;
  pending_officer_review: number;
  docs_requested: number;
  latest_application_updated_at: string | null;
  vehicles_count: number;
  prices_count: number;
  latest_audit_id: string | null;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface RuleResult {
  rule_id: string;
  clause_id: string;
  passed: boolean;
  observed: string;
  threshold: string;
  reason_code: string | null;
}

export interface EvaluationResult {
  status: DecisionStatus;
  outcome: Outcome | null;
  missing_fields: string[];
  reason_codes: string[];
  flags: string[];
  rule_results: RuleResult[];
  citations: string[];
  calculations: Record<string, string | null>;
  eligible_principal: string | null;
  borrowing_capacity: string | null;
  annual_rate: string | null;
  tenure_months: number | null;
  emi: string | null;
  processing_fee: string | null;
}

export interface Clause {
  id: string;
  section: string;
  page: number;
  title: string;
  text: string;
}

export interface DecisionSnapshot {
  engine_version: string;
  evaluated_at: string;
  as_of: string;
  application_id: string;
  input: ApplicantInput;
  input_provenance: { source: string; verified: boolean };
  policy: {
    version_id?: string;
    policy_code?: string;
    version?: string;
    lender_name?: string;
    content_sha256?: string;
    synthetic?: boolean;
    source_document?: string;
  };
  clauses: Clause[];
  result: EvaluationResult;
}

export interface Decision {
  id: string;
  application_id: string;
  status: DecisionStatus;
  outcome: Outcome | null;
  eligible_principal: string | null;
  engine_version: string;
  policy_version_id: string | null;
  result_sha256: string;
  evaluated_at: string;
  snapshot: DecisionSnapshot;
}

export interface Replay {
  decision_id: string;
  reproducible: boolean | null;
  policy_unchanged?: boolean;
  engine_version_recorded?: string;
  engine_version_current?: string;
  recorded_result_sha256?: string;
  replayed_result_sha256?: string;
  reason?: string;
}

export interface Explanation {
  id: string;
  decision_id: string;
  source: "ai" | "template";
  model: string | null;
  fallback_reason: string | null;
  created_at: string;
  content: {
    outcome: string;
    summary: string;
    points: { text: string; citations: string[] }[];
  };
}

export interface VehiclePrice {
  region: string;
  currency: string;
  ex_showroom: string;
  registration: string | null;
  insurance: string | null;
  other_charges: string | null;
  on_road: string | null;
  on_road_complete: boolean;
  price_date: string;
  source: string;
}

export interface Vehicle {
  id: string;
  make: string;
  model: string;
  variant: string;
  body_type: BodyType;
  fuel_type: FuelType;
  category: string;
  transmission: string;
  seating: number;
  specs: Record<string, string | number>;
  source: string;
  source_ref: string;
  prices: VehiclePrice[];
}

export type AssessmentStatus =
  | "AFFORDABLE"
  | "NOT_AFFORDABLE"
  | "UNVERIFIED"
  | "NOT_ELIGIBLE";

export interface VehicleAssessmentItem {
  vehicle: Pick<
    Vehicle,
    | "id"
    | "make"
    | "model"
    | "variant"
    | "body_type"
    | "fuel_type"
    | "seating"
    | "transmission"
  >;
  assessment: {
    vehicle_id: string;
    status: AssessmentStatus;
    reasons: string[];
    citations: string[];
    values: Record<string, string | null | undefined>;
  };
}

export interface AffordableVehicles {
  decision_id: string;
  region: string;
  as_of: string;
  basis: string;
  counts: Partial<Record<AssessmentStatus, number>>;
  items: VehicleAssessmentItem[];
}

export interface PolicySummary {
  id: string;
  policy_code: string;
  version: string;
  product: string;
  status: "DRAFT" | "PUBLISHED" | "RETIRED";
  effective_from: string;
  effective_to: string | null;
  content_sha256: string;
  created_by: string;
  created_at: string;
  published_by: string | null;
  published_at: string | null;
}

export interface PolicyDetail extends PolicySummary {
  source_document_id?: string | null;
  document: {
    lender_name: string;
    currency: string;
    jurisdiction: string;
    source_document: string;
    synthetic: boolean;
    clauses: Clause[];
    rules: Record<
      string,
      (Record<string, unknown> & { clause: string }) | null
    >;
  };
}

export type DocumentStatus =
  | "UPLOADED"
  | "PROCESSING"
  | "TEXT_FAILED"
  | "TEXT_EXTRACTED"
  | "EXTRACTION_FAILED"
  | "DRAFT_EXTRACTED"
  | "DRAFT_CREATED";

export interface PolicySourceDocument {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  status: DocumentStatus;
  text_version: number;
  page_count: number | null;
  ocr_model: string | null;
  error: string | null;
  extraction_model: string | null;
  policy_version_id: string | null;
  uploaded_by: string;
  created_at: string;
  updated_at: string;
}

export interface ReviewProblem {
  loc: string;
  msg: string;
}

export interface PolicyDocumentDetail extends PolicySourceDocument {
  pages: { page: number; text: string }[];
  extraction: Record<string, unknown> | null;
  extraction_problems: ReviewProblem[];
}

export interface DocumentSearch {
  document_id: string;
  text_version: number;
  query: string;
  items: {
    page: number;
    seq: number;
    section: string | null;
    text: string;
    score: number;
  }[];
}

export interface Dashboard {
  applications_total: number;
  approved: number;
  rejected: number;
  incomplete: number;
  needs_review: number;
  pending_officer_review: number;
  officer_approved: number;
  docs_requested: number;
  approval_rate: number;
  total_eligible_principal: string;
  average_eligible_principal: string;
  vehicles_in_catalogue: number;
  published_policies: number;
  series: {
    days: string[];
    applications: number[];
    decisions: number[];
    approved: number[];
    rejected: number[];
    incomplete: number[];
    needs_review: number[];
  };
}

export interface AuditEvent {
  id: string;
  actor_user_id: string;
  action: string;
  entity_type: string;
  entity_id: string;
  correlation_id: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface TenantSettings {
  tenant_id: string;
  tenant_name: string;
  brand_name: string | null;
  logo_url: string | null;
  primary_color: string | null;
  support_email: string | null;
  support_phone: string | null;
  website_url: string | null;
  grievance_officer_name: string | null;
  grievance_officer_email: string | null;
  grievance_officer_phone: string | null;
  cooling_off_days: number;
  regulatory_entity: string | null;
  staff_oidc_issuer: string | null;
  staff_oidc_audience: string | null;
  staff_oidc_jwks_url: string | null;
  staff_oidc_token_use: string | null;
  staff_oidc_required_scope: string | null;
  updated_at: string | null;
}

export interface StaffUser {
  user_id: string;
  email: string;
  display_name: string;
  roles: Role[];
  identities: { issuer: string; subject: string }[];
}

export interface Integration {
  kind: string;
  configured: boolean;
  providers: string[];
  provider?: string;
  mode?: "sandbox" | "live";
  config?: Record<string, string | number | boolean>;
  has_secret?: boolean;
  enabled?: boolean;
  updated_by?: string;
  updated_at?: string;
}

export interface DataRequest {
  id: string;
  user_id: string;
  kind: "ERASURE" | "ACCESS";
  status: string;
  reason: string | null;
  resolution_note: string | null;
  resolved_by: string | null;
  created_at: string;
  resolved_at: string | null;
  legal_hold?: boolean;
}

export interface PlatformTenant {
  id: string;
  name: string;
  status: "ACTIVE" | "SUSPENDED";
  currency: string;
  jurisdiction: string;
  default_product: string;
  created_at: string;
  staff_users: number;
  customers: number;
  sso_configured: boolean;
  admin_user_id?: string;
  draft_policy_version_id?: string | null;
}

export interface ModelVersionSummary {
  id: string;
  name: string;
  version: string;
  status: string;
  dataset_sha256: string;
  artifact_sha256: string | null;
  error: string | null;
  created_by: string;
  created_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  activated_at: string | null;
  algorithm: string | null;
  test_metrics: Record<string, number> | null;
  warnings: string[];
}

export interface FairnessResult {
  groups: {
    group: string;
    n: number;
    predicted_approval_rate: number;
    actual_approval_rate: number;
    true_positive_rate: number | null;
    false_positive_rate: number | null;
  }[];
  disparate_impact_ratio: number | null;
  equal_opportunity_gap: number | null;
  passes_four_fifths_rule: boolean;
}

export interface ModelVersionDetail extends ModelVersionSummary {
  card: Record<string, unknown> | null;
  report: {
    data_quality: Record<string, unknown>;
    discrimination: Record<string, number>;
    calibration: {
      bins: { bin: string; n: number; mean_predicted: number; observed_rate: number }[];
      expected_calibration_error: number;
    };
    fairness: Record<string, FairnessResult>;
    recommended_threshold: number;
    warnings: string[];
  } | null;
}

export interface ModelMonitoring {
  model_version_id: string;
  window_days: number;
  applications: number;
  decisions: number;
  approval_rate: number | null;
  training_approval_rate: number | null;
  drift: {
    status: string;
    max_psi: number | null;
    features: Record<string, { psi: number; level: string }>;
  };
}

export interface Verification {
  id: string;
  application_id: string;
  kind: "BUREAU" | "KYC" | "INCOME";
  provider: string;
  mode: string;
  status: string;
  reference: string | null;
  result: Record<string, unknown>;
  created_by: string;
  created_at: string;
}

export interface LoanContract {
  id: string;
  application_id: string;
  decision_id: string;
  agreement_sha256: string;
  esign_status: string;
  esign_provider: string | null;
  esign_reference: string | null;
  esign_url: string | null;
  signed_at: string | null;
  mandate_status: string;
  mandate_provider: string | null;
  mandate_reference: string | null;
  mandate_url: string | null;
  mandate_at: string | null;
  disbursement_status: string;
  disbursement_reference: string | null;
  disbursed_at: string | null;
  kfs?: Record<string, unknown>;
}
