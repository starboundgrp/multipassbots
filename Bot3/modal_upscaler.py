import json
import math
import os
import re
import subprocess
import tempfile

import modal


APP_NAME = "starbound-video-upscaler"
MAX_INPUT_BYTES = 100 * 1024 * 1024
MAX_OUTPUT_BYTES = 500 * 1024 * 1024
MAX_DURATION_SECONDS = 180
MAX_OUTPUT_PIXELS = 20_000_000

SCALE_FACTORS = {
    "1.5x": 1.5,
    "2x": 2.0,
    "3x": 3.0,
}

SHARPENING_FILTERS = {
    "none": None,
    "soft": "unsharp=5:5:0.35:5:5:0",
    "balanced": "unsharp=5:5:0.65:5:5:0",
    "strong": "unsharp=7:7:1.0:7:7:0",
}

# Denoising is deliberately opt-in. Removing it from the default pipeline
# preserves fine texture in already-clean clips.
DENOISE_FILTERS = {
    "none": None,
    "light": "hqdn3d=0.8:0.8:1.5:1.5",
    "balanced": "hqdn3d=1.2:1.2:2:2",
    "strong": "hqdn3d=1.8:1.8:3:3",
}

QUALITY_SETTINGS = {
    "smaller file": ("fast", "23"),
    "balanced": ("slow", "19"),
    "best quality": ("veryslow", "16"),
}

FRAME_RATES = {"original", "30", "60"}
ALLOWED_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg")
    .uv_pip_install("fastapi[standard]", "boto3")
)

app = modal.App(APP_NAME)


def _probe_video(path: str) -> tuple[float, int, int]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v", "error",
            "-protocol_whitelist", "file,pipe",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height:format=duration",
            "-of", "json",
            path,
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    metadata = json.loads(result.stdout)
    streams = metadata.get("streams") or []
    if not streams:
        raise ValueError("the attachment does not contain a video stream")

    duration = float((metadata.get("format") or {}).get("duration") or 0)
    width = int(streams[0].get("width") or 0)
    height = int(streams[0].get("height") or 0)
    if not math.isfinite(duration) or duration <= 0 or width <= 0 or height <= 0:
        raise ValueError("the video's duration or dimensions could not be read")
    return duration, width, height


def _upscale_video(
    input_path: str,
    output_path: str,
    scale: str,
    sharpening: str,
    denoise: str,
    frame_rate: str,
    quality: str,
) -> None:
    factor = SCALE_FACTORS[scale]
    filters = []
    if DENOISE_FILTERS[denoise]:
        filters.append(DENOISE_FILTERS[denoise])
    filters.append(
        f"scale=trunc(iw*{factor}/2)*2:trunc(ih*{factor}/2)*2:flags=lanczos"
    )
    if SHARPENING_FILTERS[sharpening]:
        filters.append(SHARPENING_FILTERS[sharpening])
    if frame_rate != "original":
        filters.append(f"fps={int(frame_rate)}")

    preset, crf = QUALITY_SETTINGS[quality]
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-protocol_whitelist", "file,pipe",
            "-i", input_path,
            "-map", "0:v:0",
            "-map", "0:a?",
            "-vf", ",".join(filters),
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", crf,
            "-profile:v", "high",
            "-level:v", "5.1",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            "-fs", str(MAX_OUTPUT_BYTES),
            output_path,
        ],
        capture_output=True,
        check=True,
        timeout=10 * 60,
    )


# Upload capabilities are separate from the proxy-authenticated bot API.
import hashlib
import base64
import secrets
import time
from contextlib import contextmanager, asynccontextmanager
from urllib.parse import urlparse

jobs = modal.Dict.from_name(f"{APP_NAME}-jobs", create_if_missing=True)
claims = modal.Dict.from_name(f"{APP_NAME}-claims", create_if_missing=True)
b2_secret = modal.Secret.from_name("b2-upscaler")


def normalize_b2_endpoint(value):
    from fastapi import HTTPException
    endpoint = value.strip().rstrip("/")
    if "://" not in endpoint:
        endpoint = "https://" + endpoint
    parsed = urlparse(endpoint)
    if (parsed.scheme != "https" or not parsed.hostname
            or not re.fullmatch(r"s3\.[a-z0-9-]+\.backblazeb2\.com", parsed.netloc)
            or parsed.path or parsed.query or parsed.fragment):
        raise HTTPException(503, "B2_ENDPOINT_URL must be an HTTPS Backblaze S3 endpoint")
    return endpoint


def storage():
    from fastapi import HTTPException
    required = ("B2_ENDPOINT_URL", "B2_KEY_ID", "B2_APPLICATION_KEY", "B2_REGION", "B2_BUCKET")
    missing = [name for name in required if not os.environ.get(name, "").strip()]
    if missing:
        raise HTTPException(503, "Modal secret b2-upscaler is missing: " + ", ".join(missing))
    import boto3
    from botocore.config import Config
    client = boto3.client(
        "s3", endpoint_url=normalize_b2_endpoint(os.environ["B2_ENDPOINT_URL"]),
        aws_access_key_id=os.environ["B2_KEY_ID"],
        aws_secret_access_key=os.environ["B2_APPLICATION_KEY"],
        region_name=os.environ["B2_REGION"],
        config=Config(signature_version="s3v4", retries={"max_attempts": 3},
                      s3={"payload_signing_enabled": True},
                      request_checksum_calculation="when_required",
                      response_checksum_validation="when_required"),
    )
    # Boto converts bytes to a stream and adds an Expect handshake. Send the
    # body immediately for B2, including multipart output uploads.
    from botocore.handlers import add_expect_header
    client.meta.events.unregister("before-call.s3", add_expect_header)
    return client


def upload_input(target, expected_size, key):
    """Send a replayable, fixed-length body; never exceed the input memory limit."""
    target.seek(0)
    payload = target.read(MAX_INPUT_BYTES + 1)
    if not payload or len(payload) > MAX_INPUT_BYTES or len(payload) != expected_size:
        raise ValueError("upload size did not match the received video")
    checksum = base64.b64encode(hashlib.md5(payload, usedforsecurity=False).digest()).decode("ascii")
    storage().put_object(Bucket=os.environ["B2_BUCKET"], Key=key,
                         Body=payload, ContentLength=len(payload), ContentMD5=checksum)


def install_error_handler(api):
    from fastapi.responses import JSONResponse
    import logging

    @api.exception_handler(Exception)
    async def unexpected_error(request, error):
        # Do not return SDK errors or request URLs containing upload tokens.
        logging.error("B2 service request failed", exc_info=(type(error), error, error.__traceback__))
        return JSONResponse(status_code=500, content={
            "detail": "The upload service failed. Check the Modal function logs for the cause, "
                      "including the b2-upscaler secret and B2 bucket permissions."
        })


def get_job(job_id):
    from fastapi import HTTPException
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "upload job not found")
    return job


@contextmanager
def claim(job_id):
    from fastapi import HTTPException
    if not claims.put(job_id, True, skip_if_exists=True):
        raise HTTPException(409, "job is busy; try again shortly")
    try:
        yield
    finally:
        claims.pop(job_id, None)


@asynccontextmanager
async def upload_claim(job_id):
    import asyncio
    from fastapi import HTTPException
    if not await asyncio.to_thread(claims.put, job_id, True, skip_if_exists=True):
        raise HTTPException(409, "job is busy; try again shortly")
    try:
        yield
    finally:
        await asyncio.to_thread(claims.pop, job_id, None)


def public_job(job):
    result = {key: job[key] for key in ("status", "error", "output_size") if key in job}
    if job["status"] == "complete":
        remaining = int(job["download_expires"] - time.time())
        if remaining <= 0:
            return {"status": "expired"}
        result["download_url"] = storage().generate_presigned_url(
            "get_object", Params={"Bucket": os.environ["B2_BUCKET"],
                                  "Key": job["output_key"],
                                  "ResponseContentDisposition": 'attachment; filename="upscaled.mp4"'},
            ExpiresIn=remaining,
        )
    elif job["status"] in {"pending", "uploaded"} and time.time() > job["expires"]:
        result["status"] = "expired"
    return result


@app.function(image=image, secrets=[b2_secret], cpu=2.0, memory=2048,
              timeout=12 * 60, max_containers=1, scaledown_window=30)
def process_video(job_id):
    job = get_job(job_id)
    if job["status"] != "processing":
        return
    client = storage()
    bucket = os.environ["B2_BUCKET"]
    try:
        with tempfile.TemporaryDirectory(prefix="starbound_upscale_") as directory:
            source = os.path.join(directory, "input" + job["extension"])
            output = os.path.join(directory, "upscaled.mp4")
            client.download_file(bucket, job["input_key"], source)
            if os.path.getsize(source) > MAX_INPUT_BYTES:
                raise ValueError("video exceeds the 100 MB limit")
            duration, width, height = _probe_video(source)
            if duration > MAX_DURATION_SECONDS:
                raise ValueError("video exceeds the 3-minute limit")
            if width * height * SCALE_FACTORS[job["scale"]] ** 2 > MAX_OUTPUT_PIXELS:
                raise ValueError("output dimensions are too large; choose a smaller scale")
            _upscale_video(source, output, job["scale"], job["sharpening"],
                           job["denoise"], job["frame_rate"], job["quality"])
            size = os.path.getsize(output)
            if size >= MAX_OUTPUT_BYTES:
                raise ValueError("output exceeds 500 MB; choose smaller file quality")
            client.upload_file(output, bucket, job["output_key"],
                               ExtraArgs={"ContentType": "video/mp4"})
            job.update(status="complete", output_size=size,
                       download_expires=time.time() + 86400)
    except Exception:
        import logging
        logging.exception("Upscale failed for job %s", job_id)
        job.update(status="failed", error="processing failed; try a shorter video or lower settings")
    finally:
        jobs[job_id] = job
        client.delete_object(Bucket=bucket, Key=job["input_key"])


@app.function(image=image, secrets=[b2_secret], timeout=120)
@modal.asgi_app(requires_proxy_auth=True)
def web_app():
    from fastapi import FastAPI, HTTPException
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    install_error_handler(api)

    @api.post("/jobs")
    def create_job(body: dict):
        # Older Bot3 clients did not send denoise; keep them working without
        # silently re-enabling the old always-denoise behavior.
        body = dict(body or {})
        body.setdefault("denoise", "none")
        for key, choices in (("scale", SCALE_FACTORS), ("sharpening", SHARPENING_FILTERS),
                             ("denoise", DENOISE_FILTERS),
                             ("quality", QUALITY_SETTINGS), ("frame_rate", FRAME_RATES)):
            if body.get(key) not in choices:
                raise HTTPException(400, f"invalid {key}")
        base = str(body.get("upload_base_url", "")).rstrip("/")
        parsed = urlparse(base)
        if parsed.scheme != "https" or not parsed.hostname or parsed.query or parsed.fragment:
            raise HTTPException(400, "invalid upload base URL")
        job_id, token = secrets.token_hex(16), secrets.token_urlsafe(32)
        job = {key: body[key] for key in ("scale", "sharpening", "denoise", "quality", "frame_rate")}
        job.update(status="pending", user_id=str(body.get("user_id", "")),
                   token_hash=hashlib.sha256(token.encode()).hexdigest(),
                   expires=time.time() + 600, input_key=f"upscale/inputs/{job_id}",
                   output_key=f"upscale/outputs/{job_id}.mp4")
        jobs[job_id] = job
        return {"job_id": job_id, "upload_url": f"{base}/upload/{job_id}?token={token}"}

    @api.get("/jobs/{job_id}")
    def status(job_id: str):
        return public_job(get_job(job_id))

    @api.post("/jobs/{job_id}/process")
    def process(job_id: str):
        with claim(job_id):
            job = get_job(job_id)
            if job["status"] in {"processing", "complete"}:
                return public_job(job)
            if job["status"] != "uploaded" or time.time() > job["expires"]:
                raise HTTPException(409, "upload is not ready or has expired")
            job["status"] = "processing"
            jobs[job_id] = job
            try:
                process_video.spawn(job_id)
            except Exception:
                job.update(status="failed", error="could not start processing")
                jobs[job_id] = job
                raise HTTPException(503, "could not start processing")
            return {"status": "processing"}

    @api.delete("/jobs/{job_id}")
    def cancel(job_id: str):
        with claim(job_id):
            job = get_job(job_id)
            if job["status"] == "processing":
                raise HTTPException(409, "processing already started")
            job["status"] = "expired"
            jobs[job_id] = job
            storage().delete_object(Bucket=os.environ["B2_BUCKET"], Key=job["input_key"])
            return {"status": "expired"}

    return api


@app.function(image=image, secrets=[b2_secret], timeout=150, memory=512)
@modal.asgi_app()
def upload_app():
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import HTMLResponse
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    install_error_handler(api)

    def authorize(job_id, token):
        job = get_job(job_id)
        if not secrets.compare_digest(job["token_hash"], hashlib.sha256(token.encode()).hexdigest()):
            raise HTTPException(403, "invalid upload link")
        if time.time() > job["expires"] or job["status"] != "pending":
            raise HTTPException(410, "upload link expired or already used")
        return job

    @api.get("/upload/{job_id}", response_class=HTMLResponse)
    def page(job_id: str, token: str):
        authorize(job_id, token)
        return HTMLResponse(UPLOAD_PAGE, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    @api.put("/upload/{job_id}")
    async def upload(job_id: str, token: str, request: Request, filename: str = "video.mp4"):
        # Raw streaming avoids buffering an unbounded multipart body before validation.
        import asyncio
        async with upload_claim(job_id):
            job = await asyncio.to_thread(authorize, job_id, token)
            extension = os.path.splitext(filename)[1].lower()
            if extension not in ALLOWED_EXTENSIONS:
                raise HTTPException(400, "unsupported video format")
            size = 0
            with tempfile.TemporaryFile() as target:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_INPUT_BYTES:
                        raise HTTPException(413, "video exceeds the 100 MB limit")
                    target.write(chunk)
                if not size:
                    raise HTTPException(400, "video is empty")
                if time.time() > job["expires"]:
                    raise HTTPException(410, "upload link expired")
                await asyncio.to_thread(upload_input, target, size, job["input_key"])
            job.update(status="uploaded", extension=extension)
            await asyncio.to_thread(jobs.put, job_id, job)
        return {"status": "uploaded"}

    return api


UPLOAD_PAGE = '''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Upload your video</title><style>
body{font:18px system-ui;max-width:560px;margin:12vh auto;padding:24px;background:#171526;color:#faf7ff}
button,input{font:inherit;margin:16px 0;max-width:100%}button{padding:12px 24px;cursor:pointer}
</style><h1>Upload your video</h1><p>MP4, MOV, M4V, WebM or MKV · up to 100 MB · 3 minutes.</p>
<p>Keep this page open until your upload finishes, then return to Discord.</p>
<form><input aria-label="Video" type="file" accept=".mp4,.mov,.m4v,.webm,.mkv" required><br>
<button>Upload video</button></form><p role="status" id="status"></p>
<script>
const form=document.querySelector('form'), status=document.querySelector('#status');
form.onsubmit=async event=>{event.preventDefault();const file=form.querySelector('input').files[0];
if(!file||file.size>104857600||file.size===0){status.textContent='Choose a nonempty video up to 100 MB.';return;}
const button=form.querySelector('button');button.disabled=true;status.textContent='Uploading…';
try{const url=new URL(location.href);url.searchParams.set('filename',file.name);
const response=await fetch(url,{method:'PUT',body:file});
const body=await response.text();let data;
try{data=JSON.parse(body);}catch{
throw Error(`Upload service returned HTTP ${response.status}. Please try again; if it persists, check the Modal upload_app logs.`);
}
if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:`Upload failed (HTTP ${response.status}).`);
if(data.status!=='uploaded')throw Error('The server did not confirm the upload. Please try again.');
status.textContent='Upload complete! Return to Discord to see your result.';
}catch(error){status.textContent=error.message;button.disabled=false;}};
</script></html>'''


def safe_diagnostic_message(value):
    message = str(value)
    for name in ("B2_KEY_ID", "B2_APPLICATION_KEY"):
        secret = os.environ.get(name)
        if secret:
            message = message.replace(secret, "[redacted]")
    return message[:500]


def check_key_access():
    """Inspect effective key restrictions, never print the authorization response."""
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    credentials = (os.environ["B2_KEY_ID"] + ":" + os.environ["B2_APPLICATION_KEY"]).encode()
    request = Request("https://api.backblazeb2.com/b2api/v4/b2_authorize_account",
                      headers={"Authorization": "Basic " + base64.b64encode(credentials).decode()})
    try:
        with urlopen(request, timeout=30) as response:
            data = json.load(response)
    except HTTPError as error:
        details = json.loads(error.read())
        print("Native authorization failed:", error.code, details.get("code"),
              safe_diagnostic_message(details.get("message", "")))
        return
    storage_api = data.get("apiInfo", {}).get("storageApi", {})
    allowed = storage_api.get("allowed", {})
    capabilities = allowed.get("capabilities", [])
    print("Native authorization: PASS")
    print("Required capabilities:", {name: name in capabilities for name in
                                      ("readFiles", "writeFiles", "deleteFiles")})
    buckets = allowed.get("buckets")
    print("Allowed bucket names:", "all" if buckets is None else [b.get("name") for b in buckets])
    print("Configured bucket:", os.environ["B2_BUCKET"])
    print("Allowed filename prefix:", allowed.get("namePrefix"))
    actual_endpoint = storage_api.get("s3ApiUrl")
    print("B2 account S3 endpoint:", actual_endpoint)
    print("Configured endpoint matches:", actual_endpoint == normalize_b2_endpoint(os.environ["B2_ENDPOINT_URL"]))
    print("Credential values contain surrounding whitespace:", any(
        os.environ[name] != os.environ[name].strip() for name in ("B2_KEY_ID", "B2_APPLICATION_KEY")))


@app.function(image=image, secrets=[b2_secret], timeout=300)
def check_storage():
    """Run a small B2 round trip in Modal without Discord or browser input."""
    import boto3
    import botocore
    import io
    from botocore.exceptions import ClientError

    client = storage()
    bucket = os.environ["B2_BUCKET"]
    print(f"B2 diagnostic v2: boto3={boto3.__version__} botocore={botocore.__version__}")

    try:
        check_key_access()
    except Exception as error:
        print("Key access check failed:", type(error).__name__)

    def describe_request(request, **kwargs):
        # Allowlist metadata only: never log URLs, authorization, or file data.
        headers = {key.lower(): value for key, value in request.headers.items()}
        print("request:", {key: str(headers.get(key, "absent")) for key in
                           ("content-length", "expect", "transfer-encoding", "content-encoding")})

    client.meta.events.register("before-send.s3.PutObject", describe_request)
    for size in (32, 1024 * 1024):
        key = f"upscale/inputs/diagnostic-{secrets.token_hex(16)}"
        payload = b"x" * size
        version = None
        stage = "upload"
        try:
            result = client.put_object(
                Bucket=bucket, Key=key, Body=io.BytesIO(payload), ContentLength=size,
                ContentMD5=base64.b64encode(hashlib.md5(payload, usedforsecurity=False).digest()).decode(),
            )
            version = result.get("VersionId")
            stage = "download"
            read_args = {"Bucket": bucket, "Key": key}
            if version:
                read_args["VersionId"] = version
            response = client.get_object(**read_args)
            try:
                received = response["Body"].read(size + 1)
            finally:
                response["Body"].close()
            print(f"{size} bytes: {'PASS' if received == payload else 'FAIL: downloaded data mismatch'}")
        except ClientError as error:
            metadata = error.response.get("ResponseMetadata", {})
            print(f"{size} bytes: FAIL at {stage}; code={error.response.get('Error', {}).get('Code')}; "
                  f"HTTP={metadata.get('HTTPStatusCode')}; request_id={metadata.get('RequestId')}; "
                  f"message={safe_diagnostic_message(error.response.get('Error', {}).get('Message', ''))}")
        except Exception as error:
            print(f"{size} bytes: FAIL at {stage}; exception={type(error).__name__}")
        finally:
            try:
                delete_args = {"Bucket": bucket, "Key": key}
                if version:
                    delete_args["VersionId"] = version
                client.delete_object(**delete_args)
            except ClientError as error:
                detail = error.response.get("Error", {})
                print("Diagnostic cleanup failed:", detail.get("Code"),
                      safe_diagnostic_message(detail.get("Message", "")))
            except Exception as error:
                print(f"Diagnostic cleanup failed: {type(error).__name__}; lifecycle rules must remove the test object")
