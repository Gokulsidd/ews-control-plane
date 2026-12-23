# Production Operations & Cutover Runbook — `ews-control-plane`

## 1. Pre-Deploy Security & Config Checklist
- [ ] `APP_ENV=production` and `AUTH_ALLOW_DEV_TOKENS=false` (app fails startup otherwise).
- [ ] `ENTRA_OPS_TENANT_ID` and `ENTRA_OPS_AUDIENCE` configured to XecTec corporate Entra App Registration.
- [ ] `ENVELOPE_ENCRYPTION_KEY` (32-byte base64) and `ENTITLEMENT_SIGNING_PRIVATE_KEY_PEM` (Ed25519 PEM) injected strictly from Cloud Secrets Manager (AWS Secrets Manager / Azure Key Vault / HashiCorp Vault).
- [ ] `DATA_PLANE_USE_MOCK=false`, `STRIPE_API_KEY` + `STRIPE_WEBHOOK_SECRET` configured, `TEMPORAL_ENABLED=true`.
- [ ] Managed PostgreSQL 16 Multi-AZ HA + PITR enabled; Redis HA enabled; S3 bucket SSE-KMS encrypted & private ACL.

## 2. Zero-Downtime Deployment Procedure
1. Run Alembic pre-deploy migration Job (`kubectl apply -f deploy/k8s/control-plane.yaml` migrate job) and verify exit 0.
2. Roll out `ews-control-plane-api` (rolling update with `/health/ready` readiness probe checking Postgres + Redis).
3. Roll out `ews-control-plane-outbox-relay` and `ews-control-plane-temporal-worker`.
4. Verify `GET /.well-known/ews-entitlement-jwks.json` returns active `kid` and `POST /api/v1/ops/audit-logs/verify-chain` returns `valid: true`.

## 3. Operational Playbooks & SLO Alerts
- **SLO Targets**: API p95 < 300ms, PLG provisioning p95 < 15s, Availability >= 99.95%.
- **Outbox DLQ Alert (`status = 'dead_letter' > 0`)**: Inspect `GET /api/v1/ops/outbox/events?status=dead_letter`, resolve NATS/network issue, reset status to `pending`, trigger `POST /api/v1/ops/outbox/relay`.
- **Ed25519 Key Rotation**: Generate new keypair with new `ENTITLEMENT_SIGNING_KID`, publish both old + new public keys in JWKS for 24h overlap window, rotate private key, retire old public key after 24h.
- **Compliance Audit Verification**: Run `POST /api/v1/ops/audit-logs/verify-chain` weekly via scheduled job; any `valid: false` triggers immediate Security Incident P1.
- **Strangler Frontend Cutover**: Flip `CONTROL_PLANE_API` in `EWS_Portal/public/config.json` and `ews-registration-admin/public/config.json` to production Control Plane URL; retire legacy `EWS.RegistrationAPI` and direct browser calls to `XT.OneDriveServices`.
