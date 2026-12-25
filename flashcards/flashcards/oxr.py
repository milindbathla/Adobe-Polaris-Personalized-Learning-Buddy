"""
Client for OXR (https://github.com/SoMarkAI/OXR) document recognition.

OXR needs a large NVIDIA GPU, so it runs as a server that we talk to over HTTP:
either your own deployment or SoMark's free hosted API.

Nothing is uploaded unless an OXR backend is explicitly configured. The OXR FAQ
states that data sent to the free hosted API is used to improve the model, so do
not send it confidential documents.

OXR is made by the SoMark team: "Powered by SoMark OXR".
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Sequence

from .ocr import OCREngine, OCRError, OCRPage

FREE_ENDPOINTS = {
    "free": "https://free-oxr.somark.ai/api/v1",
    "free-cn": "https://free-oxr.somark.cn/api/v1",
}
OXRError = OCRError


def resolve_url(value: str | None) -> str | None:
    """Turn 'free', 'off', or a server URL into a base URL (None means disabled)."""
    value = (value or "").strip()
    if not value or value.lower() in {"off", "none", "local"}:
        return None
    if value.lower() in FREE_ENDPOINTS:
        return FREE_ENDPOINTS[value.lower()]
    if not re.match(r"https?://", value):
        raise ValueError(f"Invalid OXR setting '{value}': use 'free', 'off', or an http(s) URL")
    url = value.rstrip("/")
    return url if url.endswith("/v1") else url + "/v1"


def blocks_to_markdown(blocks: Sequence[dict]) -> str:
    """Rebuild one page of Markdown from OXR's JSON layout blocks (already in reading order)."""
    parts = []
    for block in sorted(blocks, key=lambda b: b.get("idx", 0)):
        kind = block.get("type", "Text")
        content = str(block.get("content") or "").strip()
        # Page headers/footers are noise; picture content is only a file reference.
        if not content or kind in ("Page-header", "Page-footer", "Picture"):
            continue
        if kind == "Title":
            content = content if content.startswith("#") else f"# {content}"
        elif kind in ("Formula", "Chemical Equation"):
            body = re.sub(r"^(\$\$|\\\[)\s*|\s*(\$\$|\\\])$", "", content)
            content = f"$$\n{body}\n$$"
        elif kind == "Caption":
            content = f"*{content}*"
        parts.append(content)
    return "\n\n".join(parts)


def _parse_page(page: dict) -> OCRPage:
    blocks = page.get("blocks") or []
    size = page.get("page_size") or {}
    page_area = float(size.get("w") or 0) * float(size.get("h") or 0)
    figure_area = 0.0
    if page_area:
        for b in blocks:
            if b.get("type") in ("Picture", "Figure", "Chemical Structure") and len(b.get("bbox") or []) == 4:
                x1, y1, x2, y2 = b["bbox"]
                figure_area += max(0, x2 - x1) * max(0, y2 - y1) / page_area
    return OCRPage(text=blocks_to_markdown(blocks), figure_area=min(figure_area, 1.0))


class OXRClient(OCREngine):
    """Talks to an OXR (SoMark-compatible) parsing API."""

    name = "oxr"
    label = "OXR"

    def __init__(
        self,
        url: str,
        api_key: str | None = None,
        mode: str = "auto",
        timeout: float = 300.0,
        **kwargs,
    ):
        resolved = resolve_url(url)
        if not resolved:
            raise ValueError("OXRClient needs 'free' or a server URL")
        super().__init__(mode=mode, **kwargs)
        self.url = resolved
        self.api_key = api_key or os.environ.get("OXR_API_KEY") or "dummy"
        self.timeout = timeout

    def cache_id(self) -> str:
        return f"oxr|{self.url}"

    @classmethod
    def from_setting(cls, setting: str | None = None, mode: str | None = None, **kwargs) -> OXRClient | None:
        """Build a client from an explicit setting or the FLASHCARD_OXR env var."""
        if setting is None:
            setting = os.environ.get("FLASHCARD_OXR")
        url = resolve_url(setting)
        if not url:
            return None
        return cls(url, mode=mode or os.environ.get("FLASHCARD_OCR_MODE") or "auto", **kwargs)

    # ---- HTTP ----

    def _recognize(self, data: bytes, filename: str) -> list[OCRPage]:
        import httpx

        try:
            resp = httpx.post(
                f"{self.url}/parse/sync",
                # Only the extension is sent: real filenames can contain personal details.
                files={"file": (f"document{Path(filename).suffix.lower()}", data)},
                data={
                    "api_key": self.api_key,
                    "output_formats": ["json"],
                    "element_formats": json.dumps({"image": "none", "formula": "latex", "table": "html"}),
                },
                timeout=httpx.Timeout(self.timeout, connect=20.0),
            )
        except httpx.HTTPError as e:
            raise OXRError(f"cannot reach OXR at {self.url}: {type(e).__name__} {e}", retryable=True) from e

        if resp.status_code != 200:
            raise OXRError(
                f"OXR returned HTTP {resp.status_code}",
                retryable=resp.status_code in (408, 429) or resp.status_code >= 500,
            )
        try:
            body = resp.json()
        except ValueError as e:
            raise OXRError("OXR returned a non-JSON response", retryable=True) from e

        # The API reports failures with HTTP 200 and a non-zero code.
        if body.get("code") != 0:
            code = body.get("code")
            raise OXRError(f"OXR error {code}: {body.get('message')}", retryable=code != 1133)
        try:
            pages = body["data"]["result"]["outputs"]["json"]["pages"]
            ordered = sorted(pages, key=lambda p: p.get("page_num", 0))
            return [_parse_page(p) for p in ordered]
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise OXRError(f"unexpected OXR response shape: {e!r}") from e
