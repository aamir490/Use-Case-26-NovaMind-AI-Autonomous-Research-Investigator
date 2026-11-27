"""Offline OIDC ID-token verification boundary for a future Cognito BFF."""

from __future__ import annotations

import hmac
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

import jwt

from auth.jwks import JwksProvider, JwksProviderError
from auth.models import Role


class OidcVerificationError(ValueError):
    """An ID token cannot establish an authenticated browser identity."""


_NONCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,256}$")


@dataclass(frozen=True, slots=True)
class VerifiedOidcIdentity:
    """Claims accepted only after complete ID-token verification."""

    subject: str
    issuer: str
    client_id: str
    roles: frozenset[Role]


class OidcIdTokenVerifier:
    """Verify only Cognito-style RS256 ID tokens through injected trusted JWKS."""

    def __init__(
        self,
        *,
        issuer: str,
        client_id: str,
        jwks: JwksProvider,
        user_group: str,
        admin_group: str,
    ) -> None:
        self._issuer = _validate_issuer(issuer)
        self._client_id = _validate_client_id(client_id)
        if (
            not isinstance(user_group, str)
            or not user_group.strip()
            or not isinstance(admin_group, str)
            or not admin_group.strip()
            or user_group == admin_group
        ):
            raise ValueError("OIDC role configuration is invalid.")
        self._jwks = jwks
        self._group_roles = {
            user_group: Role.USER,
            admin_group: Role.ADMIN,
        }

    @property
    def issuer(self) -> str:
        return self._issuer

    @property
    def client_id(self) -> str:
        return self._client_id

    def verify(self, id_token: str, *, expected_nonce: str) -> VerifiedOidcIdentity:
        """Return identity only after signature, claims, expiry, and nonce checks."""

        if (
            not isinstance(id_token, str)
            or not id_token
            or len(id_token) > 16_384
            or not isinstance(expected_nonce, str)
            or not _NONCE_PATTERN.fullmatch(expected_nonce)
        ):
            raise OidcVerificationError("ID token validation failed.")
        try:
            header = jwt.get_unverified_header(id_token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid or len(kid) > 256:
                raise OidcVerificationError("ID token validation failed.")
            jwk = self._jwks.get_key(kid)
            if (
                jwk is None
                or jwk.get("alg", "RS256") != "RS256"
                or jwk.get("kty") != "RSA"
                or jwk.get("use") != "sig"
            ):
                raise OidcVerificationError("ID token validation failed.")
            key = jwt.PyJWK.from_dict(dict(jwk), algorithm="RS256").key
            claims = jwt.decode(
                id_token,
                key,
                algorithms=["RS256"],
                audience=self._client_id,
                issuer=self._issuer,
                options={
                    "require": ["aud", "exp", "iat", "iss", "nonce", "sub", "token_use"],
                    "verify_aud": True,
                    "verify_exp": True,
                    "verify_iat": True,
                    "verify_nbf": True,
                },
            )
        except (AttributeError, jwt.PyJWTError, JwksProviderError, ValueError, TypeError, KeyError) as exc:
            raise OidcVerificationError("ID token validation failed.") from exc
        if not isinstance(claims, Mapping):
            raise OidcVerificationError("ID token validation failed.")
        if (
            claims.get("token_use") != "id"
            or claims.get("iss") != self._issuer
            or claims.get("aud") != self._client_id
            or not isinstance(claims.get("sub"), str)
            or not claims["sub"].strip()
            or not isinstance(claims.get("nonce"), str)
            or not _NONCE_PATTERN.fullmatch(claims["nonce"])
            or not hmac.compare_digest(claims["nonce"], expected_nonce)
        ):
            raise OidcVerificationError("ID token validation failed.")
        for name in ("exp", "iat", "nbf"):
            if name in claims and (type(claims[name]) is not int or not math.isfinite(claims[name])):
                raise OidcVerificationError("ID token validation failed.")
        groups = claims.get("cognito:groups")
        if (
            not isinstance(groups, list)
            or len(groups) != 1
            or not isinstance(groups[0], str)
            or groups[0] not in self._group_roles
        ):
            raise OidcVerificationError("ID token validation failed.")
        return VerifiedOidcIdentity(
            subject=claims["sub"],
            issuer=self._issuer,
            client_id=self._client_id,
            roles=frozenset({self._group_roles[groups[0]]}),
        )


def _validate_issuer(issuer: str) -> str:
    if not isinstance(issuer, str) or not issuer:
        raise ValueError("OIDC issuer is invalid.")
    try:
        parsed = urlsplit(issuer)
    except ValueError as exc:
        raise ValueError("OIDC issuer is invalid.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("OIDC issuer is invalid.")
    return issuer


def _validate_client_id(client_id: str) -> str:
    if not isinstance(client_id, str) or not client_id.strip() or len(client_id) > 256:
        raise ValueError("OIDC client ID is invalid.")
    return client_id
