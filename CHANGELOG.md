# Changelog

## 0.3.0 (2026-12-22)

- FastAPI support: `BucketUploadManager` now works with Dash's FastAPI backend
  (`Dash(__name__, backend = 'fastapi')`) as well as Flask, in both direct and
  relay mode. The backend is detected from the app; nothing changes for Flask
  apps. Needs Dash 4.3 or newer: `pip install "dash-bucket-upload[fastapi]"`.
  See [Flask or FastAPI](https://kihaji.github.io/dash-bucket-upload/guide/backends/).
- On FastAPI, `auth_check` and `prefix_resolver` receive a `fastapi.Request`
  and may be `async`. On Flask, an `async` hook now raises an error; previously
  an `async` `auth_check` allowed every request.
- Development dependencies updated to clear all known advisories (Dash 4.5,
  selenium 4.52, urllib3 2, jsdom 29).

## 0.2.0 (2026-11-05)

- `prefix_resolver` on `BucketUploadManager` and `register()`: a
  `(request, config) -> prefix | None` hook that resolves the key prefix per
  request. New keys go under the caller's prefix, and sign-parts, part,
  complete and abort reject keys outside it (HTTP 403), so one user cannot
  complete or abort another's upload. Returning `None` or a blank prefix
  refuses the request.
  See [Per-user prefixes](https://kihaji.github.io/dash-bucket-upload/guide/production/#per-user-prefixes).
  Backward compatible: without a resolver, keys and routes behave as in 0.1.x.

## 0.1.2 (2026-10-20)

- `BucketUpload.reset()` and the `resetKey` prop: return `BucketUpload.reset()`
  to `Output(<id>, 'resetKey')` to clear the file list and outputs back to the
  initial state, e.g. as part of an app-wide reset. In-flight uploads are
  cancelled; objects already in the bucket are not touched.
- Changing `uploadId`, `apiPath`, `maxConcurrency` or `maxFileSize` while files
  are uploading now cancels those uploads. Previously they kept running and
  their late progress events could overwrite the component's state.

## 0.1.1 (2026-10-05)

- Bucket errors are now logged on the `dash_bucket_upload.manager` logger with
  the store's full message (the browser still receives only the error code).
- Connection, TLS, timeout and credential failures now return a JSON error
  (`bucket request failed: <name>`, HTTP 502, or 504 for timeouts) instead of a
  bare 500 or a hung request that surfaced as a reverse-proxy 502.
- The bucket client now fails fast: 5 s connect timeout and at most 3 attempts.
  Override with `botocore_config`.
- Documentation site: https://kihaji.github.io/dash-bucket-upload/

## 0.1.0 (unreleased)

Initial release.

- `BucketUpload` component: dcc.Upload-style drop zone with per-file progress,
  speed, and cancel; multiple files; several-GB file support via S3 multipart
  uploads with parallel parts, retry/backoff, and abort-on-cancel.
- `BucketUploadManager`: registers the server routes, holds per-widget configs
  (bucket/prefix/mode/limits), works with any S3-compatible endpoint via boto3.
- Direct mode (browser → bucket via presigned URLs) and relay mode
  (browser → Dash server → bucket, streaming, bounded memory).
- Collision-free object keys: `<prefix>/<uuid4>/<original-filename>`.
- Server-side validation (size, extension, MIME), optional `auth_check` hook.
- Airgapped-friendly: all JS bundled in the wheel and served locally.
