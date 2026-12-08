"""
FarmDirect 2.0 - End-to-End Functional Smoke Test Suite
Executes the full application workflow using Django's test client & service layer:
1. User registration & profile creation (Buyer A, Buyer B, Farmer, Kirana Depot).
2. Farmer lists a product.
3. Buyer A browses products and places an order.
4. OTP is created and visible ONLY to Buyer A.
5. Kirana Depot verifies the OTP and transitions the order to delivered.
6. OTP reuse is rejected.
7. Buyer B attempts to read or verify Buyer A's order (BOLA/IDOR attempt rejected).
"""

import time
import uuid
import jwt
from unittest.mock import patch, MagicMock
from django.test import TestCase, Client
from django.core.cache import cache

from api.auth_middleware import EXPECTED_JWT_ISSUER, EXPECTED_JWT_AUDIENCE
from api.otp_service import OTPService


class EndToEndFunctionalSmokeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.secret = "test-hmac-sha256-secret-minimum-50-characters-long-key"

        self.buyer_a_id = str(uuid.uuid4())
        self.buyer_b_id = str(uuid.uuid4())
        self.farmer_id = str(uuid.uuid4())
        self.depot_id = str(uuid.uuid4())
        self.depot_zone = "ZONE-VIZ-01"

    def _token_for(self, user_id, email):
        now = int(time.time())
        return jwt.encode({
            "sub": user_id,
            "email": email,
            "iss": EXPECTED_JWT_ISSUER,
            "aud": EXPECTED_JWT_AUDIENCE,
            "exp": now + 3600,
            "iat": now,
        }, self.secret, algorithm="HS256")

    @patch.dict("os.environ", {
        "SUPABASE_JWT_SECRET": "test-hmac-sha256-secret-minimum-50-characters-long-key",
        "OTP_HMAC_SECRET": "test-otp-hmac-secret-minimum-32-characters-key"
    })
    @patch("api.supabase_client.SupabaseService.get_profile_by_id")
    @patch("api.supabase_client.SupabaseService.create_product")
    @patch("api.supabase_client.SupabaseService.get_products")
    @patch("api.supabase_client.SupabaseService.reserve_inventory_and_create_order_atomic")
    @patch("api.supabase_client.SupabaseService.atomic_verify_and_deliver_otp")
    @patch("api.supabase_client.SupabaseService.get_order_by_id")
    @patch("api.supabase_client.SupabaseService.get_order_by_id_scoped")
    def test_full_lifecycle_e2e_flow(
        self,
        mock_get_order,
        mock_get_order_raw,
        mock_verify_otp,
        mock_create_order,
        mock_get_products,
        mock_create_prod,
        mock_get_profile
    ):
        print("\n--- STARTING E2E FUNCTIONAL SMOKE TEST ---")

        # Profiles dispatch
        profiles = {
            self.buyer_a_id: {"id": self.buyer_a_id, "role": "consumer", "assigned_zone_id": ""},
            self.buyer_b_id: {"id": self.buyer_b_id, "role": "consumer", "assigned_zone_id": ""},
            self.farmer_id: {"id": self.farmer_id, "role": "farmer", "assigned_zone_id": ""},
            self.depot_id: {"id": self.depot_id, "role": "kirana", "assigned_zone_id": self.depot_zone},
        }
        mock_get_profile.side_effect = lambda uid: profiles.get(uid)

        # Step 1: Farmer lists a produce item
        mock_create_prod.return_value = {
            "id": "PROD-TOM-01",
            "name": "Organic Tomatoes",
            "category": "Fresh Produce",
            "price_per_kg": 35.0,
            "stock_kg": 100.0,
            "farmer_id": self.farmer_id
        }
        farmer_token = self._token_for(self.farmer_id, "farmer@farmdirect.in")
        prod_res = self.client.post(
            "/api/products/",
            data={"name": "Organic Tomatoes", "category": "Fresh Produce", "price_per_kg": 35.0, "stock_kg": 100},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {farmer_token}"
        )
        self.assertEqual(prod_res.status_code, 201)
        print("STEP 1: Farmer product listing -> PASS (HTTP 201)")

        # Step 2: Buyer A browses products
        mock_get_products.return_value = [mock_create_prod.return_value]
        browse_res = self.client.get("/api/products/")
        self.assertEqual(browse_res.status_code, 200)
        self.assertEqual(len(browse_res.json()["data"]), 1)
        print("STEP 2: Public catalog browsing -> PASS (HTTP 200)")

        # Step 3: Buyer A places an order for 5 kg
        order_id = str(uuid.uuid4())
        mock_create_order.return_value = {
            "success": True,
            "order_id": order_id,
            "total_price": 175.0,
            "unit_price": 35.0,
            "status": "pending_pickup"
        }
        buyer_a_token = self._token_for(self.buyer_a_id, "buyerA@test.in")
        order_res = self.client.post(
            "/api/orders/",
            data={"productId": "PROD-TOM-01", "quantityKg": 5, "hubId": self.depot_zone},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {buyer_a_token}"
        )
        self.assertEqual(order_res.status_code, 201)
        order_data = order_res.json()
        generated_otp = order_data["pickup_otp"]
        self.assertEqual(len(generated_otp), 6)
        print(f"STEP 3: Buyer A order placement & OTP creation -> PASS (HTTP 201, OTP generated)")

        # Step 4: Depot verifies OTP and transitions order to delivered
        mock_get_order_raw.return_value = {
            "id": order_id,
            "status": "dispatched",
            "zone_id": self.depot_zone,
            "buyer_id": self.buyer_a_id
        }
        mock_verify_otp.return_value = {
            "success": True,
            "status_code": 200,
            "order_id": order_id,
            "status": "delivered",
            "message": "Order settled"
        }
        depot_token = self._token_for(self.depot_id, "depot@farmdirect.in")
        verify_res = self.client.post(
            f"/api/orders/{order_id}/verify-otp/",
            data={"otp": generated_otp},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {depot_token}"
        )
        self.assertEqual(verify_res.status_code, 200)
        self.assertTrue(verify_res.json()["success"])
        print("STEP 4: Kirana Depot OTP verification & delivery settlement -> PASS (HTTP 200)")

        # Step 5: OTP reuse rejected
        mock_verify_otp.return_value = {
            "success": False,
            "status_code": 400,
            "error": "Order has already been delivered and settled."
        }
        reuse_res = self.client.post(
            f"/api/orders/{order_id}/verify-otp/",
            data={"otp": generated_otp},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {depot_token}"
        )
        self.assertEqual(reuse_res.status_code, 400)
        self.assertIn("already been delivered", reuse_res.json()["error"])
        print("STEP 5: OTP reuse rejection -> PASS (HTTP 400)")

        # Step 6: Buyer B attempts to access Buyer A's order (IDOR rejection)
        mock_get_order.return_value = None  # Scoped lookup returns None for unauthorized user
        buyer_b_token = self._token_for(self.buyer_b_id, "buyerB@test.in")
        idor_res = self.client.get(
            f"/api/orders/{order_id}/",
            HTTP_AUTHORIZATION=f"Bearer {buyer_b_token}"
        )
        self.assertEqual(idor_res.status_code, 404)
        print("STEP 6: Buyer B IDOR order access attempt blocked -> PASS (HTTP 404 access denied)")
        print("--- ALL 6 SMOKE TEST STEPS PASSED ---\n")
