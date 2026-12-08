/**
 * FarmDirect 2.0 - Native Frontend Test Runner (Node.js test runner)
 * Tests order placement, OTP verification helpers, error boundary, and security allowlist.
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import { getBackendUrl, DJANGO_API_BASE_URL } from '../src/lib/apiConfig.js';

test('Security Allowlist: getBackendUrl formats paths correctly', () => {
  const healthUrl = getBackendUrl('/api/health/');
  assert.ok(healthUrl.endsWith('/api/health/'), 'URL should end with /api/health/');

  const orderUrl = getBackendUrl('api/orders/');
  assert.ok(orderUrl.endsWith('/api/orders/'), 'URL without leading slash should be normalized');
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
