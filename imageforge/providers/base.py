"""Provider abstraction. ALL provider-specific code lives behind this
interface — the core pipeline never imports a concrete provider directly."""

from abc import ABC, abstractmethod


class ImageProvider(ABC):
    name = "base"
    model = "unknown"

    @abstractmethod
    def generate(self, job, out_path):
        """Generate the image for a job dict; write it to out_path.
        Returns provider metadata: at least {provider, model, seed, width,
        height}. seed may be None when the provider does not support it."""

    def regenerate(self, job, out_path):
        """Default: a regeneration is a generation with a new attempt number
        (the attempt participates in seeding, so results differ)."""
        return self.generate(job, out_path)

    @abstractmethod
    def validate_capabilities(self, requirements):
        """Return a list of human-readable capability gaps for the given
        requirements dict (aspect_ratio, needs_seed, ...). Empty = capable."""

    def get_metadata(self):
        return {"provider": self.name, "model": self.model}


def get_provider(name):
    if name == "mock":
        from .mock import MockProvider
        return MockProvider()
    if name == "flux":
        from .flux import FluxProvider
        return FluxProvider()
    if name == "comfyui":
        from .comfyui import ComfyUIProvider
        return ComfyUIProvider()
    raise ValueError(f"unknown provider '{name}' (available: mock, flux, comfyui)")
