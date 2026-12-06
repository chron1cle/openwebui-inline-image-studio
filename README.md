# Inline Image Studio

An [Open WebUI](https://openwebui.com) **tool** that generates and edits images from a local
OpenAI-compatible image backend and renders the result **inline, right where the tool chip
appeared in the chat** — no separate gallery, no markdown image tags for the model to remember.

While the render is running the chip shows a live status line (`Generating image (1024x1024)...`)
**and a placeholder card of the exact size the finished image will be** — shimmering canvas, the
requested dimensions, a ticking elapsed timer — so nothing jumps when the image lands. The finished
card then carries the image, its prompt, dimensions and render time, plus **Expand / Save / Full
PNG** actions.

```
┌ Inline Image Studio ─ generate_image ─────────────┐
│  [ image ]                                        │
│  Generated · 1024×1024 · 41.2s · a spoon…  [Expand][Save][Full PNG]
└───────────────────────────────────────────────────┘
```

## How it works

The tool returns an `(HTMLResponse, dict)` tuple. Open WebUI renders the HTML response as the
sandboxed iframe behind the tool chip, and hands the small JSON dict back to the model. The
`message` field in that dict tells the model the image is already on screen, so it stops trying to
paste `![](...)` tags into its answer.

To show progress *before* the tool returns, the tool emits its own `embeds` event
(`{"type": "embeds", "data": {"embeds": [...], "replace": true}}`) with the placeholder, then emits
the finished card the same way and returns only the JSON dict. `replace: true` matters: Open WebUI
replaces the live embed list on every event but *appends* to the stored copy, so without it a
reloaded chat would keep a shimmering placeholder next to the real image. If no event emitter is
available (tool called outside a chat), the tool falls back to the plain `HTMLResponse` return.

The full-resolution PNG is uploaded through Open WebUI's own `upload_image()` so it lands in the
normal file store and gets a `/api/v1/files/<id>/content` URL; the inline preview is a downscaled
JPEG/WebP so the chip stays light.

## Requirements

- Open WebUI with **Tools** enabled (`ENABLE_TOOLS=true`, on by default).
- Any OpenAI-compatible image backend reachable from the Open WebUI container:
  - `POST {base}/images/generations` — JSON `{model, prompt, size, n}`, replies `data[0].b64_json`
  - `POST {base}/images/edits` — `multipart/form-data` with `prompt`, `size`, `n`, and one or more
    `image[]` file parts (a legacy single `image` part also works)

This is what [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp)'s `sd-server`
exposes, e.g. serving `Qwen-Image-2.1-Turbo`:

```bash
sd-server --listen-port 8733 \
  --diffusion-model qwen-image-2.1-turbo-Q6_K_XL.gguf \
  --vae qwen_image_2.1_vae_bf16.safetensors \
  --llm Qwen3-VL-8B-Instruct-UD-Q4_K_XL.gguf --llm_vision mmproj-BF16.gguf \
  --steps 8 --cfg-scale 1.0 --sampling-method euler --sigmas qwen-image-2.1-turbo
```

## Install

1. In Open WebUI: **Admin Panel → Tools → Create Tool** (or the `+` on an existing tool).
2. Paste the contents of [`inline_image_studio.py`](inline_image_studio.py) and **Save**.
3. Open the tool's **⚙ Valves** and point `IMAGE_API_BASE_URL` at your backend.
4. Make the tool available to the models that should be able to draw (model edit screen → Tools).

When Open WebUI runs in Docker and the image backend runs on the Docker host, use
`http://host.docker.internal:8733/v1` as the base URL (and add that origin to the backend's
`--cors-origins` if it enforces CORS).

## Valves

| Valve | Default | Meaning |
| --- | --- | --- |
| `IMAGE_API_BASE_URL` | `http://host.docker.internal:8733/v1` | OpenAI-compatible image backend base URL |
| `MODEL_ID` | `Qwen-Image-2.1-Turbo` | Model name sent to the backend |
| `DEFAULT_SIZE` | `1024x1024` | Size used when the model omits one |
| `TIMEOUT_SECONDS` | `300` | Per-request HTTP timeout |
| `PREVIEW_WIDTH_PX` | `480` | Default inline card width (click to expand) |
| `PREVIEW_JPEG_QUALITY` | `90` | Preview compression quality for the inline embed |

## Tools exposed to the model

- `generate_image(prompt, size?)`
- `edit_image(prompt, image_urls?, size?)` — `image_urls` accepts a bare file id, an
  `/api/v1/files/<id>/content` path, a full URL, or a `data:image/...` URI. Omit it and the tool
  falls back to the images attached to the turn, then to the most recent images this tool placed
  in the current chat.

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| `Could not load reference image(s): ... -> file '<id>' not found` | The file id in `image_urls` doesn't exist (or belongs to a purged upload). Re-attach the image or pass a current id. |
| `'coroutine' object has no attribute 'path'` | Pre-1.1.0 bug: `Files.get_file_by_id` is async on current Open WebUI. Update the tool code. |
| `Image generation failed` with an `http_status` | The backend rejected the request — check `IMAGE_API_BASE_URL`, `MODEL_ID`, and that the size is supported. |
| Chip shows the image but **Full PNG** 404s | The upload step failed (storage/permissions); the inline preview still works. |

## Changelog

### 1.2.0

- **Same-size placeholder while rendering.** `generate_image` and `edit_image` now put a shimmering
  card on screen immediately, at the requested size's aspect ratio and the preview width, with a
  ticking elapsed timer. The finished image swaps into that exact spot instead of the chat sitting
  on an "Exploring generate_image" chip with nothing under it for a minute.
- The placeholder is cleared on every failure path, so a failed render never leaves a stuck
  shimmering box behind.
- Embeds are emitted with `replace: true` so a page reload can't show a placeholder alongside the
  finished image.

### 1.1.0

- **Fix `edit_image` failing on current Open WebUI.** `Files.get_file_by_id()` became async, so the
  un-awaited call returned a coroutine and every edit died with
  `'coroutine' object has no attribute 'path'` before reaching the backend. `_load_image_bytes()` is
  now async, and a small `_resolve()` helper keeps the tool working on both sync and async model
  layers.
- `image_urls` now accepts bare file ids and fully qualified URLs, not just `/api/v1/files/...` paths.
- Reference images load concurrently, and failures report the reason per URL instead of a bare list.
- `edit_image` can find a reference on its own from recent images in the current chat.
- Errors returned to the model now name the exception type.

### 1.0.0

Initial release: inline generation and editing cards, preview compression, full-PNG upload.

## License

MIT — see [LICENSE](LICENSE).
