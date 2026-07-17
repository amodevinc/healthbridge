from __future__ import annotations

import base64
import json
import zlib
from io import BytesIO
from typing import Any
from urllib.parse import urlparse

import httpx
import jwt
from PIL import Image


class SmartCardError(ValueError):
    """Raised when a SMART Health Card cannot be decoded or verified."""


def _base64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def decode_numeric_shc(uri: str) -> str:
    """Decode the SHC numeric URI form into its compact JWS representation."""

    if not uri.startswith("shc:/"):
        raise SmartCardError("QR code does not contain an shc:/ URI")
    value = uri.removeprefix("shc:/")
    parts = value.split("/")
    # Multi-part cards use `shc:/<sequence>/<count>/<numeric-payload>`.
    encoded = parts[-1] if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit() else value
    if not encoded.isdigit() or len(encoded) % 2:
        raise SmartCardError("Invalid SHC numeric payload")
    return "".join(chr(int(encoded[index : index + 2]) + 45) for index in range(0, len(encoded), 2))


def read_qr_image(image_bytes: bytes) -> str:
    """Read the first QR code from an uploaded image without persisting it."""

    # Import at use time so pure JWS parsing remains usable without a local ZBar install.
    from pyzbar.pyzbar import decode

    image = Image.open(BytesIO(image_bytes))
    barcodes = decode(image)
    if not barcodes:
        raise SmartCardError("No QR code found in image")
    return barcodes[0].data.decode()


def _decode_jws_payload(compact_jws: str) -> tuple[list[str], dict[str, Any], dict[str, Any]]:
    parts = compact_jws.split(".")
    if len(parts) != 3:
        raise SmartCardError("SMART Health Card must contain a compact JWS")
    try:
        header = json.loads(_base64url_decode(parts[0]))
        payload_bytes = _base64url_decode(parts[1])
        if header.get("zip") == "DEF":
            payload_bytes = zlib.decompress(payload_bytes, wbits=-15)
        payload = json.loads(payload_bytes)
    except (UnicodeDecodeError, ValueError, zlib.error) as exc:
        raise SmartCardError("SMART Health Card JWS payload is malformed") from exc
    return parts, header, payload


class SmartCardVerifier:
    """Verify a compressed SMART Health Card JWS against its issuer JWKS."""

    async def verify(self, compact_jws: str) -> dict[str, Any]:
        parts, header, payload = _decode_jws_payload(compact_jws)
        algorithm_name = header.get("alg")
        if algorithm_name not in {"RS256", "RS384", "RS512"}:
            raise SmartCardError("SMART Health Card must use an RSA JWS algorithm")
        issuer = str(payload.get("iss", ""))
        parsed_issuer = urlparse(issuer)
        if parsed_issuer.scheme not in {"https", "http"} or not parsed_issuer.netloc:
            raise SmartCardError("SMART Health Card issuer is missing or invalid")

        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{issuer.rstrip('/')}/.well-known/jwks.json")
            keys = response.raise_for_status().json().get("keys", [])
        try:
            key_data = next(key for key in keys if key.get("kid") == header.get("kid"))
            algorithm = jwt.get_algorithm_by_name(algorithm_name)
            public_key = algorithm.from_jwk(json.dumps(key_data))
            is_valid = algorithm.verify(
                f"{parts[0]}.{parts[1]}".encode(), public_key, _base64url_decode(parts[2])
            )
        except (KeyError, StopIteration, ValueError, jwt.PyJWTError) as exc:
            raise SmartCardError("SMART Health Card signing key is invalid") from exc
        if not is_valid:
            raise SmartCardError("SMART Health Card signature verification failed")
        return payload


def resources_from_card_claims(claims: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract the FHIR bundle carried by a verified SMART Health Card."""

    try:
        bundle = claims["vc"]["credentialSubject"]["fhirBundle"]
        if bundle.get("resourceType") != "Bundle":
            raise KeyError("fhirBundle is not a FHIR Bundle")
        return [entry["resource"] for entry in bundle.get("entry", []) if "resource" in entry]
    except (KeyError, TypeError) as exc:
        raise SmartCardError("SMART Health Card has no FHIR bundle") from exc
