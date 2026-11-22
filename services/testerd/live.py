"""Live view (FR-10.4) and frame scrubber (FR-10.2) over adb.

The page polls a JPEG of the latest captured frame and a small JSON history; the slider walks the
ring buffer. Clicking the image sends a tap, so the view is also an input surface. This is a local
HTTP server, not a cloud stream: frames come from `screencap` at the measured adb rate (~3.7 fps on
BlueStacks), are scaled to 480 px for the page, and never leave the machine.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from urllib.parse import parse_qs, urlparse

from PIL import Image

from .device.adb_device import AdbDevice, AdbFramePump
from .device.frames import Frame, FrameRingBuffer

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>GameTester live</title>
<style>
body{margin:0;background:#0f1115;color:#e6e9ef;font:14px/1.4 system-ui,sans-serif}
header{padding:10px 14px;border-bottom:1px solid #252a34;display:flex;gap:18px;align-items:baseline}
h1{font-size:15px;margin:0;font-weight:600}
#stats{color:#8b93a5;font-size:12px}
main{padding:14px;display:grid;grid-template-columns:minmax(300px,480px) 280px;gap:16px}
img{width:100%;border:1px solid #2a3140;border-radius:6px;cursor:crosshair;background:#000}
input[type=range]{width:100%}
aside{background:#161a22;border:1px solid #252a34;border-radius:6px;padding:10px}
button{background:#1d57d8;border:0;color:#fff;padding:6px 10px;border-radius:4px;cursor:pointer}
code{color:#9ad}
</style></head><body>
<header><h1>GameTester live</h1><span id=stats>connecting…</span></header>
<main>
 <div><img id=frame alt="latest frame"><input id=slider type=range min=0 max=0 value=0>
   <p id=where style="color:#8b93a5;font-size:12px"></p></div>
 <aside>
  <p><strong>Target</strong><br><code id=serial></code></p>
  <p><strong>Tap</strong><br>Click the frame to send a tap at that point.</p>
  <p><button id=latest>Back to live</button></p>
  <p id=note style="color:#8b93a5;font-size:12px"></p>
 </aside>
</main>
<script>
const frame=document.getElementById('frame'),slider=document.getElementById('slider'),
      stats=document.getElementById('stats'),where=document.getElementById('where'),
      note=document.getElementById('note');
let history=[],pinned=false;
async function refresh(){
  try{
    const [h,s]=await Promise.all([fetch('/history.json').then(r=>r.json()),fetch('/stats.json').then(r=>r.json())]);
    history=h.frames;stats.textContent=`${s.fps.toFixed(2)} fps · ${s.frames} frame(s) · ${s.width}x${s.height}`;
    document.getElementById('serial').textContent=s.serial;
    if(!pinned){slider.max=Math.max(0,history.length-1);slider.value=slider.max;}
    load();
  }catch(e){stats.textContent='offline';}
}
function load(){
  const index=parseInt(slider.value,10);
  const item=history[index];
  frame.src=`/frame.jpg?index=${item?item.index:'latest'}&t=${Date.now()}`;
  where.textContent=item?`frame ${item.index} · ${new Date(item.epoch_ms).toLocaleTimeString()} · ${item.age_s.toFixed(1)} s ago`:'live';
}
slider.addEventListener('input',()=>{pinned=true;load();});
document.getElementById('latest').addEventListener('click',()=>{pinned=false;refresh();});
frame.addEventListener('click',async ev=>{
  const rect=frame.getBoundingClientRect();
  const fx=(ev.clientX-rect.left)/rect.width, fy=(ev.clientY-rect.top)/rect.height;
  const r=await fetch('/tap',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({fx,fy})});
  note.textContent=r.ok?'tap sent':'tap failed';
});
refresh();setInterval(refresh,1000);
</script></body></html>"""


class LiveSession:
    def __init__(self, device: AdbDevice, *, capacity: int = 48, page_width: int = 480) -> None:
        self.device = device
        self.buffer = FrameRingBuffer(capacity=capacity)
        self.pump = AdbFramePump(device, self.buffer)
        self.page_width = int(page_width)
        self._screen = None

    def screen(self):
        if self._screen is None:
            self._screen = self.device.screen_size()
        return self._screen

    def start(self) -> "LiveSession":
        self.pump.start()
        return self

    def stop(self) -> None:
        self.pump.stop()

    def _frame(self, index: int | None) -> Frame | None:
        if index is None:
            return self.buffer.latest()
        return self.buffer.get(index)

    def frame_jpeg(self, index: int | None, quality: int = 70) -> bytes | None:
        frame = self._frame(index)
        if frame is None:
            return None
        image = Image.fromarray(frame.pixels[..., :3], "RGB")
        if image.width > self.page_width:
            image = image.resize(
                (self.page_width, round(image.height * self.page_width / image.width)),
                Image.BILINEAR,
            )
        out = BytesIO()
        image.save(out, "JPEG", quality=quality)
        return out.getvalue()

    def history(self) -> list[dict]:
        import time

        now = time.monotonic()
        return [
            {
                "index": frame.index,
                "epoch_ms": round(frame.received_epoch_ms or frame.timestamp_ms, 1),
                "age_s": round(max(0.0, now - frame.received_monotonic), 2),
            }
            for frame in self.buffer.frames()
        ]

    def stats(self) -> dict:
        screen = self.screen()
        return {
            "serial": self.device.serial,
            **self.pump.as_dict(),
            "width": screen.width,
            "height": screen.height,
            "buffered": len(self.buffer.frames()),
        }

    def tap_fraction(self, fx: float, fy: float) -> tuple[int, int]:
        screen = self.screen()
        x = max(0, min(screen.width - 1, int(fx * screen.width)))
        y = max(0, min(screen.height - 1, int(fy * screen.height)))
        self.device.tap(x, y)
        return x, y



class LiveServer:
    """Threaded local server; one session per target, one handler class per server."""

    def __init__(self, session: LiveSession, *, host: str = "127.0.0.1", port: int = 8770) -> None:
        self.session = session
        self.host = host
        self.port = int(port)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        host, port = (self._server.server_address if self._server else (self.host, self.port))
        return f"http://{host}:{port}/"

    def start(self) -> "LiveServer":
        session = self.session

        class Handler(_LiveHandler):
            pass

        Handler.session = session
        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="gametester-live", daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread:
            self._thread.join(5.0)
            self._thread = None


class _LiveHandler(BaseHTTPRequestHandler):
    session: LiveSession

    def log_message(self, *_args) -> None:  # no per-request noise
        pass

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload, status: int = 200) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return
        if parsed.path == "/stats.json":
            try:
                self._json(self.session.stats())
            except OSError as exc:
                self._json({"error": str(exc)}, 503)
            return
        if parsed.path == "/history.json":
            self._json({"frames": self.session.history()})
            return
        if parsed.path == "/frame.jpg":
            query = parse_qs(parsed.query)
            raw = (query.get("index") or ["latest"])[0]
            index = None if raw in ("", "latest") else int(raw)
            jpeg = self.session.frame_jpeg(index)
            if jpeg is None:
                self._send(404, b"no frame yet", "text/plain")
                return
            self._send(200, jpeg, "image/jpeg")
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/tap":
            self._send(404, b"not found", "text/plain")
            return
        length = int(self.headers.get("content-length", "0"))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            x, y = self.session.tap_fraction(float(payload["fx"]), float(payload["fy"]))
        except (KeyError, ValueError, TypeError, json.JSONDecodeError, OSError) as exc:
            self._json({"error": str(exc)}, 400)
            return
        self._json({"ok": True, "x": x, "y": y})
