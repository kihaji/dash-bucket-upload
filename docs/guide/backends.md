# Flask or FastAPI

Dash runs on Flask by default. Since Dash 4.2 it can also run on FastAPI.
`BucketUploadManager` supports both and detects which one the app uses, so the
upload code is the same either way.

| | Flask | FastAPI |
|---|---|---|
| Dash version | 3.0 or newer | 4.3 or newer |
| Install | `dash-bucket-upload` | `dash-bucket-upload[fastapi]` |
| Production server | gunicorn or another WSGI server | uvicorn or another ASGI server |
| Hooks receive | `flask.Request` | `fastapi.Request` |
| `async` hooks | no | yes |

Dash 4.2's FastAPI backend consumes the request body of custom routes, which
would make uploads hang. The manager refuses to start on it. Dash's Quart
backend is not supported.

## Use FastAPI

```python
from dash import Dash
from dash_bucket_upload import BucketUpload, BucketUploadManager

app = Dash(__name__, backend = 'fastapi')
server = app.server

mgr = BucketUploadManager(app, bucket = 'uploads', mode = 'relay')
app.layout = BucketUpload(id = 'up', manager = mgr)
```

```bash
uvicorn app:server --workers 4
```

An existing FastAPI app works too: pass it as `Dash(server = fastapi_app)`.
Dependencies set on the whole app, such as
`FastAPI(dependencies = [Depends(require_user)])`, also guard the upload routes.
The routes are left out of the OpenAPI schema.

## Hooks

`auth_check` and `prefix_resolver` receive the framework's own request object.
`request.headers` and `request.cookies` work on both. Hooks that use anything
else need changing when you switch backends:

| Flask | FastAPI |
|---|---|
| `request.path` | `request.url.path` |
| `request.args` | `request.query_params` |
| `request.remote_addr` | `request.client.host` |
| `flask.session`, `flask_login.current_user` | not available; use `request.session` with Starlette's `SessionMiddleware`, or your own lookup |

On FastAPI a hook can be a plain function, which runs in a thread and may block,
or an `async` function, which runs on the event loop and must not.

On Flask, hooks must be plain functions; an `async` one makes every request it
guards fail with HTTP 500.

## Relay mode

Both backends stream each part through a bounded buffer, so memory use is the
same. The difference is what a slow client costs: on Flask, each part holds a
worker thread until it has fully arrived. On FastAPI, receiving happens on the
event loop, and a thread is needed only to write and forward the data.
