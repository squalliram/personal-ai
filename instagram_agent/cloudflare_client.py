from __future__ import annotations

import base64
import json
import re
import time
import uuid
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from . import ai_usage
from .openai_client import AIError, AIJSONReplyError, NoRedirects, image_extension, jpeg_data_url

API_BASE = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/"
TEXT_MODEL = "@cf/meta/llama-4-scout-17b-16e-instruct"
IMAGE_MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
IMAGE_SIZE = "1024x1280"
MULTIPART_MODELS = ("@cf/black-forest-labs/flux-2-",)
NO_RETRY_STATUS = {400, 401, 403, 404}
urlopen = build_opener(NoRedirects()).open


class CloudflareError(AIError):
    pass


class CloudflareJSONReplyError(CloudflareError, AIJSONReplyError):
    pass


def _json_object(text: str) -> dict | None:
    """The JSON object in a model reply, tolerating a code fence or a sentence around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


class CloudflareAI:
    """Workers AI over its REST API: text and images within the free daily allocation."""

    draws_text = False  # FLUX.2 klein garbles lettering, so slides are clean photos.

    def __init__(
        self,
        account_id: str,
        api_token: str,
        *,
        text_model: str = TEXT_MODEL,
        image_model: str = IMAGE_MODEL,
        image_size: str = IMAGE_SIZE,
        timeout: float = 180.0,
        retries: int = 2,
    ) -> None:
        if not re.fullmatch(r"[0-9a-f]{32}", account_id.strip()) or not api_token.strip():
            raise ValueError("A 32-character Cloudflare account ID and an API token are required")
        self._base = API_BASE.format(account=account_id.strip())
        self._token = api_token.strip()
        self.text_model, self.image_model = text_model, image_model
        self.width, self.height = (int(v) for v in image_size.lower().split("x"))
        self.timeout, self.retries = timeout, retries

    def _run(self, model: str, body: bytes, content_type: str, *, operation: str) -> dict[str, Any]:
        if not re.fullmatch(r"@(cf|hf)/[A-Za-z0-9._/-]+", model):
            raise ValueError("Not a Workers AI model name")
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": content_type}
        for attempt in range(self.retries + 1):
            try:
                with urlopen(Request(self._base + model, body, headers), timeout=self.timeout) as response:
                    reply = json.loads(response.read().decode("utf-8"))
                if not isinstance(reply, dict) or not reply.get("success", True) or "result" not in reply:
                    raise CloudflareError("Workers AI returned no result")
                result = reply["result"]
                ai_usage.record("cloudflare", operation, result, model=model)
                return result
            except HTTPError as exc:
                if exc.code in NO_RETRY_STATUS or attempt == self.retries:
                    raise CloudflareError(f"Workers AI request failed (HTTP {exc.code})") from None
            except (URLError, HTTPException, OSError, ValueError) as exc:
                if attempt == self.retries:
                    raise CloudflareError(f"Workers AI request failed ({type(exc).__name__})") from None
            time.sleep(min(30, 5 * 2**attempt))
        raise AssertionError("unreachable")

    def chat_json(self, system: str, user: str, *, images: list[bytes] = (), max_tokens: int = 4096) -> dict[str, Any]:
        """A JSON reply; `images` are JPEGs the (vision) text model looks at alongside the user message."""
        content: Any = user
        if images:
            content = [{"type": "text", "text": user}] + [
                {"type": "image_url", "image_url": {"url": jpeg_data_url(image)}} for image in images
            ]
        payload = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        result = self._run(self.text_model, json.dumps(payload).encode(), "application/json", operation="chat")
        reply = result.get("response") if isinstance(result, dict) else None
        parsed = reply if isinstance(reply, dict) else _json_object(reply) if isinstance(reply, str) else None
        if parsed is None:
            raise CloudflareJSONReplyError("Workers AI returned no JSON reply")
        return parsed

    def chat_text(self, system: str, user: str, *, max_tokens: int = 1024) -> str:
        payload = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens,
        }
        result = self._run(self.text_model, json.dumps(payload).encode(), "application/json", operation="chat")
        reply = result.get("response") if isinstance(result, dict) else None
        if not isinstance(reply, str) or not reply.strip():
            raise CloudflareError("Workers AI returned no reply")
        return reply.strip()

    def image(self, prompt: str) -> bytes:
        fields = {"prompt": prompt[:2048], "width": str(self.width), "height": str(self.height)}
        if self.image_model.startswith(MULTIPART_MODELS):
            boundary = uuid.uuid4().hex
            body = (
                b"".join(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
                    for name, value in fields.items()
                )
                + f"--{boundary}--\r\n".encode()
            )
            result = self._run(self.image_model, body, f"multipart/form-data; boundary={boundary}", operation="image")
        else:
            result = self._run(
                self.image_model,
                json.dumps({"prompt": fields["prompt"]}).encode(),
                "application/json",
                operation="image",
            )
        try:
            data = base64.b64decode(result["image"], validate=True)
        except (KeyError, TypeError, ValueError):
            raise CloudflareError("Workers AI returned no image") from None
        if image_extension(data) is None:
            raise CloudflareError("Workers AI returned an image that is not a PNG or JPEG")
        return data
