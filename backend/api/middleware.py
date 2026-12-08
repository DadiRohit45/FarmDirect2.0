from django.conf import settings
from django.http import HttpResponse


class CORSMiddleware:
    """
    Production-ready CORS middleware for Django.
    Validates origins strictly against settings.CORS_ALLOWED_ORIGINS in production,
    while supporting localhost origins during local development (DEBUG=True).
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == 'OPTIONS':
            response = HttpResponse()
            self._add_cors_headers(response, request)
            return response

        response = self.get_response(request)
        self._add_cors_headers(response, request)
        return response

    def _add_cors_headers(self, response, request):
        origin = (request.headers.get('Origin') or '').strip().rstrip('/')
        allowed_origins = {o.rstrip('/') for o in getattr(settings, 'CORS_ALLOWED_ORIGINS', [])}
        is_debug = getattr(settings, 'DEBUG', False)

        if origin:
            if origin in allowed_origins or (is_debug and (origin.startswith('http://localhost:') or origin.startswith('http://127.0.0.1:'))):
                response['Access-Control-Allow-Origin'] = origin
                response['Access-Control-Allow-Credentials'] = 'true'
                response['Vary'] = 'Origin'
            else:
                return

        response['Access-Control-Allow-Methods'] = 'GET, POST, PUT, PATCH, DELETE, OPTIONS'
        response['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, X-Requested-With, Idempotency-Key, apikey'
        response['Access-Control-Max-Age'] = '86400'
