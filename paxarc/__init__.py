"""Paxarc AI Distraction, AI Detect and AI Contain for FastAPI, WSGI, Flask and Django."""

from .decoy import install_decoy, recovery_notice
from .detect import PermissionMonitor
from .extensions import Extensions
from .guard import SessionGuard
from .keys import DecoyKey
from .shared import RedisGuard
from .volume import VolumeMonitor
from .wsgi import WSGIDecoyMiddleware, django_decoy_middleware, install_flask_decoy

__all__ = [
    "DecoyKey",
    "Extensions",
    "PermissionMonitor",
    "RedisGuard",
    "SessionGuard",
    "VolumeMonitor",
    "WSGIDecoyMiddleware",
    "django_decoy_middleware",
    "install_decoy",
    "install_flask_decoy",
    "recovery_notice",
]
