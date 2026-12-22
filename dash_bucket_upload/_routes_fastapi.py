"""FastAPI adapter: mounts a BucketUploadManager's operations as path operations.

Imported only when the app is a FastAPI one, so FastAPI stays optional.

boto3 is synchronous, so every bucket call (and every plain-function hook) runs
in Starlette's threadpool; only body streaming happens on the event loop.
"""
from __future__ import annotations

import inspect
import json
import tempfile
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import dash
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from ._validation import UploadValidationError

if TYPE_CHECKING:
    from .manager import BucketUploadManager, UploadConfig


async def _call_hook(hook: Callable[..., Any], *args: Any) -> Any:
    """Call a plain or async hook. Plain ones may block (database lookups), so
    they run in the threadpool; context variables are carried over."""
    result = await run_in_threadpool(hook, *args)
    return await result if inspect.isawaitable(result) else result


async def _json_body(request: Request) -> dict:
    # Insist on a JSON content type, as Flask's get_json does: browsers can send
    # other types cross-origin without a CORS preflight, which would open the
    # cookie-authenticated routes to CSRF.
    mimetype = request.headers.get('content-type', '').split(';')[0].strip().lower()
    body = None
    if mimetype == 'application/json' or (mimetype.startswith('application/') and mimetype.endswith('+json')):
        try:
            body = json.loads(await request.body())
        except (ValueError, RecursionError):
            body = None
    if not isinstance(body, dict):
        raise UploadValidationError('request body must be a JSON object')
    return body


def register_routes(manager: BucketUploadManager, server: FastAPI) -> None:
    if dash.__version__.startswith('4.2.'):
        raise RuntimeError(
            "Dash 4.2's FastAPI backend consumes the JSON body of custom routes, so uploads would hang; "
            'upgrade to dash>=4.3'
        )
    # FastAPI accepts duplicate paths and silently serves only the first.
    mounted = getattr(server.state, 'dash_bucket_upload_prefixes', frozenset())
    if manager.url_prefix in mounted:
        raise ValueError(f'a BucketUploadManager is already mounted at {manager.url_prefix!r}; give each its own url_prefix')
    server.state.dash_bucket_upload_prefixes = mounted | {manager.url_prefix}

    async def config_for_caller(request: Request, upload_id: object) -> UploadConfig:
        cfg = manager._lookup_config(upload_id)
        if cfg.prefix_resolver is None:
            return cfg
        return manager._with_prefix(cfg, await _call_hook(cfg.prefix_resolver, request, cfg))

    def guarded(handler: Callable[[Request], Awaitable[dict]]):
        """Run `auth_check` first and turn known errors into JSON responses.
        Done here rather than with app-wide exception handlers, which would
        also catch the host app's own boto3 errors."""
        async def endpoint(request: Request):
            try:
                if manager._auth_check is not None and not await _call_hook(manager._auth_check, request):
                    return JSONResponse({'error': 'not authorized'}, status_code = 403)
                return JSONResponse(await handler(request))
            except ClientDisconnect:
                # Routine in relay mode (the user cancelled); nobody reads this.
                return JSONResponse({'error': 'client disconnected'}, status_code = 400)
            except manager._HANDLED_ERRORS as err:
                payload, status = manager._error_response(err, request.url.path)
                return JSONResponse(payload, status_code = status)
        return endpoint

    def json_handler(operation: Callable[[UploadConfig, dict], dict]):
        async def handler(request: Request) -> dict:
            body = await _json_body(request)
            cfg = await config_for_caller(request, body.get('uploadId'))
            return await run_in_threadpool(operation, cfg, body)
        return handler

    async def part_handler(request: Request) -> dict:
        args = request.query_params
        target = manager._part_target(await config_for_caller(request, args.get('uploadId')), args)
        # Stream the request body into a bounded spool — never request.body(),
        # which would buffer it in memory. Servers deliver small chunks, so
        # collect them and hop to the threadpool once per _RELAY_CHUNK: past the
        # spool's memory limit, a write is blocking disk I/O.
        with tempfile.SpooledTemporaryFile(max_size = manager._RELAY_SPOOL_MAX) as spool:
            received = 0
            pending = bytearray()
            async for chunk in request.stream():
                received += len(chunk)
                target.check_size(received)
                pending += chunk
                if len(pending) >= manager._RELAY_CHUNK:
                    await run_in_threadpool(spool.write, pending)
                    pending = bytearray()
            await run_in_threadpool(spool.write, pending)
            return await run_in_threadpool(manager._upload_part, target, spool, received)

    # add_api_route (not a plain Starlette route) so app-wide FastAPI
    # dependencies, e.g. FastAPI(dependencies=[Depends(auth)]), apply here too.
    def add(path: str, handler: Callable[[Request], Awaitable[dict]], method: str) -> None:
        server.add_api_route(
            manager.url_prefix + path,
            guarded(handler),
            methods = [method],
            response_model = None,
            include_in_schema = False,
        )

    for path, operation in manager._json_operations().items():
        add(path, json_handler(operation), 'POST')
    add('/part', part_handler, 'PUT')
