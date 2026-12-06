"""Server-side TPAY-AUTH-V2 signing for Triumph report requests."""
import base64
import hashlib
import os
from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


class SigningConfigurationError(ValueError):
    """A signing setup error that is safe to display without credentials."""


def configured_endpoint(path):
    try:
        base = urlsplit(os.getenv("TRIUMPH_BASE_URL", "").strip())
        port = base.port
    except ValueError as error:
        raise ValueError("Configure TRIUMPH_BASE_URL with the Triumph HTTPS origin.") from error
    if (base.scheme != "https" or not base.hostname or base.username or base.password
            or base.path not in ("", "/") or base.query or base.fragment
            or port not in (None, 443)):
        raise ValueError("Configure TRIUMPH_BASE_URL with the Triumph HTTPS origin.")

    return f"https://{base.netloc}{path}"


def sign_request(request):
    access_id = os.getenv("TRIUMPH_ACCESS_ID", "").strip()
    pem = os.getenv("TRIUMPH_PRIVATE_KEY_PEM", "")
    if (not access_id or not access_id.isascii()
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in access_id)
            or ":" in access_id):
        raise SigningConfigurationError("The Triumph access ID is missing or contains invalid characters.")
    if not pem.strip():
        raise SigningConfigurationError("The Triumph private-key secret is empty or unavailable.")

    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm) as error:
        raise SigningConfigurationError("The Triumph private-key secret is not a readable unencrypted PEM.") from error
    if not isinstance(key, rsa.RSAPrivateKey):
        raise SigningConfigurationError("The Triumph private-key secret must contain an RSA key.")

    date = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    request_id = str(uuid4())
    content_digest = hashlib.sha256(request.data or b"").hexdigest()
    content_type = request.get_header("Content-type", "")
    path = urlsplit(request.full_url).path
    canonical = "\n".join((request.get_method(), content_digest, content_type, date, request_id, path))
    signature = key.sign(canonical.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    encoded = base64.b64encode(signature).decode("ascii")
    request.add_header("Date", date)
    request.add_header("Request-Id", request_id)
    request.add_header("Authorization", f"TPAY-AUTH-V2 {access_id}:{encoded}")
