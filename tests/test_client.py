from __future__ import annotations

import json

import httpx
import pytest

from bgblur_ai import (
    AuthenticationError,
    BackgroundRemover,
    BlurImage,
    BlurVideo,
    InsufficientCreditsError,
    PrivacyBlur,
    PrivacyBlurError,
    RateLimitError,
    ServerError,
)

BASE = "https://api.bgblur.com"
IMG = "https://cdn.example.com/input.jpg"
VID = "https://cdn.example.com/input.mp4"


def _client(cls, handler, **kwargs):
    return cls(
        api_key="test-key",
        poll_interval=0.0,
        http_client=httpx.Client(base_url=BASE, transport=httpx.MockTransport(handler)),
        **kwargs,
    )


def _recorder(response_json=None, status=200):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=response_json or {"status": "completed", "output_url": "https://files.example.com/out"})

    return handler, seen


def test_empty_api_key_rejected() -> None:
    with pytest.raises(ValueError, match="api_key"):
        PrivacyBlur(api_key="  ")


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("face_blur_image", "/api/v1/images/face-blur"),
        ("license_plate_blur_image", "/api/v1/images/license-plate-blur"),
        ("face_and_plate_blur_image", "/api/v1/images/face-and-plate-blur"),
    ],
)
def test_image_endpoints_post_expected_payload(method: str, path: str) -> None:
    handler, seen = _recorder()
    client = _client(BlurImage, handler)

    result = getattr(client, method)(IMG, blur_strength=0.5, pixelated=True)

    assert result["status"] == "completed"
    assert seen[0].method == "POST" and seen[0].url.path == path
    assert json.loads(seen[0].content) == {"image_url": IMG, "blur_strength": 0.5, "pixelated": True}


def test_non_https_url_rejected() -> None:
    handler, seen = _recorder()
    client = _client(BlurImage, handler)
    with pytest.raises(ValueError, match="HTTPS"):
        client.face_blur_image("http://example.com/a.jpg")
    assert seen == []


def test_blur_anything_requires_prompt() -> None:
    handler, _ = _recorder()
    with pytest.raises(ValueError, match="prompt must not be empty"):
        _client(BlurImage, handler).blur_anything_image(IMG, prompt=" ")
    with pytest.raises(ValueError, match="prompt must not be empty"):
        _client(BlurVideo, handler).blur_anything_video(VID, prompt="")


def test_blur_dispatch_by_target() -> None:
    handler, seen = _recorder()
    client = _client(BlurImage, handler)
    client.blur(IMG, target="both")
    client.blur(IMG, target="anything", prompt="logos")
    assert [r.url.path for r in seen] == ["/api/v1/images/face-and-plate-blur", "/api/v1/images/blur-anything"]
    assert json.loads(seen[1].content)["prompt"] == "logos"
    with pytest.raises(ValueError, match="target"):
        client.blur(IMG, target="nope")


def test_bulk_limits_and_endpoint() -> None:
    handler, seen = _recorder()
    client = _client(BlurImage, handler)
    client.face_blur_bulk([IMG, IMG])
    assert seen[0].url.path == "/api/v1/images/bulk/face-blur"
    assert json.loads(seen[0].content)["image_urls"] == [IMG, IMG]
    with pytest.raises(ValueError, match="1 to 22"):
        client.face_blur_bulk([])
    with pytest.raises(ValueError, match="1 to 22"):
        client.face_blur_bulk([IMG] * 23)


def test_video_endpoints() -> None:
    handler, seen = _recorder({"status": "queued", "job_id": "job_123"})
    client = _client(BlurVideo, handler)
    client.face_blur_video(VID)
    client.license_plate_blur_video(VID)
    client.face_anonymize_video(VID)
    assert [r.url.path for r in seen] == [
        "/api/v1/videos/face-blur",
        "/api/v1/videos/license-plate-blur",
        "/api/v1/videos/face-anonymization",
    ]
    assert json.loads(seen[2].content) == {"video_url": VID}


def test_remove_background_payload() -> None:
    handler, seen = _recorder()
    _client(BackgroundRemover, handler).remove(IMG, background_color="#ffffff", output_transparent=False)
    assert seen[0].url.path == "/api/v1/images/remove-background"
    assert json.loads(seen[0].content) == {
        "image_url": IMG,
        "output_transparent": False,
        "background_color": "#ffffff",
    }


def test_webhook_added_to_payload_and_validated() -> None:
    handler, seen = _recorder()
    secret = "s" * 20
    client = _client(BlurImage, handler, webhook_url="https://hooks.example.com/x", webhook_secret=secret)
    client.face_blur_image(IMG)
    body = json.loads(seen[0].content)
    assert body["webhook_url"] == "https://hooks.example.com/x"
    assert body["webhook_secret"] == secret
    with pytest.raises(ValueError, match="webhook secret"):
        PrivacyBlur(api_key="k", webhook={"url": "https://hooks.example.com/x", "secret": "short"})


def test_wait_for_completion_polls_until_output_ready() -> None:
    statuses = iter(["queued", "processing", "completed"])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/videos/face-blur":
            return httpx.Response(200, json={"status": "queued", "job_id": "job_123"})
        if request.url.path == "/api/v1/jobs/job_123":
            return httpx.Response(200, json={"status": next(statuses), "output_url": "https://files.example.com/out.mp4"})
        return httpx.Response(404, json={"message": "not found"})

    client = _client(BlurVideo, handler)
    result = client.wait_for_completion(client.face_blur_video(VID))

    assert result.status == "completed"
    assert result.download_url == "https://files.example.com/out.mp4"


def test_wait_for_completion_returns_immediately_when_already_done() -> None:
    handler, seen = _recorder()
    client = _client(BlurImage, handler)
    submission = client.face_blur_image(IMG)
    assert client.wait_for_completion(submission) == submission
    assert len(seen) == 1


def test_failed_job_raises_sdk_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "failed", "message": "GPU failure"})

    with pytest.raises(PrivacyBlurError, match="GPU failure"):
        _client(BlurVideo, handler).wait_for_job("job_123")


def test_account_endpoints() -> None:
    handler, seen = _recorder({"credits": 5})
    client = _client(PrivacyBlur, handler)
    client.get_credits()
    client.get_account()
    client.get_features()
    assert [r.url.path for r in seen] == ["/api/v1/me/credits", "/api/v1/me", "/api/v1/features"]


@pytest.mark.parametrize(
    ("status_code", "expected_exception"),
    [(401, AuthenticationError), (429, RateLimitError), (500, ServerError)],
)
def test_http_errors_are_normalized(status_code: int, expected_exception: type[Exception]) -> None:
    handler, _ = _recorder({"message": "boom"}, status=status_code)
    client = _client(BlurImage, handler, max_retries=1)
    with pytest.raises(expected_exception):
        client.license_plate_blur_image(IMG)


def test_insufficient_credits_error_has_pricing_url() -> None:
    handler, _ = _recorder({"error": {"code": "insufficient_credits", "message": "Not enough credits"}}, status=402)
    with pytest.raises(InsufficientCreditsError, match="https://www.bgblur.com/en/pricing"):
        _client(BlurImage, handler).face_blur_image(IMG)
