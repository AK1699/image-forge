"""Image Forge — scene image generation module of the Creative Minds ecosystem.

Consumes the Story Forge package contract (reports/package.json) and produces
validated, traceable scene images plus a deterministic output manifest. It
never reads Story Forge internal state. All orchestration here is
deterministic code; provider-specific generation is isolated behind
imageforge.providers.ImageProvider.
"""

__version__ = "0.1.0"
