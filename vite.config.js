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

const ALLOWED_PRODUCTION_HOSTS = new Set([
  'farmdirect-backend.onrender.com',
  'farmdirect-api.onrender.com',
  'api.farmdirect.in'
])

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

    // 2. Validate VITE_DJANGO_API_URL against production security allowlist
    const apiUrl = env.VITE_DJANGO_API_URL
    if (apiUrl) {
      try {
        const parsed = new URL(apiUrl)
        if (parsed.protocol !== 'https:') {
          throw new Error(`[Security Build Failure] Production API URL must use HTTPS. Received: ${apiUrl}`)
        }
        if (!ALLOWED_PRODUCTION_HOSTS.has(parsed.hostname)) {
          throw new Error(`[Security Build Failure] Production API host '${parsed.hostname}' is not in the trusted allowlist (${Array.from(ALLOWED_PRODUCTION_HOSTS).join(', ')}).`)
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
