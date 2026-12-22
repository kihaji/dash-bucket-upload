import os

import boto3
import pytest

from dash_bucket_upload.manager import BucketUploadManager

# Point BUCKET_UPLOAD_S3_ENDPOINT at a real S3-compatible service (e.g. the
# MinIO compose file in examples/) to run this whole suite against it instead
# of moto. Defaults are airgap-friendly: moto runs in-process, no network.
ACCESS_KEY = os.environ.get('BUCKET_UPLOAD_S3_ACCESS_KEY', 'testing')
SECRET_KEY = os.environ.get('BUCKET_UPLOAD_S3_SECRET_KEY', 'testing')
REGION = os.environ.get('BUCKET_UPLOAD_S3_REGION', 'us-east-1')
BUCKET = os.environ.get('BUCKET_UPLOAD_S3_BUCKET', 'dash-bucket-upload-tests')


@pytest.fixture(scope = 'session')
def moto_endpoint():
    """A real HTTP S3 endpoint: an external one when configured, otherwise a
    moto server thread (real HTTP so presigned URLs can actually be PUT to)."""
    external = os.environ.get('BUCKET_UPLOAD_S3_ENDPOINT')
    if external:
        yield external
        return
    from moto.server import ThreadedMotoServer
    server = ThreadedMotoServer(port = 0)
    server.start()
    host, port = server.get_host_and_port()
    yield f'http://{host}:{port}'
    server.stop()


@pytest.fixture
def s3(moto_endpoint):
    client = boto3.client(
        's3',
        endpoint_url = moto_endpoint,
        region_name = REGION,
        aws_access_key_id = ACCESS_KEY,
        aws_secret_access_key = SECRET_KEY,
    )
    client.create_bucket(Bucket = BUCKET)
    yield client
    # Full cleanup so tests stay independent.
    for page in client.get_paginator('list_objects_v2').paginate(Bucket = BUCKET):
        for obj in page.get('Contents', []):
            client.delete_object(Bucket = BUCKET, Key = obj['Key'])
    uploads = client.list_multipart_uploads(Bucket = BUCKET).get('Uploads', [])
    for up in uploads:
        client.abort_multipart_upload(Bucket = BUCKET, Key = up['Key'], UploadId = up['UploadId'])
    client.delete_bucket(Bucket = BUCKET)


def make_manager(app, moto_endpoint, **kwargs):
    defaults = dict(
        endpoint_url = moto_endpoint,
        region = REGION,
        access_key = ACCESS_KEY,
        secret_key = SECRET_KEY,
        bucket = BUCKET,
        prefix = 'incoming',
    )
    defaults.update(kwargs)
    return BucketUploadManager(app, **defaults)


def dash_has_fastapi():
    """Whether the installed Dash has a FastAPI backend we support (4.3+)."""
    import dash
    return tuple(int(n) for n in dash.__version__.split('.')[:2]) >= (4, 3)


class FastAPIClient:
    """Starlette's TestClient behind the subset of Flask's test-client API the
    tests use, so every route test runs unchanged against both backends."""

    def __init__(self, app):
        from fastapi.testclient import TestClient
        self._client = TestClient(app)

    def _request(self, method, path, *, json = None, data = None, headers = None, content_type = None):
        headers = dict(headers or {})
        if content_type:
            headers['Content-Type'] = content_type
        resp = self._client.request(method, path, json = json, content = data, headers = headers)
        resp.get_json = resp.json
        return resp

    def post(self, path, **kwargs):
        return self._request('POST', path, **kwargs)

    def put(self, path, **kwargs):
        return self._request('PUT', path, **kwargs)


def make_client(app):
    import flask
    return app.test_client() if isinstance(app, flask.Flask) else FastAPIClient(app)


@pytest.fixture(params = ['flask', 'fastapi'])
def app(request):
    """The server of a real Dash app on each backend, so Dash's own hooks and
    middleware sit in front of the upload routes as they do in production."""
    from dash import Dash, html
    if request.param == 'fastapi':
        if not dash_has_fastapi():
            pytest.skip('this Dash version has no usable FastAPI backend')
        dash_app = Dash(__name__, backend = 'fastapi')
    else:
        dash_app = Dash(__name__)
        dash_app.server.config['TESTING'] = True
    dash_app.layout = html.Div()
    return dash_app.server


@pytest.fixture
def direct_manager(app, s3, moto_endpoint):
    return make_manager(app, moto_endpoint, mode = 'direct')


@pytest.fixture
def relay_manager(app, s3, moto_endpoint):
    return make_manager(app, moto_endpoint, mode = 'relay')


@pytest.fixture
def client(app):
    return make_client(app)
