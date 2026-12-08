-- =========================================================================
-- FarmDirect 2.0 — Migration 07: Hardened Database Privileges, RPCs & Data Protection
-- =========================================================================
-- Purpose:
-- 1. Ensure public.order_pickup_otps table exists with strict RLS (service_role only).
-- 2. Drop legacy public.temp_passwords table if it exists.
-- 3. Create hardened atomic RPCs with SET search_path = public, pg_temp:
--    - reserve_inventory_and_create_order_with_otp
--    - verify_and_deliver_order_otp (lockout at 5 failures, return status, no exception rollback)
--    - reissue_order_otp
-- 4. REVOKE EXECUTE on all three RPCs from PUBLIC, anon, authenticated; GRANT to service_role only.
-- 5. Enable RLS on every public table.
-- 6. Restrict anon SELECT privileges (products, zones, and safe public_farmers view without PII).
-- 7. Restrict authenticated users from mutating their own role or assigned_zone_id in public.profiles.
-- =========================================================================

-- 1. Drop public.temp_passwords permanently
DROP TABLE IF EXISTS public.temp_passwords CASCADE;

-- 2. Ensure schema_migrations version column is wide enough
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns 
        WHERE table_schema = 'public' 
          AND table_name = 'schema_migrations' 
          AND column_name = 'version' 
          AND character_maximum_length < 64
    ) THEN
        ALTER TABLE public.schema_migrations ALTER COLUMN version TYPE VARCHAR(64);
    END IF;
END $$;

-- 3. Ensure order_pickup_otps exists
CREATE TABLE IF NOT EXISTS public.order_pickup_otps (
    order_id VARCHAR(64) PRIMARY KEY,
    otp_hash VARCHAR(64) NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Index for expiration queries
CREATE INDEX IF NOT EXISTS idx_order_pickup_otps_expires ON public.order_pickup_otps(expires_at);

-- 4. Enable RLS on all tables in public schema
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN (
        SELECT tablename 
        FROM pg_tables 
        WHERE schemaname = 'public' 
          AND tablename NOT IN ('schema_migrations')
    ) LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', r.tablename);
    END LOOP;
END $$;

-- Lock down order_pickup_otps
REVOKE ALL ON public.order_pickup_otps FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.order_pickup_otps TO service_role;

DROP POLICY IF EXISTS "service_role_manage_pickup_otps" ON public.order_pickup_otps;
CREATE POLICY "service_role_manage_pickup_otps"
    ON public.order_pickup_otps
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

-- 5. Safe Farmers View (Excludes phone, exact residential address, and PII from anon/public)
CREATE OR REPLACE VIEW public.public_farmers AS
SELECT 
    id,
    name,
    village,
    district,
    state,
    rating,
    trust_tier,
    e_crop_verified,
    created_at
FROM public.farmers;

-- Anon table access restrictions
REVOKE ALL ON public.farmers FROM anon;
GRANT SELECT ON public.public_farmers TO anon, authenticated;

-- Ensure anon has SELECT only on products and zones
GRANT SELECT ON public.products TO anon;
GRANT SELECT ON public.zones TO anon;
REVOKE INSERT, UPDATE, DELETE ON public.products FROM anon;
REVOKE INSERT, UPDATE, DELETE ON public.zones FROM anon;

-- 6. Restrict profile role and zone modifications by non-admins
DROP TRIGGER IF EXISTS trg_prevent_role_escalation ON public.profiles;
CREATE OR REPLACE FUNCTION public.prevent_profile_role_escalation()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    -- Allow service_role to bypass restriction
    IF (CURRENT_USER = 'service_role' OR auth.role() = 'service_role') THEN
        RETURN NEW;
    END IF;

    -- If caller is authenticated user, they cannot alter their role or assigned_zone_id
    IF (NEW.role IS DISTINCT FROM OLD.role) THEN
        RAISE EXCEPTION 'Forbidden: User cannot modify account role directly.';
    END IF;

    IF (NEW.assigned_zone_id IS DISTINCT FROM OLD.assigned_zone_id) THEN
        RAISE EXCEPTION 'Forbidden: User cannot modify assigned zone directly.';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_prevent_role_escalation
BEFORE UPDATE ON public.profiles
FOR EACH ROW
EXECUTE FUNCTION public.prevent_profile_role_escalation();


-- 7. Hardened Atomic RPC 1: Reserve Inventory and Create Order with OTP
CREATE OR REPLACE FUNCTION public.reserve_inventory_and_create_order_with_otp(
    p_order_id VARCHAR(64),
    p_buyer_id UUID,
    p_product_id VARCHAR(64),
    p_quantity NUMERIC,
    p_hub_id VARCHAR(64),
    p_delivery_address TEXT,
    p_otp_hash VARCHAR(64),
    p_expires_at TIMESTAMPTZ
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_product_stock NUMERIC;
    v_unit_price NUMERIC;
    v_total_price NUMERIC;
    v_farmer_id UUID;
    v_product_name TEXT;
BEGIN
    IF p_quantity IS NULL OR p_quantity <= 0 THEN
        RETURN jsonb_build_object('success', false, 'error', 'Quantity must be greater than zero.');
    END IF;

    -- Lock product row for atomic stock check and reservation
    SELECT stock_kg, price_per_kg, farmer_id, name
    INTO v_product_stock, v_unit_price, v_farmer_id, v_product_name
    FROM public.products
    WHERE id = p_product_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'error', 'Product not found.');
    END IF;

    IF v_product_stock < p_quantity THEN
        RETURN jsonb_build_object(
            'success', false,
            'error', format('Insufficient stock. Available: %s kg, Requested: %s kg.', v_product_stock, p_quantity)
        );
    END IF;

    v_total_price := ROUND(v_unit_price * p_quantity, 2);

    -- Atomic inventory deduction
    UPDATE public.products
    SET stock_kg = stock_kg - p_quantity,
        updated_at = NOW()
    WHERE id = p_product_id;

    -- Insert order record
    INSERT INTO public.orders (
        id,
        buyer_id,
        product_id,
        farmer_id,
        quantity_kg,
        unit_price,
        total_price,
        hub_id,
        delivery_address,
        status,
        created_at,
        updated_at
    ) VALUES (
        p_order_id,
        p_buyer_id,
        p_product_id,
        v_farmer_id,
        p_quantity,
        v_unit_price,
        v_total_price,
        p_hub_id,
        p_delivery_address,
        'pending_pickup',
        NOW(),
        NOW()
    );

    -- Insert pickup OTP record
    INSERT INTO public.order_pickup_otps (
        order_id,
        otp_hash,
        attempts,
        max_attempts,
        expires_at,
        created_at,
        updated_at
    ) VALUES (
        p_order_id,
        p_otp_hash,
        0,
        5,
        p_expires_at,
        NOW(),
        NOW()
    );

    RETURN jsonb_build_object(
        'success', true,
        'order_id', p_order_id,
        'total_price', v_total_price,
        'unit_price', v_unit_price,
        'product_name', v_product_name
    );
EXCEPTION
    WHEN OTHERS THEN
        RETURN jsonb_build_object('success', false, 'error', SQLERRM);
END;
$$;


-- 8. Hardened Atomic RPC 2: Verify & Deliver Order OTP
-- Lockout after 5 failures; increments counter and returns error status code (NEVER RAISES)
CREATE OR REPLACE FUNCTION public.verify_and_deliver_order_otp(
    p_order_id VARCHAR(64),
    p_plain_otp TEXT,
    p_verified_by UUID
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_stored_hash VARCHAR(64);
    v_attempts INTEGER;
    v_max_attempts INTEGER;
    v_expires_at TIMESTAMPTZ;
    v_order_status VARCHAR(32);
    v_buyer_id UUID;
    v_computed_hash VARCHAR(64);
    v_match BOOLEAN;
BEGIN
    IF p_plain_otp IS NULL OR length(trim(p_plain_otp)) != 6 OR p_plain_otp !~ '^\d{6}$' THEN
        RETURN jsonb_build_object('success', false, 'status_code', 400, 'error', 'Invalid OTP format. Must be exactly 6 digits.');
    END IF;

    -- Row-lock OTP record for update
    SELECT otp_hash, attempts, max_attempts, expires_at
    INTO v_stored_hash, v_attempts, v_max_attempts, v_expires_at
    FROM public.order_pickup_otps
    WHERE order_id = p_order_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'status_code', 404, 'error', 'Pickup OTP record not found.');
    END IF;

    -- Row-lock Order record
    SELECT status, buyer_id
    INTO v_order_status, v_buyer_id
    FROM public.orders
    WHERE id = p_order_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'status_code', 404, 'error', 'Order not found.');
    END IF;

    IF v_order_status = 'delivered' THEN
        RETURN jsonb_build_object('success', false, 'status_code', 400, 'error', 'Order has already been delivered and settled.');
    END IF;

    -- Separate buyer and verifier roles: buyer cannot self-verify
    IF p_verified_by IS NOT NULL AND v_buyer_id = p_verified_by THEN
        RETURN jsonb_build_object('success', false, 'status_code', 403, 'error', 'Forbidden: Buyer cannot self-verify pickup.');
    END IF;

    -- Check if lockout already active (do not increment past max)
    IF v_attempts >= v_max_attempts THEN
        RETURN jsonb_build_object(
            'success', false,
            'status_code', 403,
            'error', 'Maximum verification attempts exceeded. Pickup code locked.'
        );
    END IF;

    -- Check expiry (do not consume attempt on expired code)
    IF NOW() > v_expires_at THEN
        RETURN jsonb_build_object('success', false, 'status_code', 400, 'error', 'Pickup code has expired. Request reissue.');
    END IF;

    -- Double-digest constant-time comparison across uniformly distributed 256-bit hashes
    v_computed_hash := encode(extensions.digest(p_order_id || ':' || trim(p_plain_otp), 'sha256'), 'hex');
    v_match := (extensions.digest(v_computed_hash, 'sha256') = extensions.digest(v_stored_hash, 'sha256'));

    IF NOT v_match THEN
        -- Atomically increment attempts without raising exception (persists lockout state)
        UPDATE public.order_pickup_otps
        SET attempts = attempts + 1,
            updated_at = NOW()
        WHERE order_id = p_order_id;

        IF v_attempts + 1 >= v_max_attempts THEN
            RETURN jsonb_build_object(
                'success', false,
                'status_code', 403,
                'error', 'Maximum verification attempts exceeded. Pickup code locked.'
            );
        ELSE
            RETURN jsonb_build_object(
                'success', false,
                'status_code', 400,
                'error', format('Invalid OTP code. %s attempts remaining.', v_max_attempts - (v_attempts + 1))
            );
        END IF;
    END IF;

    -- Match succeeded: Mark delivered and delete OTP row (single use)
    UPDATE public.orders
    SET status = 'delivered',
        updated_at = NOW()
    WHERE id = p_order_id;

    DELETE FROM public.order_pickup_otps WHERE order_id = p_order_id;

    RETURN jsonb_build_object(
        'success', true,
        'status_code', 200,
        'order_id', p_order_id,
        'status', 'delivered',
        'message', 'Order settled and verified successfully.'
    );
EXCEPTION
    WHEN OTHERS THEN
        RETURN jsonb_build_object('success', false, 'status_code', 500, 'error', SQLERRM);
END;
$$;


-- 9. Hardened Atomic RPC 3: Reissue Order OTP
CREATE OR REPLACE FUNCTION public.reissue_order_otp(
    p_order_id VARCHAR(64),
    p_new_otp_hash VARCHAR(64),
    p_new_expires_at TIMESTAMPTZ
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_order_status VARCHAR(32);
BEGIN
    SELECT status INTO v_order_status
    FROM public.orders
    WHERE id = p_order_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'error', 'Order not found.');
    END IF;

    IF v_order_status = 'delivered' THEN
        RETURN jsonb_build_object('success', false, 'error', 'Cannot reissue OTP for delivered order.');
    END IF;

    INSERT INTO public.order_pickup_otps (
        order_id,
        otp_hash,
        attempts,
        max_attempts,
        expires_at,
        created_at,
        updated_at
    ) VALUES (
        p_order_id,
        p_new_otp_hash,
        0,
        5,
        p_new_expires_at,
        NOW(),
        NOW()
    )
    ON CONFLICT (order_id) DO UPDATE
    SET otp_hash = EXCLUDED.otp_hash,
        attempts = 0,
        expires_at = EXCLUDED.expires_at,
        updated_at = NOW();

    RETURN jsonb_build_object(
        'success', true,
        'order_id', p_order_id,
        'message', 'New OTP recorded successfully.'
    );
EXCEPTION
    WHEN OTHERS THEN
        RETURN jsonb_build_object('success', false, 'error', SQLERRM);
END;
$$;


-- 10. Grant strict least-privilege permissions
REVOKE EXECUTE ON FUNCTION public.reserve_inventory_and_create_order_with_otp FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.reserve_inventory_and_create_order_with_otp TO service_role;

REVOKE EXECUTE ON FUNCTION public.verify_and_deliver_order_otp FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.verify_and_deliver_order_otp TO service_role;

REVOKE EXECUTE ON FUNCTION public.reissue_order_otp FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.reissue_order_otp TO service_role;

-- 11. Register migration in schema_migrations
INSERT INTO public.schema_migrations (version)
VALUES ('07_hardened_security_and_privileges')
ON CONFLICT (version) DO NOTHING;
