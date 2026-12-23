"""Proof that a request comes from one workflow of our own repository, without any shared secret.

GitHub signs a short-lived statement for a running job (OpenID Connect): which repository, branch and workflow file it is.
A fork or a pull request cannot get one that names our branch.
"""
import base64
import json
import time

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

ISSUER = "https://token.actions.githubusercontent.com"
_keys: dict[str, dict] = {}


def _decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _key(kid: str) -> dict:
    if kid not in _keys:
        answer = httpx.get(f"{ISSUER}/.well-known/jwks", timeout=5)
        answer.raise_for_status()
        _keys.clear()
        _keys.update({key["kid"]: key for key in answer.json()["keys"]})
    return _keys[kid]


def verify_workflow(statement: str, *, audience: str, repository: str, workflow: str, ref: str) -> dict:
    """The verified claims; ValueError when anything does not match exactly."""
    try:
        head, body, signature = statement.split(".")
        header, claims = json.loads(_decode(head)), json.loads(_decode(body))
        if header["alg"] != "RS256":
            raise ValueError("Unsupported algorithm")
        jwk = _key(str(header["kid"]))
        public = rsa.RSAPublicNumbers(int.from_bytes(_decode(jwk["e"]), "big"), int.from_bytes(_decode(jwk["n"]), "big")).public_key()
        public.verify(_decode(signature), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        now = time.time()
        if not int(claims["nbf"]) - 60 <= now <= int(claims["exp"]):
            raise ValueError("Statement is not valid now")
    except (InvalidSignature, KeyError, TypeError, UnicodeError, httpx.HTTPError) as exc:
        raise ValueError("Statement could not be verified") from exc
    expected = {"iss": ISSUER, "aud": audience, "repository": repository, "ref": ref,
                "workflow_ref": f"{repository}/.github/workflows/{workflow}@{ref}"}
    if any(claims.get(name) != value for name, value in expected.items()):
        raise ValueError("Statement names another workflow")
    return claims
