import mimetypes
import posixpath
import re
import threading
from urllib.parse import urljoin

import gridfs
import pymongo
from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.base import File
from django.core.files.storage import FileSystemStorage, Storage, default_storage
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.utils.deconstruct import deconstructible
from django.utils.encoding import filepath_to_uri
from django.views.static import serve as django_static_serve

_RANGE_HEADER_RE = re.compile(r'^bytes=(\d*)-(\d*)$')
_CLIENT_LOCK = threading.Lock()
_GRIDFS_CACHE = {}


def _get_gridfs_bucket():
    """Return a cached GridFS bucket configured from Django MongoDB settings."""
    mongo_options = dict(getattr(settings, 'MONGO_CLIENT_OPTIONS', {}))
    uri = mongo_options.get('host') or getattr(settings, 'MONGODB_URI', 'mongodb://localhost:27017')
    db_name = getattr(settings, 'MONGODB_NAME', 'the_moon_db')
    cache_key = (uri, db_name, str(mongo_options.get('tlsCAFile', '')))

    with _CLIENT_LOCK:
        bucket = _GRIDFS_CACHE.get(cache_key)
        if bucket is None:
            mongo_options.setdefault('connectTimeoutMS', 5000)
            mongo_options.setdefault('serverSelectionTimeoutMS', 8000)
            client = pymongo.MongoClient(**mongo_options)
            bucket = gridfs.GridFS(client[db_name], collection='media_fs')
            _GRIDFS_CACHE[cache_key] = bucket
        return bucket


def _normalize_media_path(name):
    """Normalize a relative media path and block directory traversal."""
    if not name:
        raise SuspiciousFileOperation('Empty media file path.')
    cleaned = str(name).replace('\\', '/').lstrip('/')
    normalized = posixpath.normpath(cleaned)
    if normalized in ('', '.', '..') or normalized.startswith('../') or '/..' in normalized:
        raise SuspiciousFileOperation(f'Invalid media file path: {name!r}')
    return normalized


def _iter_gridout_slice(grid_out, start, length, chunk_size=256 * 1024):
    """Yield a byte range from a GridOut stream and close the handle afterwards."""
    remaining = length
    try:
        grid_out.seek(start)
        while remaining > 0:
            chunk = grid_out.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
    finally:
        grid_out.close()


class _GridFSFile(File):
    """Django File wrapper around a pymongo GridOut stream."""

    def __init__(self, grid_out, name):
        super().__init__(grid_out, name=name)

    @property
    def size(self):
        return int(getattr(self.file, 'length', 0))

    @property
    def content_type(self):
        return getattr(self.file, 'content_type', None)

    @property
    def closed(self):
        return self.file is None or bool(getattr(self.file, '_closed', False))


@deconstructible
class MongoGridFSStorage(Storage):
    """Store user-uploaded media in MongoDB GridFS with local MEDIA_ROOT read fallback."""

    def _local_storage(self):
        return FileSystemStorage(
            location=settings.MEDIA_ROOT,
            base_url=settings.MEDIA_URL,
        )

    def _open_gridout(self, clean_name):
        bucket = _get_gridfs_bucket()
        cursor = bucket.find({'filename': clean_name}).sort('uploadDate', -1).limit(1)
        return next(cursor, None)

    def _open(self, name, mode='rb'):
        clean_name = _normalize_media_path(name)
        grid_out = self._open_gridout(clean_name)
        if grid_out is not None:
            return _GridFSFile(grid_out, name=clean_name)

        local = self._local_storage()
        if local.exists(clean_name):
            return local.open(clean_name, mode)
        raise FileNotFoundError(f'Media file not found: {clean_name}')

    def _save(self, name, content):
        clean_name = _normalize_media_path(name)
        bucket = _get_gridfs_bucket()
        content_type = (
            getattr(content, 'content_type', None)
            or mimetypes.guess_type(clean_name)[0]
            or 'application/octet-stream'
        )
        if hasattr(content, 'seek') and callable(content.seek):
            try:
                content.seek(0)
            except Exception:
                pass

        with bucket.new_file(filename=clean_name, content_type=content_type) as grid_in:
            if hasattr(content, 'chunks') and callable(content.chunks):
                for chunk in content.chunks():
                    if isinstance(chunk, str):
                        chunk = chunk.encode('utf-8')
                    grid_in.write(chunk)
            else:
                raw = content.read()
                if isinstance(raw, str):
                    raw = raw.encode('utf-8')
                grid_in.write(raw)
        return clean_name

    def delete(self, name):
        if not name:
            return
        clean_name = _normalize_media_path(name)
        bucket = _get_gridfs_bucket()
        for existing in list(bucket.find({'filename': clean_name})):
            bucket.delete(existing._id)
        local = self._local_storage()
        if local.exists(clean_name):
            local.delete(clean_name)

    def exists(self, name):
        if not name:
            return False
        clean_name = _normalize_media_path(name)
        if _get_gridfs_bucket().exists({'filename': clean_name}):
            return True
        return self._local_storage().exists(clean_name)

    def size(self, name):
        clean_name = _normalize_media_path(name)
        grid_out = self._open_gridout(clean_name)
        if grid_out is not None:
            length = int(grid_out.length)
            grid_out.close()
            return length
        return self._local_storage().size(clean_name)

    def url(self, name):
        if not name:
            return ''
        clean_name = _normalize_media_path(name)
        return urljoin(settings.MEDIA_URL, filepath_to_uri(clean_name))


def serve_media(request, path):
    """Serve media files from GridFS (with HTTP Range support) or local MEDIA_ROOT."""
    try:
        clean_path = _normalize_media_path(path)
    except SuspiciousFileOperation as exc:
        raise Http404('Invalid media path.') from exc

    if isinstance(default_storage, MongoGridFSStorage):
        grid_out = default_storage._open_gridout(clean_path)
        if grid_out is not None:
            total_size = int(grid_out.length)
            content_type = (
                getattr(grid_out, 'content_type', None)
                or mimetypes.guess_type(clean_path)[0]
                or 'application/octet-stream'
            )
            range_header = request.META.get('HTTP_RANGE', '').strip()
            range_match = _RANGE_HEADER_RE.match(range_header) if range_header else None
            if range_match and total_size > 0:
                start_str, end_str = range_match.groups()
                if start_str == '' and end_str == '':
                    grid_out.close()
                    return HttpResponse(status=416)
                if start_str == '':
                    suffix_len = int(end_str)
                    start = max(total_size - suffix_len, 0)
                    end = total_size - 1
                else:
                    start = int(start_str)
                    end = int(end_str) if end_str else total_size - 1
                if start >= total_size or start > end:
                    grid_out.close()
                    response = HttpResponse(status=416)
                    response['Content-Range'] = f'bytes */{total_size}'
                    return response
                end = min(end, total_size - 1)
                slice_length = end - start + 1
                response = StreamingHttpResponse(
                    _iter_gridout_slice(grid_out, start, slice_length),
                    status=206,
                    content_type=content_type,
                )
                response['Content-Range'] = f'bytes {start}-{end}/{total_size}'
                response['Content-Length'] = str(slice_length)
                response['Accept-Ranges'] = 'bytes'
                response['Cache-Control'] = 'public, max-age=86400'
                return response

            response = FileResponse(grid_out, content_type=content_type)
            response['Content-Length'] = str(total_size)
            response['Accept-Ranges'] = 'bytes'
            response['Cache-Control'] = 'public, max-age=86400'
            return response

    return django_static_serve(request, clean_path, document_root=settings.MEDIA_ROOT)
