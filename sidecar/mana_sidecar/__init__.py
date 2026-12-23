"""Mana v1.0 OS-agnostic AI and speech sidecar package."""

from .protocol import PROTOCOL_VERSION, SIDECAR_VERSION

__all__ = ["PROTOCOL_VERSION", "SIDECAR_VERSION", "__version__"]
__version__ = SIDECAR_VERSION
