"""
Provider: tenant_recon

Data source: Microsoft Azure AD / Entra ID public getuserrealm.srf endpoint
(https://login.microsoftonline.com/getuserrealm.srf?login=<email>&json=1).

Terms / licensing: Public unauthenticated tenant-discovery endpoint operated by Microsoft;
no contract, no SLA, subject to change. Rate limit: 1 req/s via config.yaml.

Confidence rationale: NamespaceType and FederationBrandName are returned directly by the
identity provider (confidence 80, reliability 0.80, half-life 180 days). FederationBrandName
is often the literal organization name — reported as a tenant attribute, never asserted as
a verified legal entity.
"""

from __future__ import annotations

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext


class TenantReconProvider(HttpJsonProvider):
    """Microsoft tenant namespace and federation brand discovery."""

    name = "tenant_recon"
    kind = "email"
    tier = "tier1"
    weight = 80
    reliability = 0.80
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 180.0
    timeout_kind = "default"
    url_template = "https://login.microsoftonline.com/getuserrealm.srf?login={value}&json=1"
    method = "GET"
    declared_fields = frozenset(
        {"tenant", "tenant_namespace_type", "tenant_federation_brand", "tenant_org_name"}
    )

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        data = safe_json(body)
        if not isinstance(data, dict) or status >= 400:
            return []
        namespace = data.get("NamespaceType")
        brand = data.get("FederationBrandName")
        if not any(
            data.get(k)
            for k in ("NamespaceType", "FederationBrandName", "DomainName", "CloudInstanceName")
        ):
            return []
        tenant = {
            "namespace_type": namespace,
            "federation_brand": brand,
            "org_name": brand if brand else None,
            "domain_name": data.get("DomainName"),
            "cloud_instance_name": data.get("CloudInstanceName"),
            "account_type": data.get("AccountType"),
        }
        fields = [self.make_field("tenant", tenant, 80, artifact_sha256=sha)]
        if namespace:
            fields.append(
                self.make_field("tenant_namespace_type", namespace, 80, artifact_sha256=sha)
            )
        if brand:
            fields.append(
                self.make_field("tenant_federation_brand", brand, 80, artifact_sha256=sha)
            )
            fields.append(self.make_field("tenant_org_name", brand, 75, artifact_sha256=sha))
        return fields
