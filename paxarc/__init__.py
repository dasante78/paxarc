"""Paxarc AI Distraction and AI Detect for FastAPI."""

from .decoy import install_decoy, recovery_notice
from .detect import PermissionMonitor
from .keys import DecoyKey

__all__ = ["DecoyKey", "PermissionMonitor", "install_decoy", "recovery_notice"]
