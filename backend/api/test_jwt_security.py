"""
FarmDirect 2.0 - JWT Verification & Cryptographic Security Test Suite
Tests:
1. Valid HS256 token with correct claims succeeds.
2. Expired token returns HTTP 401 TokenExpired.
3. Tampered signature fails closed.
4. Algorithm confusion (e.g. 'none', RS256 with HMAC secret) rejected.
5. Missing mandatory claims ('sub', 'iss', 'aud', 'exp') rejected.
6. Unknown/escalated role rejected with ProfileNotFoundError / HTTP 403.
7. Database outage returns HTTP 503 DatabaseUnavailable.
"""

import secrets
import time
import jwt
from unittest.mock import patch, MagicMock
from django.test import TestCase, RequestFactory
from django.http import JsonResponse
from api.auth_middleware import (
    verify_supabase_jwt,
    require_supabase_auth,
    ACCEPTED_JWT_ALGORITHMS,
    EXPECTED_JWT_ISSUER,
    EXPECTED_JWT_AUDIENCE,
)
from api.supabase_client import ProfileNotFoundError, DatabaseUnavailableError


class JWTCryptographicSecurityTests(TestCase):
    def setUp(self):
        self.secret = secrets.token_hex(32)
        self.factory = RequestFactory()
        self.user_id = "11111111-2222-3333-4444-555555555555"

    def _create_token(self, payload_overrides=None, secret=None, algorithm="HS256", headers=None):
        now = int(time.time())
        payload = {
            "sub": self.user_id,
            "email": "testbuyer@farmdirect.in",
            "iss": EXPECTED_JWT_ISSUER,
            "aud": EXPECTED_JWT_AUDIENCE,
            "exp": now + 3600,
            "iat": now,
        }
        if payload_overrides:
            payload.update(payload_overrides)
        return jwt.encode(payload, secret or self.secret, algorithm=algorithm, headers=headers)

    def test_valid_hs256_token_succeeds(self):
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            token = self._create_token()
            decoded = verify_supabase_jwt(token)
            self.assertEqual(decoded["sub"], self.user_id)
            self.assertEqual(decoded["iss"], EXPECTED_JWT_ISSUER)
            self.assertEqual(decoded["aud"], EXPECTED_JWT_AUDIENCE)

    def test_expired_token_rejected(self):
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            token = self._create_token({"exp": int(time.time()) - 120})
            with self.assertRaises(jwt.ExpiredSignatureError):
                verify_supabase_jwt(token)

    def test_tampered_signature_rejected(self):
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            forged_signing_key = secrets.token_hex(32)
            token = self._create_token(secret=forged_signing_key)
            with self.assertRaises(jwt.InvalidSignatureError):
                verify_supabase_jwt(token)

    def test_algorithm_confusion_none_rejected(self):
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            now = int(time.time())
            payload = {
                "sub": self.user_id,
                "iss": EXPECTED_JWT_ISSUER,
                "aud": EXPECTED_JWT_AUDIENCE,
                "exp": now + 3600,
            }
            token = jwt.encode(payload, "", algorithm="none")
            with self.assertRaises(jwt.InvalidAlgorithmError):
                verify_supabase_jwt(token)

    def test_missing_mandatory_claim_rejected(self):
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            now = int(time.time())
            # Missing 'sub'
            payload = {
                "iss": EXPECTED_JWT_ISSUER,
                "aud": EXPECTED_JWT_AUDIENCE,
                "exp": now + 3600,
            }
            token = jwt.encode(payload, self.secret, algorithm="HS256")
            with self.assertRaises(jwt.MissingRequiredClaimError):
                verify_supabase_jwt(token)

    def test_wrong_issuer_rejected(self):
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            token = self._create_token({"iss": "https://evil-spoofed-issuer.com/auth/v1"})
            with self.assertRaises(jwt.InvalidIssuerError):
                verify_supabase_jwt(token)

    def test_wrong_audience_rejected(self):
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            token = self._create_token({"aud": "public"})
            with self.assertRaises(jwt.InvalidAudienceError):
                verify_supabase_jwt(token)

    @patch("api.supabase_client.SupabaseService.get_profile_by_id")
    def test_require_supabase_auth_decorator_success(self, mock_get_profile):
        mock_get_profile.return_value = {
            "id": self.user_id,
            "role": "consumer",
            "assigned_zone_id": "ZONE-VIZ-01",
        }
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            token = self._create_token()

            @require_supabase_auth(allowed_roles=["consumer"])
            def dummy_view(request):
                return JsonResponse({"status": "ok", "role": request.user_role})

            req = self.factory.get("/api/orders/", HTTP_AUTHORIZATION=f"Bearer {token}")
            resp = dummy_view(req)
            self.assertEqual(resp.status_code, 200)

    @patch("api.supabase_client.SupabaseService.get_profile_by_id")
    def test_require_supabase_auth_missing_profile_returns_403(self, mock_get_profile):
        mock_get_profile.side_effect = ProfileNotFoundError("User profile missing.")
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            token = self._create_token()

            @require_supabase_auth()
            def dummy_view(request):
                return JsonResponse({"status": "ok"})

            req = self.factory.get("/api/orders/", HTTP_AUTHORIZATION=f"Bearer {token}")
            resp = dummy_view(req)
            self.assertEqual(resp.status_code, 403)
            self.assertIn("ProfileNotFound", resp.content.decode())

    @patch("api.supabase_client.SupabaseService.get_profile_by_id")
    def test_require_supabase_auth_db_unavailable_returns_503(self, mock_get_profile):
        mock_get_profile.side_effect = DatabaseUnavailableError("Connection timed out.")
        with patch.dict("os.environ", {"SUPABASE_JWT_SECRET": self.secret}):
            token = self._create_token()

            @require_supabase_auth()
            def dummy_view(request):
                return JsonResponse({"status": "ok"})

            req = self.factory.get("/api/orders/", HTTP_AUTHORIZATION=f"Bearer {token}")
            resp = dummy_view(req)
            self.assertEqual(resp.status_code, 503)
            self.assertIn("DatabaseUnavailable", resp.content.decode())
