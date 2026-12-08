/**
 * FarmDirect 2.0 — Backend API Configuration
 *
 * Directs API calls to:
 * - Local Django backend in development: http://localhost:8000
 * - Deployed Render Django backend in production: VITE_DJANGO_API_URL
 *
 * Production Allowlist:
 * Strict enforcement ensures production builds communicate only with trusted endpoints.
 */

const ALLOWED_PRODUCTION_HOSTS = new Set([
  'farmdirect-backend.onrender.com',
  'farmdirect-api.onrender.com',
  'api.farmdirect.in'
]);

function resolveBackendUrl() {
  const isProd = typeof import.meta !== 'undefined' && Boolean(import.meta.env?.PROD);
  const configuredUrl = typeof import.meta !== 'undefined' ? import.meta.env?.VITE_DJANGO_API_URL : null;

  if (isProd) {
    if (!configuredUrl) {
      throw new Error('[Security Error] VITE_DJANGO_API_URL must be configured in production.');
    }
    const cleanUrl = configuredUrl.replace(/\/+$/, '');
    try {
      const parsed = new URL(cleanUrl);
      if (parsed.protocol !== 'https:') {
        throw new Error(`[Security Error] Production API URL must use HTTPS. Received: ${cleanUrl}`);
      }
      if (!ALLOWED_PRODUCTION_HOSTS.has(parsed.hostname)) {
        throw new Error(`[Security Error] Production API host '${parsed.hostname}' is not in the trusted allowlist.`);
      }
      return cleanUrl;
    } catch (e) {
      throw new Error(`[Security Error] Invalid production API URL '${configuredUrl}': ${e.message}`);
    }
  }

  // Development / Test
  return configuredUrl ? configuredUrl.replace(/\/+$/, '') : 'http://localhost:8000';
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
