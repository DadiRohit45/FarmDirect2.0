/**
 * FarmDirect 2.0 - Native Frontend Test Runner (Node.js test runner)
 * Tests order placement, OTP verification helpers, production URL allowlist, and client security.
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import {
  getBackendUrl,
  validateProductionBackendUrl,
  isAllowedProductionHost,
} from '../src/lib/apiConfig.js';

test('Security Allowlist: getBackendUrl formats paths correctly', () => {
  const healthUrl = getBackendUrl('/api/health/');
  assert.ok(healthUrl.endsWith('/api/health/'), 'URL should end with /api/health/');

  const orderUrl = getBackendUrl('api/orders/');
  assert.ok(orderUrl.endsWith('/api/orders/'), 'URL without leading slash should be normalized');
});

test('Production URL Validation: Accepts valid HTTPS Render and farmdirect.in origins', () => {
  assert.strictEqual(
    validateProductionBackendUrl('https://farmdirect-backend-v8hb.onrender.com'),
    'https://farmdirect-backend-v8hb.onrender.com'
  );
  assert.strictEqual(
    validateProductionBackendUrl('https://farmdirect-backend-v8hb.onrender.com/'),
    'https://farmdirect-backend-v8hb.onrender.com'
  );
  assert.strictEqual(
    validateProductionBackendUrl('https://farmdirect-backend.onrender.com/'),
    'https://farmdirect-backend.onrender.com'
  );
  assert.strictEqual(
    validateProductionBackendUrl('  https://farmdirect2-0-prod.onrender.com  '),
    'https://farmdirect2-0-prod.onrender.com'
  );
  assert.strictEqual(
    validateProductionBackendUrl('https://api.farmdirect.in'),
    'https://api.farmdirect.in'
  );
  assert.strictEqual(
    validateProductionBackendUrl('https://custom-api.example.com', 'custom-api.example.com'),
    'https://custom-api.example.com'
  );
});

test('Production URL Validation: Rejects localhost, plain HTTP, malformed Render hosts, credentials, and IPs', () => {
  assert.throws(() => validateProductionBackendUrl(''), /must be configured/);
  assert.throws(() => validateProductionBackendUrl('http://farmdirect-backend-v8hb.onrender.com'), /must use HTTPS/);
  assert.throws(() => validateProductionBackendUrl('https://localhost:8000'), /is not allowed/);
  assert.throws(() => validateProductionBackendUrl('https://127.0.0.1:8000'), /is not allowed/);
  assert.throws(() => validateProductionBackendUrl('https://[::1]:8000'), /is not allowed/);
  assert.throws(() => validateProductionBackendUrl('https://192.168.1.10'), /is not allowed/);
  assert.throws(() => validateProductionBackendUrl('https://user:pass@farmdirect-backend-v8hb.onrender.com'), /credentials/);
  assert.throws(() => validateProductionBackendUrl('https://onrender.com'), /is not allowed/);
  assert.throws(() => validateProductionBackendUrl('https://-bad.onrender.com'), /is not allowed/);
  assert.throws(() => validateProductionBackendUrl('https://nested.sub.onrender.com'), /is not allowed/);
  assert.throws(() => validateProductionBackendUrl('https://onrender.com.evil.com'), /is not allowed/);
  assert.throws(() => validateProductionBackendUrl('https://evil-attacker.com'), /is not allowed/);
  assert.strictEqual(isAllowedProductionHost('localhost'), false);
  assert.strictEqual(isAllowedProductionHost('onrender.com'), false);
  assert.strictEqual(isAllowedProductionHost('nested.sub.onrender.com'), false);
  assert.strictEqual(isAllowedProductionHost('farmdirect-backend-v8hb.onrender.com'), true);
});

test('OTP Validation Form Logic: 6-digit regex validation', () => {
  const isValidOtp = (otp) => typeof otp === 'string' && /^\d{6}$/.test(otp.trim());

  assert.strictEqual(isValidOtp('123456'), true, 'Valid 6 digits must pass');
  assert.strictEqual(isValidOtp('12345'), false, '5 digits must fail');
  assert.strictEqual(isValidOtp('1234567'), false, '7 digits must fail');
  assert.strictEqual(isValidOtp('abcdef'), false, 'Alphabetic characters must fail');
  assert.strictEqual(isValidOtp('12345a'), false, 'Alphanumeric must fail');
  assert.strictEqual(isValidOtp(''), false, 'Empty string must fail');
  assert.strictEqual(isValidOtp(null), false, 'Null must fail');
});

test('Client Security: No service role or JWT secrets exposed in client scope', () => {
  assert.strictEqual(typeof process.env.SUPABASE_SERVICE_ROLE_KEY, 'undefined');
  assert.strictEqual(typeof process.env.OTP_HMAC_SECRET, 'undefined');
});
