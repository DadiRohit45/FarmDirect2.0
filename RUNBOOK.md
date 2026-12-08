# =========================================================================
# FarmDirect 2.0 — Production Operations & Security Runbook
# =========================================================================

## 1. Required Environment Variables

| Variable | Target | Description |
| :--- | :--- | :--- |
| `DJANGO_SECRET_KEY` | Render (Backend) | Strong 50+ character random secret for Django sessions and security tokens. |
| `OTP_HMAC_SECRET` | Render (Backend) | 32+ byte random secret for HMAC-SHA256 OTP hashing. Never share with frontend. |
| `SUPABASE_JWT_SECRET` | Render (Backend) | Supabase project JWT signing secret for verifying client Bearer tokens. |
| `SUPABASE_SERVICE_ROLE_KEY`| Render (Backend) | Privileged service key for executing atomic settlement RPCs and directory queries. |
| `SUPABASE_KEY` | Render & Vercel | Public anon key for unprivileged read-only catalog access. |
| `SUPABASE_URL` | Render & Vercel | Supabase Cloud project URL (`https://<project-ref>.supabase.co`). |
| `VITE_DJANGO_API_URL` | Vercel (Frontend) | URL of deployed backend (`https://farmdirect-backend.onrender.com`). Must use HTTPS. |

---

## 2. Database Migration Deployment Procedure

1. Log into your **Supabase Cloud Dashboard**.
2. Navigate to **SQL Editor**.
3. Open and run `supabase/migrations/07_hardened_security_and_privileges.sql`.
4. Open and run `sql/verify_security.sql`. Confirm all returned rows report `PASS`.

---

## 3. Secret Rotation Procedures

### Rotating `OTP_HMAC_SECRET`
- *Impact:* Active unverified pickup OTPs generated before rotation will fail verification.
- *Procedure:*
  1. Coordinate rotation during off-peak depot hours (e.g., 23:00 - 05:00 IST).
  2. Generate a new 32-byte secret (`python -c "import secrets; print(secrets.token_hex(32))"`).
  3. Update `OTP_HMAC_SECRET` in Render.
  4. Redeploy Django backend.
  5. Any customer at depot with an older OTP can request a 1-click reissue via `POST /api/orders/<id>/reissue-otp/`.

### Rotating `SUPABASE_JWT_SECRET`
- *Procedure:*
  1. Rotate JWT secret in Supabase Dashboard (Settings -> API -> JWT Settings).
  2. Immediately update `SUPABASE_JWT_SECRET` in Render environment variables.
  3. Trigger zero-downtime redeploy on Render.
  4. Active users will be prompted to re-login upon token expiration.

---

## 4. Suspected Leak Response Plan

If any service-role key, JWT secret, or API token is suspected of compromise:
1. **Revoke & Invalidate:**
   - In Supabase Dashboard, rotate the `service_role` secret and `anon` key immediately.
   - Any leaked JWT secret must be regenerated under API settings.
2. **Purge Git History (if committed):**
   - Use `git filter-repo` or BFG Repo-Cleaner to permanently scrub leaked credentials from git tree and commit history.
   - Force-push scrubbed branches and invalidate all old personal access tokens.
3. **Database Security Audit:**
   - Run `sql/verify_security.sql` to verify RLS policies and table permissions are intact.
   - Inspect PostgreSQL query logs for anomalous queries.
