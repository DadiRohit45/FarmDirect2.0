import { createClient } from '@supabase/supabase-js';
import { getBackendUrl } from './apiConfig.js';

// In local browser development on localhost, route through same-origin Vite proxy to eliminate CORS preflight & bypass ISP DNS hijacking
// In production (Vercel), connect directly to VITE_SUPABASE_URL
const isBrowser = typeof window !== 'undefined';
const isLocalhost = isBrowser && (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1');
const supabaseUrl = isLocalhost
  ? `${window.location.origin}/supabase-proxy`
  : ((typeof import.meta !== 'undefined' && import.meta.env?.VITE_SUPABASE_URL) || 'https://dqvuxqcpvkjmnslxnvrp.supabase.co');

const supabaseAnonKey = (typeof import.meta !== 'undefined' && import.meta.env?.VITE_SUPABASE_ANON_KEY) || '';
if (!supabaseAnonKey && isBrowser) {
  console.warn('VITE_SUPABASE_ANON_KEY is not configured in the environment.');
}

export const supabase = supabaseAnonKey
  ? createClient(supabaseUrl, supabaseAnonKey, { db: { retry: false } })
  : null;

/* =========================================================================
   1. USER PROFILES & AUTHENTICATION DATABASE ACTIVITIES
   ========================================================================= */

/**
 * Register a new user using native Supabase Auth (auth.users)
 * Triggers database trigger handle_new_user to securely create public.profiles record.
 */
export async function dbRegisterUser({ email, fullName, role, phone, detail, password, farmerId, shopLicenseId }) {
  try {
    const cleanEmail = (email || '').trim().toLowerCase();
    const cleanPwd = (password || '').trim();

    if (!cleanEmail || !cleanPwd || cleanPwd.length < 6) {
      console.warn('dbRegisterUser: Email and password (min 6 chars) are required.');
      return { user: null, error: 'Email and password (min 6 chars) are required.' };
    }

    const baseDetail = detail || 'Visakhapatnam Corridor';
    let combinedDetail = baseDetail;
    if (role === 'farmer' && farmerId && !combinedDetail.includes('Farmer ID:')) {
      combinedDetail = `${baseDetail} | Farmer ID: ${farmerId.trim()}`;
    } else if (role === 'kirana' && shopLicenseId && !combinedDetail.includes('Shop Lic:')) {
      combinedDetail = `${baseDetail} | Shop Lic: ${shopLicenseId.trim()}`;
    }

    // Attempt Supabase Auth signUp with metadata
    const { data: authData, error: authErr } = await supabase.auth.signUp({
      email: cleanEmail,
      password: cleanPwd,
      options: {
        data: {
          full_name: fullName.trim(),
          role: role || 'consumer',
          phone: phone ? phone.trim() : null,
          detail: combinedDetail,
          farmer_id: farmerId ? farmerId.trim() : null,
          shop_license_id: shopLicenseId ? shopLicenseId.trim() : null
        }
      }
    });

    if (authErr) {
      console.warn('Supabase Auth signUp error:', authErr.message);
      if (authErr.message.toLowerCase().includes('rate limit')) {
        return { 
          user: null, 
          error: 'Email rate limit exceeded (Supabase limit: ~3 verification emails/hour). Disable "Confirm email" in your Supabase Auth settings to register instantly without limits.' 
        };
      }
      return { user: null, error: authErr.message };
    }

    const authUser = authData?.user;
    if (!authUser) {
      return { user: null, error: 'Registration failed. Please check your credentials.' };
    }

    const sessionToken = authData?.session?.access_token || null;

    // Return hybrid object compatible with both new { user, error } and legacy direct object expectations
    const profileData = {
      id: authUser.id,
      full_name: fullName.trim(),
      name: fullName.trim(),
      email: cleanEmail,
      phone: phone ? phone.trim() : null,
      role: role || 'consumer',
      detail: combinedDetail,
      farmerId: farmerId ? farmerId.trim() : null,
      shopLicenseId: shopLicenseId ? shopLicenseId.trim() : null,
      token: sessionToken,
      user: {
        id: authUser.id,
        name: fullName.trim(),
        email: cleanEmail,
        phone: phone ? phone.trim() : null,
        role: role || 'consumer',
        detail: combinedDetail,
        farmerId: farmerId ? farmerId.trim() : null,
        shopLicenseId: shopLicenseId ? shopLicenseId.trim() : null,
        token: sessionToken
      },
      error: null
    };

    return profileData;
  } catch (err) {
    console.error('dbRegisterUser exception:', err);
    return { user: null, error: err?.message || 'Registration exception' };
  }
}

/**
 * Authenticate user using native Supabase Auth signInWithPassword
 * Falls back to legacy temp_passwords verification during staging/migration.
 */
export async function dbSignInUser({ identifier, password }) {
  try {
    const cleanId = (identifier || '').trim().toLowerCase();
    const cleanPwd = (password || '').trim();

    if (!cleanId || !cleanPwd) {
      return { user: null, error: 'Email or phone and password are required.' };
    }

    // 1. Try native Supabase Auth sign-in first (if email format)
    if (cleanId.includes('@')) {
      try {
        const { data: authData, error: authErr } = await supabase.auth.signInWithPassword({
          email: cleanId,
          password: cleanPwd
        });

        if (!authErr && authData?.user) {
          const authUser = authData.user;
          const accessToken = authData.session?.access_token || null;

          // Fetch profile details linked to auth user ID
          const { data: profile } = await supabase
            .from('profiles')
            .select('*')
            .eq('id', authUser.id)
            .maybeSingle();

          return {
            user: {
              id: authUser.id,
              name: profile?.full_name || authUser.user_metadata?.full_name || authUser.email.split('@')[0],
              email: authUser.email,
              phone: profile?.phone || authUser.user_metadata?.phone || null,
              role: profile?.role || authUser.user_metadata?.role || 'farmer',
              detail: profile?.detail || authUser.user_metadata?.detail || 'Visakhapatnam Corridor',
              token: accessToken
            },
            error: null
          };
        }
      } catch (authEx) {
        console.warn('Native Supabase Auth signIn attempt notice:', authEx?.message);
      }
    }

    // 2. Fallback check for temporary password in 'temp_passwords' table
    const { data: tempPassData } = await supabase
      .from('temp_passwords')
      .select('*')
      .eq('email', cleanId)
      .eq('temp_password', cleanPwd)
      .eq('is_used', false)
      .order('created_at', { ascending: false })
      .limit(1);

    const isTempPassword = Boolean(tempPassData && tempPassData.length > 0);
    if (isTempPassword) {
      await supabase
        .from('temp_passwords')
        .update({ is_used: true })
        .eq('id', tempPassData[0].id);
    }

    // 3. Fallback: Query profile by email or phone
    const { data: profiles, error: profileError } = await supabase
      .from('profiles')
      .select('*')
      .or(`email.ilike.${cleanId},phone.ilike.${cleanId}`)
      .limit(1);

    if (profileError) {
      console.warn('Supabase query error in dbSignInUser:', profileError.message);
      return { user: null, error: 'Database service unavailable. Please try again.' };
    }

    if (!profiles || profiles.length === 0) {
      return { user: null, error: 'Account not found with this email or phone. Please register first.' };
    }

    const user = profiles[0];
    const storedPwd = user.password || '';

    // Verify password if not using a verified temporary password
    if (!isTempPassword && storedPwd && storedPwd !== cleanPwd) {
      return { user: null, error: 'Incorrect password. Please verify your credentials.' };
    }

    return {
      user: {
        id: user.id,
        name: user.full_name,
        email: user.email,
        phone: user.phone,
        role: user.role,
        detail: user.detail,
        token: null,
        isTempPasswordLogin: isTempPassword
      },
      error: null
    };
  } catch (err) {
    console.warn('dbSignInUser exception:', err);
    return { user: null, error: 'Authentication service temporarily unavailable.' };
  }
}

/**
 * Reset password via native Supabase Auth password recovery
 */
export async function dbResetPasswordForEmail(email) {
  try {
    const cleanEmail = (email || '').trim().toLowerCase();
    if (!cleanEmail) {
      return { success: false, error: 'Email is required for password recovery.' };
    }
    const { data, error } = await supabase.auth.resetPasswordForEmail(cleanEmail, {
      redirectTo: typeof window !== 'undefined' ? `${window.location.origin}/#reset-password` : undefined
    });
    if (error) {
      return { success: false, error: error.message };
    }
    return { success: true, data };
  } catch (err) {
    return { success: false, error: err?.message || 'Password reset request failed.' };
  }
}

/**
 * Get current active Supabase Auth session and JWT access token
 */
export async function getSupabaseSession() {
  try {
    const { data, error } = await supabase.auth.getSession();
    if (error || !data) return null;
    return data.session;
  } catch (_) {
    return null;
  }
}

/**
 * Listen for Supabase Auth state changes (sign in, sign out, token refresh)
 */
export function onSupabaseAuthStateChange(callback) {
  return supabase.auth.onAuthStateChange(callback);
}

/**
 * Update user profile details
 */
export async function dbUpdateProfile({ email, fullName, phone, detail, farmerId, shopLicenseId }) {
  try {
    const updates = {};
    if (fullName) updates.full_name = fullName.trim();
    if (phone !== undefined) updates.phone = phone ? phone.trim() : null;

    let combinedDetail = detail !== undefined ? (detail ? detail.trim() : '') : null;
    if (combinedDetail !== null) {
      if (farmerId && !combinedDetail.includes('Farmer ID:')) {
        combinedDetail = `${combinedDetail} | Farmer ID: ${farmerId.trim()}`;
      } else if (shopLicenseId && !combinedDetail.includes('Shop Lic:')) {
        combinedDetail = `${combinedDetail} | Shop Lic: ${shopLicenseId.trim()}`;
      }
      updates.detail = combinedDetail;
    }
    updates.updated_at = new Date().toISOString();

    const { data, error } = await supabase
      .from('profiles')
      .update(updates)
      .eq('email', email.trim().toLowerCase())
      .select()
      .single();

    if (error) {
      console.warn('dbUpdateProfile notice:', error.message);
      return null;
    }
    return data;
  } catch (err) {
    console.error('dbUpdateProfile exception:', err);
    return null;
  }
}

// Temporary password storage permanently removed (use Supabase password reset flow).

// In-memory cache & in-flight promise deduplication to prevent duplicate/repeated requests
let _profileRolesCache = null;
let _profileRolesPromise = null;
let _lastProfileRolesFetchTime = 0;
const PROFILE_ROLES_CACHE_TTL_MS = 60000; // 60-second in-memory TTL

/**
 * Fetch user roles from Supabase 'profiles' table with in-flight deduplication and TTL caching.
 */
export async function dbFetchProfileRoles({ forceRefresh = false } = {}) {
  const now = Date.now();
  if (!forceRefresh && _profileRolesCache && (now - _lastProfileRolesFetchTime < PROFILE_ROLES_CACHE_TTL_MS)) {
    return _profileRolesCache;
  }

  if (_profileRolesPromise) {
    return _profileRolesPromise;
  }

  _profileRolesPromise = (async () => {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 3500);

    try {
      const { data, error } = await supabase
        .from('profiles')
        .select('role')
        .abortSignal(controller.signal);

      clearTimeout(timeoutId);

      if (error) {
        console.warn('Supabase fetch profile roles notice:', error.message);
        _profileRolesCache = _profileRolesCache || [];
        _lastProfileRolesFetchTime = Date.now();
        return _profileRolesCache;
      }
      _profileRolesCache = data || [];
      _lastProfileRolesFetchTime = Date.now();
      return _profileRolesCache;
    } catch (err) {
      clearTimeout(timeoutId);
      console.warn('dbFetchProfileRoles notice (using base defaults):', err?.message || err);
      _profileRolesCache = _profileRolesCache || [];
      _lastProfileRolesFetchTime = Date.now();
      return _profileRolesCache;
    } finally {
      _profileRolesPromise = null;
    }
  })();

  return _profileRolesPromise;
}

/* =========================================================================
   2. FARMERS & PRODUCERS DATABASE ACTIVITIES
   ========================================================================= */

/**
 * Fetch all farmers from Supabase 'farmers' table
 */
export async function dbFetchFarmers() {
  if (!supabase) return null;
  try {
    const { data, error } = await supabase
      .from('farmers')
      .select('*')
      .order('rating', { ascending: false });

    if (error || !data || data.length === 0) {
      return null;
    }
    return data.map(f => ({
      id: f.id,
      name: f.name,
      village: f.village,
      crop: f.crop,
      distanceKm: Number(f.distance_km),
      trustTier: f.trust_tier,
      trustScore: Number(f.trust_score),
      dailyCapacityKg: f.daily_capacity_kg,
      contractFulfillmentRate: f.fulfillment_rate,
      rating: Number(f.rating),
      eCropVerified: f.e_crop_verified
    }));
  } catch (err) {
    console.warn('dbFetchFarmers exception:', err);
    return null;
  }
}

/* =========================================================================
   3. GEOGRAPHIC ZONES DATABASE ACTIVITIES
   ========================================================================= */

/**
 * Fetch all operational zones from Supabase 'zones' table
 */
export async function dbFetchZones() {
  if (!supabase) return null;
  try {
    const { data, error } = await supabase
      .from('zones')
      .select('*')
      .order('id');

    if (error || !data || data.length === 0) {
      return null;
    }
    return data;
  } catch (err) {
    console.warn('dbFetchZones exception:', err);
    return null;
  }
}

/* =========================================================================
   4. ORDERS & DISPATCH DATABASE ACTIVITIES
   ========================================================================= */

/**
 * Fetch orders from Supabase 'orders' table with optional role / user / zone filters
 */
export async function dbFetchOrders({ email = null, role = null, zoneId = null, status = null } = {}) {
  if (!supabase) return [];
  try {
    let query = supabase
      .from('orders')
      .select('*, zones(name, pincode)')
      .order('created_at', { ascending: false });

    if (email) {
      query = query.ilike('buyer_email', email.trim());
    }
    if (role && role !== 'admin') {
      // Role-specific filtering if applicable
    }
    if (zoneId) {
      query = query.eq('zone_id', zoneId);
    }
    if (status) {
      query = query.eq('status', status);
    }

    const { data, error } = await query;

    if (error) {
      console.warn('dbFetchOrders notice:', error.message);
      return [];
    }
    return data || [];
  } catch (err) {
    console.warn('dbFetchOrders exception:', err);
    return [];
  }
}

// Client-side predictable OTP generation permanently removed.
// OTPs are issued exclusively by the backend CSPRNG service via /api/orders/.

/**
 * Create a new crop order in Supabase 'orders' table
 * Prefers secure Django backend API (/api/orders/) which computes prices server-side,
 * validates against active product catalog, locks status to 'pending', and falls back to Supabase client.
 */
export async function dbCreateOrder({
  buyerName,
  buyerEmail,
  role = 'consumer',
  cropName,
  quantityKg = 1,
  zoneId = null,
  zone = null,
  totalPrice = 0,
  totalAmount = 0,
  status = 'pending'
}) {
  try {
    const resolvedZoneId = zoneId || zone || null;
    const resolvedPrice = Number(totalPrice || totalAmount || 0);

    let sessionToken = null;
    let buyerId = null;
    try {
      const { data: sessionData } = await supabase.auth.getSession();
      if (sessionData?.session) {
        sessionToken = sessionData.session.access_token;
        buyerId = sessionData.session.user?.id;
      }
    } catch (_) {}

    // 1. Primary path: Secure Django Backend API with server-side price computation
    if (sessionToken) {
      try {
        const response = await fetch(getBackendUrl('/api/orders/'), {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${sessionToken}`
          },
          body: JSON.stringify({
            cropName,
            quantityKg: Math.round(Number(quantityKg) || 1),
            zoneId: resolvedZoneId,
            role: role || 'consumer'
          })
        });
        if (response.ok) {
          const resJson = await response.json();
          if (resJson.order) {
            const orderPayload = resJson.order;
            if (resJson.pickup_otp) {
              if (Array.isArray(orderPayload) && orderPayload[0]) {
                orderPayload[0].pickup_otp = resJson.pickup_otp;
              } else if (typeof orderPayload === 'object') {
                orderPayload.pickup_otp = resJson.pickup_otp;
              }
            }
            return orderPayload;
          }
        }
      } catch (backendErr) {
        console.warn('Backend /api/orders/ unavailable, falling back to Supabase client:', backendErr.message);
      }
    }

    // 2. Direct Supabase Client fallback (for offline backend or direct client usage)
    const orderPayload = {
      buyer_name: buyerName,
      buyer_email: buyerEmail,
      role: role || 'consumer',
      crop_name: cropName,
      quantity_kg: Math.round(Number(quantityKg) || 1),
      zone_id: resolvedZoneId,
      total_price: resolvedPrice,
      status: 'pending'
    };
    if (buyerId) {
      orderPayload.buyer_id = buyerId;
    }

    const { data, error } = await supabase
      .from('orders')
      .insert(orderPayload)
      .select()
      .single();

    if (error) {
      console.warn('dbCreateOrder notice:', error.message);
      return null;
    }
    return data;
  } catch (err) {
    console.warn('dbCreateOrder exception:', err);
    return null;
  }
}

/**
 * Update order status (e.g., pending -> dispatched -> delivered, or pending -> cancelled)
 * Enforces role-based state machine transitions via backend API / Supabase RLS.
 */
export async function dbUpdateOrderStatus(orderId, status) {
  try {
    const cleanStatus = status.trim();

    let sessionToken = null;
    try {
      const { data: sessionData } = await supabase.auth.getSession();
      if (sessionData?.session) {
        sessionToken = sessionData.session.access_token;
      }
    } catch (_) {}

    // 1. Primary path: Secure Django Backend API with state-machine RBAC enforcement
    if (sessionToken && orderId) {
      try {
        const response = await fetch(getBackendUrl(`/api/orders/${orderId}/`), {
          method: 'PATCH',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${sessionToken}`
          },
          body: JSON.stringify({ status: cleanStatus })
        });
        if (response.ok) {
          const resJson = await response.json();
          if (resJson.order) {
            const orderPayload = resJson.order;
            if (resJson.pickup_otp) {
              if (Array.isArray(orderPayload) && orderPayload[0]) {
                orderPayload[0].pickup_otp = resJson.pickup_otp;
              } else if (typeof orderPayload === 'object') {
                orderPayload.pickup_otp = resJson.pickup_otp;
              }
            }
            return orderPayload;
          }
        }
      } catch (backendErr) {
        console.warn('Backend /api/orders/:id unavailable, falling back to Supabase client:', backendErr.message);
      }
    }

    // 2. Direct Supabase Client fallback
    const { data, error } = await supabase
      .from('orders')
      .update({ status: cleanStatus })
      .eq('id', orderId)
      .select()
      .single();

    if (error) {
      console.warn('dbUpdateOrderStatus notice:', error.message);
      return null;
    }
    return data;
  } catch (err) {
    console.warn('dbUpdateOrderStatus exception:', err);
    return null;
  }
}

/**
 * Verify pickup OTP via secure backend API (/api/orders/:id/verify-otp/)
 * Enforces dual-OTP verification with brute-force lockout and atomic settlement.
 */
export async function dbVerifyOrderOtp(orderId, otp) {
  try {
    let sessionToken = null;
    try {
      const { data: sessionData } = await supabase.auth.getSession();
      if (sessionData?.session) {
        sessionToken = sessionData.session.access_token;
      }
    } catch (_) {}

    const response = await fetch(getBackendUrl(`/api/orders/${encodeURIComponent(orderId)}/verify-otp/`), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(sessionToken ? { 'Authorization': `Bearer ${sessionToken}` } : {})
      },
      body: JSON.stringify({ otp: otp ? String(otp).trim() : '' })
    });
    const resJson = await response.json();
    return {
      success: response.ok,
      data: resJson,
      error: response.ok ? null : (resJson.error || 'Verification failed')
    };
  } catch (err) {
    return { success: false, error: err?.message || 'Verification network error' };
  }
}

/* =========================================================================
   5. PRODUCTS & CROPS DATABASE ACTIVITIES
   ========================================================================= */

/**
 * Fetch all vegetables & products from Supabase 'products' table
 */
export async function dbFetchProducts() {
  if (!supabase) return null;
  try {
    const { data, error } = await supabase
      .from('products')
      .select('*')
      .order('name');

    if (error || !data || data.length === 0) {
      return null;
    }
    return data;
  } catch (err) {
    console.warn('dbFetchProducts exception:', err);
    return null;
  }
}

/**
 * Create a new produce listing in Supabase 'products' table
 */
export async function dbCreateProduct({
  name,
  category = 'Fresh Produce',
  pricePerKg,
  marketPricePerKg = null,
  unit = 'kg',
  stockKg = 100,
  farmerName = 'Verified Farmer',
  village = 'Anakapalli Agro-Cluster',
  trustTier = 'Tier A (95%)',
  rating = 4.8,
  eCropVerified = true,
  harvestTime = 'Harvested today 06:00 AM'
}) {
  try {
    const slug = name.replace(/[^a-zA-Z0-9]/g, '').toUpperCase().slice(0, 10);
    const productId = `PROD-${slug}-${Date.now() % 10000}`;
    const price = Number(pricePerKg);
    const marketPrice = marketPricePerKg ? Number(marketPricePerKg) : Math.round(price * 1.35);

    let sessionToken = null;
    let farmerUserId = null;
    try {
      const { data: sessionData } = await supabase.auth.getSession();
      if (sessionData?.session) {
        sessionToken = sessionData.session.access_token;
        farmerUserId = sessionData.session.user?.id;
      }
    } catch (_) {}

    // Prefer secure Django Backend API (/api/products/)
    if (sessionToken) {
      try {
        const response = await fetch(getBackendUrl('/api/products/'), {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${sessionToken}`
          },
          body: JSON.stringify({
            name: name.trim(),
            category: category.trim(),
            pricePerKg: price,
            marketPricePerKg: marketPrice,
            unit: unit || 'kg',
            stockKg: Number(stockKg) || 100,
            village: village,
            farmerName: farmerName
          })
        });
        if (response.ok) {
          const resJson = await response.json();
          if (resJson.product) {
            return resJson.product;
          }
        }
      } catch (backendErr) {
        console.warn('Backend /api/products/ unavailable, falling back to Supabase client:', backendErr.message);
      }
    }

    const productPayload = {
      id: productId,
      name: name.trim(),
      category: category.trim(),
      price_per_kg: price,
      market_price_per_kg: marketPrice,
      unit: unit || 'kg',
      stock_kg: Number(stockKg) || 100,
      farmer_name: farmerName,
      village: village,
      trust_tier: trustTier,
      rating: Number(rating) || 4.8,
      e_crop_verified: Boolean(eCropVerified),
      harvest_time: harvestTime || 'Harvested today 06:00 AM'
    };
    if (farmerUserId) {
      productPayload.farmer_user_id = farmerUserId;
    }

    const { data, error } = await supabase
      .from('products')
      .insert(productPayload)
      .select()
      .single();

    if (error) {
      console.warn('dbCreateProduct notice:', error.message);
      return null;
    }
    return data;
  } catch (err) {
    console.warn('dbCreateProduct exception:', err);
    return null;
  }
}

/**
 * Update existing product (e.g. stock, price)
 */
export async function dbUpdateProduct(productId, updates) {
  try {
    const { data, error } = await supabase
      .from('products')
      .update(updates)
      .eq('id', productId)
      .select()
      .single();

    if (error) {
      console.warn('dbUpdateProduct notice:', error.message);
      return null;
    }
    return data;
  } catch (err) {
    console.warn('dbUpdateProduct exception:', err);
    return null;
  }
}

/**
 * Delete product from Supabase 'products' table
 */
export async function dbDeleteProduct(productId) {
  try {
    const { error } = await supabase
      .from('products')
      .delete()
      .eq('id', productId);

    if (error) {
      console.warn('dbDeleteProduct notice:', error.message);
      return false;
    }
    return true;
  } catch (err) {
    console.warn('dbDeleteProduct exception:', err);
    return false;
  }
}
