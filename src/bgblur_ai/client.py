"""Server-side clients for the BGBlur public API."""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

import httpx

from bgblur_ai._http import APIClient, _extract_nested_value
from bgblur_ai.exceptions import PrivacyBlurError
from bgblur_ai.models import ClientConfig, JobResult, RetryConfig
from bgblur_ai.progress import NullProgressReporter, ProgressEvent, ProgressReporter, StdoutProgressReporter


class PrivacyBlur:
    """Shared synchronous BGBlur API client. Pass hosted HTTPS media URLs."""

    def __init__(self, api_key: str, *, base_url: str = "https://api.bgblur.com", timeout: float = 300.0,
                 poll_interval: float = 2.0, max_poll_time: float = 1800.0, max_retries: int = 3,
                 webhook: dict[str, str] | None = None, webhook_url: str | None = None,
                 webhook_secret: str | None = None, progress: bool = False,
                 progress_reporter: ProgressReporter | None = None, http_client: httpx.Client | None = None) -> None:
        if not api_key.strip():
            raise ValueError("api_key must not be empty.")
        self._config = ClientConfig(api_key=api_key, base_url=base_url, timeout=timeout,
                                    poll_interval=poll_interval, max_poll_time=max_poll_time,
                                    retry=RetryConfig(max_attempts=max_retries))
        self._progress = progress_reporter or (StdoutProgressReporter() if progress else NullProgressReporter())
        self._api = APIClient(self._config, progress=self._progress, http_client=http_client)
        self._webhook = webhook or ({"url": webhook_url, "secret": webhook_secret}
                                    if webhook_url or webhook_secret else None)
        if self._webhook:
            self._validate_webhook(self._webhook)

    def close(self) -> None:
        self._api.close()

    def __enter__(self): return self
    def __exit__(self, exc_type, exc, tb): self.close()

    @staticmethod
    def _https(url: str, name: str = "image_url") -> str:
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ValueError(f"{name} must be an HTTPS URL.")
        return url

    @classmethod
    def _validate_webhook(cls, webhook: dict[str, str]) -> None:
        cls._https(webhook.get("url"), "webhook url")
        secret = webhook.get("secret")
        if not isinstance(secret, str) or not 16 <= len(secret) <= 512:
            raise ValueError("webhook secret must be 16 to 512 characters.")

    def _payload(self, payload: dict[str, Any], webhook: dict[str, str] | None = None) -> dict[str, Any]:
        hook = webhook or self._webhook
        if not hook:
            return payload
        self._validate_webhook(hook)
        return {**payload, "webhook_url": hook["url"], "webhook_secret": hook["secret"]}

    def _image(self, endpoint: str, image_url: str, *, blur_strength: float = .7,
               pixelated: bool = False, webhook: dict[str, str] | None = None, **extra: Any) -> dict[str, Any]:
        self._https(image_url)
        payload = self._payload({"image_url": image_url, "blur_strength": blur_strength,
                                 "pixelated": pixelated, **extra}, webhook)
        self._progress.emit(ProgressEvent(stage="submit", message=f"Submitting {endpoint.rsplit('/', 1)[-1]}"))
        return self._api.submit_operation(endpoint, payload)

    def _video(self, endpoint: str, video_url: str, *, blur_strength: float = .7,
               pixelated: bool = False, webhook: dict[str, str] | None = None, **extra: Any) -> dict[str, Any]:
        self._https(video_url, "video_url")
        payload = self._payload({"video_url": video_url, "blur_strength": blur_strength,
                                 "pixelated": pixelated, **extra}, webhook)
        self._progress.emit(ProgressEvent(stage="submit", message=f"Submitting {endpoint.rsplit('/', 1)[-1]}"))
        return self._api.submit_operation(endpoint, payload)

    def get_job_status(self, job_id: str) -> dict[str, Any]:
        return self._api.get_job(job_id)

    def get_credits(self) -> dict[str, Any]: return self._api.request_json("GET", "/api/v1/me/credits")
    def get_account(self) -> dict[str, Any]: return self._api.request_json("GET", "/api/v1/me")
    def get_features(self) -> dict[str, Any]: return self._api.request_json("GET", "/api/v1/features")

    def wait_for_job(self, job_id: str) -> JobResult:
        started = time.monotonic()
        while True:
            payload = self.get_job_status(job_id)
            status = str(_extract_nested_value(payload, ("status", "job.status")) or "unknown").lower()
            self._progress.emit(ProgressEvent(stage="process", message=f"Job {job_id} status: {status}"))
            if status in {"completed", "succeeded", "success"}:
                output = _extract_nested_value(payload, ("output_url", "download_url", "result.output_url", "result.url"))
                return JobResult(job_id, status, str(output or ""), payload)
            if status in {"failed", "error", "cancelled", "canceled"}:
                raise PrivacyBlurError(f"Remote job failed: {_extract_nested_value(payload, ('message','error','detail')) or 'unknown error'}")
            elapsed = time.monotonic() - started
            if elapsed > self._config.max_poll_time:
                raise PrivacyBlurError(f"Timed out waiting for job {job_id} after {elapsed:.1f} seconds.")
            time.sleep(self._config.poll_interval)

    def wait_for_completion(self, submission: dict[str, Any]) -> dict[str, Any] | JobResult:
        status = str(submission.get("status", "")).lower()
        job_id = submission.get("job_id") or submission.get("jobId") or submission.get("id")
        if not job_id or status in {"completed", "succeeded", "success"}:
            return submission
        return self.wait_for_job(str(job_id))


class BlurImage(PrivacyBlur):
    def face_blur_image(self, image_url: str, **options): return self._image("/api/v1/images/face-blur", image_url, **options)
    def license_plate_blur_image(self, image_url: str, **options): return self._image("/api/v1/images/license-plate-blur", image_url, **options)
    def face_and_plate_blur_image(self, image_url: str, **options): return self._image("/api/v1/images/face-and-plate-blur", image_url, **options)
    def blur_anything_image(self, image_url: str, *, prompt: str, **options):
        if not prompt.strip(): raise ValueError("prompt must not be empty.")
        return self._image("/api/v1/images/blur-anything", image_url, prompt=prompt, **options)
    def blur(self, image_url: str, *, target: str = "face", prompt: str | None = None, **options):
        targets = {"face": self.face_blur_image, "license-plate": self.license_plate_blur_image,
                   "both": self.face_and_plate_blur_image}
        if target == "anything": return self.blur_anything_image(image_url, prompt=prompt or "", **options)
        if target not in targets: raise ValueError("target must be face, license-plate, both, or anything.")
        return targets[target](image_url, **options)
    def face_blur_bulk(self, image_urls: list[str], **options): return self._bulk("face-blur", image_urls, **options)
    def license_plate_blur_bulk(self, image_urls: list[str], **options): return self._bulk("license-plate-blur", image_urls, **options)
    def face_and_plate_blur_bulk(self, image_urls: list[str], **options): return self._bulk("face-and-license-plate-blur", image_urls, **options)
    def _bulk(self, target, image_urls, *, blur_strength=.7, pixelated=False):
        if not 1 <= len(image_urls) <= 22: raise ValueError("image_urls must contain 1 to 22 HTTPS URLs.")
        for url in image_urls: self._https(url)
        return self._api.submit_operation(f"/api/v1/images/bulk/{target}", {"image_urls": image_urls, "blur_strength": blur_strength, "pixelated": pixelated})


class BlurVideo(PrivacyBlur):
    def face_blur_video(self, video_url: str, **options): return self._video("/api/v1/videos/face-blur", video_url, **options)
    def license_plate_blur_video(self, video_url: str, **options): return self._video("/api/v1/videos/license-plate-blur", video_url, **options)
    def face_anonymize_video(self, video_url: str, *, webhook=None):
        self._https(video_url, "video_url")
        return self._api.submit_operation("/api/v1/videos/face-anonymization", self._payload({"video_url": video_url}, webhook))
    def blur_anything_video(self, video_url: str, *, prompt: str, **options):
        if not prompt.strip(): raise ValueError("prompt must not be empty.")
        return self._video("/api/v1/videos/blur-anything", video_url, prompt=prompt, **options)
    def blur(self, video_url: str, *, target="face", prompt=None, **options):
        methods = {"face": self.face_blur_video, "license-plate": self.license_plate_blur_video}
        if target == "anything": return self.blur_anything_video(video_url, prompt=prompt or "", **options)
        if target not in methods: raise ValueError("video target must be face, license-plate, or anything.")
        return methods[target](video_url, **options)


class BackgroundRemover(PrivacyBlur):
    def remove(self, image_url: str, *, background_color: str | None = None, output_transparent: bool = True,
               webhook: dict[str, str] | None = None) -> dict[str, Any]:
        self._https(image_url)
        payload: dict[str, Any] = {"image_url": image_url, "output_transparent": output_transparent}
        if background_color is not None: payload["background_color"] = background_color
        return self._api.submit_operation("/api/v1/images/remove-background", self._payload(payload, webhook))
