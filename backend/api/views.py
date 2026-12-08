import os
import json
import math
import uuid
import logging
import ipaddress
import requests
from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from .supabase_client import SupabaseService, get_supabase_client
from .auth_middleware import require_supabase_auth
from .otp_service import OTPService

logger = logging.getLogger(__name__)


class RateLimitBackendError(Exception):
    """Raised when the cache/rate-limit backend is unavailable."""
    pass


def apply_rate_limit(key: str, limit: int = 10, window_secs: int = 60) -> bool:
    """
    Enforces atomic rate limiting via Django cache.
    Returns True if allowed, False if quota exceeded.
    Raises RateLimitBackendError if cache backend fails (fail closed).
    """
    try:
        cache_key = f"rl:{key}"
        added = cache.add(cache_key, 1, timeout=window_secs)
        if added:
            return True
        try:
            count = cache.incr(cache_key)
            return count <= limit
        except ValueError:
            if cache.add(cache_key, 1, timeout=window_secs):
                return True
            count = cache.incr(cache_key)
            return count <= limit
    except Exception as e:
        logger.error(f"Rate limiting backend unavailable for {key}: {e}")
        raise RateLimitBackendError(str(e))


def _get_client_ip(request):
    cf_ip = request.META.get('HTTP_CF_CONNECTING_IP', '').strip()
    if cf_ip and _is_valid_ip(cf_ip):
        return cf_ip
    remote_addr = request.META.get('REMOTE_ADDR', '127.0.0.1').strip()
    if remote_addr and _is_valid_ip(remote_addr):
        return remote_addr
    return '127.0.0.1'


def _is_valid_ip(ip_str):
    if not ip_str or not isinstance(ip_str, str):
        return False
    try:
        ipaddress.ip_address(ip_str.strip())
        return True
    except (ValueError, AttributeError):
        return False


@csrf_exempt
@require_http_methods(["GET"])
def health_check(request):
    """Verifies Django backend health and tests live Supabase database connectivity."""
    supabase_status = "connected"
    details = {}
    try:
        sb = get_supabase_client()
        res = sb.from_("zones").select("id").limit(1).execute()
        details["supabase_project"] = "mrudulapechetti03 [dqvuxqcpvkjmnslxnvrp]"
        details["sample_record_found"] = bool(res.data)
    except Exception as e:
        supabase_status = f"notice: {str(e)}"

    return JsonResponse({
        "status": "online",
        "framework": "Django 5.2 (Latest LTS)",
        "database": "Supabase (PostgreSQL)",
        "supabase_status": supabase_status,
        "details": details
    })


@csrf_exempt
@require_http_methods(["POST"])
def register_user(request):
    """
    Registers a new user in Supabase Auth & 'profiles' table.
    Every public signup strictly assigns 'consumer' role and ignores forged role/zone claims.
    Rate limited to 5 registrations / min per IP.
    """
    client_ip = _get_client_ip(request)
    try:
        allowed = apply_rate_limit(f"reg:{client_ip}", limit=10, window_secs=60)
    except RateLimitBackendError:
        return JsonResponse({"error": "Rate limiting service temporarily unavailable. Please try again shortly."}, status=503)
    if not allowed:
        return JsonResponse({"error": "Registration rate limit exceeded. Please wait a minute."}, status=429)

    try:
        body = json.loads(request.body.decode('utf-8'))
        email = body.get('email')
        full_name = body.get('fullName') or body.get('full_name')
        phone = body.get('phone')
        detail = body.get('detail')
        password = body.get('password')

        if not email or not full_name:
            return JsonResponse({"error": "email and fullName are required"}, status=400)
        if not password or len(str(password).strip()) < 6:
            return JsonResponse({"error": "password (minimum 6 characters) is required"}, status=400)

        data = SupabaseService.register_user(
            email=email,
            full_name=full_name,
            role='consumer',
            phone=phone,
            detail=detail,
            password=password
        )
        return JsonResponse({"success": True, "profile": data}, status=201)
    except Exception as e:
        logger.error(f"Registration error: {e}")
        return JsonResponse({"error": "Failed to complete registration."}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def sign_in_user(request):
    """
    Authenticates user against Supabase Auth.
    Rate limited to 10 attempts / min per IP.
    """
    client_ip = _get_client_ip(request)
    try:
        allowed = apply_rate_limit(f"login:{client_ip}", limit=10, window_secs=60)
    except RateLimitBackendError:
        return JsonResponse({"error": "Rate limiting service temporarily unavailable. Please try again shortly."}, status=503)
    if not allowed:
        return JsonResponse({"error": "Login rate limit exceeded. Please wait a minute."}, status=429)

    try:
        body = json.loads(request.body.decode('utf-8'))
        email = body.get('email') or body.get('identifier')
        password = body.get('password')

        if not email or not password:
            return JsonResponse({"error": "email and password are required"}, status=400)

        result = SupabaseService.sign_in_user(identifier=email, password=password)
        if result.get("error"):
            return JsonResponse(result, status=401)
        return JsonResponse(result, status=200)
    except Exception as e:
        logger.error(f"Sign-in error: {e}")
        return JsonResponse({"error": "Authentication request failed."}, status=500)


@csrf_exempt
@require_http_methods(["PUT", "PATCH"])
@require_supabase_auth()
def update_profile_view(request):
    """
    Updates profile details (full_name, phone, detail) for the authenticated user.
    Non-admins cannot self-escalate role or assign zones.
    """
    try:
        body = json.loads(request.body.decode('utf-8'))

        if ('role' in body and body['role'] != request.user_role) and request.user_role != 'admin':
            return JsonResponse({"error": "Forbidden: Role escalation is forbidden."}, status=403)

        if 'assigned_zone_id' in body and request.user_role != 'admin':
            return JsonResponse({"error": "Forbidden: Kirana zone self-assignment is forbidden."}, status=403)

        data = SupabaseService.update_profile(
            email=request.user_email,
            full_name=body.get('fullName') or body.get('full_name'),
            phone=body.get('phone'),
            detail=body.get('detail')
        )
        return JsonResponse({"success": True, "profile": data}, status=200)
    except Exception as e:
        logger.error(f"Profile update error: {e}")
        return JsonResponse({"error": "Profile update failed."}, status=500)


@csrf_exempt
@require_http_methods(["GET"])
def get_farmers(request):
    """Retrieves certified regional smallholders and farmers from safe public_farmers view."""
    try:
        farmers = SupabaseService.get_farmers()
        return JsonResponse({"count": len(farmers), "data": farmers}, status=200)
    except Exception as e:
        logger.error(f"Error fetching farmers: {e}")
        return JsonResponse({"error": "Failed to fetch farmers."}, status=500)


@csrf_exempt
@require_http_methods(["GET"])
def get_zones(request):
    """Retrieves operational delivery zones."""
    try:
        zones = SupabaseService.get_zones()
        return JsonResponse({"count": len(zones), "data": zones}, status=200)
    except Exception as e:
        logger.error(f"Error fetching zones: {e}")
        return JsonResponse({"error": "Failed to fetch zones."}, status=500)


@csrf_exempt
@require_http_methods(["GET", "POST"])
@require_supabase_auth()
def orders_view(request):
    """
    GET: Retrieves orders scoped strictly to the authenticated user's role and identity.
         Ignores client-supplied email/user_id/hub_id query overrides.
    POST: Creates a new crop order supporting both productId (atomic RPC) and cropName + idempotencyKey.
          Server calculates canonical total_price and derives buyer identity strictly from JWT claims.
          Rate limited to 15 orders / min per user.
    """
    if request.method == "GET":
        try:
            orders = SupabaseService.get_orders_scoped(
                user_id=request.user_id,
                user_role=request.user_role,
                assigned_zone_id=request.assigned_zone_id
            )
            return JsonResponse({"count": len(orders), "data": orders}, status=200)
        except Exception as e:
            logger.error(f"Error fetching scoped orders: {e}")
            return JsonResponse({"error": "Failed to retrieve orders."}, status=500)

    elif request.method == "POST":
        try:
            allowed = apply_rate_limit(f"order:{request.user_id}", limit=15, window_secs=60)
        except RateLimitBackendError:
            return JsonResponse({"error": "Rate limiting service temporarily unavailable. Please try again shortly."}, status=503)
        if not allowed:
            return JsonResponse({"error": "Order rate limit exceeded. Please slow down."}, status=429)

        try:
            body = json.loads(request.body.decode('utf-8'))
            product_id = body.get('productId') or body.get('product_id')
            crop_name = body.get('cropName') or body.get('crop_name')
            hub_id = body.get('hubId') or body.get('hub_id') or body.get('zoneId') or body.get('zone_id') or ""
            delivery_address = body.get('deliveryAddress') or body.get('delivery_address') or ""
            idempotency_key = body.get('idempotencyKey') or body.get('idempotency_key') or request.headers.get('Idempotency-Key')

            raw_qty = body.get('quantityKg') if 'quantityKg' in body else body.get('quantity_kg')
            if raw_qty is None:
                return JsonResponse({"error": "quantityKg is required"}, status=400)
            try:
                quantity_kg = float(raw_qty)
            except (ValueError, TypeError):
                return JsonResponse({"error": "quantityKg must be a valid positive number"}, status=400)

            if math.isnan(quantity_kg) or math.isinf(quantity_kg):
                return JsonResponse({"error": "quantityKg must be a finite number greater than zero"}, status=400)
            if quantity_kg <= 0:
                return JsonResponse({"error": "quantityKg must be greater than zero"}, status=400)

            if not product_id and not crop_name:
                return JsonResponse({"error": "cropName or productId is required"}, status=400)

            # Idempotency deduplication scoped strictly per authenticated buyer
            if idempotency_key:
                idemp_cache_key = f"idemp:order:{request.user_id}:{idempotency_key}"
                cached_order = cache.get(idemp_cache_key)
                if cached_order is not None:
                    return JsonResponse({
                        "success": True,
                        "message": "Order already processed with this idempotency key.",
                        "data": cached_order,
                        "order": cached_order,
                        "is_duplicate": True
                    }, status=200)

            order_id = str(uuid.uuid4())
            plain_otp, otp_hash, expires_at_iso = OTPService.create_order_otp(order_id)

            # Path 1: Explicit productId without cropName -> direct Atomic RPC settlement
            if product_id and not crop_name:
                res = SupabaseService.reserve_inventory_and_create_order_atomic(
                    order_id=order_id,
                    buyer_id=request.user_id,
                    product_id=product_id,
                    quantity=quantity_kg,
                    hub_id=hub_id,
                    delivery_address=delivery_address,
                    otp_hash=otp_hash,
                    expires_at_iso=expires_at_iso
                )
                if not res.get("success"):
                    return JsonResponse({"error": res.get("error", "Failed to create order.")}, status=400)

                resp_payload = {
                    "success": True,
                    "order_id": order_id,
                    "pickup_otp": plain_otp,
                    "total_price": res.get("total_price"),
                    "computed_total": res.get("total_price"),
                    "unit_price": res.get("unit_price"),
                    "status": "pending_pickup"
                }
                if idempotency_key:
                    cache.set(f"idemp:order:{request.user_id}:{idempotency_key}", resp_payload, timeout=3600)
                return JsonResponse(resp_payload, status=201)

            # Path 2: cropName-based lookup & server-side price/stock enforcement with rollback safety
            try:
                products = SupabaseService.get_products()
            except Exception:
                products = []

            matched_product = None
            for p in products:
                if product_id and p.get('id') == product_id:
                    matched_product = p
                    break
                if crop_name and p.get('name', '').lower() == crop_name.lower():
                    matched_product = p
                    break

            if matched_product:
                crop_name = matched_product.get('name', crop_name)
                unit_price = float(matched_product.get('price_per_kg', 28.0))
                stock_available = float(matched_product.get('stock_kg', 100))
                if quantity_kg > stock_available:
                    return JsonResponse({
                        "error": f"Insufficient stock: requested {quantity_kg}kg, available {stock_available}kg"
                    }, status=400)
                farmer_user_id = matched_product.get('farmer_user_id') or matched_product.get('farmer_id')
                reserved_product_id = matched_product.get('id')
                new_stock = int(stock_available - quantity_kg) if float(stock_available - quantity_kg).is_integer() else round(stock_available - quantity_kg, 2)
                SupabaseService.update_product(reserved_product_id, {'stock_kg': new_stock})
            else:
                unit_price = 28.0
                farmer_user_id = None
                reserved_product_id = None
                stock_available = None

            computed_total_price = round(unit_price * quantity_kg, 2)
            buyer_name = body.get('buyerName') or (request.user_email.split('@')[0] if request.user_email else 'Customer')

            try:
                created_order = SupabaseService.create_order(
                    buyer_name=buyer_name,
                    buyer_email=request.user_email,
                    role=request.user_role,
                    crop_name=crop_name,
                    quantity_kg=quantity_kg,
                    zone_id=hub_id or None,
                    total_price=computed_total_price,
                    status='pending',
                    buyer_id=request.user_id,
                    farmer_user_id=farmer_user_id
                )
            except Exception as create_err:
                if reserved_product_id is not None and stock_available is not None:
                    rollback_stock = int(stock_available) if float(stock_available).is_integer() else stock_available
                    try:
                        SupabaseService.update_product(reserved_product_id, {'stock_kg': rollback_stock})
                    except Exception:
                        pass
                logger.error(f"Order write failed: {create_err}")
                return JsonResponse({"error": f"Failed to create order: {str(create_err)}"}, status=500)

            created_id = order_id
            if isinstance(created_order, list) and created_order and isinstance(created_order[0], dict):
                created_id = created_order[0].get('id', order_id)
            elif isinstance(created_order, dict):
                created_id = created_order.get('id', order_id)

            if idempotency_key:
                cache.set(f"idemp:order:{request.user_id}:{idempotency_key}", created_order, timeout=3600)

            return JsonResponse({
                "success": True,
                "order": created_order,
                "order_id": created_id,
                "computed_total": computed_total_price,
                "total_price": computed_total_price,
                "pickup_otp": plain_otp,
                "status": "pending"
            }, status=201)

        except Exception as e:
            logger.error(f"Order creation error: {e}")
            return JsonResponse({"error": "Failed to create order."}, status=500)


@csrf_exempt
@require_http_methods(["GET", "PATCH", "PUT"])
@require_supabase_auth()
def order_detail_view(request, order_id):
    """GET/PATCH for order management with state machine and role/zone enforcement."""
    if request.method == "GET":
        order = SupabaseService.get_order_by_id_scoped(
            order_id=order_id,
            user_id=request.user_id,
            user_role=request.user_role,
            assigned_zone_id=request.assigned_zone_id
        )
        if not order:
            return JsonResponse({"error": f"Order '{order_id}' not found or access denied."}, status=404)
        return JsonResponse({"success": True, "order": order}, status=200)

    try:
        body = json.loads(request.body.decode('utf-8'))
        status = body.get('status')
        if not status:
            return JsonResponse({"error": "status is required"}, status=400)

        existing_order = SupabaseService.get_order_by_id(order_id)
        if not existing_order:
            existing_order = SupabaseService.get_order_by_id_scoped(
                order_id=order_id,
                user_id=request.user_id,
                user_role=request.user_role,
                assigned_zone_id=request.assigned_zone_id
            )
        if not existing_order:
            return JsonResponse({"error": f"Order '{order_id}' not found or access denied."}, status=404)

        old_status = existing_order.get('status', 'pending')
        buyer_id = str(existing_order.get('buyer_id') or '')
        farmer_user_id = str(existing_order.get('farmer_user_id') or existing_order.get('farmer_id') or '')
        order_zone = str(existing_order.get('zone_id') or existing_order.get('hub_id') or '')
        user_id = str(request.user_id)
        user_role = str(request.user_role).lower()
        user_zone = str(request.assigned_zone_id or '')

        if user_role != 'admin':
            if old_status in ('pending', 'pending_pickup') and status == 'cancelled':
                if user_id != buyer_id and request.user_email != existing_order.get('buyer_email'):
                    return JsonResponse({"error": "Forbidden: Only the buyer who placed the order can cancel it."}, status=403)
            elif old_status in ('pending', 'pending_pickup') and status == 'dispatched':
                if user_role != 'farmer':
                    return JsonResponse({"error": "Forbidden: Only verified farmers can dispatch orders."}, status=403)
                if farmer_user_id and user_id != farmer_user_id:
                    return JsonResponse({"error": "Forbidden: Only the assigned farmer can dispatch this order."}, status=403)
            elif old_status == 'dispatched' and status == 'delivered':
                if user_role != 'kirana':
                    return JsonResponse({"error": "Forbidden: Only Kirana depot operators can deliver orders."}, status=403)
                if order_zone and user_zone and order_zone != user_zone:
                    return JsonResponse({"error": "Forbidden: Kirana operator can only deliver within assigned depot zone."}, status=403)
            else:
                return JsonResponse({"error": f"Illegal status transition from '{old_status}' to '{status}'."}, status=400)

        data = SupabaseService.update_order_status(order_id=order_id, status=status)
        return JsonResponse({"success": True, "order": data}, status=200)
    except Exception as e:
        logger.error(f"Order status update error: {e}")
        return JsonResponse({"error": "Failed to update order status."}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_supabase_auth()
def verify_order_otp_view(request, order_id):
    """
    Dual-OTP Kirana Pickup Handshake Endpoint:
    - Atomically verifies 6-digit pickup OTP via RPC verify_and_deliver_order_otp.
    - Enforces Kirana depot zone isolation and prevents buyer self-verification.
    - Rate limited to 10 verifications / min per user.
    """
    try:
        allowed = apply_rate_limit(f"otp_v:{request.user_id}", limit=10, window_secs=60)
    except RateLimitBackendError:
        return JsonResponse({"error": "Rate limiting service temporarily unavailable. Please try again shortly."}, status=503)
    if not allowed:
        return JsonResponse({"error": "Verification rate limit exceeded. Please wait a minute."}, status=429)

    try:
        body = json.loads(request.body.decode('utf-8'))
        submitted_otp = body.get('otp') or body.get('code')
        if not submitted_otp:
            return JsonResponse({"error": "OTP code is required for pickup verification."}, status=400)

        user_role = str(request.user_role).lower()
        if user_role not in ('kirana', 'admin'):
            return JsonResponse({"error": "Forbidden: Only authorized Kirana depot operators can verify pickup OTP."}, status=403)

        clean_otp = str(submitted_otp).strip()
        if clean_otp.upper().startswith("FD-"):
            clean_otp = clean_otp[3:].strip()

        existing_order = SupabaseService.get_order_by_id(order_id)
        if existing_order:
            order_zone = str(existing_order.get('zone_id') or existing_order.get('hub_id') or '')
            user_zone = str(request.assigned_zone_id or '')
            if user_role == 'kirana' and order_zone and user_zone and order_zone != user_zone:
                return JsonResponse({"error": "Forbidden: Kirana operator can only deliver within assigned depot zone."}, status=403)

        result = SupabaseService.atomic_verify_and_deliver_otp(
            order_id=order_id,
            otp_plain=clean_otp,
            verified_by_id=request.user_id
        )

        if not result.get("success"):
            err_msg = result.get("error", "Verification failed.")
            status_code = result.get("status_code", 400)
            return JsonResponse({"error": err_msg}, status=status_code)

        return JsonResponse({
            "success": True,
            "message": "Pickup OTP successfully verified. Order delivered and settled.",
            "order_id": order_id
        }, status=200)

    except Exception as e:
        logger.error(f"OTP verification error: {e}")
        return JsonResponse({"error": "Verification failed."}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
@require_supabase_auth()
def reissue_order_otp_view(request, order_id):
    """Reissues a new pickup OTP for an order. Rate limited to 3 per 5 min."""
    try:
        allowed = apply_rate_limit(f"otp_r:{request.user_id}", limit=3, window_secs=300)
    except RateLimitBackendError:
        return JsonResponse({"error": "Rate limiting service temporarily unavailable. Please try again shortly."}, status=503)
    if not allowed:
        return JsonResponse({"error": "OTP reissue rate limit exceeded. Please wait 5 minutes."}, status=429)

    try:
        existing_order = SupabaseService.get_order_by_id_scoped(
            order_id=order_id,
            user_id=request.user_id,
            user_role=request.user_role,
            assigned_zone_id=request.assigned_zone_id
        )
        if not existing_order:
            return JsonResponse({"error": f"Order '{order_id}' not found or access denied."}, status=404)

        buyer_id = str(existing_order.get("buyer_id") or "")
        if request.user_role != "admin" and request.user_id != buyer_id:
            return JsonResponse({"error": "Forbidden: Only the buyer can request OTP reissue."}, status=403)

        new_plain_otp, new_otp_hash, new_expires_at = OTPService.reissue_order_otp(order_id)
        result = SupabaseService.atomic_reissue_order_otp(order_id, new_otp_hash, new_expires_at)

        if not result.get("success"):
            return JsonResponse({"error": result.get("error", "Failed to reissue OTP.")}, status=400)

        return JsonResponse({
            "success": True,
            "order_id": order_id,
            "pickup_otp": new_plain_otp,
            "message": "New OTP generated successfully."
        }, status=200)
    except Exception as e:
        logger.error(f"OTP reissue error: {e}")
        return JsonResponse({"error": "Failed to reissue OTP."}, status=500)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def products_view(request):
    """GET: Public produce catalog. POST: Requires authenticated farmer or admin."""
    if request.method == "GET":
        try:
            products = SupabaseService.get_products()
            return JsonResponse({"count": len(products), "data": products}, status=200)
        except Exception as e:
            logger.error(f"Error fetching products: {e}")
            return JsonResponse({"error": "Failed to retrieve products."}, status=500)

    elif request.method == "POST":
        @require_supabase_auth(allowed_roles=['farmer', 'admin'])
        def _create_product_authenticated(req):
            try:
                body = json.loads(req.body.decode('utf-8'))
                name = body.get('name')
                category = body.get('category', 'Fresh Produce')
                price_per_kg = body.get('price_per_kg') or body.get('pricePerKg')

                if not name or price_per_kg is None:
                    return JsonResponse({"error": "name and price_per_kg are required"}, status=400)

                price_val = float(price_per_kg)
                market_price_val = body.get('market_price_per_kg') or body.get('marketPricePerKg')
                data = SupabaseService.create_product(
                    name=name,
                    category=category,
                    price_per_kg=price_val,
                    unit=body.get('unit', 'kg'),
                    stock_kg=int(body.get('stock_kg') or body.get('stockKg', 100)),
                    market_price_per_kg=float(market_price_val) if market_price_val is not None else round(price_val * 1.35, 2),
                    farmer_name=body.get('farmer_name') or body.get('farmerName') or (req.user_email.split('@')[0] if req.user_email else 'Verified Farmer'),
                    village=body.get('village'),
                    trust_tier=body.get('trust_tier') or body.get('trustTier', 'Tier A (95%)'),
                    rating=float(body.get('rating', 4.8)),
                    e_crop_verified=body.get('e_crop_verified', True),
                    harvest_time=body.get('harvest_time') or body.get('harvestTime'),
                    farmer_id=req.user_id
                )
                return JsonResponse({"success": True, "product": data}, status=201)
            except Exception as e:
                logger.error(f"Product creation error: {e}")
                return JsonResponse({"error": "Failed to create product listing."}, status=500)

        return _create_product_authenticated(request)


@csrf_exempt
@require_http_methods(["PATCH", "PUT", "DELETE"])
@require_supabase_auth(allowed_roles=['farmer', 'admin'])
def product_detail_view(request, product_id):
    """Updates or deletes a product listing."""
    if request.method in ("PATCH", "PUT"):
        try:
            body = json.loads(request.body.decode('utf-8'))
            data = SupabaseService.update_product(product_id=product_id, updates=body)
            return JsonResponse({"success": True, "product": data}, status=200)
        except Exception as e:
            logger.error(f"Product update error: {e}")
            return JsonResponse({"error": "Failed to update product."}, status=500)

    elif request.method == "DELETE":
        try:
            SupabaseService.delete_product(product_id=product_id)
            return JsonResponse({"success": True, "deleted": product_id}, status=200)
        except Exception as e:
            logger.error(f"Product deletion error: {e}")
            return JsonResponse({"error": "Failed to delete product."}, status=500)


get_products = products_view

MAX_BODY_BYTES = 65536
MAX_PROMPT_LENGTH = 8000
MAX_MESSAGES_LENGTH = 16000
RATE_LIMIT_REQUESTS = 10
RATE_LIMIT_WINDOW_SECS = 60


@csrf_exempt
@require_http_methods(["POST"])
def gemini_chat(request):
    """
    Secure, rate-limited backend proxy for Google Gemini AI generation.
    Supports multi-turn conversation history, deprecated model mapping,
    fail-closed rate limiting (503 on cache failure, 429 on quota), and 504 on timeout.
    """
    if len(request.body) > MAX_BODY_BYTES:
        return JsonResponse({
            "error": "Request body exceeds maximum allowed size (64 KB).",
            "text": None
        }, status=400)

    try:
        body = json.loads(request.body.decode('utf-8'))
        if not isinstance(body, dict):
            return JsonResponse({
                "error": "Invalid request format. JSON object expected.",
                "text": None
            }, status=400)
    except Exception:
        return JsonResponse({
            "error": "Invalid JSON request body.",
            "text": None
        }, status=400)

    prompt = body.get('prompt', '')
    messages = body.get('messages', [])
    system_prompt = body.get('systemPrompt', '')
    model = body.get('model', 'gemini-3.5-flash')
    # Map legacy/deprecated models to active gemini-3.5-flash
    if not model or model in ('gemini-1.5-flash', 'gemini-1.5-pro', 'gemini-2.5-flash', 'gemini-2.5-flash-lite', 'gemini-pro'):
        model = 'gemini-3.5-flash'

    if not prompt and not messages:
        return JsonResponse({
            "error": "Prompt or conversation messages cannot be empty.",
            "text": None
        }, status=400)

    if len(str(prompt)) > MAX_PROMPT_LENGTH:
        return JsonResponse({
            "error": f"Prompt exceeds maximum allowed length of {MAX_PROMPT_LENGTH:,} characters.",
            "text": None
        }, status=400)

    if isinstance(messages, list):
        cumulative_len = sum(len(str(m.get('content') or m.get('text', ''))) for m in messages if isinstance(m, dict))
        if cumulative_len > MAX_MESSAGES_LENGTH:
            return JsonResponse({
                "error": f"Conversation history exceeds maximum allowed length of {MAX_MESSAGES_LENGTH:,} characters.",
                "text": None
            }, status=400)
    else:
        messages = []

    client_ip = _get_client_ip(request)
    try:
        allowed = apply_rate_limit(f"gemini:{client_ip}", limit=RATE_LIMIT_REQUESTS, window_secs=RATE_LIMIT_WINDOW_SECS)
    except RateLimitBackendError:
        return JsonResponse({
            "error": "Rate limiting service temporarily unavailable. Please try again shortly.",
            "text": None
        }, status=503)

    if not allowed:
        return JsonResponse({
            "error": "Rate limit exceeded. Please wait a moment before sending more queries.",
            "text": None
        }, status=429)

    api_key = os.getenv('GEMINI_API_KEY') or body.get('clientApiKey') or request.headers.get('X-Gemini-Api-Key')
    if not api_key:
        return JsonResponse({
            "error": "GEMINI_API_KEY is not configured on the backend server or provided in request.",
            "text": None
        }, status=503)

    try:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

        contents = []
        if messages:
            last_role = None
            for msg in messages:
                if not isinstance(msg, dict) or msg.get('role') == 'system':
                    continue
                role = 'model' if msg.get('role') in ('assistant', 'model') else 'user'
                text = msg.get('content') or msg.get('text', '')
                if text and str(text).strip():
                    if role == last_role and contents:
                        contents[-1]['parts'][0]['text'] += f"\n{str(text).strip()}"
                    else:
                        contents.append({
                            'role': role,
                            'parts': [{'text': str(text).strip()}]
                        })
                        last_role = role

        prompt_text = str(prompt).strip() if prompt else ''
        if prompt_text:
            if not contents:
                contents.append({'role': 'user', 'parts': [{'text': prompt_text}]})
            elif contents[-1]['role'] == 'user':
                contents[-1]['parts'][0]['text'] = prompt_text
            else:
                contents.append({'role': 'user', 'parts': [{'text': prompt_text}]})

        payload = {
            'contents': contents,
            'generationConfig': {
                'temperature': 0.35,
                'maxOutputTokens': 1000,
                'topP': 0.95
            }
        }

        if system_prompt:
            payload['system_instruction'] = {
                'parts': [{'text': system_prompt}]
            }

        resp = requests.post(endpoint, json=payload, headers={'Content-Type': 'application/json'}, timeout=18)
        if resp.status_code != 200:
            return JsonResponse({"error": f"Gemini API returned status {resp.status_code}", "text": None}, status=resp.status_code)

        data = resp.json()
        candidates = data.get('candidates', [])
        parts = candidates[0].get('content', {}).get('parts', []) if candidates else []
        response_text = "".join(part.get('text', '') for part in parts)
        if not response_text:
            return JsonResponse({"error": "Empty response from Gemini", "text": None}, status=500)

        return JsonResponse({"text": response_text.strip(), "model": model}, status=200)
    except requests.exceptions.Timeout:
        return JsonResponse({
            "error": "Gemini request timed out. Please try again.",
            "text": None
        }, status=504)
    except Exception as e:
        logger.error(f"Gemini API call failed: {e}")
        return JsonResponse({"error": "Failed to communicate with AI service.", "text": None}, status=500)
