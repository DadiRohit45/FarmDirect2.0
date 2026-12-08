-- ============================================================================
-- FarmDirect 2.0 — Migration 03: Data Archive & Plaintext Password Elimination
-- Target Database: Supabase PostgreSQL (Cloud / Staging / Local)
-- Mode: Transaction-Safe, Verification-First Quarantine & Schema Hardening
-- ============================================================================

BEGIN;

-- 1. Verify Predecessor Migration
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM public.schema_migrations WHERE version = '02_rls_and_permissions'
  ) THEN
    RAISE EXCEPTION 'Migration sequence error: 02_rls_and_permissions must be applied before 03_data_archive_and_cleanup.';
  END IF;
END $$;

DO $$
DECLARE
  v_demo_count integer;
  v_archived_demo_count integer;
BEGIN
  -- --------------------------------------------------------------------------
  -- STEP 1: Archive Historical Prototype Demo Profiles (Excluding Passwords!)
  -- --------------------------------------------------------------------------
  INSERT INTO public.profiles_archive_demo (id, email, phone, full_name, role, detail, archive_reason)
  SELECT 
    p.id,
    p.email,
    p.phone,
    p.full_name,
    p.role,
    p.detail,
    'Historical prototype demo profile (pre-seeded October 2026 fixture)'
  FROM public.profiles p
  WHERE lower(trim(p.email)) IN (
    'ramesh.farmer@farmdirect.in',
    'purchase@novotelvizag.com',
    'suresh.kirana@vizaghub.in',
    'ananya.vizag@gmail.com'
  )
  ON CONFLICT (id) DO NOTHING;

  -- Rigorous content-level verification: Assert EVERY demo profile exists in archive before source deletion
  IF EXISTS (
    SELECT 1 FROM public.profiles p
    WHERE lower(trim(p.email)) IN (
      'ramesh.farmer@farmdirect.in',
      'purchase@novotelvizag.com',
      'suresh.kirana@vizaghub.in',
      'ananya.vizag@gmail.com'
    )
    AND NOT EXISTS (
      SELECT 1 FROM public.profiles_archive_demo a 
      WHERE a.id = p.id AND lower(trim(a.email)) = lower(trim(p.email))
    )
  ) THEN
    RAISE EXCEPTION 'Archive verification failed: One or more demo profiles were not copied into profiles_archive_demo.';
  END IF;

  -- Delete verified quarantined demo profiles
  DELETE FROM public.profiles 
  WHERE lower(trim(email)) IN (
    'ramesh.farmer@farmdirect.in',
    'purchase@novotelvizag.com',
    'suresh.kirana@vizaghub.in',
    'ananya.vizag@gmail.com'
  );

  -- --------------------------------------------------------------------------
  -- STEP 2: Archive Historical Prototype & Orphaned Orders
  -- --------------------------------------------------------------------------
  -- A. Archive prototype demo order for ananya.vizag@gmail.com
  INSERT INTO public.orders_archive_demo (id, buyer_name, buyer_email, role, crop_name, quantity_kg, zone_id, status, total_price, created_at, archive_reason)
  SELECT 
    o.id,
    o.buyer_name,
    o.buyer_email,
    o.role,
    o.crop_name,
    o.quantity_kg,
    o.zone_id,
    o.status,
    o.total_price,
    o.created_at,
    'Demo order placed during prototype testing'
  FROM public.orders o
  WHERE o.id = '2e9b3845-9b29-4ef0-9b10-f53a7d492e76'
  ON CONFLICT (id) DO NOTHING;

  -- Assert copied record exists in archive before deleting source
  IF NOT EXISTS (
    SELECT 1 FROM public.orders_archive_demo WHERE id = '2e9b3845-9b29-4ef0-9b10-f53a7d492e76'
  ) THEN
    RAISE EXCEPTION 'Archive verification failed: Demo order 2e9b3845-9b29-4ef0-9b10-f53a7d492e76 was not archived.';
  END IF;

  DELETE FROM public.orders WHERE id = '2e9b3845-9b29-4ef0-9b10-f53a7d492e76';

  -- B. Archive orphaned order referencing non-existent pooja.bulk@farmdirect.in
  INSERT INTO public.orders_archive_orphaned (id, buyer_name, buyer_email, role, crop_name, quantity_kg, zone_id, status, total_price, created_at, archive_reason)
  SELECT 
    o.id,
    o.buyer_name,
    o.buyer_email,
    o.role,
    o.crop_name,
    o.quantity_kg,
    o.zone_id,
    o.status,
    o.total_price,
    o.created_at,
    'Orphaned order: buyer email pooja.bulk@farmdirect.in has no registered profile'
  FROM public.orders o
  WHERE o.id = '322d3e00-aff1-49d5-8ad9-203d06cb8fb5'
  ON CONFLICT (id) DO NOTHING;

  -- Assert copied record exists in archive before deleting source
  IF NOT EXISTS (
    SELECT 1 FROM public.orders_archive_orphaned WHERE id = '322d3e00-aff1-49d5-8ad9-203d06cb8fb5'
  ) THEN
    RAISE EXCEPTION 'Archive verification failed: Orphaned order 322d3e00-aff1-49d5-8ad9-203d06cb8fb5 was not archived.';
  END IF;

  DELETE FROM public.orders WHERE id = '322d3e00-aff1-49d5-8ad9-203d06cb8fb5';

  -- --------------------------------------------------------------------------
  -- STEP 3: Map Legitimate User Account & Active Orders
  -- --------------------------------------------------------------------------
  -- Map buyer_id on active legitimate order b0052884-c320-4153-8a24-ea6ec21cdb1a to rohitdadi45@gmail.com
  UPDATE public.orders o
  SET buyer_id = p.id::uuid
  FROM public.profiles p
  WHERE o.id = 'b0052884-c320-4153-8a24-ea6ec21cdb1a'
    AND lower(trim(o.buyer_email)) = lower(trim(p.email))
    AND p.id ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$';

  -- --------------------------------------------------------------------------
  -- STEP 4: Permanent Elimination of Plaintext Password Storage (CWE-256)
  -- --------------------------------------------------------------------------
  IF EXISTS (
    SELECT 1 FROM information_schema.columns 
    WHERE table_schema = 'public' AND table_name = 'profiles' AND column_name = 'password'
  ) THEN
    ALTER TABLE public.profiles DROP COLUMN password;
  END IF;

  -- Deprecate temp_passwords with RESTRICT (check foreign keys first)
  IF EXISTS (
    SELECT 1 FROM information_schema.table_constraints tc
    JOIN information_schema.referential_constraints rc ON tc.constraint_name = rc.constraint_name
    WHERE tc.table_name = 'temp_passwords'
  ) THEN
    RAISE EXCEPTION 'Safety check failed: temp_passwords has active foreign key dependencies.';
  END IF;
  
  DROP TABLE IF EXISTS public.temp_passwords RESTRICT;

  -- --------------------------------------------------------------------------
  -- STEP 5: Final Integrity Invariant Assertions
  -- --------------------------------------------------------------------------
  -- 1. Assert rohitdadi45@gmail.com is preserved
  IF NOT EXISTS (
    SELECT 1 FROM public.profiles WHERE lower(trim(email)) = 'rohitdadi45@gmail.com'
  ) THEN
    RAISE EXCEPTION 'Data integrity violation: Legitimate user rohitdadi45@gmail.com was removed.';
  END IF;

  -- 2. Assert fabb7654321@gmail.com is preserved
  IF NOT EXISTS (
    SELECT 1 FROM public.profiles WHERE lower(trim(email)) = 'fabb7654321@gmail.com'
  ) THEN
    RAISE EXCEPTION 'Data integrity violation: Legitimate user fabb7654321@gmail.com was removed.';
  END IF;

  -- 3. Assert legitimate order b0052884-c320-4153-8a24-ea6ec21cdb1a is preserved with ₹9,000 total
  IF NOT EXISTS (
    SELECT 1 FROM public.orders 
    WHERE id = 'b0052884-c320-4153-8a24-ea6ec21cdb1a' 
      AND total_price = 9000.00
  ) THEN
    RAISE EXCEPTION 'Data integrity violation: Legitimate order b0052884-c320-4153-8a24-ea6ec21cdb1a was corrupted or removed.';
  END IF;

  -- 4. Assert products catalog is intact (10 products)
  IF (SELECT count(*) FROM public.products) < 10 THEN
    RAISE EXCEPTION 'Data integrity violation: Products catalog count is less than 10.';
  END IF;

  -- 5. Assert all 7 corridor zones are intact
  IF (SELECT count(*) FROM public.zones) < 7 THEN
    RAISE EXCEPTION 'Data integrity violation: Corridor zones count is less than 7.';
  END IF;

END $$;

-- 6. Record Migration in Ledger at the END
INSERT INTO public.schema_migrations (version, name, applied_at, checksum, description)
VALUES (
  '03_data_archive_and_cleanup',
  'Data Archive & Credential Hardening',
  now(),
  'sha256:03_data_archive_cleanup_v2_hardened',
  'Quarantines prototype fixtures with content-level verification, safely eliminates plaintext passwords, and asserts preservation of legitimate users and orders.'
)
ON CONFLICT (version) DO UPDATE 
  SET applied_at = now(), checksum = EXCLUDED.checksum, description = EXCLUDED.description;

COMMIT;
