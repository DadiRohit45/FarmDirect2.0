-- ============================================================================
-- FarmDirect 2.0 — Migration 04: Forward-Fix Policy & Trigger Template
-- Target Database: Supabase PostgreSQL (Cloud / Staging / Local)
-- Governance Directive: NEVER Disable Row-Level Security during a Hotfix.
-- Usage: Copy and specialize this template to apply scoped security corrections.
-- ============================================================================

BEGIN;

-- 1. Assert Predecessor Migration
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM public.schema_migrations WHERE version = '03_data_archive_and_cleanup'
  ) THEN
    RAISE EXCEPTION 'Predecessor migration 03_data_archive_and_cleanup must be present before applying forward-fixes.';
  END IF;
END $$;

-- 2. Scoped Policy Replacement (Correct PostgreSQL Syntax)
-- PostgreSQL does NOT support CREATE OR REPLACE POLICY.
-- The approved atomic pattern is: DROP POLICY IF EXISTS followed by CREATE POLICY in the same transaction.

DROP POLICY IF EXISTS "orders_update_scoped" ON public.orders;

CREATE POLICY "orders_update_scoped"
ON public.orders FOR UPDATE
TO authenticated
USING (
  -- Scoped access boundaries
  (buyer_id = auth.uid() AND status = 'pending')
  OR (farmer_user_id = auth.uid() AND public.current_user_role() = 'farmer' AND status = 'pending')
  OR (public.current_user_role() = 'kirana' AND zone_id = public.current_user_zone() AND status = 'dispatched')
  OR public.is_admin()
)
WITH CHECK (
  -- Valid destination states
  (buyer_id = auth.uid() AND status = 'cancelled')
  OR (farmer_user_id = auth.uid() AND public.current_user_role() = 'farmer' AND status = 'dispatched')
  OR (public.current_user_role() = 'kirana' AND zone_id = public.current_user_zone() AND status = 'delivered')
  OR public.is_admin()
);

-- 3. Record Forward-Fix in Ledger
INSERT INTO public.schema_migrations (version, name, applied_at, checksum, description)
VALUES (
  '04_forward_fix_policy_template',
  'Forward-Fix Template & Scoped Policy Replacement',
  now(),
  'sha256:04_forward_fix_template',
  'Demonstrates atomic DROP POLICY / CREATE POLICY pattern without ever disabling RLS.'
)
ON CONFLICT (version) DO UPDATE 
  SET applied_at = now(), checksum = EXCLUDED.checksum, description = EXCLUDED.description;

COMMIT;

