"""Offline API contract tests; no Modal account or B2 credentials required."""
import asyncio
import base64
import hashlib
import io
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch


class Store(dict):
    def put(self, key, value, skip_if_exists=False):
        if skip_if_exists and key in self:
            return False
        self[key] = value
        return True


fake_modal = MagicMock()
fake_modal.App.return_value.function.return_value = lambda fn: fn
fake_modal.asgi_app.return_value = lambda fn: fn
fake_modal.Dict.from_name.side_effect = lambda *args, **kwargs: Store()
spec = importlib.util.spec_from_file_location("upscaler_under_test", Path(__file__).with_name("modal_upscaler.py"))
worker = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"modal": fake_modal}):
    spec.loader.exec_module(worker)


def endpoint(api, path, method):
    return next(route.endpoint for route in api.routes if route.path == path and method in route.methods)


class UploadTests(unittest.TestCase):
    def setUp(self):
        worker.jobs.clear()
        worker.claims.clear()
        self.admin = worker.web_app()
        self.public = worker.upload_app()
        self.storage = MagicMock()
        self.patcher = patch.object(worker, "storage", return_value=self.storage)
        self.patcher.start()
        self.env = patch.dict(os.environ, {"B2_BUCKET": "test"})
        self.env.start()
        self.addCleanup(self.patcher.stop)
        self.addCleanup(self.env.stop)
        self.body = dict(scale="2x", sharpening="balanced", frame_rate="original",
                         quality="balanced", upload_base_url="https://upload.example", user_id="123")
        self.created = endpoint(self.admin, "/jobs", "POST")(self.body)
        self.id = self.created["job_id"]
        self.token = self.created["upload_url"].split("token=")[1]

    def upload(self, chunks, token=None, filename="video.mp4"):
        class Request:
            async def stream(self):
                for chunk in chunks:
                    yield chunk
        return asyncio.run(endpoint(self.public, "/upload/{job_id}", "PUT")(
            self.id, token or self.token, Request(), filename))

    def test_endpoint_normalization(self):
        expected = "https://s3.us-east-005.backblazeb2.com"
        self.assertEqual(worker.normalize_b2_endpoint("s3.us-east-005.backblazeb2.com"), expected)
        self.assertEqual(worker.normalize_b2_endpoint(" " + expected + "/ "), expected)
        for invalid in ("http://s3.us-east-005.backblazeb2.com", "https://example.com",
                        expected + "/bucket", expected + "?key=value"):
            with self.assertRaises(Exception) as caught:
                worker.normalize_b2_endpoint(invalid)
            self.assertEqual(caught.exception.status_code, 503)

    def test_upload_and_replay(self):
        self.assertEqual(self.upload([b"video"]), {"status": "uploaded"})
        self.storage.put_object.assert_called_once()
        with self.assertRaises(Exception) as caught:
            self.upload([b"replacement"])
        self.assertEqual(caught.exception.status_code, 410)

    def test_upload_body_matches_length_and_checksum(self):
        payload = b"first chunk" + bytes(range(256))
        self.upload([b"first chunk", bytes(range(256)), b""])
        sent = self.storage.put_object.call_args.kwargs
        self.assertEqual(sent["Body"], payload)
        self.assertEqual(sent["ContentLength"], len(payload))
        self.assertEqual(sent["ContentMD5"], base64.b64encode(
            hashlib.md5(payload, usedforsecurity=False).digest()).decode("ascii"))

    def test_mismatched_body_is_not_sent(self):
        with self.assertRaises(ValueError):
            worker.upload_input(io.BytesIO(b"short"), 20, "test")
        self.storage.put_object.assert_not_called()

    def test_storage_failure_leaves_upload_retryable(self):
        self.storage.put_object.side_effect = RuntimeError("IncompleteBody")
        with self.assertRaises(RuntimeError):
            self.upload([b"video"])
        self.assertEqual(worker.jobs[self.id]["status"], "pending")
        self.assertNotIn(self.id, worker.claims)
        self.storage.put_object.side_effect = None
        self.assertEqual(self.upload([b"video"]), {"status": "uploaded"})

    def test_invalid_token_and_expiry(self):
        with self.assertRaises(Exception) as caught:
            self.upload([b"video"], token="wrong")
        self.assertEqual(caught.exception.status_code, 403)
        worker.jobs[self.id]["expires"] = 0
        with self.assertRaises(Exception) as caught:
            self.upload([b"video"])
        self.assertEqual(caught.exception.status_code, 410)
        self.storage.put_object.assert_not_called()

    def test_stream_limit_and_format(self):
        with patch.object(worker, "MAX_INPUT_BYTES", 4):
            with self.assertRaises(Exception) as caught:
                self.upload([b"123", b"45"])
        self.assertEqual(caught.exception.status_code, 413)
        with self.assertRaises(Exception) as caught:
            self.upload([b"video"], filename="file.txt")
        self.assertEqual(caught.exception.status_code, 400)
        self.storage.put_object.assert_not_called()
        self.assertNotIn(self.id, worker.claims)

    def test_process_is_idempotent(self):
        self.upload([b"video"])
        with patch.object(worker, "process_video") as process:
            route = endpoint(self.admin, "/jobs/{job_id}/process", "POST")
            self.assertEqual(route(self.id), {"status": "processing"})
            self.assertEqual(route(self.id), {"status": "processing"})
            process.spawn.assert_called_once_with(self.id)

    def test_pending_cannot_process(self):
        with self.assertRaises(Exception) as caught:
            endpoint(self.admin, "/jobs/{job_id}/process", "POST")(self.id)
        self.assertEqual(caught.exception.status_code, 409)

    def test_download_expiry_and_private_status(self):
        job = worker.jobs[self.id]
        self.assertNotIn("token_hash", worker.public_job(job))
        job.update(status="complete", download_expires=0)
        self.assertEqual(worker.public_job(job), {"status": "expired"})
        self.storage.generate_presigned_url.assert_not_called()

    def test_cancel_invalidates_link(self):
        endpoint(self.admin, "/jobs/{job_id}", "DELETE")(self.id)
        with self.assertRaises(Exception) as caught:
            self.upload([b"video"])
        self.assertEqual(caught.exception.status_code, 410)

    def test_worker_failure_persists_status_and_removes_input(self):
        worker.jobs[self.id].update(status="processing", extension=".mp4")
        self.storage.download_file.side_effect = RuntimeError("storage failure")
        with self.assertLogs(level="ERROR"):
            worker.process_video(self.id)
        self.assertEqual(worker.jobs[self.id]["status"], "failed")
        self.storage.delete_object.assert_called_once()


@unittest.skipUnless(importlib.util.find_spec("boto3"), "install boto3 for SDK request tests")
class StorageRequestTests(unittest.TestCase):
    def test_real_sdk_sends_complete_body_without_expect_handshake(self):
        class RequestCaptured(Exception):
            pass

        environment = dict(B2_ENDPOINT_URL="https://s3.us-east-005.backblazeb2.com",
                           B2_REGION="us-east-005", B2_BUCKET="test-bucket",
                           B2_KEY_ID="offline-test", B2_APPLICATION_KEY="offline-test")
        payload = bytes(range(256)) * 4096
        captured = []

        def inspect(request, **kwargs):
            headers = {key.lower(): value for key, value in request.headers.items()}
            body = request.body.read()
            self.assertEqual(body, payload)
            self.assertEqual(int(headers["content-length"]), len(payload))
            self.assertNotIn("expect", headers)
            self.assertNotIn("transfer-encoding", headers)
            self.assertNotIn("content-encoding", headers)
            self.assertEqual(headers["x-amz-content-sha256"].decode(), hashlib.sha256(payload).hexdigest())
            captured.append(True)
            raise RequestCaptured()

        with patch.dict(os.environ, environment):
            client = worker.storage()
            client.meta.events.register("before-send.s3.PutObject", inspect)
            client.meta.events.register("before-send.s3.UploadPart", inspect)
            with patch.object(worker, "storage", return_value=client):
                with self.assertRaises(RequestCaptured):
                    worker.upload_input(io.BytesIO(payload), len(payload), "input")
            with self.assertRaises(RequestCaptured):
                client.upload_part(Bucket="test-bucket", Key="output", UploadId="offline",
                                   PartNumber=1, Body=io.BytesIO(payload))
        self.assertEqual(len(captured), 2)


if __name__ == "__main__":
    unittest.main()
