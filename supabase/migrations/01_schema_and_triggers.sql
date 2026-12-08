-- ============================================================================
-- FarmDirect 2.0 — Migration 01: Schema Extensions, Ledger & Protective Triggers
-- Target Database: Supabase PostgreSQL (Cloud / Staging / Local)
-- Mode: Transaction-Safe, Idempotent & Non-Destructive
-- ============================================================================

BEGIN;

-- 1. Schema Migration Ledger
CREATE TABLE IF NOT EXISTS public.schema_migrations (
    version VARCHAR(32) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    checksum VARCHAR(64) NULL,
    description TEXT NULL
);

-- Enable RLS on schema_migrations immediately
ALTER TABLE public.schema_migrations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.schema_migrations FROM public, anon, authenticated;

-- 2. Structured Quarantine & Archive Tables (EXCLUDING plaintext passwords)
CREATE TABLE IF NOT EXISTS public.profiles_archive_demo (
    id VARCHAR(64) PRIMARY KEY,
    email VARCHAR(255) NOT NULL,
    phone VARCHAR(32) NULL,
    full_name VARCHAR(255) NULL,
    role VARCHAR(32) NULL,
    detail VARCHAR(255) NULL,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    archive_reason TEXT NOT NULL DEFAULT 'Pre-launch October 2026 prototype demo account'
);
ALTER TABLE public.profiles_archive_demo ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.profiles_archive_demo FROM public, anon, authenticated;

CREATE TABLE IF NOT EXISTS public.orders_archive_demo (
    id VARCHAR(64) PRIMARY KEY,
    buyer_name VARCHAR(255) NULL,
    buyer_email VARCHAR(255) NULL,
    role VARCHAR(32) NULL,
    crop_name VARCHAR(255) NULL,
    quantity_kg NUMERIC NULL,
    zone_id VARCHAR(64) NULL,
    status VARCHAR(32) NULL,
    total_price NUMERIC NULL,
    created_at TIMESTAMPTZ NULL,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    archive_reason TEXT NOT NULL DEFAULT 'October 2026 prototype demonstration order'
);
ALTER TABLE public.orders_archive_demo ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.orders_archive_demo FROM public, anon, authenticated;

CREATE TABLE IF NOT EXISTS public.orders_archive_orphaned (
    id VARCHAR(64) PRIMARY KEY,
    buyer_name VARCHAR(255) NULL,
    buyer_email VARCHAR(255) NULL,
    role VARCHAR(32) NULL,
    crop_name VARCHAR(255) NULL,
    quantity_kg NUMERIC NULL,
    zone_id VARCHAR(64) NULL,
    status VARCHAR(32) NULL,
    total_price NUMERIC NULL,
    created_at TIMESTAMPTZ NULL,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    archive_reason TEXT NOT NULL DEFAULT 'Order references non-existent buyer profile (unregistered account)'
);
ALTER TABLE public.orders_archive_orphaned ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.orders_archive_orphaned FROM public, anon, authenticated;

-- 3. Schema Extensions for Authenticated Ownership
-- Add buyer_id to orders referencing auth.users(id)
ALTER TABLE public.orders 
ADD COLUMN IF NOT EXISTS buyer_id UUID REFERENCES auth.users(id) ON DELETE RESTRICT;

-- Add farmer_user_id to orders referencing auth.users(id) for verified farmer dispatch scoping
ALTER TABLE public.orders 
ADD COLUMN IF NOT EXISTS farmer_user_id UUID REFERENCES auth.users(id) ON DELETE RESTRICT;

-- Add farmer_user_id to products referencing auth.users(id)
ALTER TABLE public.products 
ADD COLUMN IF NOT EXISTS farmer_user_id UUID REFERENCES auth.users(id) ON DELETE RESTRICT;

-- Add assigned_zone_id to profiles for Kirana depot scoping
ALTER TABLE public.profiles 
ADD COLUMN IF NOT EXISTS assigned_zone_id VARCHAR(64) REFERENCES public.zones(id) ON DELETE SET NULL;

-- 4. Secure Helper Functions for Non-Recursive Authorization
-- Explicit search_path and SECURITY DEFINER prevent search_path hijacking and RLS recursion
CREATE OR REPLACE FUNCTION public.current_user_role()
RETURNS text
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT role FROM public.profiles WHERE id = auth.uid()::text OR id = auth.uid()::varchar;
$$;

REVOKE EXECUTE ON FUNCTION public.current_user_role() FROM public, anon;
GRANT EXECUTE ON FUNCTION public.current_user_role() TO authenticated;

CREATE OR REPLACE FUNCTION public.is_admin()
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT coalesce((public.current_user_role() = 'admin'), false);
$$;

REVOKE EXECUTE ON FUNCTION public.is_admin() FROM public, anon;
GRANT EXECUTE ON FUNCTION public.is_admin() TO authenticated;

CREATE OR REPLACE FUNCTION public.current_user_zone()
RETURNS text
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT assigned_zone_id FROM public.profiles WHERE id = auth.uid()::text OR id = auth.uid()::varchar;
$$;

REVOKE EXECUTE ON FUNCTION public.current_user_zone() FROM public, anon;
GRANT EXECUTE ON FUNCTION public.current_user_zone() TO authenticated;

-- 5. Safe Account Linking and ATO-Protected Auth Trigger
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger AS 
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

    -- NOTE: Order-linking by bare email string is intentionally removed.
    -- Orders must be linked strictly by verified authenticated buyer UUID.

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

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE FUNCTION public.handle_new_user();

-- 6. Protective Column Immutability Triggers (Defense-in-Depth)
CREATE OR REPLACE FUNCTION public.protect_profile_columns()
RETURNS trigger AS $$
BEGIN
  -- Profile ID modification is strictly forbidden unless executing authorized atomic legacy account linking
  IF OLD.id IS NOT NULL AND NEW.id IS DISTINCT FROM OLD.id THEN
    IF current_setting('farmdirect.linking_in_progress', true) = 'true' THEN
      -- Scoped verification: must link to an existing auth.users record with matching email
      IF NOT EXISTS (SELECT 1 FROM auth.users WHERE id::text = NEW.id) THEN
        RAISE EXCEPTION 'Security violation: Profile ID can only be linked to an authenticated user.';
      END IF;
      IF lower(trim(OLD.email)) IS DISTINCT FROM lower(trim(NEW.email)) THEN
        RAISE EXCEPTION 'Security violation: Cannot re-link profile to a different email address.';
      END IF;
      IF NEW.role IS DISTINCT FROM OLD.role THEN
        RAISE EXCEPTION 'Security violation: Role cannot be modified during account linking.';
      END IF;
    ELSE
      RAISE EXCEPTION 'Profile ID is immutable once linked.';
    END IF;
  END IF;

  -- Profile email cannot be modified directly
  IF OLD.email IS NOT NULL AND NEW.email IS DISTINCT FROM OLD.email THEN
    RAISE EXCEPTION 'Profile email cannot be modified directly.';
  END IF;

  -- Role Self-Escalation Prevention: only platform admins can alter roles
  IF NEW.role IS DISTINCT FROM OLD.role AND NOT public.is_admin() THEN
    RAISE EXCEPTION 'Unauthorized: Users cannot modify their assigned platform role.';
  END IF;

  -- Kirana Zone Self-Assignment Prevention: only platform admins can alter assigned depot zone
  IF NEW.assigned_zone_id IS DISTINCT FROM OLD.assigned_zone_id AND NOT public.is_admin() THEN
    RAISE EXCEPTION 'Unauthorized: Users cannot modify their assigned depot zone.';
  END IF;

  NEW.updated_at := now();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp;

DROP TRIGGER IF EXISTS trg_protect_profile_columns ON public.profiles;
CREATE TRIGGER trg_protect_profile_columns
  BEFORE UPDATE ON public.profiles
  FOR EACH ROW EXECUTE FUNCTION public.protect_profile_columns();

-- 7. Order Integrity & State Transition Trigger
CREATE OR REPLACE FUNCTION public.protect_order_integrity()
RETURNS trigger AS $$
DECLARE
  v_user_role text;
  v_user_zone text;
BEGIN
  -- Protected field immutability: financial and ownership fields cannot be altered after creation
  IF NOT public.is_admin() THEN
    IF NEW.buyer_id IS DISTINCT FROM OLD.buyer_id THEN
      RAISE EXCEPTION 'Order buyer_id is strictly immutable.';
    END IF;
    IF NEW.farmer_user_id IS DISTINCT FROM OLD.farmer_user_id THEN
      RAISE EXCEPTION 'Order farmer_user_id is strictly immutable.';
    END IF;
    IF NEW.total_price IS DISTINCT FROM OLD.total_price THEN
      RAISE EXCEPTION 'Order total_price cannot be altered after checkout.';
    END IF;
    IF NEW.quantity_kg IS DISTINCT FROM OLD.quantity_kg OR NEW.crop_name IS DISTINCT FROM OLD.crop_name THEN
      RAISE EXCEPTION 'Order line items cannot be modified once created.';
    END IF;
    IF NEW.created_at IS DISTINCT FROM OLD.created_at THEN
      RAISE EXCEPTION 'Order creation timestamp is immutable.';
    END IF;
  END IF;

  -- Order Status State Machine Transition Validation
  IF NEW.status IS DISTINCT FROM OLD.status AND NOT public.is_admin() THEN
    v_user_role := public.current_user_role();
    v_user_zone := public.current_user_zone();

    -- Rule 1: Buyer-only cancellation from pending status
    IF OLD.status = 'pending' AND NEW.status = 'cancelled' THEN
      IF auth.uid() IS DISTINCT FROM OLD.buyer_id THEN
        RAISE EXCEPTION 'Only the buyer who placed the order or admin can cancel a pending order.';
      END IF;

    -- Rule 2: Assigned farmer dispatch from pending status (pending -> dispatched)
    ELSIF OLD.status = 'pending' AND NEW.status = 'dispatched' THEN
      IF v_user_role <> 'farmer' AND NOT public.is_admin() THEN
        RAISE EXCEPTION 'Only verified farmers can dispatch agricultural crates.';
      END IF;
      -- Scoped farmer check: only the specific farmer assigned to this order may dispatch it
      IF auth.uid() IS DISTINCT FROM OLD.farmer_user_id AND NOT public.is_admin() THEN
        RAISE EXCEPTION 'Security violation: Only the farmer assigned to fulfill this order may dispatch it.';
      END IF;

    -- Rule 3: Kirana Hub delivery from dispatched status (dispatched -> delivered ONLY)
    -- Direct transition from pending to delivered is strictly rejected!
    ELSIF OLD.status = 'dispatched' AND NEW.status = 'delivered' THEN
      IF v_user_role <> 'kirana' AND NOT public.is_admin() THEN
        RAISE EXCEPTION 'Only authorized Kirana hub operators can complete delivery handoff.';
      END IF;
      IF OLD.zone_id IS DISTINCT FROM v_user_zone AND NOT public.is_admin() THEN
        RAISE EXCEPTION 'Kirana partners can only deliver orders assigned to their depot zone.';
      END IF;

    ELSE
      RAISE EXCEPTION 'Illegal order status transition from % to %.', OLD.status, NEW.status;
    END IF;
  END IF;

  RETURN NEW;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp;

DROP TRIGGER IF EXISTS trg_protect_order_integrity ON public.orders;
CREATE TRIGGER trg_protect_order_integrity
  BEFORE UPDATE ON public.orders
  FOR EACH ROW EXECUTE FUNCTION public.protect_order_integrity();

-- 8. Record Ledger Entry at the END of Migration
INSERT INTO public.schema_migrations (version, name, applied_at, checksum, description)
VALUES (
  '01_schema_and_triggers',
  'Schema Extensions & Protective Triggers',
  now(),
  'sha256:01_schema_triggers_v2_hardened',
  'Adds ownership UUIDs, archive tables with RLS, safe atomic auth linking trigger, and immutability triggers.'
)
ON CONFLICT (version) DO UPDATE 
  SET applied_at = now(), checksum = EXCLUDED.checksum, description = EXCLUDED.description;

COMMIT;
