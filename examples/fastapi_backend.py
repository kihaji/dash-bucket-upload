"""FastAPI-backend demo: the same app as relay_mode.py on Dash's FastAPI backend
(Dash 4.3+), with an async auth_check.

Start MinIO first:
    docker compose -f examples/docker-compose.minio.yml up -d
Then:
    uv run python examples/fastapi_backend.py
or, as in production:
    uv run uvicorn --app-dir examples fastapi_backend:server --workers 2
"""
import json

from dash import Dash, Input, Output, html

from dash_bucket_upload import BucketUpload, BucketUploadManager

app = Dash(__name__, backend = 'fastapi')
server = app.server


async def auth_check(request):   # fastapi.Request
    # Replace with a real check, e.g. an async session lookup.
    return request.headers.get('sec-fetch-site', 'same-origin') == 'same-origin'


mgr = BucketUploadManager(
    app,
    endpoint_url = 'http://localhost:9000',
    region = 'us-east-1',
    access_key = 'minioadmin',
    secret_key = 'minioadmin',
    bucket = 'uploads',
    prefix = 'fastapi',
    mode = 'relay',
    auth_check = auth_check,
)

app.layout = html.Div(
    [
        html.H3('dash-bucket-upload: FastAPI backend'),
        BucketUpload(id = 'uploader', manager = mgr),
        html.H4('Last completed batch'),
        html.Pre(id = 'output'),
    ],
    style = {'maxWidth': '700px', 'margin': '40px auto', 'fontFamily': 'sans-serif'},
)


@app.callback(Output('output', 'children'), Input('uploader', 'lastUploadedBatch'))
def show_batch(batch):
    if not batch:
        return 'Nothing uploaded yet.'
    return json.dumps(batch, indent = 2)


if __name__ == '__main__':
    app.run(debug = True)
