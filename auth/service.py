"""Cryptographic Cognito access-token verification and trusted identity mapping."""

from __future__ import annotations

import re

import jwt

from auth.jwks import JwksProvider, JwksProviderError
from auth.membership import MembershipRepository
from auth.models import (
    AuthenticatedUser,
    MembershipStatus,
    Permission,
    Role,
    TenantMembership,
    VerifiedIdentity,
)
from config import Settings
from rag.agentic import VerifiedPrincipal
from rag.models import TrustedAccessContext


class AuthenticationError(Exception):
    """Sanitized authentication failure."""


class AuthorizationError(Exception):
    """Sanitized authorization failure."""


class AuthenticationConfigurationError(Exception):
    """Authentication cannot be enabled with incomplete trusted configuration."""


_REGION = re.compile(r"^[a-z]{2}-[a-z]+-\d+$")
_POOL = re.compile(r"^[a-z]{2}-[a-z]+-\d+_[A-Za-z0-9]+$")


class AuthenticationService:
    def __init__(
        self,
        *,
        settings: Settings,
        jwks: JwksProvider,
        memberships: MembershipRepository,
    ) -> None:
        self._settings = settings
        self._jwks = jwks
        self._memberships = memberships
        self._issuer = self._validate_configuration(settings)

    @staticmethod
    def _validate_configuration(settings: Settings) -> str:
        if not settings.auth_enabled:
            raise AuthenticationConfigurationError("Authentication is disabled.")
        region = settings.cognito_region
        pool = settings.cognito_user_pool_id
        issuer = f"https://cognito-idp.{region}.amazonaws.com/{pool}"
        if (
            not _REGION.fullmatch(region)
            or not _POOL.fullmatch(pool)
            or not pool.startswith(f"{region}_")
            or not settings.cognito_app_client_id
            or not settings.cognito_issuer
            or settings.cognito_issuer != issuer
            or settings.cognito_jwt_algorithm != "RS256"
            or not settings.cognito_user_group
            or not settings.cognito_admin_group
            or settings.cognito_user_group == settings.cognito_admin_group
        ):
            raise AuthenticationConfigurationError("Authentication configuration is invalid.")
        return issuer

    def authenticate(self, token: str) -> AuthenticatedUser:
        if not isinstance(token, str) or not token or len(token) > 16_384:
            raise AuthenticationError("Invalid access token.")
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
                raise AuthenticationError("Invalid access token.")
            jwk = self._jwks.get_key(kid)
            if (
                jwk is None
                or jwk.get("alg", "RS256") != "RS256"
                or jwk.get("kty") != "RSA"
                or jwk.get("use", "sig") != "sig"
            ):
                raise AuthenticationError("Invalid access token.")
            key = jwt.PyJWK.from_dict(dict(jwk), algorithm="RS256").key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self._issuer,
                options={
                    "verify_aud": False,
                    "require": ["exp", "iat", "iss", "sub", "client_id", "token_use"],
                },
            )
        except (jwt.PyJWTError, JwksProviderError, ValueError, TypeError, KeyError) as exc:
            raise AuthenticationError("Invalid access token.") from exc
        if not isinstance(claims, dict):
            raise AuthenticationError("Invalid access token.")
        for name in ("exp", "iat", "nbf"):
            if name in claims and (type(claims[name]) is not int or claims[name] < 0):
                raise AuthenticationError("Invalid access token.")
        if (
            claims.get("token_use") != "access"
            or claims.get("client_id") != self._settings.cognito_app_client_id
            or not isinstance(claims.get("sub"), str)
            or not claims["sub"].strip()
        ):
            raise AuthenticationError("Invalid access token.")
        groups = claims.get("cognito:groups")
        if not isinstance(groups, list) or not groups or not all(isinstance(group, str) for group in groups):
            raise AuthorizationError("Permission denied.")
        group_names = {
            self._settings.cognito_user_group: Role.USER,
            self._settings.cognito_admin_group: Role.ADMIN,
        }
        if len(set(groups)) != len(groups) or any(group not in group_names for group in groups):
            raise AuthorizationError("Permission denied.")
        roles = frozenset(group_names[group] for group in groups)
        subject = claims["sub"]
        try:
            membership = self._memberships.resolve(subject, self._issuer)
        except Exception as exc:
            raise AuthorizationError("Permission denied.") from exc
        if (
            not isinstance(membership, TenantMembership)
            or membership.status is not MembershipStatus.ACTIVE
            or membership.subject != subject
            or membership.issuer != self._issuer
            or membership.tenant_id not in membership.tenant_scopes
            or not isinstance(membership.tenant_id, str)
            or not membership.tenant_id.strip()
            or not isinstance(membership.owner_id, str)
            or not membership.owner_id.strip()
            or (membership.role is not None and roles != frozenset({membership.role}))
        ):
            raise AuthorizationError("Permission denied.")
        try:
            context = TrustedAccessContext(
                tenant_id=membership.tenant_id,
                principal_id=subject,
                owner_id=membership.owner_id,
            )
        except ValueError as exc:
            raise AuthorizationError("Permission denied.") from exc
        return AuthenticatedUser(
            identity=VerifiedIdentity(
                subject=subject,
                issuer=self._issuer,
                client_id=self._settings.cognito_app_client_id,
                roles=roles,
            ),
            principal=VerifiedPrincipal(
                access_context=context,
                authenticated=True,
                issuer=self._issuer,
            ),
            membership=membership,
        )

    @staticmethod
    def require_permission(user: AuthenticatedUser, permission: Permission) -> AuthenticatedUser:
        if not isinstance(user, AuthenticatedUser) or not user.permits(permission):
            raise AuthorizationError("Permission denied.")
        return user

    @staticmethod
    def require_tenant(user: AuthenticatedUser, tenant_id: str) -> AuthenticatedUser:
        if user.principal.access_context.tenant_id != tenant_id:
            raise AuthorizationError("Permission denied.")
        return user
