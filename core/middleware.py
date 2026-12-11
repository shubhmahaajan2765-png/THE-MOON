import re
from django.conf import settings


_DIALOG_TAG_MARKER = 'moon_dialogs.js'
_HEAD_OPEN_RE = re.compile(r'(<head\b[^>]*>)', re.IGNORECASE)
_BODY_CLOSE_RE = re.compile(r'(</body>)', re.IGNORECASE)


class MoonDialogMiddleware:
    """Inject global animated cosmic alert/confirm/prompt helper into HTML pages."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(response, 'streaming', False):
            return response

        content_type = (response.get('Content-Type') or '').lower()
        if 'text/html' not in content_type or not getattr(response, 'content', None):
            return response

        try:
            html = response.content.decode('utf-8')
        except UnicodeDecodeError:
            return response

        if _DIALOG_TAG_MARKER in html:
            return response

        static_url = settings.STATIC_URL or '/static/'
        if not static_url.endswith('/'):
            static_url = f'{static_url}/'
        script_tag = f'<script src="{static_url}js/moon_dialogs.js?v=5"></script>'

        updated, count = _HEAD_OPEN_RE.subn(rf'\1\n    {script_tag}', html, count=1)
        if not count:
            updated, count = _BODY_CLOSE_RE.subn(rf'    {script_tag}\n\1', html, count=1)
        if not count:
            return response

        response.content = updated.encode('utf-8')
        if response.has_header('Content-Length'):
            response['Content-Length'] = str(len(response.content))
        return response
