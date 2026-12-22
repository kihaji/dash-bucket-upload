"""Flask adapter: mounts a BucketUploadManager's operations as a blueprint."""
from __future__ import annotations

import inspect
import tempfile
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import flask

from ._validation import UploadValidationError

if TYPE_CHECKING:
    from .manager import BucketUploadManager, UploadConfig


def _call_hook(hook: Callable[..., Any], *args: Any) -> Any:
    result = hook(*args)
    # A coroutine is truthy: an async auth_check would silently allow everyone.
    if inspect.isawaitable(result):
        if inspect.iscoroutine(result):
            result.close()
        raise TypeError('async auth_check/prefix_resolver hooks need the FastAPI backend; use a plain function on Flask')
    return result


def register_routes(manager: BucketUploadManager, server: flask.Flask) -> None:
    # Blueprint name must be unique per manager so one app can mount
    # several managers under different url prefixes.
    name = 'dash_bucket_upload_' + manager.url_prefix.strip('/').replace('/', '_')
    bp = flask.Blueprint(name, __name__, url_prefix = manager.url_prefix)

    def guard():
        if manager._auth_check is not None and not _call_hook(manager._auth_check, flask.request):
            return flask.jsonify({'error': 'not authorized'}), 403
        return None

    def config_for_caller(upload_id: object) -> UploadConfig:
        cfg = manager._lookup_config(upload_id)
        if cfg.prefix_resolver is None:
            return cfg
        return manager._with_prefix(cfg, _call_hook(cfg.prefix_resolver, flask.request, cfg))

    def json_view(operation: Callable[[UploadConfig, dict], dict]):
        def view():
            body = flask.request.get_json(silent = True)
            if not isinstance(body, dict):
                raise UploadValidationError('request body must be a JSON object')
            return flask.jsonify(operation(config_for_caller(body.get('uploadId')), body))
        return view

    def part_view():
        args = flask.request.args
        target = manager._part_target(config_for_caller(args.get('uploadId')), args)
        # Stream the request body into a bounded spool — never request.data,
        # which would buffer the body in memory.
        with tempfile.SpooledTemporaryFile(max_size = manager._RELAY_SPOOL_MAX) as spool:
            received = 0
            while chunk := flask.request.stream.read(manager._RELAY_CHUNK):
                received += len(chunk)
                target.check_size(received)
                spool.write(chunk)
            return flask.jsonify(manager._upload_part(target, spool, received))

    def handle_error(err: Exception):
        payload, status = manager._error_response(err, flask.request.path)
        return flask.jsonify(payload), status

    bp.before_request(guard)
    for path, operation in manager._json_operations().items():
        bp.add_url_rule(path, endpoint = path.strip('/'), view_func = json_view(operation), methods = ['POST'])
    bp.add_url_rule('/part', endpoint = 'part', view_func = part_view, methods = ['PUT'])
    for exc_type in manager._HANDLED_ERRORS:
        bp.register_error_handler(exc_type, handle_error)

    server.register_blueprint(bp)
