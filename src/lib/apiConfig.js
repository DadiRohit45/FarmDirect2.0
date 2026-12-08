/**
 * FarmDirect 2.0 — Backend API Configuration
 *
 * Directs API calls to:
 * - Local Django backend in development: http://localhost:8000
 * - Deployed Render Django backend in production: VITE_DJANGO_API_URL
 *
 * Production Security Policy:
 * - Requires HTTPS protocol in production (never localhost, loopback, IP literals, or plain HTTP).
 * - Permits known production hosts (including farmdirect-backend-v8hb.onrender.com)
 *   and valid single-label Render subdomains (*.onrender.com) or *.farmdirect.in hosts.
 */

const EXACT_ALLOWED_HOSTS = new Set([
  'farmdirect-backend-v8hb.onrender.com',
  'farmdirect-backend.onrender.com',
  'farmdirect-api.onrender.com',
  'api.farmdirect.in',
  'farmdirect.in'
]);

const RENDER_SUBDOMAIN_REGEX = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com$/;
const FARMDIRECT_SUBDOMAIN_REGEX = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.farmdirect\.in$/;
const PRIVATE_OR_LOCAL_HOST_REGEX = /^(localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[?::1\]?|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|169\.254\.\d+\.\d+|\d{1,3}(?:\.\d{1,3}){3}|\[.*\])$/i;

export function isAllowedProductionHost(hostname, extraHostsRaw = '') {
  if (!hostname || typeof hostname !== 'string') return false;
  const host = hostname.toLowerCase().trim();
  if (!host || PRIVATE_OR_LOCAL_HOST_REGEX.test(host) || host.endsWith('.local')) {
    return false;
  }
  if (EXACT_ALLOWED_HOSTS.has(host)) return true;
  if (RENDER_SUBDOMAIN_REGEX.test(host)) return true;
  if (FARMDIRECT_SUBDOMAIN_REGEX.test(host)) return true;

  if (extraHostsRaw) {
    const extras = new Set(
      extraHostsRaw.split(',').map(h => h.trim().toLowerCase()).filter(Boolean)
    );
    if (extras.has(host)) return true;
  }
  return false;
}

export function validateProductionBackendUrl(rawUrl, extraHostsRaw = '') {
  const cleaned = typeof rawUrl === 'string' ? rawUrl.trim().replace(/\/+$/, '') : '';
  if (!cleaned) {
    throw new Error(
      '[Security Error] VITE_DJANGO_API_URL must be configured in production (e.g. https://farmdirect-backend-v8hb.onrender.com).'
    );
  }

  let parsed;
  try {
    parsed = new URL(cleaned);
  } catch {
    throw new Error(`[Security Error] Invalid VITE_DJANGO_API_URL format: '${cleaned}'. Expected https://<service>.onrender.com.`);
  }

  if (parsed.protocol !== 'https:') {
    throw new Error(`[Security Error] Production API URL must use HTTPS. Received: ${cleaned}`);
  }
  if (parsed.username || parsed.password) {
    throw new Error('[Security Error] Production API URL must not embed credentials.');
  }
  if (!isAllowedProductionHost(parsed.hostname, extraHostsRaw)) {
    throw new Error(
      `[Security Error] Production API host '${parsed.hostname}' is not allowed. Expected an HTTPS *.onrender.com or *.farmdirect.in host.`
    );
  }
  return parsed.origin;
}

function resolveBackendUrl() {
  const isProd = typeof import.meta !== 'undefined' && Boolean(import.meta.env?.PROD);
  const configuredUrl = typeof import.meta !== 'undefined' ? import.meta.env?.VITE_DJANGO_API_URL : null;
  const extraHosts = typeof import.meta !== 'undefined' ? (import.meta.env?.VITE_ALLOWED_API_HOSTS || '') : '';

  if (isProd) {
    return validateProductionBackendUrl(configuredUrl, extraHosts);
  }

  // Development / Test
  const devUrl = typeof configuredUrl === 'string' ? configuredUrl.trim().replace(/\/+$/, '') : '';
  return devUrl || 'http://localhost:8000';
}

export const DJANGO_API_BASE_URL = resolveBackendUrl();

/**
 * Helper to construct full backend API endpoints
 * @param {string} endpoint - Path such as '/api/health/' or '/api/orders/'
 */
export function getBackendUrl(endpoint) {
  const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
  return `${DJANGO_API_BASE_URL}${cleanEndpoint}`;
}
