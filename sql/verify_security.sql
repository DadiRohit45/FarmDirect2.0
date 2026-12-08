-- =========================================================================
-- FarmDirect 2.0 — Security Verification Queries
-- =========================================================================
-- Run this in the Supabase SQL Editor.
-- Every check outputs a category, check_name, status (PASS/FAIL), and details.
-- =========================================================================

WITH rpc_checks AS (
    SELECT 
        'RPC Privileges & Search Path' AS category,
        p.proname AS check_name,
        CASE 
            WHEN has_function_privilege('anon', p.oid, 'EXECUTE') = false
             AND has_function_privilege('authenticated', p.oid, 'EXECUTE') = false
             AND has_function_privilege('service_role', p.oid, 'EXECUTE') = true
             AND array_to_string(p.proconfig, ',') LIKE '%search_path=public, pg_temp%'
            THEN 'PASS'
            ELSE 'FAIL'
        END AS status,
        format('anon:%s, auth:%s, service_role:%s, config:%s', 
            has_function_privilege('anon', p.oid, 'EXECUTE'),
            has_function_privilege('authenticated', p.oid, 'EXECUTE'),
            has_function_privilege('service_role', p.oid, 'EXECUTE'),
            array_to_string(p.proconfig, ',')
        ) AS details
    FROM pg_proc p
    JOIN pg_namespace n ON p.pronamespace = n.oid
    WHERE n.nspname = 'public' 
      AND p.proname IN ('reserve_inventory_and_create_order_with_otp', 'verify_and_deliver_order_otp', 'reissue_order_otp')
),
temp_password_check AS (
    SELECT 
        'Credential Security' AS category,
        'temp_passwords_dropped' AS check_name,
        CASE 
            WHEN to_regclass('public.temp_passwords') IS NULL THEN 'PASS'
            ELSE 'FAIL'
        END AS status,
        CASE 
            WHEN to_regclass('public.temp_passwords') IS NULL THEN 'Table public.temp_passwords does not exist.'
            ELSE 'Table public.temp_passwords still exists in schema!'
        END AS details
),
rls_table_checks AS (
    SELECT 
        'Row Level Security' AS category,
        tablename AS check_name,
        CASE 
            WHEN rowsecurity = true THEN 'PASS'
            ELSE 'FAIL'
        END AS status,
        format('rowsecurity=%s', rowsecurity) AS details
    FROM pg_tables 
    WHERE schemaname = 'public' 
      AND tablename IN ('orders', 'products', 'farmers', 'zones', 'profiles', 'order_pickup_otps')
),
farmers_pii_check AS (
    SELECT 
        'Data Privacy & PII' AS category,
        'farmers_anon_exposure' AS check_name,
        CASE 
            WHEN has_table_privilege('anon', 'public.farmers', 'SELECT') = false
             AND to_regclass('public.public_farmers') IS NOT NULL
            THEN 'PASS'
            ELSE 'FAIL'
        END AS status,
        format('anon_select_on_farmers=%s, public_farmers_view_exists=%s',
            has_table_privilege('anon', 'public.farmers', 'SELECT'),
            (to_regclass('public.public_farmers') IS NOT NULL)
        ) AS details
),
profile_trigger_check AS (
    SELECT 
        'Privilege Escalation' AS category,
        'role_escalation_trigger' AS check_name,
        CASE 
            WHEN EXISTS (
                SELECT 1 FROM pg_trigger 
                WHERE tgname = 'trg_prevent_role_escalation'
            ) THEN 'PASS'
            ELSE 'FAIL'
        END AS status,
        'Trigger trg_prevent_role_escalation registered on public.profiles.' AS details
)

SELECT * FROM rpc_checks
UNION ALL
SELECT * FROM temp_password_check
UNION ALL
SELECT * FROM rls_table_checks
UNION ALL
SELECT * FROM farmers_pii_check
UNION ALL
SELECT * FROM profile_trigger_check
ORDER BY category, check_name;
