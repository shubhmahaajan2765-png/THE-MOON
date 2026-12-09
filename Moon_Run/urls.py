from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path

from core.storage import serve_media

urlpatterns = [
    path('admin/', admin.site.urls), # 🟢 Yahan 'admin.site.urls' rakhein
    re_path(r'^media/(?P<path>.*)$', serve_media, name='serve_media'),
    path('', include('core.urls')), 
]

# 🟢 FIX: Inhe list ke BAHAR jodein
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)