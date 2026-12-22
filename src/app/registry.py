"""Auto-discovery and eligibility evaluation of provider plugins."""

from __future__ import annotations

import importlib
import inspect
import logging
import pkgutil
from dataclasses import dataclass

from . import providers as providers_pkg
from .config import Settings
from .providers.base_provider import BaseProvider, Tier

logger = logging.getLogger(__name__)

_COST_ORDER = {"free": 0, "free_tier": 1, "paid": 2}
_TIER_ORDER: dict[Tier, int] = {"static": 0, "tier1": 1, "tier2": 2, "tier3": 3, "tier4": 4}


@dataclass(frozen=True)
class ProviderState:
    """A discovered provider plus its effective enabled/disabled state."""

    provider: BaseProvider
    enabled: bool
    reason: str | None = None


def discover_providers(config: Settings) -> list[ProviderState]:
    """Import every module in app/providers and collect concrete BaseProvider subclasses.

    Adding a new provider file never requires editing a registry file.
    Returns providers in offline-first, tier-ordered sequence.
    """
    discovered: list[BaseProvider] = []
    for module_info in pkgutil.iter_modules(providers_pkg.__path__):
        if module_info.name.startswith("_") or module_info.name == "base_provider":
            continue
        module = importlib.import_module(f"{providers_pkg.__name__}.{module_info.name}")
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(obj, BaseProvider)
                and obj is not BaseProvider
                and obj.__module__ == module.__name__
                and not inspect.isabstract(obj)
            ):
                discovered.append(obj())

    discovered.sort(
        key=lambda p: (
            _TIER_ORDER.get(p.tier, 9),
            p.network,
            _COST_ORDER.get(p.cost_class, 3),
            -p.weight,
            p.name,
        )
    )

    states: list[ProviderState] = []
    for provider in discovered:
        policy = config.provider_defaults.get(provider.name)
        tier_policy = config.tiers.get(provider.tier)
        if provider.requires_key and config.key_for_env(provider.key_env) is None:
            state = ProviderState(provider, enabled=False, reason=f"Missing key {provider.key_env}")
        elif policy is not None and not policy.enabled:
            state = ProviderState(provider, enabled=False, reason="Disabled in config.yaml")
        elif tier_policy is not None and not tier_policy.enabled:
            state = ProviderState(provider, enabled=False, reason=f"Tier {provider.tier} disabled")
        elif not provider.enabled_by_default:
            state = ProviderState(provider, enabled=False, reason="Opt-in provider")
        else:
            state = ProviderState(provider, enabled=True)
        if not state.enabled:
            logger.info(
                "provider_disabled",
                extra={"context": {"provider": provider.name, "reason": state.reason}},
            )
        states.append(state)
    return states
