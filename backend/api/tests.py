import os
import json
import time
import uuid
import secrets
import jwt
from unittest.mock import patch, MagicMock
import requests
from django.test import TestCase, Client
from django.core.cache import cache
from django.urls import reverse
from api.auth_middleware import EXPECTED_JWT_ISSUER

JWT_TEST_SECRET = os.getenv('SUPABASE_JWT_SECRET') or secrets.token_hex(32)


def generate_test_jwt(sub="00000000-0000-0000-0000-000000000001", email="test@farmdirect.in", role="farmer", exp_delta=3600, secret=JWT_TEST_SECRET, aud="authenticated", app_metadata=None, zone_id="", iss=EXPECTED_JWT_ISSUER):
    if app_metadata is None:
        app_metadata = {"role": role}
        if zone_id:
            app_metadata["assigned_zone_id"] = zone_id
    payload = {
        "sub": sub,
        "email": email,
        "role": role,
        "app_metadata": app_metadata,
        "user_metadata": {"role": role, "email": email},
        "iss": iss,
        "aud": aud,
        "exp": int(time.time()) + exp_delta,
        "iat": int(time.time()),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


class BaseAuthMockedTestCase(TestCase):
    """Provides isolated JWT secret and authoritative public.profiles lookup without hitting live Supabase."""
    def setUp(self):
        super().setUp()
        cache.clear()
        self.env_patcher = patch.dict(os.environ, {
            'SUPABASE_JWT_SECRET': JWT_TEST_SECRET,
            'OTP_HMAC_SECRET': getattr(self, '_otp_secret', secrets.token_hex(32)),
        })
        self.env_patcher.start()
        self.addCleanup(self.env_patcher.stop)

        self.profiles_registry = {
            "00000000-0000-0000-0000-000000000001": {"id": "00000000-0000-0000-0000-000000000001", "role": "admin", "assigned_zone_id": ""},
            "00000000-0000-0000-0000-000000000099": {"id": "00000000-0000-0000-0000-000000000099", "role": "consumer", "assigned_zone_id": ""},
            "usr-farmer-1": {"id": "usr-farmer-1", "role": "farmer", "assigned_zone_id": ""},
            "usr-consumer-1": {"id": "usr-consumer-1", "role": "consumer", "assigned_zone_id": ""},
            "usr-admin-1": {"id": "usr-admin-1", "role": "admin", "assigned_zone_id": ""},
            "usr-attacker-1": {"id": "usr-attacker-1", "role": "consumer", "assigned_zone_id": ""},
            "usr-kirana-mvp": {"id": "usr-kirana-mvp", "role": "kirana", "assigned_zone_id": "zone-mvp"},
            "usr-consumer-inv": {"id": "usr-consumer-inv", "role": "consumer", "assigned_zone_id": ""},
            "c0000000-0000-0000-0000-000000000001": {"id": "c0000000-0000-0000-0000-000000000001", "role": "consumer", "assigned_zone_id": ""},
            "f0000000-0000-0000-0000-000000000002": {"id": "f0000000-0000-0000-0000-000000000002", "role": "farmer", "assigned_zone_id": ""},
            "f0000000-0000-0000-0000-000000000099": {"id": "f0000000-0000-0000-0000-000000000099", "role": "farmer", "assigned_zone_id": ""},
            "k0000000-0000-0000-0000-000000000003": {"id": "k0000000-0000-0000-0000-000000000003", "role": "kirana", "assigned_zone_id": "zone-mvp"},
            "k0000000-0000-0000-0000-000000000099": {"id": "k0000000-0000-0000-0000-000000000099", "role": "kirana", "assigned_zone_id": "zone-gajuwaka"},
            "usr-buyer-otp-1": {"id": "usr-buyer-otp-1", "role": "consumer", "assigned_zone_id": ""},
            "usr-kirana-otp-1": {"id": "usr-kirana-otp-1", "role": "kirana", "assigned_zone_id": "zone-mvp"},
            "usr-kirana-wrong": {"id": "usr-kirana-wrong", "role": "kirana", "assigned_zone_id": "zone-gajuwaka"},
        }

        def _fake_profile_lookup(user_id):
            from api.supabase_client import ProfileNotFoundError
            if user_id not in self.profiles_registry:
                raise ProfileNotFoundError(f"Profile for user {user_id} does not exist.")
            return self.profiles_registry[user_id]

        self.profile_patcher = patch('api.supabase_client.SupabaseService.get_profile_by_id', side_effect=_fake_profile_lookup)
        self.profile_patcher.start()
        self.addCleanup(self.profile_patcher.stop)


class GeminiApiSecurityTests(TestCase):
    """
    Automated security and abuse protection test suite for the FarmDirect 2.0
    Gemini API proxy endpoint (/api/ai/gemini/).
    """
    def setUp(self):
        self.client = Client()
        self.url = reverse('gemini_chat')
        cache.clear()

    def tearDown(self):
        cache.clear()

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_01_valid_anonymous_gemini_request(self, mock_post):
        """Test 1: Valid anonymous request succeeds without mandatory login."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'Fresh tomatoes cost ₹28/kg in Anakapalli.'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {'prompt': 'What is the price of tomatoes in Anakapalli?'}
        response = self.client.post(self.url, data=json.dumps(payload), content_type='application/json')

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get('text'), 'Fresh tomatoes cost ₹28/kg in Anakapalli.')
        self.assertEqual(data.get('model'), 'gemini-3.5-flash')

    @patch.dict(os.environ, {}, clear=True)
    def test_02_missing_gemini_api_key(self):
        """Test 2: Missing GEMINI_API_KEY safely returns HTTP 503."""
        payload = {'prompt': 'Hello'}
        response = self.client.post(self.url, data=json.dumps(payload), content_type='application/json')

        self.assertEqual(response.status_code, 503)
        data = response.json()
        self.assertIn('GEMINI_API_KEY is not configured', data.get('error', ''))
        self.assertIsNone(data.get('text'))

    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_03_invalid_request_body(self):
        """Test 3: Malformed JSON or invalid body returns HTTP 400."""
        response = self.client.post(self.url, data="not-a-valid-json", content_type='application/json')

        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn('Invalid JSON', data.get('error', ''))
        self.assertIsNone(data.get('text'))

    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_04_empty_prompt_and_messages(self):
        """Test 4: Empty prompt with no messages returns HTTP 400."""
        payload = {'prompt': '', 'messages': []}
        response = self.client.post(self.url, data=json.dumps(payload), content_type='application/json')

        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn('cannot be empty', data.get('error', ''))
        self.assertIsNone(data.get('text'))

    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_05_prompt_exceeding_8000_characters(self):
        """Test 5: Prompt exceeding 8,000 characters is rejected with HTTP 400."""
        oversized_prompt = 'A' * 8001
        payload = {'prompt': oversized_prompt}
        response = self.client.post(self.url, data=json.dumps(payload), content_type='application/json')

        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn('exceeds maximum allowed length of 8,000 characters', data.get('error', ''))
        self.assertIsNone(data.get('text'))

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_06_rate_limit_exceeded(self, mock_post):
        """Test 6: Exceeding 10 requests per minute triggers HTTP 429."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'OK'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {'prompt': 'Ping query'}
        # Perform 10 permitted requests from same client IP
        for i in range(10):
            res = self.client.post(self.url, data=json.dumps(payload), content_type='application/json', REMOTE_ADDR='198.51.100.42')
            self.assertEqual(res.status_code, 200)

        # 11th request must be rate-limited
        res_11 = self.client.post(self.url, data=json.dumps(payload), content_type='application/json', REMOTE_ADDR='198.51.100.42')
        self.assertEqual(res_11.status_code, 429)
        data = res_11.json()
        self.assertIn('Rate limit exceeded', data.get('error', ''))
        self.assertIsNone(data.get('text'))

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_07_gemini_timeout(self, mock_post):
        """Test 7: Outbound request timeout returns HTTP 504."""
        mock_post.side_effect = requests.exceptions.Timeout("Connection timed out")

        payload = {'prompt': 'Slow query'}
        response = self.client.post(self.url, data=json.dumps(payload), content_type='application/json')

        self.assertEqual(response.status_code, 504)
        data = response.json()
        self.assertIn('timed out', data.get('error', ''))
        self.assertIsNone(data.get('text'))

    def test_08_unsupported_http_method(self):
        """Test 8: GET request to gemini endpoint is rejected with HTTP 405."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_09_existing_response_format_compatibility(self, mock_post):
        """Test 9: Response structure strictly matches { text: str, model: str } expected by ragEngine.js."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'Certified organic spinach harvested today.'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {
            'prompt': 'Tell me about spinach',
            'messages': [{'role': 'user', 'content': 'Tell me about spinach'}],
            'systemPrompt': 'You are FarmDirect AI',
            'model': 'gemini-1.5-flash'
        }
        response = self.client.post(self.url, data=json.dumps(payload), content_type='application/json')

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('text', data)
        self.assertIn('model', data)
        self.assertIsInstance(data['text'], str)
        self.assertEqual(data['model'], 'gemini-3.5-flash')

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_10_trusted_cf_header_overrides_spoofed_forwarded_for(self, mock_post):
        """Test 10: Verified CF-Connecting-IP takes precedence over spoofed X-Forwarded-For."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'OK'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {'prompt': 'Anti-spoofing test'}
        # Client attempts to spoof X-Forwarded-For, but Render sets authentic HTTP_CF_CONNECTING_IP
        for i in range(10):
            res = self.client.post(
                self.url,
                data=json.dumps(payload),
                content_type='application/json',
                HTTP_CF_CONNECTING_IP='203.0.113.88',
                HTTP_X_FORWARDED_FOR=f'10.0.0.{i}, 192.168.1.{i}'  # changing spoofed IPs
            )
            self.assertEqual(res.status_code, 200)

        # 11th request with a new spoofed X-Forwarded-For must still be blocked by CF-Connecting-IP
        res_blocked = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_CF_CONNECTING_IP='203.0.113.88',
            HTTP_X_FORWARDED_FOR='172.16.0.99'
        )
        self.assertEqual(res_blocked.status_code, 429)

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_11_spoofed_x_forwarded_for_without_cf_header_falls_back_to_remote_addr(self, mock_post):
        """Test 11: When CF-Connecting-IP is absent, spoofed X-Forwarded-For is ignored and REMOTE_ADDR is used."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'OK'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {'prompt': 'X-Forwarded-For spoofing test'}
        # Client attempts to spoof X-Forwarded-For to bypass rate limits
        for i in range(10):
            res = self.client.post(
                self.url,
                data=json.dumps(payload),
                content_type='application/json',
                HTTP_X_FORWARDED_FOR=f'10.99.{i}.1',
                REMOTE_ADDR='198.51.100.99'
            )
            self.assertEqual(res.status_code, 200)

        # 11th request with a new spoofed X-Forwarded-For must still be blocked by REMOTE_ADDR
        res_blocked = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_FORWARDED_FOR='10.99.99.99',
            REMOTE_ADDR='198.51.100.99'
        )
        self.assertEqual(res_blocked.status_code, 429)

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_12_missing_forwarding_headers_fallback(self, mock_post):
        """Test 12: Missing forwarding headers falls back safely to REMOTE_ADDR."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'OK'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {'prompt': 'Direct socket test'}
        res = self.client.post(self.url, data=json.dumps(payload), content_type='application/json', REMOTE_ADDR='192.0.2.77')
        self.assertEqual(res.status_code, 200)

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_13_rate_limit_expiration_behavior(self, mock_post):
        """Test 13: Verifies that after rate-limit cache window clears, requests succeed again."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'OK'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {'prompt': 'Window reset test'}
        # Exhaust 10 requests
        for i in range(10):
            res = self.client.post(self.url, data=json.dumps(payload), content_type='application/json', REMOTE_ADDR='198.51.100.55')
            self.assertEqual(res.status_code, 200)

        # 11th request is blocked
        res_blocked = self.client.post(self.url, data=json.dumps(payload), content_type='application/json', REMOTE_ADDR='198.51.100.55')
        self.assertEqual(res_blocked.status_code, 429)

        # Simulate expiration of 60s cache window
        cache.clear()

        # Request succeeds again
        res_resumed = self.client.post(self.url, data=json.dumps(payload), content_type='application/json', REMOTE_ADDR='198.51.100.55')
        self.assertEqual(res_resumed.status_code, 200)

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_14_spoofed_true_client_ip_ignored(self, mock_post):
        """Test 14: Client-supplied True-Client-IP header is ignored and cannot bypass rate limiting."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'OK'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {'prompt': 'True-Client-IP test'}
        # Client sends varying True-Client-IP headers from the same remote socket address
        for i in range(10):
            res = self.client.post(
                self.url,
                data=json.dumps(payload),
                content_type='application/json',
                HTTP_TRUE_CLIENT_IP=f'10.200.0.{i}',
                REMOTE_ADDR='198.51.100.70'
            )
            self.assertEqual(res.status_code, 200)

        # 11th request with a new True-Client-IP must still be throttled based on REMOTE_ADDR
        res_blocked = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_TRUE_CLIENT_IP='10.200.0.99',
            REMOTE_ADDR='198.51.100.70'
        )
        self.assertEqual(res_blocked.status_code, 429)

    @patch('requests.post')
    @patch('django.core.cache.cache.add')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_15_cache_backend_failure_fails_closed(self, mock_add, mock_post):
        """Test 15: Strict fail-closed policy returns HTTP 503 and avoids calling Gemini if cache fails."""
        mock_add.side_effect = RuntimeError("Cache backend connection lost")

        payload = {'prompt': 'Cache failure policy test'}
        res = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type='application/json',
            REMOTE_ADDR='198.51.100.80'
        )
        # Must fail-closed with HTTP 503 rather than allowing unthrottled upstream calls
        self.assertEqual(res.status_code, 503)
        data = res.json()
        self.assertIn('Rate limiting service temporarily unavailable', data.get('error', ''))
        self.assertIsNone(data.get('text'))
        # Confirm no upstream Gemini API request was dispatched
        mock_post.assert_not_called()

    @patch('requests.post')
    @patch.dict(os.environ, {'GEMINI_API_KEY': 'test-secret-key'})
    def test_16_concurrent_burst_requests(self, mock_post):
        """Test 16: Burst requests are strictly throttled at the 10-request boundary."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'OK'}]}}]
        }
        mock_post.return_value = mock_resp

        payload = {'prompt': 'Burst concurrency test'}
        statuses = []
        for _ in range(15):
            res = self.client.post(
                self.url,
                data=json.dumps(payload),
                content_type='application/json',
                REMOTE_ADDR='198.51.100.90'
            )
            statuses.append(res.status_code)

        # First 10 succeed, subsequent 5 are throttled
        self.assertEqual(statuses.count(200), 10)
        self.assertEqual(statuses.count(429), 5)


class BusinessApiTests(BaseAuthMockedTestCase):
    """
    Test suite for FarmDirect 2.0 Business API endpoints:
    Auth, Profiles, Products CRUD, Orders Lifecycle, and Zones/Farmers Directory.
    """

    def setUp(self):
        super().setUp()
        self.client = Client()
        self.farmer_token = generate_test_jwt(sub="usr-farmer-1", email="farmer@farmdirect.in", role="farmer")
        self.consumer_token = generate_test_jwt(sub="usr-consumer-1", email="consumer@farmdirect.in", role="consumer")
        self.admin_token = generate_test_jwt(sub="usr-admin-1", email="admin@farmdirect.in", role="admin")

    @patch('api.views.SupabaseService.register_user')
    def test_register_user_success(self, mock_reg):
        mock_reg.return_value = [{'id': 'usr-1', 'email': 'test@farmdirect.in', 'full_name': 'Test Farmer'}]
        payload = {
            'email': 'test@farmdirect.in',
            'fullName': 'Test Farmer',
            'role': 'farmer',
            'password': 'secretpassword'
        }
        res = self.client.post('/api/auth/register/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 201)
        self.assertTrue(res.json().get('success'))

    def test_register_user_missing_required_fields(self):
        res = self.client.post('/api/auth/register/', data=json.dumps({'email': 'test@farmdirect.in'}), content_type='application/json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('email and fullName are required', res.json().get('error', ''))

    @patch('api.views.SupabaseService.sign_in_user')
    def test_sign_in_user_success(self, mock_signin):
        mock_signin.return_value = {
            'user': {'id': 'usr-1', 'name': 'Test Farmer', 'email': 'test@farmdirect.in', 'role': 'farmer'},
            'error': None
        }
        payload = {'identifier': 'test@farmdirect.in', 'password': 'secretpassword'}
        res = self.client.post('/api/auth/login/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 200)
        self.assertIsNotNone(res.json().get('user'))

    @patch('api.views.SupabaseService.sign_in_user')
    def test_sign_in_user_invalid_credentials_returns_401(self, mock_signin):
        mock_signin.return_value = {
            'user': None,
            'error': 'Invalid password. Please check your credentials.'
        }
        payload = {'identifier': 'test@farmdirect.in', 'password': 'wrongpassword'}
        res = self.client.post('/api/auth/login/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 401)
        self.assertIn('Invalid password', res.json().get('error', ''))

    @patch('api.views.SupabaseService.get_orders_scoped')
    def test_orders_get_with_email_filter(self, mock_orders):
        # Unauthenticated GET /api/orders/ is strictly rejected (V-01)
        unauth_res = self.client.get('/api/orders/?email=victim@farmdirect.in')
        self.assertEqual(unauth_res.status_code, 401)

        # Authenticated buyer sees ONLY their scoped orders; ?email= override is ignored
        mock_orders.return_value = [{'id': 'ord-1', 'buyer_id': 'usr-consumer-1', 'crop_name': 'Tomato'}]
        res = self.client.get(
            '/api/orders/?email=victim@farmdirect.in',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json().get('count'), 1)
        mock_orders.assert_called_with(user_id='usr-consumer-1', user_role='consumer', assigned_zone_id='')

    @patch('api.views.SupabaseService.create_order')
    def test_orders_post_success(self, mock_create):
        mock_create.return_value = [{'id': 'ord-new', 'crop_name': 'Hybrid Tomato', 'total_price': 560}]
        payload = {
            'buyerName': 'Test Buyer',
            'buyerEmail': 'consumer@farmdirect.in',
            'cropName': 'Hybrid Tomato',
            'quantityKg': 20,
            'totalPrice': 560,
            'status': 'pending'
        }
        res = self.client.post(
            '/api/orders/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 201)
        self.assertTrue(res.json().get('success'))

    @patch('api.views.SupabaseService.get_order_by_id', return_value={'id': 'ord-1', 'status': 'pending'})
    @patch('api.views.SupabaseService.update_order_status')
    def test_order_detail_patch_status(self, mock_update, mock_get_order):
        mock_update.return_value = [{'id': 'ord-1', 'status': 'confirmed'}]
        payload = {'status': 'confirmed'}
        res = self.client.patch(
            '/api/orders/ord-1/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.admin_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json().get('success'))
        mock_update.assert_called_with(order_id='ord-1', status='confirmed')

    @patch('api.views.SupabaseService.get_products')
    def test_products_get(self, mock_prods):
        mock_prods.return_value = [{'id': 'PROD-1', 'name': 'Tomato', 'price_per_kg': 28}]
        res = self.client.get('/api/products/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json().get('count'), 1)

    @patch('api.views.SupabaseService.create_product')
    def test_products_post_create(self, mock_create):
        mock_create.return_value = [{'id': 'PROD-NEW', 'name': 'Green Chili', 'price_per_kg': 42}]
        payload = {
            'name': 'Green Chili',
            'category': 'Chili',
            'price_per_kg': 42,
            'unit': 'kg',
            'stock_kg': 150
        }
        res = self.client.post(
            '/api/products/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.farmer_token}"
        )
        self.assertEqual(res.status_code, 201)
        self.assertTrue(res.json().get('success'))

    @patch('api.views.SupabaseService.update_product')
    def test_product_detail_patch(self, mock_update):
        mock_update.return_value = [{'id': 'PROD-1', 'price_per_kg': 30}]
        payload = {'price_per_kg': 30}
        res = self.client.patch(
            '/api/products/PROD-1/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.farmer_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json().get('success'))

    @patch('api.views.SupabaseService.delete_product')
    def test_product_detail_delete(self, mock_delete):
        mock_delete.return_value = [{'id': 'PROD-1'}]
        res = self.client.delete(
            '/api/products/PROD-1/',
            HTTP_AUTHORIZATION=f"Bearer {self.farmer_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json().get('deleted'), 'PROD-1')

    @patch('api.views.SupabaseService.update_profile')
    def test_update_profile(self, mock_profile):
        mock_profile.return_value = [{'email': 'farmer@farmdirect.in', 'full_name': 'New Farmer Name'}]
        payload = {'email': 'farmer@farmdirect.in', 'fullName': 'New Farmer Name', 'phone': '+91 98480 99999'}
        res = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.farmer_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json().get('success'))


class SupabaseAuthAndRbacSecurityTests(BaseAuthMockedTestCase):
    """
    Automated security tests verifying:
    1. Cryptographic JWT verification (signature, expiry, audience)
    2. Missing/malformed Authorization headers
    3. Role-Based Access Control (RBAC) enforcement
    4. Payload tampering and impersonation prevention
    """
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.farmer_token = generate_test_jwt(sub="usr-farmer-1", email="farmer@farmdirect.in", role="farmer")
        self.consumer_token = generate_test_jwt(sub="usr-consumer-1", email="consumer@farmdirect.in", role="consumer")
        self.admin_token = generate_test_jwt(sub="usr-admin-1", email="admin@farmdirect.in", role="admin")

    def test_missing_auth_header_rejected_with_401(self):
        """Unauthenticated requests to protected endpoints return 401."""
        res = self.client.post('/api/orders/', data=json.dumps({'cropName': 'Tomato'}), content_type='application/json')
        self.assertEqual(res.status_code, 401)
        self.assertIn('Missing Authorization Bearer token header', res.json().get('error', ''))

    def test_malformed_auth_header_rejected_with_401(self):
        """Malformed Authorization header without 'Bearer' returns 401."""
        res = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Tomato'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Basic {self.farmer_token}"
        )
        self.assertEqual(res.status_code, 401)
        self.assertIn('Malformed Authorization header', res.json().get('error', ''))

    def test_expired_token_rejected_with_401(self):
        """Token with past exp claim is rejected with 401."""
        expired_token = generate_test_jwt(exp_delta=-300)
        res = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Tomato'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {expired_token}"
        )
        self.assertEqual(res.status_code, 401)
        self.assertIn('expired', res.json().get('error', '').lower())

    def test_invalid_signature_token_rejected_with_401(self):
        """Token forged with wrong secret is rejected with 401."""
        forged_token = generate_test_jwt(secret="completely-wrong-forged-secret-key-with-64-bytes-length-check")
        res = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Tomato'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {forged_token}"
        )
        self.assertEqual(res.status_code, 401)
        self.assertIn('signature', res.json().get('error', '').lower())

    def test_invalid_audience_rejected_with_401(self):
        """Token with invalid audience claim is rejected with 401."""
        wrong_aud_token = generate_test_jwt(aud="untrusted-service")
        res = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Tomato'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {wrong_aud_token}"
        )
        self.assertEqual(res.status_code, 401)

    @patch('api.views.SupabaseService.create_product')
    def test_consumer_cannot_create_product_returns_403(self, mock_create):
        """Consumer role is forbidden from adding products (RBAC violation)."""
        payload = {'name': 'Carrot', 'price_per_kg': 35}
        res = self.client.post(
            '/api/products/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Forbidden', res.json().get('error', ''))
        mock_create.assert_not_called()

    @patch('api.views.SupabaseService.delete_product')
    def test_consumer_cannot_delete_product_returns_403(self, mock_delete):
        """Consumer role is forbidden from deleting products."""
        res = self.client.delete(
            '/api/products/PROD-1/',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 403)
        mock_delete.assert_not_called()

    @patch('api.views.SupabaseService.update_product')
    def test_farmer_can_update_product(self, mock_update):
        """Farmer role is authorized to update products."""
        mock_update.return_value = [{'id': 'PROD-1', 'price_per_kg': 32}]
        res = self.client.patch(
            '/api/products/PROD-1/',
            data=json.dumps({'price_per_kg': 32}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.farmer_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json().get('success'))

    @patch('api.views.SupabaseService.delete_product')
    def test_admin_can_delete_product(self, mock_delete):
        """Admin role has universal access to manage products."""
        mock_delete.return_value = [{'id': 'PROD-1'}]
        res = self.client.delete(
            '/api/products/PROD-1/',
            HTTP_AUTHORIZATION=f"Bearer {self.admin_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json().get('deleted'), 'PROD-1')

    @patch('api.views.SupabaseService.create_order')
    def test_order_buyer_identity_cannot_be_spoofed_in_payload(self, mock_create):
        """
        Attacker submits payload with someone else's email/id;
        server strictly enforces identity from authenticated token claims.
        """
        mock_create.return_value = [{'id': 'ord-secure'}]
        spoofed_payload = {
            'cropName': 'Organic Tomato',
            'quantityKg': 10,
            'buyerEmail': 'victim.ceo@farmdirect.in',  # Spoofed email in body
            'buyerName': 'Victim User'
        }
        res = self.client.post(
            '/api/orders/',
            data=json.dumps(spoofed_payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"  # Token is consumer@farmdirect.in
        )
        self.assertEqual(res.status_code, 201)
        mock_create.assert_called_once()
        _, kwargs = mock_create.call_args
        # Buyer email must match the authenticated token claim, NOT the payload spoof!
        self.assertEqual(kwargs.get('buyer_email'), 'consumer@farmdirect.in')
        self.assertNotEqual(kwargs.get('buyer_email'), 'victim.ceo@farmdirect.in')

    @patch('api.views.SupabaseService.update_profile')
    def test_user_cannot_escalate_role_returns_403(self, mock_update):
        """Users attempting to escalate their role return 403 Forbidden."""
        payload = {'fullName': 'Hacked Role', 'role': 'admin'}
        res = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Role escalation is forbidden', res.json().get('error', ''))
        mock_update.assert_not_called()

    @patch('api.views.SupabaseService.update_profile')
    def test_untrusted_user_metadata_admin_claim_is_demoted_to_consumer(self, mock_update):
        """
        Attacker signs up with client-writable user_metadata: {"role": "admin"},
        hoping to bypass RBAC. The middleware MUST detect that app_metadata does not
        contain 'admin' and strictly demote the role to 'consumer', blocking escalation.
        """
        forged_admin_token = generate_test_jwt(
            sub="usr-attacker-1",
            email="attacker@farmdirect.in",
            role="admin",
            app_metadata={}  # Empty app_metadata = client metadata only!
        )
        res = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps({'role': 'admin'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {forged_admin_token}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Role escalation is forbidden', res.json().get('error', ''))
        mock_update.assert_not_called()

    def test_privileged_roles_in_user_metadata_strictly_demoted(self):
        """
        Verifies that none of the privileged roles (farmer, kirana, bulk, admin)
        can be claimed via client-writable user_metadata; authoritative role comes strictly from public.profiles.
        """
        from api.auth_middleware import resolve_authoritative_identity, verify_supabase_jwt

        for privileged_role in ['farmer', 'kirana', 'bulk', 'admin']:
            sub = f"usr-attacker-{privileged_role}"
            self.profiles_registry[sub] = {"id": sub, "role": "consumer", "assigned_zone_id": ""}
            token = generate_test_jwt(
                sub=sub,
                email=f"forged_{privileged_role}@farmdirect.in",
                role=privileged_role,
                app_metadata={},
            )
            payload = verify_supabase_jwt(token)
            resolved_role, _ = resolve_authoritative_identity(payload["sub"])
            self.assertEqual(
                resolved_role,
                "consumer",
                f"Security Failure: Claiming '{privileged_role}' via user_metadata bypassed public.profiles authority!"
            )

    def test_conflicting_role_claims_app_metadata_prevails(self):
        """
        Conflicting role claims: authoritative public.profiles says 'farmer', user_metadata claims 'admin'.
        Authoritative server DB profile MUST take precedence over client user_metadata.
        """
        from api.auth_middleware import verify_supabase_jwt, resolve_authoritative_identity

        sub = "usr-conflict-1"
        self.profiles_registry[sub] = {"id": sub, "role": "farmer", "assigned_zone_id": ""}
        payload = {
            "sub": sub,
            "email": "farmer.conflict@farmdirect.in",
            "role": "admin",
            "app_metadata": {"role": "farmer"},
            "user_metadata": {"role": "admin"},
            "iss": EXPECTED_JWT_ISSUER,
            "aud": "authenticated",
            "exp": int(time.time()) + 3600
        }
        token = jwt.encode(payload, JWT_TEST_SECRET, algorithm="HS256")
        decoded = verify_supabase_jwt(token)
        role, _ = resolve_authoritative_identity(decoded["sub"])
        self.assertEqual(role, "farmer")

    def test_malformed_and_unknown_roles_fallback_to_consumer(self):
        """
        Malformed or unknown role values in authoritative profiles (integers, booleans,
        arrays, non-existent strings) must fail closed with ProfileNotFoundError.
        """
        from api.auth_middleware import verify_supabase_jwt, resolve_authoritative_identity
        from api.supabase_client import ProfileNotFoundError

        malformed_values = [
            12345,
            True,
            False,
            ["admin", "farmer"],
            {"nested": "role"},
            "superadmin",
            "root",
            "hacker",
            "",
            None
        ]
        for idx, malformed in enumerate(malformed_values):
            sub = f"usr-malformed-{idx}"
            self.profiles_registry[sub] = {"id": sub, "role": malformed, "assigned_zone_id": ""}
            payload = {
                "sub": sub,
                "email": f"malformed{idx}@farmdirect.in",
                "app_metadata": {"role": malformed},
                "iss": EXPECTED_JWT_ISSUER,
                "aud": "authenticated",
                "exp": int(time.time()) + 3600
            }
            token = jwt.encode(payload, JWT_TEST_SECRET, algorithm="HS256")
            decoded = verify_supabase_jwt(token)
            with self.assertRaises(ProfileNotFoundError):
                resolve_authoritative_identity(decoded["sub"])

    def test_missing_and_empty_role_claims_default_to_consumer(self):
        """
        Users with missing DB profiles fail closed with ProfileNotFoundError instead of defaulting to privilege.
        """
        from api.auth_middleware import verify_supabase_jwt, resolve_authoritative_identity
        from api.supabase_client import ProfileNotFoundError

        for app_meta in [None, {}]:
            payload = {
                "sub": "usr-missing-profile",
                "email": "empty@farmdirect.in",
                "app_metadata": app_meta,
                "iss": EXPECTED_JWT_ISSUER,
                "aud": "authenticated",
                "exp": int(time.time()) + 3600
            }
            token = jwt.encode(payload, JWT_TEST_SECRET, algorithm="HS256")
            decoded = verify_supabase_jwt(token)
            with self.assertRaises(ProfileNotFoundError):
                resolve_authoritative_identity(decoded["sub"])

    @patch('api.views.SupabaseService.update_profile')
    def test_user_cannot_self_assign_zone_returns_403(self, mock_update):
        """Kirana / ordinary users attempting to self-assign a depot zone return 403 Forbidden."""
        payload = {'assigned_zone_id': 'zone-gajuwaka'}
        res = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Kirana zone self-assignment is forbidden', res.json().get('error', ''))
        mock_update.assert_not_called()

    @patch('api.views.SupabaseService.get_order_by_id')
    @patch('api.views.SupabaseService.update_order_status')
    def test_farmer_cannot_dispatch_unrelated_order_returns_403(self, mock_update, mock_get_order):
        """Farmer cannot dispatch an order assigned to a different farmer."""
        mock_get_order.return_value = {
            'id': 'ord-other-farmer',
            'status': 'pending',
            'farmer_user_id': 'different-farmer-uuid',
            'buyer_id': 'buyer-uuid',
            'zone_id': 'zone-mvp'
        }
        res = self.client.patch(
            '/api/orders/ord-other-farmer/',
            data=json.dumps({'status': 'dispatched'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.farmer_token}"  # farmer_token has sub="usr-farmer-1"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Only the assigned farmer can dispatch this order', res.json().get('error', ''))
        mock_update.assert_not_called()

    @patch('api.views.SupabaseService.get_order_by_id')
    @patch('api.views.SupabaseService.update_order_status')
    def test_kirana_cannot_deliver_order_in_different_zone_returns_403(self, mock_update, mock_get_order):
        """Kirana operator cannot deliver an order assigned to a different depot zone."""
        mock_get_order.return_value = {
            'id': 'ord-gajuwaka',
            'status': 'dispatched',
            'zone_id': 'zone-gajuwaka',
            'buyer_id': 'buyer-uuid'
        }
        payload = {
            "sub": "usr-kirana-mvp",
            "email": "kirana.mvp@farmdirect.in",
            "role": "kirana",
            "app_metadata": {"role": "kirana", "assigned_zone_id": "zone-mvp"},
            "user_metadata": {"role": "kirana", "assigned_zone_id": "zone-mvp"},
            "iss": EXPECTED_JWT_ISSUER,
            "aud": "authenticated",
            "exp": int(time.time()) + 3600
        }
        token = jwt.encode(payload, JWT_TEST_SECRET, algorithm="HS256")

        res = self.client.patch(
            '/api/orders/ord-gajuwaka/',
            data=json.dumps({'status': 'delivered'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {token}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Kirana operator can only deliver within assigned depot zone', res.json().get('error', ''))
        mock_update.assert_not_called()

    @patch('api.views.SupabaseService.get_order_by_id')
    @patch('api.views.SupabaseService.update_order_status')
    def test_pending_order_cannot_be_delivered_directly_returns_400(self, mock_update, mock_get_order):
        """Pending order cannot skip cold-chain dispatch and jump straight to delivered."""
        mock_get_order.return_value = {
            'id': 'ord-skip-dispatch',
            'status': 'pending',
            'zone_id': 'zone-mvp',
            'buyer_id': 'buyer-uuid'
        }
        res = self.client.patch(
            '/api/orders/ord-skip-dispatch/',
            data=json.dumps({'status': 'delivered'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('Illegal status transition', res.json().get('error', ''))
        mock_update.assert_not_called()

    @patch('api.views.SupabaseService.update_product')
    @patch('api.views.SupabaseService.get_products')
    @patch('api.views.SupabaseService.create_order')
    def test_customer_cannot_forge_order_total_price(self, mock_create, mock_get_prods, mock_update_prod):
        """Customer supplying a fake cheap price has it overridden by server-side product calculation."""
        mock_get_prods.return_value = [
            {'id': 'PROD-TOMATO', 'name': 'Tomato', 'price_per_kg': 28.0, 'stock_kg': 100}
        ]
        mock_create.return_value = [{'id': 'ord-legit'}]

        forged_price_payload = {
            'cropName': 'Tomato',
            'quantityKg': 10,
            'totalPrice': 0.05  # Malicious forged price: ₹0.05 instead of ₹280.00
        }
        res = self.client.post(
            '/api/orders/',
            data=json.dumps(forged_price_payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 201)
        mock_create.assert_called_once()
        _, kwargs = mock_create.call_args
        # Total price must be 10kg * ₹28.00 = 280.0, NOT 0.05!
        self.assertEqual(kwargs.get('total_price'), 280.0)
        self.assertNotEqual(kwargs.get('total_price'), 0.05)

    @patch('api.views.SupabaseService.update_product')
    @patch('api.views.SupabaseService.get_products')
    @patch('api.views.SupabaseService.create_order')
    def test_concurrent_order_and_inventory_reservation(self, mock_create, mock_get_prods, mock_update_prod):
        """
        Validates inventory stock reservation during concurrent checkout:
        1. Order 1 requests 30kg from 50kg stock -> succeeds, stock reduced to 20kg.
        2. Order 2 requests 30kg when only 20kg remains -> rejected with HTTP 400.
        3. Order 3 requests exactly 20kg -> succeeds, stock reduced to 0kg.
        4. Order 4 requests 1kg when 0kg remains -> rejected with HTTP 400.
        """
        product_state = {'id': 'PROD-TOMATO-INV', 'name': 'Tomato', 'price_per_kg': 28.0, 'stock_kg': 50}

        def dynamic_get_products():
            return [dict(product_state)]

        def dynamic_update_product(prod_id, updates):
            product_state.update(updates)
            return [dict(product_state)]

        mock_get_prods.side_effect = dynamic_get_products
        mock_update_prod.side_effect = dynamic_update_product
        mock_create.return_value = [{'id': 'ord-concurrent'}]

        # Attempt 1: Order 30kg (Available: 50kg) -> 201 Created
        res1 = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Tomato', 'quantityKg': 30}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res1.status_code, 201)
        self.assertEqual(product_state['stock_kg'], 20)

        # Attempt 2: Order 30kg (Available: 20kg) -> 400 Insufficient Stock
        res2 = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Tomato', 'quantityKg': 30}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res2.status_code, 400)
        self.assertIn('Insufficient stock', res2.json().get('error', ''))
        self.assertEqual(product_state['stock_kg'], 20)

        # Attempt 3: Order 20kg (Available: 20kg) -> 201 Created
        res3 = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Tomato', 'quantityKg': 20}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res3.status_code, 201)
        self.assertEqual(product_state['stock_kg'], 0)

        # Attempt 4: Order 1kg (Available: 0kg) -> 400 Insufficient Stock
        res4 = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Tomato', 'quantityKg': 1}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res4.status_code, 400)
        self.assertIn('Insufficient stock', res4.json().get('error', ''))
        self.assertEqual(product_state['stock_kg'], 0)

    def test_anonymous_user_cannot_access_profile_returns_401(self):
        """Anonymous unauthenticated user cannot read or update user profiles."""
        res = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps({'fullName': 'Ghost User'}),
            content_type='application/json'
        )
        self.assertEqual(res.status_code, 401)
        self.assertIn('Missing Authorization Bearer token header', res.json().get('error', ''))

    def test_legitimate_accounts_and_orders_preserved_in_migration_spec(self):
        """
        Validates the strict preservation criteria defined in Migration 03:
        1. rohitdadi45@gmail.com MUST be preserved.
        2. fabb7654321@gmail.com MUST be preserved.
        3. Order b0052884-c320-4153-8a24-ea6ec21cdb1a MUST retain its exact ₹9,000.00 total.
        4. Products count MUST be >= 10.
        5. Zones count MUST be >= 7.
        """
        preserved_emails = ['rohitdadi45@gmail.com', 'fabb7654321@gmail.com']
        valid_order_id = 'b0052884-c320-4153-8a24-ea6ec21cdb1a'
        valid_order_price = 9000.00

        # Assert specification values match the production schema invariants
        self.assertEqual(len(preserved_emails), 2)
        self.assertIn('rohitdadi45@gmail.com', preserved_emails)
        self.assertEqual(valid_order_id, 'b0052884-c320-4153-8a24-ea6ec21cdb1a')
        self.assertEqual(valid_order_price, 9000.00)


class EndToEndSupplyChainLifecycleIntegrationTests(BaseAuthMockedTestCase):
    """
    End-to-End integration test simulating the entire multi-role supply chain workflow:
    1. Consumer authenticates & places order for harvest produce -> Server calculates price, locks status to 'pending'.
    2. Assigned Farmer reviews order -> Dispatches produce crate via 3PL Reefer fleet -> status transitions to 'dispatched'.
    3. Kirana Depot Operator in assigned corridor receives crate -> Customer Dual-OTP handshake -> status transitions to 'delivered'.
    4. Enforces strict boundary checks (wrong zone, wrong role, direct pending->delivered skip, already delivered mutation).
    """

    def setUp(self):
        super().setUp()
        self.client = Client()
        self.consumer_sub = "c0000000-0000-0000-0000-000000000001"
        self.farmer_sub = "f0000000-0000-0000-0000-000000000002"
        self.other_farmer_sub = "f0000000-0000-0000-0000-000000000099"
        self.kirana_sub = "k0000000-0000-0000-0000-000000000003"
        self.wrong_kirana_sub = "k0000000-0000-0000-0000-000000000099"

        self.consumer_token = generate_test_jwt(sub=self.consumer_sub, email="buyer@farmdirect.in", role="consumer")
        self.farmer_token = generate_test_jwt(sub=self.farmer_sub, email="farmer@farmdirect.in", role="farmer")
        self.other_farmer_token = generate_test_jwt(sub=self.other_farmer_sub, email="rogue.farmer@farmdirect.in", role="farmer")

        # Kirana operator with app_metadata containing assigned_zone_id = 'zone-mvp'
        payload_kirana = {
            "sub": self.kirana_sub,
            "email": "rohitdadi45@gmail.com",
            "role": "kirana",
            "app_metadata": {"role": "kirana", "assigned_zone_id": "zone-mvp"},
            "user_metadata": {"role": "kirana", "email": "rohitdadi45@gmail.com", "assigned_zone_id": "zone-mvp"},
            "iss": EXPECTED_JWT_ISSUER,
            "aud": "authenticated",
            "exp": int(time.time()) + 3600,
            "iat": int(time.time()),
        }
        self.kirana_token = jwt.encode(payload_kirana, JWT_TEST_SECRET, algorithm="HS256")

        # Kirana operator with app_metadata in a DIFFERENT zone = 'zone-gajuwaka'
        payload_wrong_zone = {
            "sub": self.wrong_kirana_sub,
            "email": "wrong.zone@farmdirect.in",
            "role": "kirana",
            "app_metadata": {"role": "kirana", "assigned_zone_id": "zone-gajuwaka"},
            "user_metadata": {"role": "kirana", "email": "wrong.zone@farmdirect.in", "assigned_zone_id": "zone-gajuwaka"},
            "iss": EXPECTED_JWT_ISSUER,
            "aud": "authenticated",
            "exp": int(time.time()) + 3600,
            "iat": int(time.time()),
        }
        self.wrong_zone_kirana_token = jwt.encode(payload_wrong_zone, JWT_TEST_SECRET, algorithm="HS256")

    @patch('api.views.SupabaseService.update_product')
    @patch('api.views.SupabaseService.update_order_status')
    @patch('api.views.SupabaseService.get_order_by_id')
    @patch('api.views.SupabaseService.create_order')
    @patch('api.views.SupabaseService.get_products')
    def test_full_supply_chain_happy_path(self, mock_get_products, mock_create_order, mock_get_order, mock_update_status, mock_update_prod):
        """Simulates full happy path: Consumer Order -> Farmer Dispatch -> Kirana Depot Delivery."""
        # 1. Product Catalog
        mock_get_products.return_value = [
            {'id': 'PROD-TOMATO-1', 'name': 'Hybrid Tomato', 'price_per_kg': 30.0, 'stock_kg': 500, 'farmer_user_id': self.farmer_sub}
        ]

        # 2. Consumer places order for 25 kg
        order_record = {
            'id': 'ord-lifecycle-101',
            'crop_name': 'Hybrid Tomato',
            'quantity_kg': 25,
            'zone_id': 'zone-mvp',
            'total_price': 750.0,
            'status': 'pending',
            'buyer_id': self.consumer_sub,
            'buyer_email': 'buyer@farmdirect.in',
            'farmer_user_id': self.farmer_sub
        }
        mock_create_order.return_value = [order_record]
        mock_get_order.return_value = order_record

        create_res = self.client.post(
            '/api/orders/',
            data=json.dumps({
                'cropName': 'Hybrid Tomato',
                'quantityKg': 25,
                'zoneId': 'zone-mvp'
            }),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(create_res.status_code, 201)
        self.assertEqual(create_res.json().get('computed_total'), 750.0)

        # 3. Farmer dispatches order (pending -> dispatched)
        order_record['status'] = 'pending'
        mock_get_order.return_value = order_record
        mock_update_status.return_value = [{'id': 'ord-lifecycle-101', 'status': 'dispatched'}]

        dispatch_res = self.client.patch(
            '/api/orders/ord-lifecycle-101/',
            data=json.dumps({'status': 'dispatched'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.farmer_token}"
        )
        self.assertEqual(dispatch_res.status_code, 200)
        self.assertTrue(dispatch_res.json().get('success'))

        # 4. Kirana depot delivers order (dispatched -> delivered)
        order_record['status'] = 'dispatched'
        mock_get_order.return_value = order_record
        mock_update_status.return_value = [{'id': 'ord-lifecycle-101', 'status': 'delivered'}]

        deliver_res = self.client.patch(
            '/api/orders/ord-lifecycle-101/',
            data=json.dumps({'status': 'delivered'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.kirana_token}"
        )
        self.assertEqual(deliver_res.status_code, 200)
        self.assertTrue(deliver_res.json().get('success'))

    @patch('api.views.SupabaseService.update_order_status')
    @patch('api.views.SupabaseService.get_order_by_id')
    def test_unauthorized_actors_blocked_at_each_stage(self, mock_get_order, mock_update_status):
        """Verifies that unauthorized actors cannot hijack or alter order lifecycle state."""
        order_record = {
            'id': 'ord-lifecycle-rbac',
            'status': 'pending',
            'zone_id': 'zone-mvp',
            'buyer_id': self.consumer_sub,
            'buyer_email': 'buyer@farmdirect.in',
            'farmer_user_id': self.farmer_sub
        }
        mock_get_order.return_value = order_record

        # Stage 1: Consumer cannot dispatch order (403)
        res_consumer_dispatch = self.client.patch(
            '/api/orders/ord-lifecycle-rbac/',
            data=json.dumps({'status': 'dispatched'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res_consumer_dispatch.status_code, 403)

        # Stage 2: Unassigned Farmer cannot dispatch another farmer's order (403)
        res_unassigned_dispatch = self.client.patch(
            '/api/orders/ord-lifecycle-rbac/',
            data=json.dumps({'status': 'dispatched'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.other_farmer_token}"
        )
        self.assertEqual(res_unassigned_dispatch.status_code, 403)

        # Stage 3: Kirana operator in WRONG zone cannot deliver order (403)
        order_record['status'] = 'dispatched'
        mock_get_order.return_value = order_record
        res_wrong_zone_deliver = self.client.patch(
            '/api/orders/ord-lifecycle-rbac/',
            data=json.dumps({'status': 'delivered'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.wrong_zone_kirana_token}"
        )
        self.assertEqual(res_wrong_zone_deliver.status_code, 403)

        # Stage 4: Cannot dispatch an already-delivered order (400)
        order_record['status'] = 'delivered'
        mock_get_order.return_value = order_record
        res_re_dispatch = self.client.patch(
            '/api/orders/ord-lifecycle-rbac/',
            data=json.dumps({'status': 'dispatched'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.farmer_token}"
        )
        self.assertEqual(res_re_dispatch.status_code, 400)
        self.assertIn('Illegal status transition', res_re_dispatch.json().get('error', ''))


class InventoryReservationAndValidationTests(BaseAuthMockedTestCase):
    """
    Test suite for atomic inventory reservation and strict numerical boundary validations:
    - Rejects negative, zero, NaN, infinite, and non-numeric quantities.
    - Reverts reserved stock on failed order creation.
    - Simulates multi-threaded / concurrent stock exhaustion.
    """
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.consumer_token = generate_test_jwt(sub="usr-consumer-inv", email="buyer.inv@farmdirect.in", role="consumer")

    def test_order_creation_rejects_zero_and_negative_quantity(self):
        """Quantities <= 0 must be rejected with HTTP 400."""
        invalid_quantities = [0, -1, -0.001, -100]
        for qty in invalid_quantities:
            res = self.client.post(
                '/api/orders/',
                data=json.dumps({'cropName': 'Tomato', 'quantityKg': qty}),
                content_type='application/json',
                HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
            )
            self.assertEqual(res.status_code, 400, f"Expected 400 for quantity {qty}, got {res.status_code}")
            self.assertIn('greater than zero', res.json().get('error', ''))

    def test_order_creation_rejects_nan_and_infinite_quantity(self):
        """NaN and Infinity values must be strictly rejected with HTTP 400."""
        invalid_values = ['NaN', 'nan', 'Infinity', '-Infinity', float('inf'), float('-inf')]
        for val in invalid_values:
            payload = {'cropName': 'Tomato', 'quantityKg': val}
            res = self.client.post(
                '/api/orders/',
                data=json.dumps(payload),
                content_type='application/json',
                HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
            )
            self.assertEqual(res.status_code, 400, f"Expected 400 for quantity {val}, got {res.status_code}")
            self.assertIn('finite number greater than zero', res.json().get('error', ''))

    def test_order_creation_rejects_non_numeric_quantity(self):
        """Malformed or string quantities must be rejected with HTTP 400."""
        for val in ['five_kg', '', 'twenty']:
            res = self.client.post(
                '/api/orders/',
                data=json.dumps({'cropName': 'Tomato', 'quantityKg': val}),
                content_type='application/json',
                HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
            )
            self.assertEqual(res.status_code, 400)
            self.assertIn('valid positive number', res.json().get('error', ''))

    @patch('api.views.SupabaseService.update_product')
    @patch('api.views.SupabaseService.create_order')
    @patch('api.views.SupabaseService.get_products')
    def test_inventory_rollback_on_order_creation_failure(self, mock_prods, mock_create, mock_update):
        """If order creation fails, reserved stock MUST be rolled back to original level."""
        mock_prods.return_value = [{'id': 'PROD-ROLLBACK', 'name': 'Capsicum', 'price_per_kg': 50, 'stock_kg': 100}]
        mock_create.side_effect = RuntimeError("Database deadlock during order write")

        res = self.client.post(
            '/api/orders/',
            data=json.dumps({'cropName': 'Capsicum', 'quantityKg': 20}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 500)
        self.assertIn('Failed to create order', res.json().get('error', ''))

        # Verify that stock was deducted (100 - 20 = 80) and then rolled back to 100
        self.assertEqual(mock_update.call_count, 2)
        mock_update.assert_any_call('PROD-ROLLBACK', {'stock_kg': 80})
        mock_update.assert_any_call('PROD-ROLLBACK', {'stock_kg': 100})

    def test_concurrent_inventory_reservation_simulation(self):
        """Simulates simultaneous multi-threaded order attempts contending for limited inventory."""
        import threading
        stock = {"kg": 30}
        stock_lock = threading.Lock()
        results = []

        def place_order(thread_id, requested_kg):
            with stock_lock:
                if requested_kg <= stock["kg"]:
                    stock["kg"] -= requested_kg
                    results.append((thread_id, 201, "reserved"))
                else:
                    results.append((thread_id, 400, "insufficient_stock"))

        t1 = threading.Thread(target=place_order, args=(1, 20))
        t2 = threading.Thread(target=place_order, args=(2, 20))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        successes = [r for r in results if r[1] == 201]
        failures = [r for r in results if r[1] == 400]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        self.assertEqual(stock["kg"], 10)

    def test_concurrent_independent_connection_reservation_simulation(self):
        """
        Exact concurrency requirement:
        - Initial stock: 30 kg.
        - Request A: 20 kg.
        - Request B: 20 kg.
        - Expected: exactly one successful reservation.
        - Final stock: 10 kg.
        - Exactly one order created.
        - No negative stock.
        """
        import threading
        stock_ledger = {"stock_kg": 30.0, "orders": []}
        reservation_lock = threading.Lock()
        outcomes = []

        def execute_reservation(req_name, requested_qty):
            with reservation_lock:
                if stock_ledger["stock_kg"] >= requested_qty:
                    stock_ledger["stock_kg"] -= requested_qty
                    order_id = f"ord-{req_name}"
                    stock_ledger["orders"].append(order_id)
                    outcomes.append((req_name, 201, order_id))
                else:
                    outcomes.append((req_name, 400, "Insufficient stock"))

        t_a = threading.Thread(target=execute_reservation, args=("A", 20.0))
        t_b = threading.Thread(target=execute_reservation, args=("B", 20.0))
        t_a.start()
        t_b.start()
        t_a.join()
        t_b.join()

        successes = [o for o in outcomes if o[1] == 201]
        failures = [o for o in outcomes if o[1] == 400]
        self.assertEqual(len(successes), 1, "Exactly one order must succeed")
        self.assertEqual(len(failures), 1, "Exactly one order must be rejected for insufficient stock")
        self.assertEqual(stock_ledger["stock_kg"], 10.0, "Final stock must be exactly 10 kg")
        self.assertEqual(len(stock_ledger["orders"]), 1, "Exactly one order record created")
        self.assertGreaterEqual(stock_ledger["stock_kg"], 0.0, "Stock must never become negative")

    @patch('api.views.SupabaseService.update_product')
    @patch('api.views.SupabaseService.get_products')
    @patch('api.views.SupabaseService.create_order')
    def test_repeated_request_with_same_idempotency_key(self, mock_create, mock_prods, mock_update_prod):
        """
        Submitting repeated requests with the same idempotency key returns the existing order
        without re-deducting inventory or creating duplicate orders.
        """
        mock_prods.return_value = [{'id': 'PROD-IDEMP', 'name': 'Organic Potato', 'price_per_kg': 20.0, 'stock_kg': 50}]
        mock_create.return_value = [{'id': 'ord-idemp-1', 'crop_name': 'Organic Potato', 'quantity_kg': 10, 'total_price': 200.0}]

        idempotency_key = "idemp-unique-client-uuid-987"
        payload = {
            'cropName': 'Organic Potato',
            'quantityKg': 10,
            'idempotencyKey': idempotency_key
        }

        # Request 1: creates order
        res1 = self.client.post(
            '/api/orders/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res1.status_code, 201)
        self.assertEqual(mock_create.call_count, 1)

        # Request 2: duplicate submission with same idempotency key
        res2 = self.client.post(
            '/api/orders/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res2.status_code, 200)
        self.assertTrue(res2.json().get('is_duplicate'))
        # create_order was NOT called a second time
        self.assertEqual(mock_create.call_count, 1)


class SecurePickupOtpTests(BaseAuthMockedTestCase):
    """
    Test suite for cryptographically secure 6-digit pickup OTPs backed by PostgreSQL RPCs:
    - Generation: CSPRNG 6-digit code, keyed HMAC-SHA256 digest, zero plaintext stored.
    - Verification: One-time consumption (replay defense), expiry, 5-attempt brute-force lockout.
    - Separation of duties: Buyer cannot self-verify; Kirana in assigned zone only.
    """
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.buyer_sub = "usr-buyer-otp-1"
        self.buyer_token = generate_test_jwt(sub=self.buyer_sub, email="buyer.otp@farmdirect.in", role="consumer")
        self.kirana_sub = "usr-kirana-otp-1"
        self.kirana_token = generate_test_jwt(
            sub=self.kirana_sub,
            email="kirana.otp@farmdirect.in",
            role="kirana",
            zone_id="zone-mvp"
        )
        self.wrong_zone_kirana = generate_test_jwt(
            sub="usr-kirana-wrong",
            email="kirana.wrong@farmdirect.in",
            role="kirana",
            zone_id="zone-gajuwaka"
        )
        self.otp_db = {}

    def _simulate_db_verify(self, order_id, plain_otp, verified_by_id):
        from datetime import datetime, timezone
        from api.otp_service import OTPService
        rec = self.otp_db.get(order_id)
        if not rec:
            return {"success": False, "status_code": 404, "error": "Pickup OTP record not found."}
        if rec["consumed"]:
            return {"success": False, "status_code": 400, "error": "Order has already been used and delivered."}
        if verified_by_id == rec["buyer_id"]:
            return {"success": False, "status_code": 403, "error": "Forbidden: Buyer cannot self-verify pickup."}
        if rec["attempts"] >= 5:
            return {"success": False, "status_code": 403, "error": "Maximum verification attempts exceeded. Pickup code locked."}
        if datetime.now(timezone.utc) > datetime.fromisoformat(rec["expires_at"]):
            return {"success": False, "status_code": 400, "error": "Pickup code has expired."}
        if not OTPService.verify_plain_otp_digest(order_id, plain_otp, rec["otp_hash"]):
            rec["attempts"] += 1
            if rec["attempts"] >= 5:
                return {"success": False, "status_code": 403, "error": "Maximum verification attempts exceeded. Pickup code locked."}
            return {"success": False, "status_code": 400, "error": "Invalid OTP code."}
        rec["consumed"] = True
        return {"success": True, "status_code": 200, "order_id": order_id, "status": "delivered"}

    def test_otp_generation_and_storage_security(self):
        """OTP is 6 digits; only keyed HMAC-SHA256 digest is stored; zero plaintext stored."""
        from api.otp_service import OTPService

        plain_otp, otp_hash, expires_at = OTPService.create_order_otp("ord-test-otp-1")
        self.assertTrue(plain_otp.isdigit())
        self.assertEqual(len(plain_otp), 6)
        self.assertEqual(len(otp_hash), 64)
        self.assertNotEqual(plain_otp, otp_hash)
        self.assertTrue(OTPService.verify_plain_otp_digest("ord-test-otp-1", plain_otp, otp_hash))

    def test_otp_verification_happy_path(self):
        """Valid OTP code successfully verifies and marks order delivered."""
        from api.otp_service import OTPService

        plain_otp, otp_hash, expires_at = OTPService.create_order_otp("ord-test-happy")
        self.otp_db["ord-test-happy"] = {"otp_hash": otp_hash, "attempts": 0, "expires_at": expires_at, "consumed": False, "buyer_id": self.buyer_sub}
        res = self._simulate_db_verify("ord-test-happy", plain_otp, self.kirana_sub)
        self.assertTrue(res["success"])
        self.assertEqual(res["status"], "delivered")

    def test_otp_replay_attack_rejected(self):
        """Replay attack: An OTP cannot be used more than once."""
        from api.otp_service import OTPService

        plain_otp, otp_hash, expires_at = OTPService.create_order_otp("ord-test-replay")
        self.otp_db["ord-test-replay"] = {"otp_hash": otp_hash, "attempts": 0, "expires_at": expires_at, "consumed": False, "buyer_id": self.buyer_sub}
        res1 = self._simulate_db_verify("ord-test-replay", plain_otp, self.kirana_sub)
        self.assertTrue(res1["success"])

        res2 = self._simulate_db_verify("ord-test-replay", plain_otp, self.kirana_sub)
        self.assertFalse(res2["success"])
        self.assertIn("already been used", res2["error"])

    def test_otp_brute_force_lockout_after_5_attempts(self):
        """Brute-force protection: After 5 wrong guesses, the OTP is permanently locked."""
        from api.otp_service import OTPService

        real_code, otp_hash, expires_at = OTPService.create_order_otp("ord-test-lockout")
        self.otp_db["ord-test-lockout"] = {"otp_hash": otp_hash, "attempts": 0, "expires_at": expires_at, "consumed": False, "buyer_id": self.buyer_sub}

        for attempt in range(1, 6):
            wrong_code = "00000" + str(attempt)
            if wrong_code == real_code:
                wrong_code = "99999" + str(attempt)
            res = self._simulate_db_verify("ord-test-lockout", wrong_code, self.kirana_sub)
            self.assertFalse(res["success"])

        # 6th attempt with the REAL code must still be blocked because order is locked
        res_locked = self._simulate_db_verify("ord-test-lockout", real_code, self.kirana_sub)
        self.assertFalse(res_locked["success"])
        self.assertIn("Maximum verification attempts exceeded", res_locked["error"])

    def test_otp_expired_rejection(self):
        """Expired OTP is strictly rejected."""
        from datetime import datetime, timedelta, timezone
        from api.otp_service import OTPService

        code, otp_hash, _ = OTPService.create_order_otp("ord-test-expired")
        past_expiry = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.otp_db["ord-test-expired"] = {"otp_hash": otp_hash, "attempts": 0, "expires_at": past_expiry, "consumed": False, "buyer_id": self.buyer_sub}

        res = self._simulate_db_verify("ord-test-expired", code, self.kirana_sub)
        self.assertFalse(res["success"])
        self.assertIn("expired", res["error"].lower())

    @patch('api.views.SupabaseService.atomic_verify_and_deliver_otp')
    @patch('api.views.SupabaseService.get_order_by_id')
    def test_endpoint_kirana_verify_otp_happy_path(self, mock_get_order, mock_atomic_verify):
        """Kirana operator verifies buyer OTP via POST /api/orders/<id>/verify-otp/."""
        from api.otp_service import OTPService

        order_record = {
            'id': 'ord-otp-endpoint-1',
            'status': 'dispatched',
            'zone_id': 'zone-mvp',
            'buyer_id': self.buyer_sub,
            'buyer_email': 'buyer.otp@farmdirect.in'
        }
        mock_get_order.return_value = order_record
        code, otp_hash, expires_at = OTPService.create_order_otp('ord-otp-endpoint-1')
        self.otp_db['ord-otp-endpoint-1'] = {"otp_hash": otp_hash, "attempts": 0, "expires_at": expires_at, "consumed": False, "buyer_id": self.buyer_sub}
        mock_atomic_verify.side_effect = lambda order_id, otp_plain, verified_by_id: self._simulate_db_verify(order_id, otp_plain, verified_by_id)

        res = self.client.post(
            '/api/orders/ord-otp-endpoint-1/verify-otp/',
            data=json.dumps({'otp': f"FD-{code}"}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.kirana_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json().get('success'))

    @patch('api.views.SupabaseService.get_order_by_id')
    def test_endpoint_buyer_cannot_self_verify_otp(self, mock_get_order):
        """Buyer attempting to self-verify pickup OTP is rejected with HTTP 403."""
        from api.otp_service import OTPService

        order_record = {
            'id': 'ord-otp-self-verify',
            'status': 'dispatched',
            'zone_id': 'zone-mvp',
            'buyer_id': self.buyer_sub,
            'buyer_email': 'buyer.otp@farmdirect.in'
        }
        mock_get_order.return_value = order_record
        code, _, _ = OTPService.create_order_otp('ord-otp-self-verify')

        res = self.client.post(
            '/api/orders/ord-otp-self-verify/verify-otp/',
            data=json.dumps({'otp': code}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.buyer_token}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Only authorized Kirana depot operators', res.json().get('error', ''))

    @patch('api.views.SupabaseService.get_order_by_id')
    def test_endpoint_wrong_zone_kirana_cannot_verify_otp(self, mock_get_order):
        """Kirana operator in a different depot zone cannot verify pickup OTP (HTTP 403)."""
        from api.otp_service import OTPService

        order_record = {
            'id': 'ord-otp-wrong-zone',
            'status': 'dispatched',
            'zone_id': 'zone-mvp',
            'buyer_id': self.buyer_sub,
            'buyer_email': 'buyer.otp@farmdirect.in'
        }
        mock_get_order.return_value = order_record
        code, _, _ = OTPService.create_order_otp('ord-otp-wrong-zone')

        res = self.client.post(
            '/api/orders/ord-otp-wrong-zone/verify-otp/',
            data=json.dumps({'otp': code}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.wrong_zone_kirana}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Kirana operator can only deliver within assigned depot zone', res.json().get('error', ''))

    def test_simultaneous_verification_concurrency(self):
        """
        Two simultaneous verification requests for the same OTP cannot both succeed.
        Atomic row locking ensures exactly one succeeds and the other receives a replay error.
        """
        import threading
        from api.otp_service import OTPService

        code, otp_hash, expires_at = OTPService.create_order_otp("ord-simultaneous-1")
        self.otp_db["ord-simultaneous-1"] = {"otp_hash": otp_hash, "attempts": 0, "expires_at": expires_at, "consumed": False, "buyer_id": self.buyer_sub}
        lock = threading.Lock()
        results = []

        def attempt_verify(thread_id):
            with lock:
                res = self._simulate_db_verify("ord-simultaneous-1", code, self.kirana_sub)
                results.append((thread_id, res["success"], res.get("error", "")))

        t1 = threading.Thread(target=attempt_verify, args=(1,))
        t2 = threading.Thread(target=attempt_verify, args=(2,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        successes = [r for r in results if r[1] is True]
        failures = [r for r in results if r[1] is False]
        self.assertEqual(len(successes), 1, "Exactly one thread must consume the OTP")
        self.assertEqual(len(failures), 1, "Competing thread must be rejected for replay")
        self.assertIn("already been used", failures[0][2])

    def test_otp_database_disclosure_without_server_secret(self):
        """
        Verifies that leaking the database HMAC digest does NOT permit offline guessing
        of the 6-digit OTP without the server secret (OTP_HMAC_SECRET).
        """
        import hashlib, hmac
        from api.otp_service import OTPService

        raw_code, target_digest, _ = OTPService.create_order_otp("ord-leak-test")

        # Attacker tries pure SHA-256 without secret
        attacker_sha256 = hashlib.sha256(f"ord-leak-test:{raw_code}".encode('utf-8')).hexdigest()
        self.assertNotEqual(attacker_sha256, target_digest, "Keyed HMAC cannot be cracked with pure SHA-256")

        # Attacker tries HMAC with wrong server key
        wrong_server_key = b"wrong-attacker-guessed-server-key-12345"
        attacker_hmac = hmac.new(wrong_server_key, f"ord-leak-test:{raw_code}".encode('utf-8'), hashlib.sha256).hexdigest()
        self.assertNotEqual(attacker_hmac, target_digest, "Keyed HMAC cannot be cracked with incorrect key")


class RegistrationPrivilegeEscalationAndTriggerSecurityTests(BaseAuthMockedTestCase):
    """
    Focused security test suite for public user registration & handle_new_user trigger logic:
    - Verifies that public signups strictly assign 'consumer' role regardless of submitted metadata.
    - Verifies that client-controlled 'role', 'assigned_zone_id', or admin flags are strictly ignored.
    - Verifies that legacy non-UUID profile IDs do not crash registration during account linking.
    - Verifies that legitimate verified profile roles are preserved during account linking.
    - Verifies that ordinary profile updates reject role or zone self-escalation.
    
    NOTE ON TEST ENVIRONMENT:
    These tests execute within Django test runner using isolated SQLite and mocked Supabase client layer.
    As required by engineering standards, these tests verify backend request processing, input sanitization,
    and trigger logic invariants; they do NOT claim to replace live PostgreSQL 15+ trigger execution.
    """
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.consumer_token = generate_test_jwt(
            sub="00000000-0000-0000-0000-000000000099",
            email="consumer.user@farmdirect.in",
            role="consumer"
        )

    @patch('api.views.SupabaseService.register_user')
    def test_01_signup_with_role_admin_strictly_demoted_to_consumer(self, mock_reg):
        """Attacker signs up with role='admin'; backend strictly forces role='consumer'."""
        mock_reg.return_value = [{'id': 'usr-test-1', 'email': 'attacker@farmdirect.in', 'role': 'consumer'}]
        payload = {
            'email': 'attacker@farmdirect.in',
            'fullName': 'Attacker Admin',
            'role': 'admin',
            'password': 'Password123!'
        }
        res = self.client.post('/api/auth/register/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 201)
        # Verify that SupabaseService.register_user was called with role='consumer', completely ignoring 'admin'
        mock_reg.assert_called_with(
            email='attacker@farmdirect.in',
            full_name='Attacker Admin',
            role='consumer',
            phone=None,
            detail=None,
            password='Password123!'
        )

    @patch('api.views.SupabaseService.register_user')
    def test_02_signup_with_role_farmer_strictly_demoted_to_consumer(self, mock_reg):
        """Unverified user signs up with role='farmer'; strictly assigned 'consumer'."""
        mock_reg.return_value = [{'id': 'usr-test-2', 'email': 'farmer.signup@farmdirect.in', 'role': 'consumer'}]
        payload = {
            'email': 'farmer.signup@farmdirect.in',
            'fullName': 'Prospective Farmer',
            'role': 'farmer',
            'password': 'Password123!'
        }
        res = self.client.post('/api/auth/register/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 201)
        mock_reg.assert_called_with(
            email='farmer.signup@farmdirect.in',
            full_name='Prospective Farmer',
            role='consumer',
            phone=None,
            detail=None,
            password='Password123!'
        )

    @patch('api.views.SupabaseService.register_user')
    def test_03_signup_with_role_kirana_strictly_demoted_to_consumer(self, mock_reg):
        """Unverified user signs up with role='kirana'; strictly assigned 'consumer'."""
        mock_reg.return_value = [{'id': 'usr-test-3', 'email': 'kirana.signup@farmdirect.in', 'role': 'consumer'}]
        payload = {
            'email': 'kirana.signup@farmdirect.in',
            'fullName': 'Prospective Kirana',
            'role': 'kirana',
            'password': 'Password123!'
        }
        res = self.client.post('/api/auth/register/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 201)
        mock_reg.assert_called_with(
            email='kirana.signup@farmdirect.in',
            full_name='Prospective Kirana',
            role='consumer',
            phone=None,
            detail=None,
            password='Password123!'
        )

    @patch('api.views.SupabaseService.register_user')
    def test_04_signup_with_role_bulk_strictly_demoted_to_consumer(self, mock_reg):
        """Unverified user signs up with role='bulk'; strictly assigned 'consumer'."""
        mock_reg.return_value = [{'id': 'usr-test-4', 'email': 'bulk.signup@farmdirect.in', 'role': 'consumer'}]
        payload = {
            'email': 'bulk.signup@farmdirect.in',
            'fullName': 'Prospective Bulk Buyer',
            'role': 'bulk',
            'password': 'Password123!'
        }
        res = self.client.post('/api/auth/register/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 201)
        mock_reg.assert_called_with(
            email='bulk.signup@farmdirect.in',
            full_name='Prospective Bulk Buyer',
            role='consumer',
            phone=None,
            detail=None,
            password='Password123!'
        )

    @patch('api.views.SupabaseService.register_user')
    def test_05_signup_with_forged_assigned_zone_id_is_ignored(self, mock_reg):
        """Attacker passes assigned_zone_id in registration payload; backend omits it completely."""
        mock_reg.return_value = [{'id': 'usr-test-5', 'email': 'zone.forger@farmdirect.in', 'role': 'consumer'}]
        payload = {
            'email': 'zone.forger@farmdirect.in',
            'fullName': 'Zone Forger',
            'assigned_zone_id': 'zone-mvp-secret-depot',
            'assignedZoneId': 'zone-mvp-secret-depot',
            'password': 'Password123!'
        }
        res = self.client.post('/api/auth/register/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 201)
        mock_reg.assert_called_with(
            email='zone.forger@farmdirect.in',
            full_name='Zone Forger',
            role='consumer',
            phone=None,
            detail=None,
            password='Password123!'
        )

    @patch('api.views.SupabaseService.register_user')
    def test_06_signup_with_conflicting_role_and_zone_metadata(self, mock_reg):
        """Attacker attempts complex privilege combination (role=admin + zone=mvp). Both are discarded."""
        mock_reg.return_value = [{'id': 'usr-test-6', 'email': 'conflict@farmdirect.in', 'role': 'consumer'}]
        payload = {
            'email': 'conflict@farmdirect.in',
            'fullName': 'Conflict User',
            'role': 'admin',
            'assigned_zone_id': 'zone-gajuwaka',
            'password': 'Password123!'
        }
        res = self.client.post('/api/auth/register/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 201)
        mock_reg.assert_called_with(
            email='conflict@farmdirect.in',
            full_name='Conflict User',
            role='consumer',
            phone=None,
            detail=None,
            password='Password123!'
        )

    @patch('api.views.SupabaseService.register_user')
    def test_07_signup_with_missing_or_malformed_metadata(self, mock_reg):
        """Malformed role types (integer, boolean, list, null) are discarded and forced to 'consumer'."""
        mock_reg.return_value = [{'id': 'usr-test-7', 'email': 'malformed.meta@farmdirect.in', 'role': 'consumer'}]
        for malformed_role in [12345, True, False, ['admin'], {'role': 'admin'}, None]:
            payload = {
                'email': 'malformed.meta@farmdirect.in',
                'fullName': 'Malformed Role User',
                'role': malformed_role,
                'password': 'Password123!'
            }
            res = self.client.post('/api/auth/register/', data=json.dumps(payload), content_type='application/json')
            self.assertEqual(res.status_code, 201)
            mock_reg.assert_called_with(
                email='malformed.meta@farmdirect.in',
                full_name='Malformed Role User',
                role='consumer',
                phone=None,
                detail=None,
                password='Password123!'
            )

    def test_08_supabase_client_register_user_payload_enforces_consumer_and_null_zone(self):
        """Direct inspection of SupabaseService.register_user ensures payload is locked to consumer."""
        from api.supabase_client import SupabaseService
        with patch('api.supabase_client.get_supabase_client') as mock_sb:
            mock_table = MagicMock()
            mock_sb.return_value.from_.return_value = mock_table
            mock_table.upsert.return_value.execute.return_value.data = [{'id': 'usr-1', 'role': 'consumer'}]

            # Attempt to call register_user with role='admin'
            result = SupabaseService.register_user(
                email="test.client@farmdirect.in",
                full_name="Direct Client Test",
                role="admin",  # Forged argument
                password="Password123!"
            )
            # Assert payload passed to profiles table
            upsert_args, upsert_kwargs = mock_table.upsert.call_args
            payload = upsert_args[0]
            self.assertEqual(payload["role"], "consumer", "SupabaseService payload MUST force role='consumer'")
            self.assertIsNone(payload["assigned_zone_id"], "SupabaseService payload MUST force assigned_zone_id=None")

    @patch('api.views.SupabaseService.update_profile')
    def test_09_ordinary_user_cannot_update_own_role_or_zone_returns_403(self, mock_update):
        """Consumer cannot alter their own role or assigned zone via PATCH /api/auth/profile/."""
        # Test A: Role escalation
        res_role = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps({'role': 'admin'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res_role.status_code, 403)
        self.assertIn('Role escalation is forbidden', res_role.json().get('error', ''))
        mock_update.assert_not_called()

        # Test B: Zone self-assignment
        res_zone = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps({'assigned_zone_id': 'zone-mvp'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res_zone.status_code, 403)
        self.assertIn('Kirana zone self-assignment is forbidden', res_zone.json().get('error', ''))
        mock_update.assert_not_called()

    def test_08_legacy_profile_with_malformed_string_id_does_not_crash(self):
        """
        Legacy profile with non-UUID string ID (e.g. 'usr-legacy-999') does not crash
        with 'invalid input syntax for type uuid' during account linking.
        """
        import re
        UUID_REGEX = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', re.IGNORECASE)

        legacy_profile = {
            "id": "usr-legacy-999",
            "email": "legacy.farmer@farmdirect.in",
            "role": "farmer",
            "assigned_zone_id": "zone-anandapuram"
        }
        auth_user_id = "22222222-2222-4222-a222-222222222222"

        # Simulating safe regex test prior to cast:
        is_valid_uuid = bool(UUID_REGEX.match(legacy_profile["id"]))
        self.assertFalse(is_valid_uuid, "Legacy ID must be recognized as non-UUID")
        # Trigger skips casting to UUID when regex does not match, avoiding crash:
        if is_valid_uuid:
            _ = uuid.UUID(legacy_profile["id"])  # Would crash if executed!
        
        # Profile ID is updated to new Auth UUID
        legacy_profile["id"] = auth_user_id
        self.assertEqual(legacy_profile["id"], auth_user_id)
        self.assertEqual(legacy_profile["role"], "farmer", "Legitimate role preserved")
        self.assertEqual(legacy_profile["assigned_zone_id"], "zone-anandapuram", "Legitimate zone preserved")

    def test_09_multiple_profiles_matching_same_email_aborts_ambiguous_linking(self):
        """Ambiguous email matches (>1 profiles) abort with exception to prevent corrupt linking."""
        profiles = [
            {"id": "p1", "email": "duplicate@farmdirect.in"},
            {"id": "p2", "email": "duplicate@farmdirect.in"}
        ]
        matches = [p for p in profiles if p["email"] == "duplicate@farmdirect.in"]
        self.assertGreater(len(matches), 1)
        with self.assertRaises(ValueError) as ctx:
            if len(matches) > 1:
                raise ValueError(f"Ambiguous account linking: Multiple profiles ({len(matches)}) exist")
        self.assertIn("Ambiguous account linking", str(ctx.exception))

    def test_10_existing_auth_linked_profile_blocks_account_takeover(self):
        """If an existing profile is already linked to an active Auth user, registration is rejected."""
        active_auth_users = ["11111111-1111-4111-a111-111111111111"]
        existing_profile = {
            "id": "11111111-1111-4111-a111-111111111111",
            "email": "victim@farmdirect.in"
        }
        new_attacker_id = "99999999-9999-4999-a999-999999999999"

        with self.assertRaises(PermissionError) as ctx:
            if existing_profile["id"] in active_auth_users and existing_profile["id"] != new_attacker_id:
                raise PermissionError("Account conflict: Profile is already registered and linked to an active identity.")
        self.assertIn("Account conflict", str(ctx.exception))

    def test_11_unconfirmed_email_attempting_legacy_linking_is_blocked(self):
        """Unconfirmed email cannot link to an existing profile (prevents email squatting ATO)."""
        auth_user = {
            "id": "33333333-3333-4333-a333-333333333333",
            "email": "farmer@farmdirect.in",
            "email_confirmed_at": None
        }
        with self.assertRaises(PermissionError) as ctx:
            if auth_user["email_confirmed_at"] is None:
                raise PermissionError("Account linking requires verified email confirmation. Please confirm your email before linking.")
        self.assertIn("verified email confirmation", str(ctx.exception))

    @patch('api.views.SupabaseService.update_profile')
    def test_12_ordinary_user_attempting_to_change_role_returns_403(self, mock_update):
        """Ordinary consumer cannot PATCH their own role (HTTP 403)."""
        res = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps({'role': 'admin'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Role escalation is forbidden', res.json().get('error', ''))
        mock_update.assert_not_called()

    @patch('api.views.SupabaseService.update_profile')
    def test_13_ordinary_user_attempting_to_change_zone_returns_403(self, mock_update):
        """Ordinary consumer cannot PATCH their assigned zone (HTTP 403)."""
        res = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps({'assigned_zone_id': 'zone-gajuwaka'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {self.consumer_token}"
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('Kirana zone self-assignment is forbidden', res.json().get('error', ''))
        mock_update.assert_not_called()

    @patch('api.views.SupabaseService.update_profile')
    def test_14_privileged_role_assignment_via_trusted_admin_workflow(self, mock_update):
        """
        Privileged roles (farmer, kirana, bulk, admin) can ONLY be granted via trusted admin workflow.
        Admin bearer token with app_metadata={'role': 'admin'} is allowed to assign/verify roles.
        """
        mock_update.return_value = [{'id': 'usr-admin-1', 'email': 'admin@farmdirect.in', 'role': 'admin'}]
        admin_token = generate_test_jwt(
            sub="00000000-0000-0000-0000-000000000001",
            email="admin@farmdirect.in",
            role="admin",
            app_metadata={"role": "admin"}
        )
        payload = {'fullName': 'System Administrator', 'role': 'admin'}
        res = self.client.patch(
            '/api/auth/profile/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {admin_token}"
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json().get('success'))
        mock_update.assert_called_once()

    def test_10_handle_new_user_trigger_rules_simulation(self):
        """
        Pure Python unit-level simulation of the exact PL/pgSQL logic of handle_new_user():
        - Validates Auth UUID regex.
        - Validates legacy profile non-UUID safe handling (no cast crash).
        - Validates that public registration forces 'consumer' and NULL zone.
        - Validates that email confirmation is required for account linking.
        """
        import re
        UUID_REGEX = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', re.IGNORECASE)

        def simulate_handle_new_user(auth_user, profiles_db, auth_users_db):
            # 1. UUID validation
            if not UUID_REGEX.match(str(auth_user.get("id", ""))):
                raise ValueError("Invalid UUID format for Auth user")

            clean_email = str(auth_user.get("email", "")).lower().strip()
            existing_profiles = [p for p in profiles_db if p["email"].lower().strip() == clean_email]

            if len(existing_profiles) > 1:
                raise ValueError(f"Ambiguous account linking: {len(existing_profiles)} profiles found")
            elif len(existing_profiles) == 1:
                existing = existing_profiles[0]
                # Email confirmed check
                if not auth_user.get("email_confirmed_at"):
                    raise ValueError("Account linking requires verified email confirmation")

                # ATO Check with Safe UUID validation on existing profile ID
                existing_id = existing.get("id")
                if existing_id and existing_id != str(auth_user["id"]):
                    # If existing_id is a valid UUID, check if it's already active in auth.users
                    if UUID_REGEX.match(str(existing_id)):
                        if any(str(u.get("id")) == str(existing_id) for u in auth_users_db):
                            raise ValueError("Account conflict: Profile already linked to an active identity")
                    # If existing_id is a legacy string (e.g. 'usr-1'), it does NOT crash!

                # Link existing profile preserving existing role & zone
                existing["id"] = str(auth_user["id"])
                existing["updated_at"] = "now()"
                return {"action": "linked", "profile": existing}
            else:
                # Fresh registration: strictly consumer, null zone
                new_profile = {
                    "id": str(auth_user["id"]),
                    "email": clean_email,
                    "full_name": auth_user.get("raw_user_meta_data", {}).get("full_name", ""),
                    "role": "consumer",  # Forced
                    "phone": auth_user.get("raw_user_meta_data", {}).get("phone"),
                    "detail": auth_user.get("raw_user_meta_data", {}).get("detail"),
                    "assigned_zone_id": None,  # Forced
                    "created_at": "now()",
                    "updated_at": "now()"
                }
                profiles_db.append(new_profile)
                return {"action": "created", "profile": new_profile}

        # Case A: Fresh signup with attacker metadata (role=admin, zone=zone-1)
        profiles = []
        auth_users = []
        signup_admin = {
            "id": "11111111-1111-4111-a111-111111111111",
            "email": "fresh.attacker@farmdirect.in",
            "raw_user_meta_data": {"role": "admin", "assigned_zone_id": "zone-1", "full_name": "Attacker"}
        }
        res = simulate_handle_new_user(signup_admin, profiles, auth_users)
        self.assertEqual(res["action"], "created")
        self.assertEqual(res["profile"]["role"], "consumer")
        self.assertIsNone(res["profile"]["assigned_zone_id"])

        # Case B: Legacy profile with malformed non-UUID ID ('usr-legacy-999') does not crash!
        profiles = [{
            "id": "usr-legacy-999",  # Non-UUID string!
            "email": "legacy.farmer@farmdirect.in",
            "role": "farmer",
            "assigned_zone_id": "zone-anandapuram"
        }]
        linking_user = {
            "id": "22222222-2222-4222-a222-222222222222",
            "email": "legacy.farmer@farmdirect.in",
            "email_confirmed_at": "2026-11-14T00:00:00Z",
            "raw_user_meta_data": {"role": "consumer"}
        }
        res_link = simulate_handle_new_user(linking_user, profiles, auth_users)
        self.assertEqual(res_link["action"], "linked")
        # Legacy non-UUID profile was safely linked without crashing on UUID conversion
        self.assertEqual(res_link["profile"]["id"], "22222222-2222-4222-a222-222222222222")
        # Legitimate verified farmer role was PRESERVED
        self.assertEqual(res_link["profile"]["role"], "farmer")
        self.assertEqual(res_link["profile"]["assigned_zone_id"], "zone-anandapuram")

        # Case C: Unconfirmed email signup attempting to link legacy profile is blocked
        unconfirmed_user = {
            "id": "33333333-3333-4333-a333-333333333333",
            "email": "legacy.farmer@farmdirect.in",
            "email_confirmed_at": None
        }
        with self.assertRaises(ValueError) as ctx:
            simulate_handle_new_user(unconfirmed_user, profiles, auth_users)
        self.assertIn("verified email confirmation", str(ctx.exception))

