# bgblur-ai

Server-side Python SDK for BGBlur. Pass hosted HTTPS media URLs; keep your API key on the server.

## Install

```bash
pip install bgblur-ai
```

## Image processing

```python
import os
from bgblur_ai import BlurImage

blur_image = BlurImage(api_key=os.environ["BGBLUR_AI_API_KEY"])
result = blur_image.face_and_plate_blur_image(
    "https://cdn.example.com/car.jpg",
    blur_strength=0.7,
)
print(result["output_url"])
```

Image features: `face_blur_image`, `license_plate_blur_image`, `face_and_plate_blur_image`, and `blur_anything_image`. Bulk methods accept 1 to 22 image URLs: `face_blur_bulk`, `license_plate_blur_bulk`, `face_and_plate_blur_bulk`.

## Video jobs

```python
from bgblur_ai import BlurVideo

blur_video = BlurVideo(api_key=os.environ["BGBLUR_AI_API_KEY"])
job = blur_video.face_blur_video("https://cdn.example.com/video.mp4")
result = blur_video.wait_for_job(job["job_id"])
print(result.raw_response)
```

Video methods: `face_blur_video`, `license_plate_blur_video`, `blur_anything_video`, and `face_anonymize_video`. Poll with `wait_for_job(job_id)` or `wait_for_completion(submission)`. Set `poll_interval` and `max_poll_time` in the service constructor.

## Webhooks

Configure a signed customer webhook for single image and video requests when constructing the service:

```python
blur_image = BlurImage(
    api_key=os.environ["BGBLUR_AI_API_KEY"],
    webhook={"url": os.environ["BGBLUR_WEBHOOK_URL"], "secret": os.environ["BGBLUR_WEBHOOK_SECRET"]},
)
```

The webhook URL must use HTTPS and the secret must be 16 to 512 characters. Bulk image methods return results directly and do not use webhooks.

## Other helpers

`BackgroundRemover.remove(image_url, output_transparent=True)` removes an image background. Services also provide `get_credits()`, `get_account()`, `get_features()`, and `get_job_status(job_id)`.

The default API URL is `https://api.bgblur.com`. Override it with `base_url` if needed. The API key must remain on your server; do not expose it in browser code.
