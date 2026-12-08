import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'
import https from 'node:https'
import dns from 'node:dns'

// Dynamic DNS-over-HTTPS (DoH) resolver to query public Cloudflare/Google DoH standard APIs
// Bypasses local ISP UDP port 53 DNS interception dynamically without hardcoding any IP addresses
async function getSupabaseEdgeIp(hostname) {
  return new Promise((resolve) => {
    https.get(`https://1.1.1.1/dns-query?name=${hostname}`, {
      headers: { 'accept': 'application/dns-json' },
      timeout: 3000
    }, (res) => {
      let data = ''
      res.on('data', chunk => data += chunk)
      res.on('end', () => {
        try {
          const json = JSON.parse(data)
          const record = json.Answer?.find(x => x.type === 1)
          if (record?.data) {
            resolve(record.data)
            return
          }
        } catch (_) {}
        resolve(null)
      })
    }).on('error', () => resolve(null))
  })
}

// Initialize upstream agent with dynamic DoH resolution for the Supabase host
const supabaseHostname = 'dqvuxqcpvkjmnslxnvrp.supabase.co'
let resolvedEdgeIp = null

// Pre-resolve on server bootstrap
getSupabaseEdgeIp(supabaseHostname).then(ip => {
  resolvedEdgeIp = ip
})

const upstreamAgent = new https.Agent({
  lookup: (hostname, options, callback) => {
    if (typeof options === 'function') {
      callback = options
      options = {}
    }
    if (hostname === supabaseHostname && resolvedEdgeIp) {
      if (options && options.all) {
        callback(null, [{ address: resolvedEdgeIp, family: 4 }])
      } else {
        callback(null, resolvedEdgeIp, 4)
      }
    } else {
      dns.lookup(hostname, options, callback)
    }
  }
})

const EXACT_ALLOWED_HOSTS = new Set([
  'farmdirect-backend-v8hb.onrender.com',
  'farmdirect-backend.onrender.com',
  'farmdirect-api.onrender.com',
  'api.farmdirect.in',
  'farmdirect.in'
])

const RENDER_SUBDOMAIN_REGEX = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com$/
const FARMDIRECT_SUBDOMAIN_REGEX = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.farmdirect\.in$/
const PRIVATE_OR_LOCAL_HOST_REGEX = /^(localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[?::1\]?|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|169\.254\.\d+\.\d+|\d{1,3}(?:\.\d{1,3}){3}|\[.*\])$/i

function isAllowedProductionHost(hostname, extraHostsRaw = '') {
  if (!hostname) return false
  const host = hostname.toLowerCase().trim()
  if (!host || PRIVATE_OR_LOCAL_HOST_REGEX.test(host) || host.endsWith('.local')) {
    return false
  }
  if (EXACT_ALLOWED_HOSTS.has(host)) return true
  if (RENDER_SUBDOMAIN_REGEX.test(host)) return true
  if (FARMDIRECT_SUBDOMAIN_REGEX.test(host)) return true
  if (extraHostsRaw) {
    const extras = new Set(extraHostsRaw.split(',').map(h => h.trim().toLowerCase()).filter(Boolean))
    if (extras.has(host)) return true
  }
  return false
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')

  if (mode === 'production') {
    // 1. Scan for leaked server secrets in VITE_ environment variables
    const dangerousSecretKeys = ['SERVICE_ROLE', 'SERVICE_KEY', 'JWT_SECRET', 'HMAC_SECRET', 'DATABASE_URL']
    for (const key of Object.keys(env)) {
      if (key.startsWith('VITE_')) {
        for (const secretName of dangerousSecretKeys) {
          if (key.toUpperCase().includes(secretName)) {
            throw new Error(`[Security Build Failure] Leaked secret detected in frontend environment variable: '${key}'. Never expose service role or signing secrets to client bundle.`)
          }
        }
      }
    }

    // 2. Validate VITE_DJANGO_API_URL against production security policy
    const rawApiUrl = (env.VITE_DJANGO_API_URL || process.env.VITE_DJANGO_API_URL || '').trim()
    const extraHosts = (env.VITE_ALLOWED_API_HOSTS || process.env.VITE_ALLOWED_API_HOSTS || '').trim()

    if (!rawApiUrl && process.env.VERCEL) {
      throw new Error('[Security Build Failure] Missing VITE_DJANGO_API_URL on Vercel. Configure it in Project Settings -> Environment Variables (e.g. https://farmdirect-backend.onrender.com).')
    }

    if (rawApiUrl) {
      try {
        const parsed = new URL(rawApiUrl)
        if (parsed.protocol !== 'https:') {
          throw new Error(`Production API URL must use HTTPS. Received: ${rawApiUrl}`)
        }
        if (parsed.username || parsed.password) {
          throw new Error('Production API URL must not embed credentials.')
        }
        if (!isAllowedProductionHost(parsed.hostname, extraHosts)) {
          throw new Error(`Production API host '${parsed.hostname}' is not allowed. Expected HTTPS *.onrender.com or *.farmdirect.in.`)
        }
      } catch (err) {
        throw new Error(`[Security Build Failure] Invalid VITE_DJANGO_API_URL: ${err.message}`)
      }
    }
  }

  return {
    plugins: [react()],
    server: {
      port: 5173,
      watch: {
        ignored: ['**/dist/**']
      },
      proxy: {
        // Same-origin development proxy: eliminates CORS preflight & routes through DoH agent
        '/supabase-proxy': {
          target: `https://${supabaseHostname}`,
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/supabase-proxy/, ''),
          agent: upstreamAgent,
          secure: true
        }
      }
    }
  }
})
