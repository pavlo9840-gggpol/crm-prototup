from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from core.publisher_admin import publisher_admin_site
from django.views.static import serve


def serve_local_media(request, path):
    # Resolve MEDIA_ROOT at request time so deployment overrides are respected.
    return serve(request, path, document_root=settings.MEDIA_ROOT, show_indexes=False)


urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
    path("publisher/", publisher_admin_site.urls),
]

# AutoZapaz is a local desktop/server application. Waitress is bound to loopback
# by default; serve uploaded shop media explicitly even when DEBUG=False.
if getattr(settings, "AUTOZAPAZ_SERVE_MEDIA", True):
    urlpatterns.append(re_path(r"^media/(?P<path>.*)$", serve_local_media))

# Friendly, branded error pages for production/local packaged deployments.
handler400 = "django.views.defaults.bad_request"
handler403 = "django.views.defaults.permission_denied"
handler404 = "django.views.defaults.page_not_found"
handler500 = "django.views.defaults.server_error"
