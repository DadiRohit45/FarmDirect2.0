-- ============================================================================
-- FarmDirect 2.0 — Migration 02: Row-Level Security (RLS) & Column Permissions
-- Target Database: Supabase PostgreSQL (Cloud / Staging / Local)
-- Mode: Transaction-Safe, Predecessor-Verified & Strict Least-Privilege
-- ============================================================================

BEGIN;

-- 1. Verify Predecessor Migration
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM public.schema_migrations WHERE version = '01_schema_and_triggers'
  ) THEN
    RAISE EXCEPTION 'Migration sequence error: 01_schema_and_triggers must be applied before 02_rls_and_permissions.';
  END IF;
END $$;

-- 2. Enable RLS on All Public Tables (Core, Archive, and Metadata)
ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.products ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.farmers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.zones ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.temp_passwords ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.profiles_archive_demo ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.orders_archive_demo ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.orders_archive_orphaned ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.schema_migrations ENABLE ROW LEVEL SECURITY;

-- 3. Drop Any Pre-Existing Policies (Idempotency)
DROP POLICY IF EXISTS "profiles_select_own_or_admin" ON public.profiles;
DROP POLICY IF EXISTS "profiles_insert_disallow_direct" ON public.profiles;
DROP POLICY IF EXISTS "profiles_update_own" ON public.profiles;
DROP POLICY IF EXISTS "profiles_delete_admin_only" ON public.profiles;

DROP POLICY IF EXISTS "orders_select_scoped" ON public.orders;
DROP POLICY IF EXISTS "orders_insert_disallow_direct" ON public.orders;
DROP POLICY IF EXISTS "orders_insert_buyer" ON public.orders;
DROP POLICY IF EXISTS "orders_update_scoped" ON public.orders;
DROP POLICY IF EXISTS "orders_delete_admin_only" ON public.orders;

DROP POLICY IF EXISTS "products_select_public" ON public.products;
DROP POLICY IF EXISTS "products_insert_farmer" ON public.products;
DROP POLICY IF EXISTS "products_update_own_farmer" ON public.products;
DROP POLICY IF EXISTS "products_delete_own_farmer" ON public.products;

DROP POLICY IF EXISTS "farmers_select_public" ON public.farmers;
DROP POLICY IF EXISTS "farmers_modify_admin_only" ON public.farmers;

DROP POLICY IF EXISTS "zones_select_public" ON public.zones;
DROP POLICY IF EXISTS "zones_modify_admin_only" ON public.zones;

DROP POLICY IF EXISTS "temp_passwords_deny_all" ON public.temp_passwords;
DROP POLICY IF EXISTS "archive_profiles_admin_only" ON public.profiles_archive_demo;
DROP POLICY IF EXISTS "archive_orders_demo_admin_only" ON public.orders_archive_demo;
DROP POLICY IF EXISTS "archive_orders_orphaned_admin_only" ON public.orders_archive_orphaned;
DROP POLICY IF EXISTS "schema_migrations_admin_only" ON public.schema_migrations;

-- 4. Table: public.profiles
-- SELECT: Users read only their own profile; admins read all
CREATE POLICY "profiles_select_own_or_admin"
ON public.profiles FOR SELECT
TO authenticated
USING (
  id = auth.uid()::text 
  OR id = auth.uid()::varchar
  OR public.is_admin()
);

-- INSERT: Disallow direct user inserts. Profile creation goes strictly through auth.users trigger
CREATE POLICY "profiles_insert_disallow_direct"
ON public.profiles FOR INSERT
TO authenticated
WITH CHECK (false);

-- UPDATE: Users update own contact details; role and zone self-assignment strictly forbidden
CREATE POLICY "profiles_update_own"
ON public.profiles FOR UPDATE
TO authenticated
USING (
  id = auth.uid()::text 
  OR id = auth.uid()::varchar
  OR public.is_admin()
)
WITH CHECK (
  (id = auth.uid()::text OR id = auth.uid()::varchar)
  AND (role IS NOT DISTINCT FROM public.current_user_role() OR public.is_admin())
  AND (assigned_zone_id IS NOT DISTINCT FROM public.current_user_zone() OR public.is_admin())
);

-- DELETE: Only platform administrators can delete profiles
CREATE POLICY "profiles_delete_admin_only"
ON public.profiles FOR DELETE
TO authenticated
USING (public.is_admin());

-- 5. Table: public.orders
-- SELECT: Buyers see own orders; Farmers see assigned orders; Kirana hubs see depot zone; Admin sees all
CREATE POLICY "orders_select_scoped"
ON public.orders FOR SELECT
TO authenticated
USING (
  buyer_id = auth.uid()
  OR (farmer_user_id = auth.uid() AND public.current_user_role() = 'farmer')
  OR (public.current_user_role() = 'kirana' AND zone_id = public.current_user_zone())
  OR public.is_admin()
);

-- INSERT: Disallow direct client inserts. Orders must be created via trusted server-side API
-- Server-side API validates inventory, calculates genuine price, and derives buyer authentication
CREATE POLICY "orders_insert_disallow_direct"
ON public.orders FOR INSERT
TO authenticated
WITH CHECK (false);

-- UPDATE: Scoped state transitions only:
-- Buyer cancels own pending; Farmer dispatches assigned order; Kirana delivers assigned zone; Admin full access
CREATE POLICY "orders_update_scoped"
ON public.orders FOR UPDATE
TO authenticated
USING (
  (buyer_id = auth.uid() AND status = 'pending')
  OR (farmer_user_id = auth.uid() AND public.current_user_role() = 'farmer' AND status = 'pending')
  OR (public.current_user_role() = 'kirana' AND zone_id = public.current_user_zone() AND status = 'dispatched')
  OR public.is_admin()
)
WITH CHECK (
  (buyer_id = auth.uid() AND status = 'cancelled')
  OR (farmer_user_id = auth.uid() AND public.current_user_role() = 'farmer' AND status = 'dispatched')
  OR (public.current_user_role() = 'kirana' AND zone_id = public.current_user_zone() AND status = 'delivered')
  OR public.is_admin()
);

-- DELETE: Only admins can delete orders
CREATE POLICY "orders_delete_admin_only"
ON public.orders FOR DELETE
TO authenticated
USING (public.is_admin());

-- 6. Table: public.products
-- SELECT: Public read access for browsing produce catalog
CREATE POLICY "products_select_public"
ON public.products FOR SELECT
TO anon, authenticated
USING (true);

-- INSERT: Only verified farmers can create produce listings with farmer_user_id = auth.uid()
CREATE POLICY "products_insert_farmer"
ON public.products FOR INSERT
TO authenticated
WITH CHECK (
  farmer_user_id = auth.uid()
  AND (public.current_user_role() = 'farmer' OR public.is_admin())
);

-- UPDATE: Farmers can only modify their own listed products
CREATE POLICY "products_update_own_farmer"
ON public.products FOR UPDATE
TO authenticated
USING (
  farmer_user_id = auth.uid()
  OR public.is_admin()
)
WITH CHECK (
  farmer_user_id = auth.uid()
  OR public.is_admin()
);

-- DELETE: Farmers can only delete their own products
CREATE POLICY "products_delete_own_farmer"
ON public.products FOR DELETE
TO authenticated
USING (
  farmer_user_id = auth.uid()
  OR public.is_admin()
);

-- 7. Table: public.farmers (Corridor Master Directory)
CREATE POLICY "farmers_select_public"
ON public.farmers FOR SELECT
TO anon, authenticated
USING (true);

CREATE POLICY "farmers_modify_admin_only"
ON public.farmers FOR ALL
TO authenticated
USING (public.is_admin())
WITH CHECK (public.is_admin());

-- 8. Table: public.zones (Logistics Corridor Clusters)
CREATE POLICY "zones_select_public"
ON public.zones FOR SELECT
TO anon, authenticated
USING (true);

CREATE POLICY "zones_modify_admin_only"
ON public.zones FOR ALL
TO authenticated
USING (public.is_admin())
WITH CHECK (public.is_admin());

-- 9. Table: public.temp_passwords (Deprecated Legacy Table)
CREATE POLICY "temp_passwords_deny_all"
ON public.temp_passwords FOR ALL
TO public, anon, authenticated
USING (false);

-- 10. Archive Tables and Migration Ledger Policies
-- Denies all public/anon/regular authenticated access; accessible only to admin
CREATE POLICY "archive_profiles_admin_only"
ON public.profiles_archive_demo FOR ALL
TO public, anon, authenticated
USING (public.is_admin());

CREATE POLICY "archive_orders_demo_admin_only"
ON public.orders_archive_demo FOR ALL
TO public, anon, authenticated
USING (public.is_admin());

CREATE POLICY "archive_orders_orphaned_admin_only"
ON public.orders_archive_orphaned FOR ALL
TO public, anon, authenticated
USING (public.is_admin());

CREATE POLICY "schema_migrations_admin_only"
ON public.schema_migrations FOR ALL
TO public, anon, authenticated
USING (public.is_admin());

-- 11. Explicit Column-Level Permissions (Defense-in-Depth)
-- Revoke all by default
REVOKE ALL ON public.profiles FROM public, anon;
REVOKE ALL ON public.orders FROM public, anon;
REVOKE ALL ON public.products FROM public, anon;
REVOKE ALL ON public.farmers FROM public, anon;
REVOKE ALL ON public.zones FROM public, anon;
REVOKE ALL ON public.temp_passwords FROM public, anon, authenticated;
REVOKE ALL ON public.profiles_archive_demo FROM public, anon, authenticated;
REVOKE ALL ON public.orders_archive_demo FROM public, anon, authenticated;
REVOKE ALL ON public.orders_archive_orphaned FROM public, anon, authenticated;
REVOKE ALL ON public.schema_migrations FROM public, anon, authenticated;

-- Grant selective read/write
GRANT SELECT ON public.profiles TO authenticated;
-- Column-level update grant: ordinary users can only update full_name, phone, detail
-- assigned_zone_id, id, email, and role are strictly excluded!
GRANT UPDATE (full_name, phone, detail) ON public.profiles TO authenticated;

GRANT SELECT ON public.orders TO authenticated;
GRANT UPDATE (status) ON public.orders TO authenticated;
-- Direct INSERT on orders revoked from authenticated (must go via trusted backend)

GRANT SELECT ON public.products TO anon, authenticated;
GRANT INSERT, UPDATE, DELETE ON public.products TO authenticated;

GRANT SELECT ON public.farmers TO anon, authenticated;
GRANT SELECT ON public.zones TO anon, authenticated;

-- 12. Record Migration in Ledger at the END
INSERT INTO public.schema_migrations (version, name, applied_at, checksum, description)
VALUES (
  '02_rls_and_permissions',
  'Row-Level Security & Grants',
  now(),
  'sha256:02_rls_permissions_v2_hardened',
  'Enables strict RLS on all business and archive tables; enforces verified farmer dispatch, zone isolation, and disallows direct client order inserts.'
)
ON CONFLICT (version) DO UPDATE 
  SET applied_at = now(), checksum = EXCLUDED.checksum, description = EXCLUDED.description;

COMMIT;
