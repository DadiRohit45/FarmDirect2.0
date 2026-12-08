-- ============================================================================
-- FarmDirect 2.0 — Migration 05: Forward Security Fix: Registration Hardening, Atomic Inventory & Safe Legacy Account Linking
-- Target Database: Supabase PostgreSQL (Cloud / Staging / Local)
-- Security Advisory: CVE-FD20-2026-004 (Registration Privilege Escalation via User Metadata)
-- Security Advisory: CVE-FD20-2026-005 (Non-Atomic Inventory Reservation Race Condition)
-- ============================================================================

BEGIN;

-- 1. Assert Predecessor Migration
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM public.schema_migrations WHERE version IN ('03_data_archive_and_cleanup', '04_forward_fix_policy_template')
  ) THEN
    RAISE EXCEPTION 'Predecessor migration 03_data_archive_and_cleanup must be present before applying migration 05.';
  END IF;
END $$;

-- 2. Correct Registration Trigger: Eliminate Privilege Escalation & Legacy ID Crash
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger AS $$
DECLARE
  v_clean_email text;
  v_profile_count integer;
  v_existing_profile record;
BEGIN
  -- 1. Validate Auth UUID formatting with standard UUID regex
  IF new.id::text !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$' THEN
    RAISE EXCEPTION 'Invalid UUID format for Auth user: %', new.id;
  END IF;

  v_clean_email := lower(trim(new.email));

  -- 2. Match email to eligible profiles with ambiguity prevention
  SELECT count(*) INTO v_profile_count FROM public.profiles WHERE lower(trim(email)) = v_clean_email;

  IF v_profile_count > 1 THEN
    RAISE EXCEPTION 'Ambiguous account linking: Multiple profiles (%) exist for email %', v_profile_count, v_clean_email;
  ELSIF v_profile_count = 1 THEN
    -- 3. Require verified email confirmation before linking legacy profile
    IF new.email_confirmed_at IS NULL THEN
      RAISE EXCEPTION 'Account linking requires verified email confirmation. Please confirm your email before linking.';
    END IF;

    SELECT * INTO v_existing_profile FROM public.profiles WHERE lower(trim(email)) = v_clean_email;

    -- 4. Account Takeover Prevention:
    -- Verify existing profile is not already linked to a different active Auth user.
    -- Safely validate whether existing profile ID is a valid UUID before casting to ::uuid
    -- to prevent malformed or legacy non-UUID profile IDs (e.g. 'usr-1', 'farmer-legacy') from crashing registration.
    IF v_existing_profile.id IS NOT NULL 
       AND v_existing_profile.id <> new.id::text 
       AND v_existing_profile.id ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
       AND EXISTS (SELECT 1 FROM auth.users WHERE id = v_existing_profile.id::uuid) THEN
      RAISE EXCEPTION 'Account conflict: Profile is already registered and linked to an active identity.';
    END IF;

    -- Enable transaction-local account-linking authorization flag for protect_profile_columns()
    PERFORM set_config('farmdirect.linking_in_progress', 'true', true);

    -- Link the existing profile to the newly confirmed Auth account
    -- CRITICAL: Preserve existing verified role, name, phone, detail, and zone.
    -- NEVER overwrite role, assigned_zone_id, or identity from unverified registration metadata!
    UPDATE public.profiles
    SET id = new.id::text,
        updated_at = now()
    WHERE lower(trim(email)) = v_clean_email;

  ELSE
    -- 5. Insert fresh user profile:
    -- MANDATORY PRIVILEGE SEPARATION:
    -- Every public signup is strictly assigned the unprivileged 'consumer' role.
    -- Client-controlled 'role', 'assigned_zone_id', admin flags, or verification claims
    -- from raw_user_meta_data are STRICTLY IGNORED.
    -- Privileged roles (farmer, kirana, bulk, admin) and depot zones are ONLY granted
    -- through trusted backend admin operations, invitations, or verified approval workflows.
    INSERT INTO public.profiles (
      id,
      email,
      full_name,
      role,
      phone,
      detail,
      assigned_zone_id,
      created_at,
      updated_at
    )
    VALUES (
      new.id::text,
      v_clean_email,
      coalesce(new.raw_user_meta_data->>'full_name', ''),
      'consumer',    -- Strictly unprivileged consumer role
      new.raw_user_meta_data->>'phone',
      new.raw_user_meta_data->>'detail',
      NULL,          -- assigned_zone_id is strictly NULL on public registration
      now(),
      now()
    );
  END IF;

  RETURN new;
EXCEPTION
  WHEN OTHERS THEN
    -- Fail safely: rolling back the trigger also rolls back the auth.users insertion
    RAISE LOG 'Error in handle_new_user trigger: %', SQLERRM;
    RAISE;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp;

-- 3. Re-bind Trigger on auth.users
DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE FUNCTION public.handle_new_user();

-- 4. Idempotency Key Schema Extension on Orders
ALTER TABLE public.orders ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128) NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_idempotency_key 
  ON public.orders(idempotency_key) 
  WHERE idempotency_key IS NOT NULL;

-- 5. Atomic Inventory Reservation & Order Creation RPC Function
-- Prevents race conditions, double-allocation, and negative stock by executing inside a single DB transaction.
CREATE OR REPLACE FUNCTION public.reserve_inventory_and_create_order(
  p_product_id text,
  p_crop_name text,
  p_quantity_kg numeric,
  p_buyer_id text,
  p_buyer_name text,
  p_buyer_email text,
  p_role text,
  p_zone_id text,
  p_idempotency_key text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_product record;
  v_unit_price numeric;
  v_computed_total numeric;
  v_farmer_user_id text;
  v_new_stock numeric;
  v_order_id text;
  v_existing_order record;
BEGIN
  -- A. Numerical input validation
  IF p_quantity_kg IS NULL OR p_quantity_kg <= 0 THEN
    RAISE EXCEPTION 'quantity_kg must be a positive number greater than zero';
  END IF;

  -- B. Idempotency check: if an order with this idempotency key already exists, return it safely
  IF p_idempotency_key IS NOT NULL AND length(trim(p_idempotency_key)) > 0 THEN
    SELECT * INTO v_existing_order 
    FROM public.orders 
    WHERE idempotency_key = p_idempotency_key
    LIMIT 1;

    IF v_existing_order.id IS NOT NULL THEN
      RETURN jsonb_build_object(
        'success', true,
        'order_id', v_existing_order.id,
        'is_duplicate', true,
        'status', v_existing_order.status,
        'total_price', v_existing_order.total_price
      );
    END IF;
  END IF;

  -- C. Atomic row-lock: SELECT ... FOR UPDATE ensures serializable stock checks
  IF p_product_id IS NOT NULL AND length(trim(p_product_id)) > 0 THEN
    SELECT * INTO v_product 
    FROM public.products 
    WHERE id = p_product_id 
    FOR UPDATE;
  ELSE
    SELECT * INTO v_product 
    FROM public.products 
    WHERE lower(name) = lower(p_crop_name) 
    FOR UPDATE 
    LIMIT 1;
  END IF;

  IF v_product.id IS NULL THEN
    RAISE EXCEPTION 'Product not found in catalog';
  END IF;

  -- D. Stock verification
  IF v_product.stock_kg < p_quantity_kg THEN
    RAISE EXCEPTION 'Insufficient stock: requested % kg, available % kg', p_quantity_kg, v_product.stock_kg;
  END IF;

  -- E. Deduct stock atomically within this transaction
  v_new_stock := v_product.stock_kg - p_quantity_kg;
  UPDATE public.products 
  SET stock_kg = v_new_stock, updated_at = now() 
  WHERE id = v_product.id;

  v_unit_price := coalesce(v_product.price_per_kg, 28.0);
  v_computed_total := round(v_unit_price * p_quantity_kg, 2);
  v_farmer_user_id := v_product.farmer_user_id;

  -- F. Create order inside the same atomic transaction
  v_order_id := 'ord-' || substr(md5(random()::text || clock_timestamp()::text), 1, 12);
  INSERT INTO public.orders (
    id,
    buyer_name,
    buyer_email,
    crop_name,
    quantity_kg,
    zone_id,
    total_price,
    status,
    buyer_id,
    farmer_user_id,
    idempotency_key,
    created_at,
    updated_at
  ) VALUES (
    v_order_id,
    coalesce(p_buyer_name, split_part(p_buyer_email, '@', 1)),
    p_buyer_email,
    coalesce(v_product.name, p_crop_name),
    p_quantity_kg,
    p_zone_id,
    v_computed_total,
    'pending',
    p_buyer_id,
    v_farmer_user_id,
    p_idempotency_key,
    now(),
    now()
  );

  RETURN jsonb_build_object(
    'success', true,
    'order_id', v_order_id,
    'crop_name', coalesce(v_product.name, p_crop_name),
    'quantity_kg', p_quantity_kg,
    'unit_price', v_unit_price,
    'total_price', v_computed_total,
    'remaining_stock', v_new_stock,
    'is_duplicate', false
  );
END;
$$;

-- 6. Restrict Permissions on RPC function (Least Privilege)
REVOKE ALL ON FUNCTION public.reserve_inventory_and_create_order(text, text, numeric, text, text, text, text, text, text) FROM public, anon;
GRANT EXECUTE ON FUNCTION public.reserve_inventory_and_create_order(text, text, numeric, text, text, text, text, text, text) TO authenticated, service_role;

-- 7. Record Forward-Fix in Ledger
INSERT INTO public.schema_migrations (version, name, applied_at, checksum, description)
VALUES (
  '05_fix_registration_privilege_escalation',
  'Hardened handle_new_user: Zero Privilege Escalation & Safe Legacy ID Validation',
  now(),
  'sha256:05_fix_registration_privilege_escalation',
  'Enforces consumer role on public signup, ignores client role/zone metadata, and implements atomic reserve_inventory_and_create_order RPC.'
)
ON CONFLICT (version) DO UPDATE 
  SET applied_at = now(), checksum = EXCLUDED.checksum, description = EXCLUDED.description;

COMMIT;
