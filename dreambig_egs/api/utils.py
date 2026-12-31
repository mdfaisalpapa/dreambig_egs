# Copyright (c) 2026, Dream Big and contributors
# For license information, please see license.txt

import functools
import hashlib
import hmac
import secrets
import time
import frappe
from frappe import _


def mask_phone(phone: str) -> str:
    """Mask personal phone numbers, leaving only the last 4 digits visible."""
    if not phone:
        return ""
    digits = "".join(c for c in str(phone) if c.isdigit())
    if len(digits) <= 4:
        return "*" * len(digits)
    return f"{'*' * (len(digits) - 4)}{digits[-4:]}"


def verify_access_token(stored_token: str, provided_token: str) -> bool:
    """Constant-time access token comparison."""
    if not stored_token or not provided_token:
        return False
    return hmac.compare_digest(str(stored_token), str(provided_token))


def generate_access_token() -> str:
    """Generate a cryptographically strong URL-safe access token (256 bits)."""
    return secrets.token_urlsafe(32)


def get_client_ip() -> str:
    """Return the best-effort client IP for rate limiting."""
    if getattr(frappe.local, "request", None):
        cf_ip = frappe.get_request_header("CF-Connecting-IP")
        if cf_ip:
            return cf_ip.strip()
        xff = frappe.get_request_header("X-Forwarded-For")
        if xff:
            return xff.split(",")[0].strip()
        return getattr(frappe.local.request, "remote_addr", None) or "unknown"
    return "internal"


def check_rate_limit(key: str, limit: int = 10, window_sec: int = 60) -> None:
    """Enforce a simple Redis-backed sliding/fixed window rate limit."""
    cache = frappe.cache()
    cache_key = f"egs_rl:{key}"
    current = cache.get_value(cache_key)
    count = int(current) if current is not None else 0
    if count >= limit:
        frappe.throw(_("Too many requests. Please try again later."), frappe.ValidationError)
    cache.set_value(cache_key, count + 1, expires_in_sec=window_sec)


def require_bot_hmac(max_skew_seconds: int = 300) -> None:
    """
    Authenticate server-to-server bot/dispatcher API requests using HMAC-SHA256.
    Expects headers:
      - X-EGS-Timestamp: Unix epoch seconds
      - X-EGS-Signature: hex HMAC-SHA256(secret, f"{timestamp}.{raw_body}")
    Fails closed when invoked over HTTP if secret is unset or signature is invalid.
    Internal Python calls (no active HTTP request) are permitted.
    """
    req = getattr(frappe.local, "request", None)
    if not req:
        return

    secret = frappe.conf.get("egs_bot_hmac_secret")
    if not secret:
        frappe.throw(_("Bot API authentication is not configured."), frappe.PermissionError)

    timestamp = (frappe.get_request_header("X-EGS-Timestamp") or "").strip()
    signature = (frappe.get_request_header("X-EGS-Signature") or "").strip()
    if not timestamp or not signature:
        frappe.throw(_("Missing authentication signature."), frappe.PermissionError)

    try:
        ts_int = int(timestamp)
    except ValueError:
        frappe.throw(_("Invalid authentication timestamp."), frappe.PermissionError)

    if abs(int(time.time()) - ts_int) > max_skew_seconds:
        frappe.throw(_("Expired authentication timestamp."), frappe.PermissionError)

    raw_body = req.get_data(as_text=True) or ""
    if not raw_body and req.query_string:
        raw_body = req.query_string.decode("utf-8", errors="replace")

    signing_payload = f"{timestamp}.{raw_body}".encode("utf-8")
    expected = hmac.new(str(secret).encode("utf-8"), signing_payload, hashlib.sha256).hexdigest()

    if not hmac.compare_digest(expected, signature.lower()):
        frappe.throw(_("Invalid authentication signature."), frappe.PermissionError)


def portal_api(fn):
    """
    Decorator for EGS portal & chatbot APIs:
    1. Returns standard Python dictionary if called internally.
    2. Catches exceptions and formats uniform JSON response for headless HTTP clients & universal_chatbot:
       {"success": True, "data": ...} or {"success": False, "error_code": ..., "message": ...}
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        is_api_request = (
            frappe.request
            and (
                getattr(frappe.request, "path", "").startswith("/api/method/")
                or frappe.get_request_header("Accept") == "application/json"
                or getattr(frappe, "form_dict", {}).get("cmd")
            )
        )

        try:
            result = fn(*args, **kwargs)
            if is_api_request and isinstance(result, dict) and "success" not in result:
                return {"success": True, "data": result}
            return result

        except frappe.PermissionError as pe:
            if not is_api_request:
                raise pe
            frappe.response["http_status_code"] = 403
            return {
                "success": False,
                "error_code": "PERMISSION_DENIED",
                "message": _("You do not have permission to perform this action."),
            }

        except frappe.ValidationError as ve:
            if not is_api_request:
                raise ve
            frappe.response["http_status_code"] = 400
            return {
                "success": False,
                "error_code": "VALIDATION_ERROR",
                "message": str(ve) or _("Invalid data submitted."),
            }

        except Exception as e:
            if not is_api_request:
                raise e
            correlation_id = secrets.token_hex(6)
            frappe.log_error(
                title=f"EGS API Exception [{correlation_id}] in {fn.__name__}",
                message=frappe.get_traceback(),
            )
            frappe.response["http_status_code"] = 500
            return {
                "success": False,
                "error_code": "INTERNAL_SERVER_ERROR",
                "correlation_id": correlation_id,
                "message": _("An unexpected error occurred. Reference ID: {0}").format(correlation_id),
            }

    return wrapper
