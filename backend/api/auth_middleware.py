"""
FarmDirect 2.0 - Cryptographic Authentication Middleware
Enterprise-grade Supabase JWT verification, authoritative identity resolution,
and role/zone-based access control.
"""

import os
import functools
import logging
import jwt
from django.http import JsonResponse
from .supabase_client import get_supabase_service_client, DatabaseUnavailableError, ProfileNotFoundError

logger = logging.getLogger(__name__)

# Strict Server-Enforced Signing Configuration
# Bound strictly to server configuration, never header 'alg' claim
ACCEPTED_JWT_ALGORITHMS = ["HS256"]
SUPABASE_URL = os.getenv("SUPABASE_URL", "https://dqvuxqcpvkjmnslxnvrp.supabase.co").rstrip("/")
EXPECTED_JWT_ISSUER = f"{SUPABASE_URL}/auth/v1"
EXPECTED_JWT_AUDIENCE = "authenticated"

VALID_ROLES = {"consumer", "farmer", "kirana", "bulk", "admin"}


def verify_supabase_jwt(token: str) -> dict:
    """
    Cryptographically verifies a Supabase JWT.
    Enforces:
    1. Signature verification against server secret.
    2. Strict algorithm binding (HS256 only).
    3. Mandatory claims: iss, aud, exp, sub.
    4. Exact issuer and audience matching.
    5. Rejection of expired, malformed, or tampered tokens.
    Never falls back after a cryptographic failure.
    """
    secret = os.getenv("SUPABASE_JWT_SECRET")
    if not secret:
        logger.critical("SUPABASE_JWT_SECRET is missing from server environment.")
        raise ValueError("JWT verification secret is unconfigured on the server.")

    expected_issuer = f"{os.getenv('SUPABASE_URL', SUPABASE_URL).rstrip('/')}/auth/v1"

    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=ACCEPTED_JWT_ALGORITHMS,
            audience=EXPECTED_JWT_AUDIENCE,
            issuer=expected_issuer,
            options={
                "verify_signature": True,
                "require": ["exp", "iss", "aud", "sub"],
                "verify_exp": True,
                "verify_iss": True,
                "verify_aud": True,
            },
        )
        return payload
    except jwt.ExpiredSignatureError:
        logger.warning("Supabase JWT validation failed: token has expired.")
        raise
    except jwt.InvalidAlgorithmError as e:
        logger.warning(f"Supabase JWT validation failed: invalid algorithm: {e}")
        raise
    except jwt.InvalidTokenError as e:
        logger.warning(f"Supabase JWT validation failed: {type(e).__name__}")
        raise


def resolve_authoritative_identity(user_id: str) -> tuple:
    """
    Resolves the authoritative role and assigned zone strictly from public.profiles.
    Never trusts client-supplied metadata.
    Distinguishes profile absence (403 ProfileNotFoundError) from DB outage (503 DatabaseUnavailableError).
    Returns (role, assigned_zone_id).
    """
    from .supabase_client import SupabaseService
    profile = SupabaseService.get_profile_by_id(user_id)
    role = str(profile.get("role", "")).lower().strip()
    zone = str(profile.get("assigned_zone_id", "") or "").strip()

    if role not in VALID_ROLES:
        logger.warning(f"User {user_id} has invalid/unknown role '{role}'. Denying access.")
        raise ProfileNotFoundError(f"Invalid account role configured for user {user_id}.")

    return (role, zone)


def require_supabase_auth(allowed_roles=None):
    """
    Decorator for Django view functions requiring verified Supabase authentication.
    Extracts Bearer token, validates signature/claims, resolves authoritative profile.
    Populates:
      - request.user_id
      - request.user_email
      - request.user_role
      - request.assigned_zone_id
      - request.user_zone (alias)
      - request.jwt_payload
      - request.jwt_claims (alias)
    """
    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            auth_header = request.headers.get("Authorization", "")
            if not auth_header:
                return JsonResponse({
                    "success": False,
                    "error": "Unauthorized: Missing Authorization Bearer token header.",
                    "message": "Authorization header with valid Bearer token is required."
                }, status=401)

            parts = auth_header.strip().split()
            if len(parts) != 2 or parts[0].lower() != "bearer":
                return JsonResponse({
                    "success": False,
                    "error": "Unauthorized: Malformed Authorization header. Expected 'Bearer <token>'.",
                    "message": "Malformed Authorization header. Expected 'Bearer <token>'."
                }, status=401)

            token = parts[1].strip()
            if not token:
                return JsonResponse({
                    "success": False,
                    "error": "Unauthorized: Bearer token is empty.",
                    "message": "Bearer token is empty."
                }, status=401)

            try:
                payload = verify_supabase_jwt(token)
            except jwt.ExpiredSignatureError:
                return JsonResponse({
                    "success": False,
                    "error": "Unauthorized: Token has expired.",
                    "message": "Authentication token has expired. Please sign in again."
                }, status=401)
            except jwt.InvalidSignatureError:
                return JsonResponse({
                    "success": False,
                    "error": "Unauthorized: Invalid token signature.",
                    "message": "Authentication token signature is invalid."
                }, status=401)
            except (jwt.InvalidTokenError, ValueError):
                return JsonResponse({
                    "success": False,
                    "error": "InvalidToken",
                    "message": "Authentication token could not be verified."
                }, status=401)
            except Exception as e:
                logger.error(f"Unexpected token verification error: {type(e).__name__}")
                return JsonResponse({
                    "success": False,
                    "error": "AuthenticationFailed",
                    "message": "Authentication failed."
                }, status=401)

            user_id = payload.get("sub")
            if not user_id:
                return JsonResponse({
                    "success": False,
                    "error": "InvalidSubject",
                    "message": "Token subject is missing."
                }, status=401)

            try:
                role, zone = resolve_authoritative_identity(user_id)
            except ProfileNotFoundError:
                return JsonResponse({
                    "success": False,
                    "error": "ProfileNotFound",
                    "message": "User profile not found or role is unassigned. Please complete registration."
                }, status=403)
            except DatabaseUnavailableError:
                return JsonResponse({
                    "success": False,
                    "error": "DatabaseUnavailable",
                    "message": "Directory service is temporarily unavailable. Please retry shortly."
                }, status=503)
            except Exception as e:
                logger.error(f"Authoritative identity lookup error: {type(e).__name__}")
                return JsonResponse({
                    "success": False,
                    "error": "ServiceUnavailable",
                    "message": "Authentication verification failed due to internal service error."
                }, status=503)

            if allowed_roles:
                roles_set = {str(r).lower() for r in (allowed_roles if isinstance(allowed_roles, (list, set, tuple)) else [allowed_roles])}
                if role != "admin" and role not in roles_set:
                    return JsonResponse({
                        "success": False,
                        "error": "Forbidden",
                        "message": f"Access denied. Required role: {', '.join(sorted(roles_set))}."
                    }, status=403)

            request.user_id = user_id
            request.user_email = payload.get("email", "")
            request.user_role = role
            request.assigned_zone_id = zone
            request.user_zone = zone
            request.jwt_payload = payload
            request.jwt_claims = payload

            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator
