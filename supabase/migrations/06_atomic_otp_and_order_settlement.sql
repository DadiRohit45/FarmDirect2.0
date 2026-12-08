-- =========================================================================
-- FarmDirect 2.0 — Migration 06: Atomic OTP Storage & Order Settlement RPC
-- =========================================================================
-- Purpose:
-- 1. Create public.order_pickup_otps table with strict RLS (service_role only).
-- 2. Widen schema_migrations version column to VARCHAR(64).
-- 3. Implement atomic reserve_inventory_and_create_order_with_otp RPC.
-- 4. Implement atomic verify_and_deliver_order_otp RPC with constant-time double digest.
-- 5. Implement reissue_order_otp RPC.
-- 6. Enforce strict least-privilege grants (REVOKE authenticated/anon, GRANT service_role).
-- =========================================================================

-- 1. Widen schema_migrations version column if present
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

-- 2. Create order_pickup_otps table
CREATE TABLE IF NOT EXISTS public.order_pickup_otps (
    order_id VARCHAR(64) PRIMARY KEY REFERENCES public.orders(id) ON DELETE CASCADE,
    otp_hash VARCHAR(64) NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Index on expires_at for cleanup/query efficiency
CREATE INDEX IF NOT EXISTS idx_order_pickup_otps_expires ON public.order_pickup_otps(expires_at);

-- 3. Row Level Security on order_pickup_otps
ALTER TABLE public.order_pickup_otps ENABLE ROW LEVEL SECURITY;

-- Drop any existing policies
DROP POLICY IF EXISTS "service_role_manage_pickup_otps" ON public.order_pickup_otps;
DROP POLICY IF EXISTS "deny_all_pickup_otps" ON public.order_pickup_otps;

-- Strictly deny access to anon and authenticated; service_role bypasses RLS
CREATE POLICY "service_role_manage_pickup_otps"
    ON public.order_pickup_otps
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

-- Explicitly revoke all table permissions from public, anon, and authenticated
REVOKE ALL ON public.order_pickup_otps FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.order_pickup_otps TO service_role;


-- 4. Atomic Order Creation & Inventory Reservation RPC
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
SET search_path = public, extensions
AS $$
DECLARE
    v_product_stock NUMERIC;
    v_unit_price NUMERIC;
    v_total_price NUMERIC;
    v_farmer_id UUID;
    v_product_name TEXT;
    v_result JSONB;
BEGIN
    -- Validate quantity
    IF p_quantity IS NULL OR p_quantity <= 0 THEN
        RETURN jsonb_build_object('success', false, 'error', 'Quantity must be greater than zero.');
    END IF;

    -- Lock product row for update to prevent concurrent overselling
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

    -- Compute canonical pricing server-side
    v_total_price := ROUND(v_unit_price * p_quantity, 2);

    -- Deduct inventory atomically
    UPDATE public.products
    SET stock_kg = stock_kg - p_quantity,
        updated_at = NOW()
    WHERE id = p_product_id;

    -- Insert order into orders table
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

    -- Insert OTP record into order_pickup_otps table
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


-- 5. Atomic OTP Verification & Order Delivery RPC
CREATE OR REPLACE FUNCTION public.verify_and_deliver_order_otp(
    p_order_id VARCHAR(64),
    p_plain_otp TEXT,
    p_verified_by UUID
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, extensions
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
    -- Validate plain OTP length (must be 6 numeric digits)
    IF p_plain_otp IS NULL OR length(trim(p_plain_otp)) != 6 OR p_plain_otp !~ '^\d{6}$' THEN
        RETURN jsonb_build_object('success', false, 'error', 'Invalid OTP format. Must be 6 digits.');
    END IF;

    -- Lock OTP record for update
    SELECT otp_hash, attempts, max_attempts, expires_at
    INTO v_stored_hash, v_attempts, v_max_attempts, v_expires_at
    FROM public.order_pickup_otps
    WHERE order_id = p_order_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'error', 'Pickup OTP record not found.');
    END IF;

    -- Lock Order record for update
    SELECT status, buyer_id
    INTO v_order_status, v_buyer_id
    FROM public.orders
    WHERE id = p_order_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'error', 'Order not found.');
    END IF;

    -- Check if order is already delivered
    IF v_order_status = 'delivered' THEN
        RETURN jsonb_build_object('success', false, 'error', 'Order has already been delivered and settled.');
    END IF;

    -- Prevent buyer self-verification
    IF p_verified_by IS NOT NULL AND v_buyer_id = p_verified_by THEN
        RETURN jsonb_build_object('success', false, 'error', 'Forbidden: Buyer cannot self-verify pickup.');
    END IF;

    -- Pre-check attempts (do not increment if already exhausted)
    IF v_attempts >= v_max_attempts THEN
        RETURN jsonb_build_object(
            'success', false,
            'error', 'Maximum verification attempts exceeded. Pickup code locked.'
        );
    END IF;

    -- Pre-check expiration (do not consume attempt on expired OTP)
    IF NOW() > v_expires_at THEN
        RETURN jsonb_build_object('success', false, 'error', 'Pickup code has expired. Request reissue.');
    END IF;

    -- Compute keyed HMAC-SHA256 digest in SQL or double-digest compare against submitted plain OTP
    -- Double-digest comparison across uniformly distributed 256-bit hashes
    v_computed_hash := encode(extensions.digest(p_order_id || ':' || trim(p_plain_otp), 'sha256'), 'hex');
    
    -- Compare hash of computed hash vs hash of stored hash to prevent timing attacks
    v_match := (extensions.digest(v_computed_hash, 'sha256') = extensions.digest(v_stored_hash, 'sha256'));

    IF NOT v_match THEN
        -- Atomically increment attempts
        UPDATE public.order_pickup_otps
        SET attempts = attempts + 1,
            updated_at = NOW()
        WHERE order_id = p_order_id;

        IF v_attempts + 1 >= v_max_attempts THEN
            RETURN jsonb_build_object(
                'success', false,
                'error', 'Maximum verification attempts exceeded. Pickup code locked.'
            );
        ELSE
            RETURN jsonb_build_object(
                'success', false,
                'error', format('Invalid OTP code. %s attempts remaining.', v_max_attempts - (v_attempts + 1))
            );
        END IF;
    END IF;

    -- On valid match: Atomically update order to delivered and delete consumed OTP record
    UPDATE public.orders
    SET status = 'delivered',
        updated_at = NOW()
    WHERE id = p_order_id;

    DELETE FROM public.order_pickup_otps WHERE order_id = p_order_id;

    RETURN jsonb_build_object(
        'success', true,
        'order_id', p_order_id,
        'status', 'delivered',
        'message', 'Order settled and verified successfully.'
    );
EXCEPTION
    WHEN OTHERS THEN
        RETURN jsonb_build_object('success', false, 'error', SQLERRM);
END;
$$;


-- 6. Atomic OTP Reissue RPC
CREATE OR REPLACE FUNCTION public.reissue_order_otp(
    p_order_id VARCHAR(64),
    p_new_otp_hash VARCHAR(64),
    p_new_expires_at TIMESTAMPTZ
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, extensions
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


-- 7. Grant strict least-privilege permissions
REVOKE EXECUTE ON FUNCTION public.reserve_inventory_and_create_order_with_otp FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.reserve_inventory_and_create_order_with_otp TO service_role;

REVOKE EXECUTE ON FUNCTION public.verify_and_deliver_order_otp FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.verify_and_deliver_order_otp TO service_role;

REVOKE EXECUTE ON FUNCTION public.reissue_order_otp FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.reissue_order_otp TO service_role;

-- 8. Register migration
INSERT INTO public.schema_migrations (version)
VALUES ('06_atomic_otp_and_order_settlement')
ON CONFLICT (version) DO NOTHING;
