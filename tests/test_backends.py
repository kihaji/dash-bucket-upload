"""Behaviour specific to one web framework; everything both share is covered by
the other test modules, which run against each backend."""
import asyncio
import threading

import flask
import pytest

from dash_bucket_upload._keys import MiB

from .conftest import BUCKET, dash_has_fastapi, make_client, make_manager

API = '/dash-bucket-upload'
CREATE = {'uploadId': 'default', 'filename': 'a.txt', 'size': 10}


@pytest.fixture
def fastapi_app():
    if not dash_has_fastapi():
        pytest.skip('this Dash version has no usable FastAPI backend')
    from fastapi import FastAPI
    return FastAPI()


def start_relay(app, upload_id = 'default'):
    body = make_client(app).post(f'{API}/create', json = {**CREATE, 'uploadId': upload_id}).get_json()
    return {'uploadId': upload_id, 'key': body['key'], 's3UploadId': body['s3UploadId'], 'partNumber': '1'}


def call_part_route(app, query, receive):
    """Drive PUT /part at the ASGI level, to control how the body arrives."""
    from urllib.parse import urlencode
    sent = []

    async def send(message):
        sent.append(message)

    scope = {
        'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'PUT', 'scheme': 'http',
        'path': f'{API}/part', 'raw_path': f'{API}/part'.encode(), 'root_path': '', 'query_string': urlencode(query).encode(),
        'headers': [(b'content-type', b'application/octet-stream')], 'client': ('test', 1), 'server': ('test', 80),
    }
    asyncio.run(app(scope, receive, send))
    return sent


@pytest.mark.parametrize('hook', ['auth_check', 'prefix_resolver'])
def test_flask_refuses_async_hooks(s3, moto_endpoint, hook):
    # An un-awaited coroutine is truthy: it must never count as "authorized".
    async def async_hook(*args):
        return False

    app = flask.Flask(__name__)
    make_manager(app, moto_endpoint, **{hook: async_hook})
    assert app.test_client().post(f'{API}/create', json = CREATE).status_code == 500
    assert s3.list_multipart_uploads(Bucket = BUCKET).get('Uploads', []) == []


def test_fastapi_awaits_async_hooks(fastapi_app, s3, moto_endpoint):
    async def auth_check(request):
        await asyncio.sleep(0)
        return request.headers.get('X-User') != 'mallory'

    async def prefix_resolver(request, config):
        await asyncio.sleep(0)
        return f"users/{request.headers['X-User']}"

    make_manager(fastapi_app, moto_endpoint, auth_check = auth_check, prefix_resolver = prefix_resolver)
    client = make_client(fastapi_app)
    assert client.post(f'{API}/create', headers = {'X-User': 'mallory'}, json = CREATE).status_code == 403
    ok = client.post(f'{API}/create', headers = {'X-User': 'alice'}, json = CREATE)
    assert ok.get_json()['key'].startswith('users/alice/')


def test_fastapi_keeps_blocking_work_off_the_event_loop(fastapi_app):
    threads = {}

    @fastapi_app.middleware('http')
    async def record_loop_thread(request, call_next):
        threads['loop'] = threading.get_ident()
        return await call_next(request)

    def auth_check(request):
        threads['auth_check'] = threading.get_ident()
        return True

    class Client:
        def create_multipart_upload(self, **_):
            threads['s3'] = threading.get_ident()
            return {'UploadId': 'u'}

    from dash_bucket_upload import BucketUploadManager
    BucketUploadManager(fastapi_app, s3_client = Client(), bucket = 'b', auth_check = auth_check)
    assert make_client(fastapi_app).post(f'{API}/create', json = CREATE).status_code == 200
    assert threads['auth_check'] != threads['loop']
    assert threads['s3'] != threads['loop']


def test_fastapi_app_wide_dependencies_guard_the_routes(moto_endpoint, fastapi_app):
    from fastapi import Depends, FastAPI, HTTPException

    def deny():
        raise HTTPException(status_code = 401)

    app = FastAPI(dependencies = [Depends(deny)])
    make_manager(app, moto_endpoint)
    assert make_client(app).post(f'{API}/create', json = CREATE).status_code == 401


def test_fastapi_relay_stops_reading_an_oversized_body(fastapi_app, s3, moto_endpoint):
    make_manager(fastapi_app, moto_endpoint, mode = 'relay').register('tiny', part_size = 1024)
    query = start_relay(fastapi_app, 'tiny')
    served = 0

    async def endless_body():
        nonlocal served
        served += 1
        assert served < 100, 'kept reading past the size cap'
        return {'type': 'http.request', 'body': b'z' * 65536, 'more_body': True}

    sent = call_part_route(fastapi_app, query, endless_body)
    assert sent[0]['status'] == 413
    assert served * 65536 < 2 * MiB


def test_fastapi_cancelled_relay_part_uploads_nothing(fastapi_app, s3, moto_endpoint):
    make_manager(fastapi_app, moto_endpoint, mode = 'relay')
    query = start_relay(fastapi_app)
    messages = [
        {'type': 'http.request', 'body': b'partial', 'more_body': True},
        {'type': 'http.disconnect'},
    ]

    async def disconnecting():
        return messages.pop(0)

    call_part_route(fastapi_app, query, disconnecting)   # must not raise either
    parts = s3.list_parts(Bucket = BUCKET, Key = query['key'], UploadId = query['s3UploadId'])
    assert parts.get('Parts', []) == []


def test_dash_4_2_fastapi_is_refused(fastapi_app, moto_endpoint, monkeypatch):
    import dash
    monkeypatch.setattr(dash, '__version__', '4.2.0')
    with pytest.raises(RuntimeError, match = 'dash>=4.3'):
        make_manager(fastapi_app, moto_endpoint)
