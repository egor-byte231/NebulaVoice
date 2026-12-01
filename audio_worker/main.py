import asyncio
import hmac
import os
import tempfile
from pathlib import Path

from aiohttp import web

from normalize import normalize_audio

MAX_INPUT = 20 * 1024 * 1024


def create_app(secret):
    slots = asyncio.Semaphore(1)
    expected = ("Bearer " + secret).encode()

    async def health(request):
        return web.json_response({"ready": True})

    async def process(request):
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected):
            raise web.HTTPUnauthorized()
        if slots.locked():
            raise web.HTTPServiceUnavailable()
        async with slots:
            payload = await request.read()
            if not payload:
                raise web.HTTPBadRequest()
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source"
                output = Path(directory) / "normalized.ogg"
                source.write_bytes(payload)
                try:
                    code = await normalize_audio(source, output)
                except asyncio.TimeoutError:
                    raise web.HTTPGatewayTimeout() from None
                if code or not output.is_file() or not output.stat().st_size:
                    raise web.HTTPUnprocessableEntity()
                return web.Response(body=output.read_bytes(), content_type="audio/ogg")

    app = web.Application(client_max_size=MAX_INPUT)
    app.router.add_get("/health", health)
    app.router.add_post("/normalize", process)
    return app


if __name__ == "__main__":
    secret = os.environ.get("AUDIO_WORKER_SECRET")
    if not secret:
        raise SystemExit("Set AUDIO_WORKER_SECRET")
    web.run_app(create_app(secret), host="0.0.0.0", port=8080, handler_cancellation=True)
