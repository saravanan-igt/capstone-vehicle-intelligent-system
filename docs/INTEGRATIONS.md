# Integration contract for lender-hosted provider adapters

Each lender connects its own provider accounts on **Administration → Integrations**. Two kinds of provider are
supported for every capability:

- **sandbox**: deterministic simulated responses for UAT. Refused when `APP_ENV=production`.
- **http**: the platform calls the lender's **integration layer**, a small service the lender (or a systems
  integrator) runs in front of its real vendors: CIBIL/Experian, the PAN/KYC registry, an Account Aggregator,
  an Aadhaar e-Sign provider, an e-NACH sponsor bank and an SMS gateway.

Email may also use `smtp`, and malware scanning may use `clamav` (clamd `INSTREAM` over TCP).

## Transport and authentication

- `POST {url}/{path}` with a JSON body. In live mode the URL must be `https://`.
- Headers:
  - `Authorization: Bearer <secret>`: the secret stored (encrypted) for the integration.
  - `X-VLA-Timestamp: <unix seconds>`
  - `X-VLA-Signature: sha256=<hex HMAC-SHA256(secret, timestamp + "." + raw_body)>`
- Reject requests whose timestamp is more than 5 minutes old, and compare signatures in constant time.
- Respond with JSON and HTTP 2xx. Any other status, a timeout (`timeout_seconds`, default 20) or a non-JSON body
  is treated as a provider failure (`502 INTEGRATION_FAILED`). The platform never falls back to simulated data.

## Endpoints

| Path                   | Request                                                                                             | Response                                                                                                                    |
| ---------------------- | --------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `bureau/report`        | `{pan, name, consent_reference}`                                                                    | `{score (300-900), bureau, active_loans, monthly_obligations, report_id}`                                                   |
| `kyc/pan`              | `{pan, name, dob}`                                                                                  | `{status: VERIFIED or MISMATCH, name_on_record, reference}`                                                                 |
| `income/verify`        | `{application_reference, consent_reference, declared_monthly_income}`                               | `{verified_monthly_income, months_analysed, reference}`                                                                     |
| `esign/requests`       | `{contract_reference, document_sha256, signer: {name, email}, callback_url}`                        | `{reference, signing_url}`                                                                                                  |
| `enach/mandates`       | `{contract_reference, max_amount, frequency: "monthly", customer: {name, email}, callback_url}`     | `{reference, authorisation_url}`                                                                                            |
| `notifications`        | `{channel: email or sms, to, subject, body}`                                                        | `{reference}`                                                                                                               |
| `messages` (`whatsapp`)| `{to, body}`                                                                                        | `{reference}`                                                                                                               |
| `leads` (`crm_webhook`)| `{event: "lead.prequalified", lead_id, tenant_id, buyer, prequalification, deal_jacket}`            | `{id or reference}`                                                                                                         |
| `scan`                 | `{content_base64, sha256}`                                                                          | `{clean: true or false, signature}`                                                                                         |

`consent_reference` is the id of the customer's recorded consent. Keep it with the bureau enquiry or the Account
Aggregator consent artefact for audit.

## Callbacks (e-Sign and e-NACH)

When a signature or mandate completes, the integration layer calls the public API:

```
POST {API_PUBLIC_URL}/v1/webhooks/{tenant_id}/esign    (or /enach)
X-VLA-Timestamp / X-VLA-Signature   signed with the same integration secret as above
{"reference": "<reference from the start call>", "status": "SIGNED" | "FAILED" | "ACTIVE" | "PENDING", "event_id": "..."}
```

Transitions only move forward and repeated deliveries are idempotent. When the agreement is `SIGNED`, the platform
starts the e-NACH mandate. When the mandate is `ACTIVE`, the loan becomes `READY` for disbursement. A loan officer
then records the disbursement reference (UTR or LMS id).

The webhook path must be reachable from the provider. Expose `/v1/webhooks/*` on the public ingress; every other
API route is reachable only through the BFFs.
