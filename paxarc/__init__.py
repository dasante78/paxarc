"""Paxarc AI Distraction for FastAPI."""

from .decoy import install_decoy, recovery_notice
from .keys import DecoyKey

__all__ = ["DecoyKey", "install_decoy", "recovery_notice"]
