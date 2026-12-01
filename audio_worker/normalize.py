import asyncio


async def normalize_audio(source, output):
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-loglevel", "error",
        "-protocol_whitelist", "file,pipe", "-i", str(source), "-vn",
        "-af", "highpass=f=60,atempo=0.85,volume=5dB,alimiter=limit=0.95:level=0:latency=1,apad=pad_dur=1",
        "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "96k",
        str(output), stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        return await asyncio.wait_for(process.wait(), 30)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
