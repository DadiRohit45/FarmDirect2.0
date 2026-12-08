"""
FarmDirect 2.0 - Secure OTP Generation & Cryptographic Verification Service
Employs HMAC-SHA256 with CSPRNG secrets and constant-time digest comparison.
State persistence is delegated entirely to PostgreSQL via Supabase RPCs.
"""

import hmac
import hashlib
import secrets
import os
import logging
from datetime import datetime, timezone, timedelta
from typing import Tuple

logger = logging.getLogger(__name__)

OTP_EXPIRY_MINUTES = 15
OTP_LENGTH = 6
_EPHEMERAL_DEV_OTP_SECRET = secrets.token_bytes(32)


def get_otp_hmac_secret() -> bytes:
    """
    Resolves the keyed HMAC secret strictly from OTP_HMAC_SECRET env or Django settings.
    Never falls back to SUPABASE_JWT_SECRET or hardcoded secrets in production.
    """
    env_secret = (os.getenv("OTP_HMAC_SECRET") or "").strip()
    if env_secret:
        return env_secret.encode("utf-8")

    try:
        from django.conf import settings
        if settings.configured:
            cfg_secret = getattr(settings, "OTP_HMAC_SECRET", None)
            if isinstance(cfg_secret, bytes) and cfg_secret:
                return cfg_secret
            if isinstance(cfg_secret, str) and cfg_secret.strip():
                return cfg_secret.strip().encode("utf-8")
            if getattr(settings, "DEBUG", False):
                return _EPHEMERAL_DEV_OTP_SECRET
    except Exception:
        pass

    if os.getenv("DJANGO_DEBUG", "False").lower() in ("true", "1", "yes"):
        return _EPHEMERAL_DEV_OTP_SECRET

    raise ValueError("CRITICAL: OTP_HMAC_SECRET environment variable must be set in production!")


class OTPService:
    @staticmethod
    def generate_secure_otp() -> str:
        """
        Generates a 6-digit numeric OTP using secrets.randbelow (CSPRNG).
        Range: 100000 to 999999 inclusive.
        """
        return str(secrets.randbelow(900000) + 100000)

    @staticmethod
    def compute_otp_hash(order_id: str, plain_otp: str) -> str:
        """
        Computes a keyed HMAC-SHA256 digest of the order_id and OTP.
        Keyed with OTP_HMAC_SECRET to prevent precomputation and rainbow attacks.
        """
        message = f"{order_id}:{str(plain_otp).strip()}".encode("utf-8")
        return hmac.new(get_otp_hmac_secret(), message, hashlib.sha256).hexdigest()

    @classmethod
    def verify_plain_otp_digest(cls, order_id: str, plain_otp: str, expected_hash: str) -> bool:
        """
        Performs constant-time HMAC comparison using hmac.compare_digest in application layer.
        """
        computed = cls.compute_otp_hash(order_id, plain_otp)
        return hmac.compare_digest(computed, expected_hash)

    @classmethod
    def create_order_otp(cls, order_id: str) -> Tuple[str, str, str]:
        """
        Generates a new secure OTP, computes its HMAC hash, and sets expiry.
        Returns: (plain_otp, otp_hash, expires_at_iso)
        The plain OTP is returned ONCE for delivery to the authorized buyer.
        """
        plain_otp = cls.generate_secure_otp()
        otp_hash = cls.compute_otp_hash(order_id, plain_otp)
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=OTP_EXPIRY_MINUTES)
        expires_at_iso = expires_at.isoformat()
        return plain_otp, otp_hash, expires_at_iso

    @classmethod
    def reissue_order_otp(cls, order_id: str) -> Tuple[str, str, str]:
        """
        Reissues a new OTP for an order, resetting attempts and expiry.
        Returns: (new_plain_otp, new_otp_hash, new_expires_at_iso)
        """
        return cls.create_order_otp(order_id)
