"""`models/registry.yaml` as an object (§9.2).

The registry is data: providers say where models live, slots say what a role needs. This loader only
validates the shape and exposes the pairing prefixes — resolution policy lives in the caller, so a
new provider is a config change, not a code change.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .bundles import DRAFT_PREFIX, PROJECTOR_PREFIX

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "models" / "registry.yaml"


class RegistryError(ValueError):
    """The registry file is not usable."""


@dataclass(frozen=True)
class Registry:
    version: int
    providers: dict = field(default_factory=dict)
    paths: dict = field(default_factory=dict)
    runtimes: dict = field(default_factory=dict)
    slots: dict = field(default_factory=dict)
    source: str | None = None

    @classmethod
    def from_dict(cls, data, source: str | None = None) -> "Registry":
        if not isinstance(data, dict):
            raise RegistryError("registry must be a mapping")
        version = data.get("version")
        if not isinstance(version, int) or isinstance(version, bool):
            raise RegistryError("version: required integer")
        providers = data.get("providers", {})
        if providers is None:
            providers = {}
        if not isinstance(providers, dict):
            raise RegistryError("providers: expected a mapping")
        for name, provider in providers.items():
            if not isinstance(provider, dict):
                raise RegistryError(f"providers.{name}: expected a mapping")
        return cls(
            version=version,
            providers=providers,
            paths=data.get("paths") or {},
            runtimes=data.get("runtimes") or {},
            slots=data.get("slots") or {},
            source=source,
        )

    @classmethod
    def load(cls, path: str | Path = DEFAULT_PATH) -> "Registry":
        path = Path(path)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise RegistryError(f"registry not found: {path}") from exc
        except yaml.YAMLError as exc:
            raise RegistryError(f"{path}: invalid YAML: {exc}") from exc
        return cls.from_dict(data, source=str(path))

    # -- queries ------------------------------------------------------------------------
    def provider(self, name: str) -> dict:
        provider = self.providers.get(name)
        if not isinstance(provider, dict):
            raise RegistryError(f"unknown provider {name!r}")
        return provider

    def enabled_providers(self) -> list[str]:
        return [
            name
            for name, provider in self.providers.items()
            if isinstance(provider, dict) and provider.get("enabled", True)
        ]

    def pairing(self, name: str) -> tuple[str, str]:
        provider = self.provider(name)
        pairing = provider.get("pairing", {}) or {}
        return (
            str(pairing.get("projector_prefix", PROJECTOR_PREFIX)),
            str(pairing.get("draft_prefix", DRAFT_PREFIX)),
        )
