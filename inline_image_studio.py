"""
title: Inline Image Studio
description: Generates and edits images via Qwen-Image-2.1-Turbo and displays them inline right where the tool chip appeared in chat.
version: 1.3.0
"""

import asyncio
import base64
import html
import inspect
import io
import json
import os
import re
import time
from typing import Any, Callable, List, Optional

import aiohttp
from fastapi.responses import HTMLResponse
from PIL import Image
from pydantic import BaseModel, Field

from open_webui.models.chats import Chats
from open_webui.models.files import Files
from open_webui.models.users import UserModel
from open_webui.routers.images import upload_image
from open_webui.storage.provider import Storage


def _compress_preview(png_bytes: bytes, max_dim: int = 1024, quality: int = 90) -> tuple[str, str, int, int]:
    img = Image.open(io.BytesIO(png_bytes))
    orig_w, orig_h = img.size
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    if max(img.size) > max_dim:
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    if img.mode == "RGBA":
        img.save(buf, format="WEBP", quality=quality, method=4)
        mime = "image/webp"
    else:
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        mime = "image/jpeg"
    return base64.b64encode(buf.getvalue()).decode("ascii"), mime, orig_w, orig_h


def _build_inline_card(
    preview_b64: str,
    preview_mime: str,
    prompt: str,
    width: int,
    height: int,
    elapsed_s: float,
    label: str = "Generated",
) -> str:
    safe_prompt = html.escape(prompt.strip())
    short_prompt = safe_prompt if len(safe_prompt) <= 140 else safe_prompt[:137] + "..."
    data_uri = f"data:{preview_mime};base64,{preview_b64}"
    ext = "webp" if preview_mime == "image/webp" else "jpg"
    dl_name = f"qwen-image-{int(time.time())}.{ext}"

    return f'''<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="dark light">
<style>
  :root {{
    color-scheme: dark light;
    --card-bg: rgba(127, 127, 127, 0.08);
    --border: rgba(127, 127, 127, 0.22);
    --text: #e5e7eb;
    --muted: #9ca3af;
    --btn-bg: rgba(127, 127, 127, 0.16);
    --btn-hover: rgba(127, 127, 127, 0.30);
    --scrim: rgba(6, 7, 10, 0.92);
  }}
  @media (prefers-color-scheme: light) {{
    :root {{ --text: #111827; --muted: #6b7280; --scrim: rgba(18, 18, 22, 0.88); }}
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    background: transparent;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    overflow: hidden;
  }}
  .wrap {{
    width: 100%;
    border-radius: 14px;
    overflow: hidden;
    border: 1px solid var(--border);
    background: var(--card-bg);
  }}
  .img-box {{ position: relative; cursor: zoom-in; line-height: 0; }}
  .img-box img {{ width: 100%; height: auto; display: block; }}
  .hint {{
    position: absolute;
    right: 10px; bottom: 10px;
    padding: 4px 9px;
    font-size: 11px;
    color: #fff;
    background: rgba(0, 0, 0, 0.62);
    border-radius: 999px;
    opacity: 0;
    transition: opacity 0.15s ease;
    pointer-events: none;
  }}
  .img-box:hover .hint {{ opacity: 1; }}
  .bar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 8px 12px;
    font-size: 12px;
    color: var(--muted);
    border-top: 1px solid var(--border);
  }}
  .meta {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }}
  .meta strong {{ color: var(--text); font-weight: 600; }}
  .actions {{ display: flex; gap: 6px; flex-shrink: 0; }}
  .btn {{
    appearance: none;
    border: 1px solid var(--border);
    background: var(--btn-bg);
    color: var(--text);
    border-radius: 7px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 500;
    text-decoration: none;
    cursor: pointer;
    font-family: inherit;
  }}
  .btn:hover {{ background: var(--btn-hover); }}
  /* Viewer: fills the iframe, which is grown to viewport height while open. */
  #viewer {{
    position: fixed;
    inset: 0;
    display: none;
    flex-direction: column;
    background: var(--scrim);
    z-index: 10;
  }}
  #viewer.open {{ display: flex; }}
  #viewer .vbar {{
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    font-size: 12px;
    color: #cbd5e1;
    flex-shrink: 0;
  }}
  #viewer .vspacer {{ flex: 1; }}
  #viewer .btn {{
    color: #f3f4f6;
    background: rgba(255, 255, 255, 0.14);
    border-color: rgba(255, 255, 255, 0.26);
  }}
  #viewer .btn:hover {{ background: rgba(255, 255, 255, 0.26); }}
  #viewer .stage {{ flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; padding: 4px 10px; }}
  #viewer .stage img {{ max-width: 100%; max-height: 100%; object-fit: contain; }}
  #viewer .vcap {{
    padding: 6px 16px 12px;
    font-size: 12px;
    color: #9ca3af;
    text-align: center;
    flex-shrink: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }}
</style>
</head>
<body>
  <div id="card" class="wrap">
    <div id="imgbox" class="img-box" title="Click for full size">
      <img id="img" src="{data_uri}" alt="{safe_prompt}">
      <span class="hint">Full size</span>
    </div>
    <div class="bar">
      <div class="meta" title="{safe_prompt}"><strong>{html.escape(label)}</strong> · {width}×{height} · {elapsed_s:.1f}s · {short_prompt}</div>
      <div class="actions">
        <button id="openBtn" class="btn" type="button">Full size</button>
        <a class="btn" href="{data_uri}" download="{dl_name}">Download</a>
      </div>
    </div>
  </div>

  <div id="viewer" aria-hidden="true" role="dialog" aria-label="Full size image">
    <div class="vbar">
      <span>{width}×{height}</span>
      <span class="vspacer"></span>
      <a class="btn" href="{data_uri}" download="{dl_name}">Download</a>
      <button id="closeBtn" class="btn" type="button">Close</button>
    </div>
    <div class="stage"><img src="{data_uri}" alt="{safe_prompt}"></div>
    <div class="vcap">{short_prompt}</div>
  </div>

  <script>
    const card = document.getElementById('card');
    const img = document.getElementById('img');
    const viewer = document.getElementById('viewer');
    const NATURAL_H = {height};

    function setHeight(h) {{
      window.parent.postMessage({{ type: 'iframe:height', height: Math.ceil(h) }}, '*');
    }}
    function cardHeight() {{
      return card.getBoundingClientRect().height + 4;
    }}
    function openViewer() {{
      viewer.classList.add('open');
      viewer.setAttribute('aria-hidden', 'false');
      // The iframe is the only canvas we have: grow it so the viewer has room.
      const want = Math.min(Math.max(NATURAL_H + 110, 460), 1400);
      setHeight(Math.max(want, cardHeight()));
    }}
    function closeViewer() {{
      viewer.classList.remove('open');
      viewer.setAttribute('aria-hidden', 'true');
      setHeight(cardHeight());
    }}

    document.getElementById('imgbox').addEventListener('click', openViewer);
    document.getElementById('openBtn').addEventListener('click', openViewer);
    document.getElementById('closeBtn').addEventListener('click', closeViewer);
    viewer.addEventListener('click', (e) => {{ if (e.target === viewer) closeViewer(); }});
    document.addEventListener('keydown', (e) => {{ if (e.key === 'Escape') closeViewer(); }});

    img.addEventListener('load', () => setHeight(cardHeight()));
    if (typeof ResizeObserver !== 'undefined') {{
      new ResizeObserver(() => {{ if (!viewer.classList.contains('open')) setHeight(cardHeight()); }}).observe(card);
    }}
    window.addEventListener('resize', () => setHeight(viewer.classList.contains('open') ? Math.max(NATURAL_H + 110, cardHeight()) : cardHeight()));
    setHeight(cardHeight());
  </script>
</body>
</html>'''


def _build_placeholder_card(
    width: int,
    height: int,
    prompt: str,
    label: str = "Rendering",
) -> str:
    """A stand-in at the same width and aspect ratio as the card that replaces it,
    so the chat doesn't jump when the image lands."""
    safe_prompt = html.escape(prompt.strip())
    short_prompt = safe_prompt if len(safe_prompt) <= 140 else safe_prompt[:137] + "..."

    return f'''<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="dark light">
<style>
  :root {{
    color-scheme: dark light;
    --card-bg: rgba(127, 127, 127, 0.08);
    --border: rgba(127, 127, 127, 0.22);
    --text: #e5e7eb;
    --muted: #9ca3af;
    --sheen: rgba(127, 127, 127, 0.22);
    --accent: rgba(130, 150, 255, 0.75);
  }}
  @media (prefers-color-scheme: light) {{
    :root {{ --text: #111827; --muted: #6b7280; }}
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    background: transparent;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    overflow: hidden;
  }}
  .wrap {{
    width: 100%;
    border-radius: 14px;
    overflow: hidden;
    border: 1px solid var(--border);
    background: var(--card-bg);
  }}
  .canvas {{
    position: relative;
    width: 100%;
    aspect-ratio: {width} / {height};
    background: linear-gradient(100deg, transparent 20%, var(--sheen) 45%, transparent 70%);
    background-size: 300% 100%;
    animation: shimmer 1.6s ease-in-out infinite;
  }}
  @keyframes shimmer {{
    0% {{ background-position: 130% 0; }}
    100% {{ background-position: -30% 0; }}
  }}
  .glyph {{
    position: absolute;
    inset: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--muted);
    font-size: 12px;
    letter-spacing: 0.1em;
    text-transform: uppercase;
  }}
  .track {{
    position: absolute;
    left: 0; right: 0; bottom: 0;
    height: 2px;
    background: rgba(127, 127, 127, 0.18);
    overflow: hidden;
  }}
  .fill {{
    position: absolute;
    top: 0; bottom: 0;
    width: 40%;
    background: var(--accent);
    animation: slide 1.3s ease-in-out infinite;
  }}
  @keyframes slide {{
    0% {{ left: -40%; }}
    100% {{ left: 100%; }}
  }}
  .bar {{
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    font-size: 12px;
    color: var(--muted);
    border-top: 1px solid var(--border);
  }}
  .meta {{
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
  }}
  .meta strong {{ color: var(--text); font-weight: 600; }}
</style>
</head>
<body>
  <div id="card" class="wrap">
    <div class="canvas">
      <div class="glyph">{width} × {height}</div>
      <div class="track"><div class="fill"></div></div>
    </div>
    <div class="bar">
      <div class="meta" title="{safe_prompt}"><strong>{html.escape(label)}…</strong> · <span id="elapsed">0.0s</span> · {short_prompt}</div>
    </div>
  </div>
  <script>
    const card = document.getElementById('card');
    function reportHeight() {{
      const h = Math.ceil(card.getBoundingClientRect().height) + 4;
      window.parent.postMessage({{ type: 'iframe:height', height: h }}, '*');
    }}
    if (typeof ResizeObserver !== 'undefined') {{
      new ResizeObserver(reportHeight).observe(card);
    }}
    window.addEventListener('resize', reportHeight);
    reportHeight();

    const t0 = performance.now();
    const elapsed = document.getElementById('elapsed');
    setInterval(() => {{
      elapsed.textContent = ((performance.now() - t0) / 1000).toFixed(1) + 's';
    }}, 100);
  </script>
</body>
</html>'''
def _parse_size(size: str) -> tuple[int, int]:
    m = re.match(r"^\s*(\d+)\s*[xX*]\s*(\d+)\s*$", size or "")
    if m:
        return int(m.group(1)), int(m.group(2))
    return 1024, 1024


async def _message_embeds(chat_id: str, message_id: str) -> list:
    """Embeds already rendered on this message (e.g. an earlier image in the turn)."""
    try:
        raw = await _resolve(Chats.get_message_metadata(chat_id, message_id, "embeds"))
    except Exception:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    return raw if isinstance(raw, list) else []


async def _show_embed(
    emitter: Optional[Callable],
    chat_id: Optional[str],
    message_id: Optional[str],
    html_body: str,
    prior: list,
) -> bool:
    """Render html_body as this message's embed right now, ahead of the tool return.

    Open WebUI replaces (not appends) the live embed list on each 'embeds' event, and
    `replace` keeps the stored copy in step so a reload can't show a stale placeholder.
    Returns False if we can't drive embeds this way and the caller should fall back to
    returning the HTMLResponse itself.
    """
    if not (emitter and chat_id and message_id):
        return False
    try:
        await emitter({"type": "embeds", "data": {"embeds": [html_body] + prior, "replace": True}})
        return True
    except Exception:
        return False


async def _clear_embed(emitter, chat_id, message_id, prior: list) -> None:
    """Drop the placeholder without leaving anything behind (used on failure paths)."""
    try:
        if emitter and chat_id and message_id:
            await emitter({"type": "embeds", "data": {"embeds": list(prior), "replace": True}})
    except Exception:
        pass


async def _resolve(value: Any) -> Any:
    """Await `value` if it needs it, otherwise pass it straight through.

    OpenWebUI's model layer went async (Files.* return coroutines), but older
    builds return the record directly. This keeps the tool working on both.
    """
    if inspect.isawaitable(value):
        return await value
    return value


_FILE_ID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _extract_file_id(url: str) -> Optional[str]:
    """Pull a file id out of whatever the model handed us.

    Models pass all three shapes: a bare id, an '/api/v1/files/<id>/content'
    path, or a fully qualified URL with a query string.
    """
    if not url:
        return None
    m = _FILE_ID_RE.search(url)
    return m.group(0) if m else None


async def _load_image_bytes(url: str) -> tuple[bytes, str]:
    """Return (bytes, mime) for a data URI, a file id, or a files-API URL.

    Raises ValueError naming the reason, so edit_image can report what actually
    went wrong instead of a bare "could not load".
    """
    if not url:
        raise ValueError("empty image reference")

    if url.startswith("data:image/"):
        header, _, b64 = url.partition(",")
        mime = header.split(";")[0].replace("data:", "") or "image/png"
        try:
            return base64.b64decode(b64), mime
        except Exception as e:
            raise ValueError(f"undecodable data URI ({e})")

    fid = _extract_file_id(url)
    if not fid:
        raise ValueError(f"no file id found in '{url[:120]}'")

    file_rec = await _resolve(Files.get_file_by_id(fid))
    if not file_rec or not file_rec.path:
        raise ValueError(f"file '{fid}' not found")

    local_path = Storage.get_file(file_rec.path)
    if not local_path or not os.path.exists(local_path):
        raise ValueError(f"stored file '{fid}' is missing on disk")

    with open(local_path, "rb") as f:
        raw = f.read()
    mime = (file_rec.meta or {}).get("content_type") or "image/png"
    return raw, mime


def _find_recent_chat_images(messages: Optional[list], files: Optional[list]) -> list[str]:
    urls: list[str] = []
    for f in files or []:
        if isinstance(f, dict):
            u = f.get("url") or (f.get("file", {}) or {}).get("id")
            if isinstance(u, str):
                if not u.startswith(("http", "/", "data:")):
                    u = f"/api/v1/files/{u}/content"
                urls.append(u)
    for msg in reversed(messages or []):
        if not isinstance(msg, dict):
            continue
        for f in msg.get("files") or []:
            if isinstance(f, dict) and f.get("url"):
                urls.append(f["url"])
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    iu = (part.get("image_url") or {}).get("url")
                    if iu:
                        urls.append(iu)
        if urls:
            break
    # deduplicate preserving order
    seen = set()
    out = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


async def _find_recent_chat_images_async(
    messages: Optional[list],
    files: Optional[list],
    user_id: Optional[str] = None,
    chat_id: Optional[str] = None,
    limit: int = 2,
) -> list[str]:
    """Same as _find_recent_chat_images, plus a fallback to the images this tool
    already placed in this chat when nothing is attached to the current turn."""
    urls = _find_recent_chat_images(messages, files)
    if urls or not user_id:
        return urls[:limit]

    try:
        records = await _resolve(Files.get_files_by_user_id(user_id))
    except Exception:
        return []

    found: list[str] = []
    for rec in sorted(records or [], key=lambda r: getattr(r, "created_at", 0) or 0, reverse=True):
        meta = rec.meta or {}
        if not str(meta.get("content_type") or "").startswith("image/"):
            continue
        if chat_id and meta.get("chat_id") and meta.get("chat_id") != chat_id:
            continue
        found.append(f"/api/v1/files/{rec.id}/content")
        if len(found) >= limit:
            break
    return found


class Tools:
    class Valves(BaseModel):
        IMAGE_API_BASE_URL: str = Field(
            default="http://host.docker.internal:8733/v1",
            description="OpenAI-compatible image backend base URL",
        )
        MODEL_ID: str = Field(
            default="Qwen-Image-2.1-Turbo",
            description="Model name sent to the image backend",
        )
        DEFAULT_SIZE: str = Field(
            default="1024x1024",
            description="Default WIDTHxHEIGHT size",
        )
        TIMEOUT_SECONDS: int = Field(
            default=300,
            description="HTTP timeout per image request in seconds",
        )
        PREVIEW_JPEG_QUALITY: int = Field(
            default=90,
            description="Preview compression quality for inline embed",
        )

    def __init__(self):
        self.valves = self.Valves()

    async def generate_image(
        self,
        prompt: str,
        size: Optional[str] = None,
        __request__: Any = None,
        __user__: Optional[dict] = None,
        __event_emitter__: Optional[Callable] = None,
        __chat_id__: Optional[str] = None,
        __message_id__: Optional[str] = None,
    ) -> Any:
        """
        Generate an image from a detailed text prompt and display it inline right here in the conversation.

        :param prompt: Detailed description of the image to generate.
        :param size: Optional WIDTHxHEIGHT (e.g. '1024x1024', '1280x768', '768x1280'). Omit for default 1024x1024.
        """
        req_size = (size or self.valves.DEFAULT_SIZE).strip()
        if __event_emitter__:
            await __event_emitter__(
                {"type": "status", "data": {"description": f"Generating image ({req_size})...", "done": False}}
            )

        # Put a same-size placeholder on screen immediately, so the chip has
        # something under it while the renderer works.
        pw, ph = _parse_size(req_size)
        prior = await _message_embeds(__chat_id__, __message_id__) if (__chat_id__ and __message_id__) else []
        shown = await _show_embed(
            __event_emitter__,
            __chat_id__,
            __message_id__,
            _build_placeholder_card(pw, ph, prompt, "Generating"),
            prior,
        )

        t0 = time.perf_counter()
        url = f"{self.valves.IMAGE_API_BASE_URL.rstrip('/')}/images/generations"
        payload = {
            "model": self.valves.MODEL_ID,
            "prompt": prompt,
            "size": req_size,
            "n": 1,
        }

        try:
            timeout = aiohttp.ClientTimeout(total=self.valves.TIMEOUT_SECONDS)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, json=payload) as resp:
                    if resp.status >= 400:
                        err_txt = await resp.text()
                        await _clear_embed(__event_emitter__, __chat_id__, __message_id__, prior)
                        if __event_emitter__:
                            await __event_emitter__(
                                {"type": "status", "data": {"description": "Image generation failed", "done": True}}
                            )
                        return json.dumps({"status": "error", "http_status": resp.status, "detail": err_txt[:400]})
                    data = await resp.json()

            b64_png = data["data"][0]["b64_json"]
            png_bytes = base64.b64decode(b64_png)
            elapsed = time.perf_counter() - t0

            file_url = ""
            if __request__ is not None and __user__:
                try:
                    user_obj = UserModel(**__user__)
                    meta = {"prompt": prompt, "model": self.valves.MODEL_ID}
                    if __chat_id__ and __message_id__:
                        meta["chat_id"] = __chat_id__
                        meta["message_id"] = __message_id__
                    _, file_meta = await _resolve(
                        upload_image(__request__, png_bytes, "image/png", meta, user_obj, name="qwen-image")
                    )
                    file_url = str(file_meta.get("url", "")) if isinstance(file_meta, dict) else str(file_meta or "")
                except Exception:
                    file_url = ""

            prev_b64, prev_mime, w, h = _compress_preview(
                png_bytes, max_dim=1280, quality=self.valves.PREVIEW_JPEG_QUALITY
            )
            card_html = _build_inline_card(
                preview_b64=prev_b64,
                preview_mime=prev_mime,
                prompt=prompt,
                width=w,
                height=h,
                elapsed_s=elapsed,
                label="Generated",
            )

            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": f"Image ready ({elapsed:.1f}s)", "done": True}}
                )

            result = {
                "status": "success",
                "message": "The generated image is now displayed inline right where this tool was called. Do not insert markdown image tags or regenerate it unless the user asks.",
                "image_url": file_url,
                "size": f"{w}x{h}",
                "render_seconds": round(elapsed, 2),
            }
            if shown and await _show_embed(__event_emitter__, __chat_id__, __message_id__, card_html, prior):
                return result
            return (
                HTMLResponse(content=card_html, headers={"Content-Disposition": "inline"}),
                result,
            )
        except Exception as e:
            await _clear_embed(__event_emitter__, __chat_id__, __message_id__, prior)
            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": f"Image error: {e}", "done": True}}
                )
            return json.dumps({"status": "error", "error": f"{type(e).__name__}: {e}"})

    async def edit_image(
        self,
        prompt: str,
        image_urls: Optional[List[str]] = None,
        size: Optional[str] = None,
        __request__: Any = None,
        __user__: Optional[dict] = None,
        __event_emitter__: Optional[Callable] = None,
        __chat_id__: Optional[str] = None,
        __message_id__: Optional[str] = None,
        __messages__: Optional[list] = None,
        __files__: Optional[list] = None,
    ) -> Any:
        """
        Edit one or more existing images from the conversation according to a text prompt and display the edited image inline.

        :param prompt: Instructions describing how to edit or combine the reference image(s).
        :param image_urls: Optional list of image URLs (e.g. '/api/v1/files/.../content'). If omitted, uses the most recent image(s) in chat.
        :param size: Optional WIDTHxHEIGHT (e.g. '1024x1024'). Omit for default 1024x1024.
        """
        req_size = (size or self.valves.DEFAULT_SIZE).strip()
        target_urls = [u.strip() for u in (image_urls or []) if isinstance(u, str) and u.strip()]
        if not target_urls:
            target_urls = await _find_recent_chat_images_async(
                __messages__, __files__, (__user__ or {}).get("id"), __chat_id__
            )
        target_urls = target_urls[:4]
        if not target_urls:
            return json.dumps(
                {
                    "status": "error",
                    "error": "No reference image found in chat to edit. Pass image_urls with a file id "
                    "or an '/api/v1/files/<file_id>/content' path.",
                }
            )

        results = await asyncio.gather(*[_load_image_bytes(u) for u in target_urls], return_exceptions=True)
        loaded: list[tuple[bytes, str]] = []
        failures: list[str] = []
        for u, item in zip(target_urls, results):
            if isinstance(item, BaseException):
                failures.append(f"{u} -> {item}")
            else:
                loaded.append(item)
        if not loaded:
            return json.dumps(
                {
                    "status": "error",
                    "error": "Could not load reference image(s): " + " | ".join(failures)[:400],
                }
            )

        if __event_emitter__:
            await __event_emitter__(
                {"type": "status", "data": {"description": f"Editing image ({req_size})...", "done": False}}
            )

        # Same-size placeholder while the renderer works; see generate_image.
        pw, ph = _parse_size(req_size)
        prior = await _message_embeds(__chat_id__, __message_id__) if (__chat_id__ and __message_id__) else []
        shown = await _show_embed(
            __event_emitter__,
            __chat_id__,
            __message_id__,
            _build_placeholder_card(pw, ph, prompt, "Editing"),
            prior,
        )

        t0 = time.perf_counter()
        url = f"{self.valves.IMAGE_API_BASE_URL.rstrip('/')}/images/edits"

        try:
            form = aiohttp.FormData()
            form.add_field("model", self.valves.MODEL_ID)
            form.add_field("prompt", prompt)
            form.add_field("size", req_size)
            form.add_field("n", "1")
            for idx, (raw, mime) in enumerate(loaded):
                ext = "png" if "png" in mime else "jpg"
                form.add_field("image[]", raw, filename=f"ref_{idx}.{ext}", content_type=mime)

            timeout = aiohttp.ClientTimeout(total=self.valves.TIMEOUT_SECONDS)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, data=form) as resp:
                    if resp.status >= 400:
                        err_txt = await resp.text()
                        await _clear_embed(__event_emitter__, __chat_id__, __message_id__, prior)
                        if __event_emitter__:
                            await __event_emitter__(
                                {"type": "status", "data": {"description": "Image edit failed", "done": True}}
                            )
                        return json.dumps({"status": "error", "http_status": resp.status, "detail": err_txt[:400]})
                    data = await resp.json()

            b64_png = data["data"][0]["b64_json"]
            png_bytes = base64.b64decode(b64_png)
            elapsed = time.perf_counter() - t0

            file_url = ""
            if __request__ is not None and __user__:
                try:
                    user_obj = UserModel(**__user__)
                    meta = {"prompt": prompt, "model": self.valves.MODEL_ID, "edited_from": target_urls}
                    if __chat_id__ and __message_id__:
                        meta["chat_id"] = __chat_id__
                        meta["message_id"] = __message_id__
                    _, file_meta = await _resolve(
                        upload_image(__request__, png_bytes, "image/png", meta, user_obj, name="qwen-image-edit")
                    )
                    file_url = str(file_meta.get("url", "")) if isinstance(file_meta, dict) else str(file_meta or "")
                except Exception:
                    file_url = ""

            prev_b64, prev_mime, w, h = _compress_preview(
                png_bytes, max_dim=1280, quality=self.valves.PREVIEW_JPEG_QUALITY
            )
            card_html = _build_inline_card(
                preview_b64=prev_b64,
                preview_mime=prev_mime,
                prompt=prompt,
                width=w,
                height=h,
                elapsed_s=elapsed,
                label="Edited",
            )

            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": f"Edited image ready ({elapsed:.1f}s)", "done": True}}
                )

            result = {
                "status": "success",
                "message": "The edited image is now displayed inline right where this tool was called. Do not insert markdown image tags or regenerate it unless the user asks.",
                "image_url": file_url,
                "size": f"{w}x{h}",
                "render_seconds": round(elapsed, 2),
            }
            if shown and await _show_embed(__event_emitter__, __chat_id__, __message_id__, card_html, prior):
                return result
            return (
                HTMLResponse(content=card_html, headers={"Content-Disposition": "inline"}),
                result,
            )
        except Exception as e:
            await _clear_embed(__event_emitter__, __chat_id__, __message_id__, prior)
            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": f"Image edit error: {e}", "done": True}}
                )
            return json.dumps({"status": "error", "error": f"{type(e).__name__}: {e}"})
