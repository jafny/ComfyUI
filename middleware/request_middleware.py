"""Request tracking and error handling middleware for ComfyUI 2.0"""

import time
import uuid
import json
import logging
import traceback

from aiohttp import web


@web.middleware
async def request_id_middleware(request: web.Request, handler):
    """Attach a unique request ID to every request for tracing."""
    request_id = request.headers.get("X-Request-ID", uuid.uuid4().hex[:16])
    request["request_id"] = request_id
    request["request_start_time"] = time.monotonic()

    try:
        response = await handler(request)
    except web.HTTPException:
        raise
    except Exception:
        logging.error(
            "Unhandled exception in request %s %s [req_id=%s]: %s",
            request.method,
            request.path,
            request_id,
            traceback.format_exc(),
        )
        error_body = json.dumps({
            "error": {
                "type": "internal_error",
                "message": "An internal server error occurred",
                "request_id": request_id,
            }
        })
        response = web.Response(
            status=500,
            body=error_body,
            content_type="application/json",
        )

    response.headers["X-Request-ID"] = request_id

    elapsed = time.monotonic() - request["request_start_time"]
    response.headers["X-Response-Time"] = f"{elapsed:.4f}s"

    # Log slow requests (> 5 seconds, excluding websocket and streaming)
    if elapsed > 5.0 and not request.path.startswith("/ws"):
        logging.warning(
            "Slow request: %s %s took %.2fs [req_id=%s]",
            request.method,
            request.path,
            elapsed,
            request_id,
        )

    return response
