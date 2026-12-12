"""Standalone demo. Run with uvicorn examples.django_app:app --no-proxy-headers."""

from secrets import token_urlsafe

from django.conf import settings
from django.core.asgi import get_asgi_application
from django.core.wsgi import get_wsgi_application
from django.http import JsonResponse
from django.urls import path

from paxarc import Policy
from paxarc.adapters import wrap_asgi, wrap_wsgi

settings.configure(
    ALLOWED_HOSTS=["localhost", "127.0.0.1", "testserver"],
    ROOT_URLCONF=__name__,
    SECRET_KEY=token_urlsafe(48),
)
policy = Policy(sensitive=("/private",))


def index(request):
    return JsonResponse({"mode": policy.mode})


def private(request):
    return JsonResponse({"message": "Sign in first."}, status=401)


urlpatterns = [path("", index), path("private", private)]
app = wrap_asgi(get_asgi_application(), policy)
wsgi_app = wrap_wsgi(get_wsgi_application(), policy)
