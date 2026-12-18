"""Native Frontier Silicon player integration."""

from .provider import FrontierProvider


async def setup(mass, manifest, config):
    """Set up the Frontier provider."""
    return FrontierProvider(mass, manifest, config, set())
