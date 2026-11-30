# Running the platform for real lenders

This guide is for the **vendor** that hosts the platform and onboards lenders. Each lender is the regulated
entity: it holds the lending licence, the credit-bureau membership, the vendor contracts and the borrower
relationship. The platform gives each lender an isolated tenant with its own policies, credit-risk model,
staff sign-in, provider credentials, branding and statutory disclosures.

## 1. What the platform provides

| Area                     | Capability                                                                                                                                                                                                                                                      | Where                                                                                          |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| Lender onboarding        | Platform operators provision and suspend lenders. Each lender gets an admin, default disclosures and an optional starter draft policy. Operators hold no access to lender data.                                                                                 | Dashboard → Platform → Lenders; `POST /v1/platform/tenants`                                    |
| Staff identity           | The platform IdP plus **each lender's own OIDC IdP**. Tokens from a lender's IdP are confined to that lender. Staff, roles (loan officer, policy admin, model-risk officer, tenant admin) and SSO links are managed by the lender.                                | Administration → Settings / Staff & roles                                                      |
| Borrower identity        | Email one-time passcode. Only salted hashes of codes and tokens are stored; attempts are rate-limited and lock out; sessions are server-side and revocable. Staff accounts cannot use it.                                                                       | Customer portal; `POST /v1/customer-auth/*`                                                    |
| Consent                  | Versioned consent texts (data processing, bureau pull, KYC, income verification, communications). Each consent is recorded against the exact text hash. Consent can be withdrawn, and the API enforces it (HTTP 428).                                          | `GET /v1/consent-texts`, `POST /v1/consents`                                                   |
| Disclosures              | Key Fact Statement with an APR computed by IRR on the actual cash flows, a full repayment schedule, the cooling-off period and the grievance officer.                                                                                                           | `GET /v1/decisions/{id}/kfs[?format=html]`                                                     |
| Verification             | Credit bureau, PAN KYC and Account Aggregator income checks through the lender's providers. Verified values replace self-declared ones, always taking the less favourable value. Officers cannot sanction without bureau and KYC checks (outside development). | `POST /v1/applications/{id}/verifications/*`                                                   |
| Post-sanction            | KFS and agreement issued, then e-sign, then e-NACH mandate, then ready to disburse, then disbursed. Provider callbacks arrive on HMAC-signed webhooks. The borrower is notified at each step.                                                                    | `POST /v1/applications/{id}/contract`, `/v1/webhooks/{tenant}/{kind}`                          |
| Lender-owned risk models | The lender uploads its repayment history and the platform trains a model in the background. The validation report covers discrimination, calibration, fairness by segment (four-fifths rule) and data quality. A different person must approve it before activation. Drift is monitored by PSI. | Risk & policy → Risk models; `/v1/models/*`                                                    |
| Data protection          | AES-256-GCM application-level encryption of applicant inputs, decisions, notes, provider payloads, integration secrets and every stored document, with key rotation. Personal data is redacted from logs. S3 storage uses SSE-KMS.                              | `DATA_ENCRYPTION_KEYS`, `python -m app.ops.rekey`                                              |
| Data-subject rights      | Self-service data export. Erasure requests go through the lender's privacy queue, with a legal hold for sanctioned loans. A retention job erases approved requests and purges unsanctioned applications after N days.                                          | `/v1/me/export`, `/v1/me/data-requests`, `python -m app.ops.retention run`                     |
| Uploads                  | Content-type sniffing plus malware scanning (ClamAV or HTTP). Uploads fail closed if the scanner is down.                                                                                                                                                      | `CLAMAV_HOST` or the lender's `malware_scan` integration                                       |
| Real-time                | Server-Sent Events push queue changes to the dashboard, falling back to polling. Streams re-authenticate every 10 minutes.                                                                                                                                      | `GET /v1/events/stream`                                                                        |
| Global SaaS Widget       | 5-minute `<script>` embeddable Hybrid UI widget with live sliders, white-label branding, custom domain CORS allowlists, GDPR/CCPA/PDPL soft-prequal consent, and WhatsApp continuation links/tokens.                                                             | `/embed/{widget_key}`, `/v1/widget/{widget_key}/*`                                             |
| Global Financing & Rescue| Deterministic `Decimal` engines for UK PCP/HP, UAE Islamic Murabaha, Australia Chattel & Novated Lease, EV True Monthly Cost offset, 3-path Approval-Rescue Simulator, Multi-Lender Broker Matrix, No-Code Rate-Sheet Builder, Beat My Quote, and Zero-PII Deal Jacket. | Dashboard → AI Financing Copilot (`/advisor`); `/v1/saas/*`                                    |
| CRM & SaaS Billing       | HMAC-signed CRM lead webhooks (`crm_webhook`), WhatsApp Business handoff (`whatsapp`), and Merchant-of-Record global VAT/GST subscription checkout + signed webhooks (`billing_mor` for Paddle / Lemon Squeezy).                                                 | Dashboard → Widget Leads (`/leads`), Settings & Integrations; `/v1/saas/webhooks/{tenant}/billing` |
| Hardening                | Startup guard for staging and production. Per-client and auth-endpoint rate limits. CSP, HSTS and frame-deny headers. Secrets can be mounted as files (`*_FILE`). API docs are disabled in production.                                                         | `app/config.py`, `app/main.py`, `frontend/next.config.ts`                                      |

## 2. Production configuration

`APP_ENV=production` refuses to start unless all of these hold:

- `AUTH_MODE=oidc`
- a random `DEV_BFF_SHARED_SECRET` of at least 32 characters
- `DATA_ENCRYPTION_KEYS` set
- PostgreSQL in place of SQLite
- `STORAGE_BACKEND=s3`
- an `https://` `API_PUBLIC_URL`
- `SEED_ON_STARTUP=false`

Use `APP_ENV=staging` for UAT: it enforces the same rules except S3 and seeding, and it allows sandbox providers.

```powershell
# Encryption key (store it in your secrets manager; mount as DATA_ENCRYPTION_KEYS_FILE)
python -c "import base64,os;print('k1:'+base64.b64encode(os.urandom(32)).decode())"
```

Recommended topology: [docker-compose.full.yml](../docker-compose.full.yml) for UAT, and Kubernetes or ECS for
production. That means:

- PostgreSQL with RLS (the API runs as `vla_app`)
- separate Redis instances for cache/rate limits and for the queue
- the BullMQ worker
- S3 with a KMS key
- ClamAV
- an SMTP or SMS provider

Expose only the BFFs (Next.js, Streamlit) and `/v1/webhooks/*` publicly. Run uvicorn with
`--proxy-headers --forwarded-allow-ips=<ingress CIDR>` so rate limits see real client IPs.

### Scheduled jobs (run as the database owner role)

| Job               | Command                                       | Schedule                      |
| ----------------- | --------------------------------------------- | ----------------------------- |
| Retention/erasure | `python -m app.ops.retention run`             | Daily                         |
| Key rotation      | `python -m app.ops.rekey` (after adding a key) | On rotation (e.g. yearly)     |
| Backups           | RDS snapshots + PITR, S3 versioning           | Continuous                    |

Kubernetes CronJob sketch:

```yaml
apiVersion: batch/v1
kind: CronJob
metadata: { name: retention }
spec:
  schedule: "30 2 * * *"
  concurrencyPolicy: Forbid
  jobTemplate:
    spec:
      template:
        spec:
          restartPolicy: OnFailure
          containers:
            - name: retention
              image: vla-api
              command: ["python", "-m", "app.ops.retention", "run"]
              envFrom: [{ configMapRef: { name: vla-config } }]
              env:
                - { name: DATABASE_ADMIN_URL_FILE, value: /run/secrets/db-owner-url }
                - { name: DATA_ENCRYPTION_KEYS_FILE, value: /run/secrets/data-keys }
```

### First-time setup

1. Bootstrap the vendor's operator account:
   `python -m app.ops.tenants bootstrap-platform-admin --email ops@vendor.com --name "Ops" --issuer <vendor IdP> --subject <sub>`
2. Sign in to the dashboard and go to **Platform → Lenders → Onboard lender**.
3. The lender's tenant admin then works through these in order:
   1. **Settings**: branding, regulated entity, grievance officer, cooling-off period, its own SSO issuer.
   2. **Staff & roles**: invite staff and link each person's IdP subject.
   3. **Integrations**: bureau, KYC, income, e-Sign, e-NACH, email and malware scanning, first in sandbox mode for UAT, then live.
   4. **Policies**: review, edit and publish the starter draft (or upload the scanned credit policy).
   5. **Risk models**: upload repayment history, train, and have the model-risk officer approve and activate.
4. Deploy a customer portal per lender with `LENDER_TENANT_ID=<tenant>` (white-label), or one shared portal with a
   lender picker.

## 3. What the code cannot do for you

Lenders' vendor due diligence (RBI Master Direction on outsourcing of IT services) will ask for evidence that only
your organisation can produce:

- **Security assurance:** an independent VAPT (penetration test) report on the deployed environment, and SOC 2
  Type II or ISO 27001 certification.
- **Data residency and continuity:** hosting in India (e.g. AWS `ap-south-1`), a tested backup/restore and DR
  plan, and RTO/RPO commitments in the SLA.
- **Contracts:** a data processing agreement, audit and inspection rights for the lender and the RBI, breach
  notification timelines, and sub-processor disclosure (cloud provider, Gemini if enabled).
- **Legal review:** the lender's counsel must approve the consent texts (`app/domain/consent.py`), the KFS layout
  and the loan agreement template (`app/application/contracts.py`). They are versioned, and changing a consent
  text needs a new version.
- **Model governance:** the lender's model-risk function signs off its own models. The validation report supports
  that review but does not replace it. The bundled baseline model is trained on synthetic data and should be
  disabled (`ALLOW_BASELINE_MODEL=false`) once a lender has an approved model.
- **Provider contracts and integration layer:** each lender's bureau membership, KYC/AA/e-Sign/e-NACH accounts,
  and the small integration service that implements [INTEGRATIONS.md](INTEGRATIONS.md) for those vendors.
- **Load and resilience testing** of the production topology at the lender's expected volumes.
