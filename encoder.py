# SPDX-License-Identifier: AGPL-3.0-or-later
"""Video: cut the h264 pipe into access units, run ffmpeg, feed the viewers."""

from __future__ import annotations

import asyncio
import sys
import time

from settings import CFG, NO_WINDOW, PRESETS


class Framer:
    """Cuts the h264 pipe into access units.

    ffmpeg writes one AUD before every frame, so a new frame starts at an AUD
    that follows slice data. SPS/PPS are remembered and glued to later IDRs,
    otherwise a viewer that connects late cannot decode.
    """

    LIMIT = 8 * 1024 * 1024

    def __init__(self) -> None:
        self.buf = bytearray()
        self.sps = self.pps = b""

    @staticmethod
    def _nals(buf: bytearray) -> list[tuple[int, int]]:
        found, i = [], 0
        while True:
            j = buf.find(b"\x00\x00\x01", i)
            if j < 0 or j + 3 >= len(buf):
                return found
            found.append((j, buf[j + 3] & 0x1F))
            i = j + 3

    def feed(self, data: bytes) -> list[tuple[bytes, bool]]:
        self.buf += data
        if len(self.buf) > self.LIMIT:
            print("[enc] framer overflow, resync", file=sys.stderr)
            self.buf.clear()
            return []

        nals = self._nals(self.buf)
        units: list[tuple[bytes, bool]] = []
        start, has_slice = 0, False
        for idx, (pos, kind) in enumerate(nals[:-1]):     # last NAL may be partial
            if kind == 9 and has_slice:
                units.append(self._seal(bytes(self.buf[start:pos])))
                start, has_slice = pos, False
                continue
            has_slice = has_slice or kind in (1, 5)
            if kind in (7, 8):
                end = nals[idx + 1][0] if idx + 1 < len(nals) else len(self.buf)
                if kind == 7:
                    self.sps = bytes(self.buf[pos:end])
                else:
                    self.pps = bytes(self.buf[pos:end])
        del self.buf[:start]
        return units

    def _seal(self, chunk: bytes) -> tuple[bytes, bool]:
        has_idr = has_sps = False
        i = 0
        while True:
            j = chunk.find(b"\x00\x00\x01", i)
            if j < 0 or j + 3 >= len(chunk):
                break
            kind = chunk[j + 3] & 0x1F
            has_idr = has_idr or kind == 5
            has_sps = has_sps or kind == 7
            i = j + 3
        if has_idr and not has_sps and self.sps and self.pps:
            chunk = self.sps + self.pps + chunk
        return chunk, has_idr

    def drain(self) -> list[tuple[bytes, bool]]:
        if not self.buf:
            return []
        chunk = bytes(self.buf)
        self.buf = bytearray()
        return [self._seal(chunk)]


def encoder_cmd(kind: str, preset: str, monitor: int) -> list[str]:
    width, fps, bitrate = PRESETS[preset]
    source = f"ddagrab=output_idx={monitor}:framerate={fps}:draw_mouse=0:dup_frames=0"
    vf = "hwdownload,format=bgra"
    if width < 1920:
        vf += f",scale={width}:-2:flags=fast_bilinear"
    rate = ["-b:v", bitrate, "-maxrate", bitrate, "-bufsize", "1M", "-g", str(fps), "-bf", "0"]
    if kind == "amf":
        codec = ["-c:v", "h264_amf", "-usage", "lowlatency", "-quality", "speed",
                 "-rc", "cbr", *rate, "-profile:v", "main", "-latency", "1"]
    elif kind == "nvenc":
        codec = ["-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ll", "-rc", "cbr",
                 *rate, "-profile:v", "main", "-delay", "0", "-zerolatency", "1"]
    elif kind == "qsv":
        codec = ["-c:v", "h264_qsv", "-preset", "veryfast", "-look_ahead", "0",
                 "-async_depth", "1", *rate, "-profile:v", "main"]
    else:
        codec = ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                 "-profile:v", "main", *rate,
                 "-x264-params", f"aud=1:keyint={fps}:bframes=0:scenecut=0"]
    return [CFG["ffmpeg"], "-hide_banner", "-loglevel", "warning",
            "-f", "lavfi", "-i", source, "-vf", vf, *codec, "-f", "h264", "pipe:1"]


def encoder_order() -> list[str]:
    """`encoder`: auto | amf | nvenc | qsv | x264.

    "auto" walks the hardware encoders and keeps the first one that survives.
    """
    want = str(CFG.get("encoder", "auto")).lower()
    if want in ("amf", "nvenc", "qsv", "x264"):
        return [want] if want == "x264" else [want, "x264"]
    return ["nvenc", "qsv", "amf", "x264"]


class Hub:
    """Viewers, the GOP cache between them, and the encoder they share.

    A GOP cache means a new viewer starts decoding at the last keyframe instead
    of waiting for the next one (or, worse, restarting ffmpeg).
    """

    GOP_LIMIT = 120          # access units kept, ~4 s at 30 fps

    def __init__(self) -> None:
        self.clients: dict = {}
        self.preset = str(CFG.get("preset", "hd"))
        self.monitor = int(CFG.get("monitor", 0))
        self.kind = str(CFG.get("encoder", "auto"))
        self.frames = 0
        self.key_at = 0.0
        self.gop: list[tuple[bytes, bool]] = []
        self.task: asyncio.Task | None = None
        self.idle: asyncio.Task | None = None

    def info(self) -> dict:
        return {"preset": self.preset, "monitor": self.monitor,
                "fps": PRESETS[self.preset][1], "encoder": self.kind}

    async def push(self, unit: tuple[bytes, bool]) -> None:
        data, key = unit
        self.frames += 1
        if key:
            self.key_at = time.monotonic()
            self.gop = [unit]                     # a new GOP starts here
        elif self.gop:
            self.gop.append(unit)
            if len(self.gop) > self.GOP_LIMIT:
                self.gop.pop(0)
        payload = bytes([int(key)]) + data
        for ws in list(self.clients):
            try:
                await ws.send_bytes(payload)
            except Exception:  # noqa: BLE001
                self.clients.pop(ws, None)

    async def catch_up(self, ws) -> None:
        """Replay the current GOP so the viewer has a picture immediately."""
        for data, key in list(self.gop):
            await ws.send_bytes(bytes([int(key)]) + data)

    async def broadcast(self, msg: dict) -> None:
        import json
        text = json.dumps(msg)
        for ws in list(self.clients):
            try:
                await ws.send_str(text)
            except Exception:  # noqa: BLE001
                self.clients.pop(ws, None)

    def start(self) -> None:
        if self.idle and not self.idle.done():
            self.idle.cancel()
            self.idle = None
        if not (self.task and not self.task.done()):
            self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task, self.task = self.task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def restart(self) -> None:
        await self.stop()
        if self.clients:
            self.start()

    def schedule_idle(self) -> None:
        # Nothing to encode when nobody watches: stop after idle_stop seconds.
        if self.idle and not self.idle.done():
            self.idle.cancel()

        async def later() -> None:
            try:
                await asyncio.sleep(float(CFG.get("idle_stop", 12)))
            except asyncio.CancelledError:
                return
            if not self.clients:
                print("[enc] idle, stopped", flush=True)
                await self.stop()

        self.idle = asyncio.create_task(later())

    async def _run(self) -> None:
        order = encoder_order()
        attempt = 0
        while True:
            kind = order[min(attempt, len(order) - 1)]
            started = time.monotonic()
            print(f"[enc] {kind} mon={self.monitor} {PRESETS[self.preset]}", flush=True)
            proc = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    *encoder_cmd(kind, self.preset, self.monitor),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    stdin=asyncio.subprocess.DEVNULL, creationflags=NO_WINDOW)
                self.kind = kind
                self.gop = []
                framer = Framer()
                pump = asyncio.create_task(_drain(proc))
                while True:
                    chunk = await proc.stdout.read(65536)
                    if not chunk:
                        break
                    for unit in framer.feed(chunk):
                        await self.push(unit)
                for unit in framer.drain():
                    await self.push(unit)
                pump.cancel()
                await proc.wait()
            except asyncio.CancelledError:
                if proc and proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                raise
            except Exception as exc:  # noqa: BLE001
                print(f"[enc] {kind} died: {exc}", file=sys.stderr)
            # A healthy encoder runs for minutes; a fast death means this GPU
            # cannot do it, so step down the ladder.
            if time.monotonic() - started > 20:
                attempt = 0
            else:
                attempt += 1
            await asyncio.sleep(1.0)


async def _drain(proc) -> None:
    while True:
        line = await proc.stderr.readline()
        if not line:
            return
        print(f"[ffmpeg] {line.decode('utf-8', 'replace').rstrip()}", file=sys.stderr, flush=True)


HUB = Hub()
