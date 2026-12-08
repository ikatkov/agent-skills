"""Static server with HTTP Range support (iOS Safari will not play/seek audio without it;
python -m http.server lacks it).

Usage: python3 -I serve.py SITE_DIR [PORT]     PORT defaults to $PASEO_PORT, then 8765.
Bind addresses come from $BIND (comma-separated), default 127.0.0.1. To reach it from the user's
phone over Tailscale without exposing it elsewhere: BIND=127.0.0.1,$(tailscale ip -4)
"""
import http.server, os, re, sys
from functools import partial
from pathlib import Path



class RangeHandler(http.server.SimpleHTTPRequestHandler):
    def send_head(self):
        rng = self.headers.get("Range")
        path = Path(self.translate_path(self.path))
        if not rng or not path.is_file():
            return super().send_head()
        m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
        size = path.stat().st_size
        if not m:
            self.send_error(416); return None
        start_s, end_s = m.groups()
        if start_s:
            start, end = int(start_s), int(end_s) if end_s else size - 1
        else:  # suffix range: last N bytes
            start, end = max(0, size - int(end_s)), size - 1
        end = min(end, size - 1)
        if start > end:
            self.send_response(416); self.send_header("Content-Range", f"bytes */{size}"); self.end_headers()
            return None
        f = open(path, "rb"); f.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self._remaining = end - start + 1
        return f

    def copyfile(self, source, outputfile):
        remaining = getattr(self, "_remaining", None)
        if remaining is None:
            return super().copyfile(source, outputfile)
        while remaining > 0:
            buf = source.read(min(64 * 1024, remaining))
            if not buf:
                break
            outputfile.write(buf); remaining -= len(buf)
        self._remaining = None

    def end_headers(self):
        if not self.headers.get("Range"):
            self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def main():
    import threading
    if len(sys.argv) < 2 or not Path(sys.argv[1]).is_dir():
        sys.exit(__doc__)
    site = Path(sys.argv[1]).resolve()
    port = int(sys.argv[2]) if len(sys.argv) > 2 else int(os.environ.get("PASEO_PORT", 8765))
    # BIND: comma-separated addresses, e.g. "127.0.0.1,100.x.y.z" (localhost + tailnet only).
    hosts = [h.strip() for h in os.environ.get("BIND", "127.0.0.1").split(",") if h.strip()]
    handler = partial(RangeHandler, directory=str(site))
    servers = [http.server.ThreadingHTTPServer((h, port), handler) for h in hosts]
    pidfile = site.parent / "serve.pid"   # outside the served dir
    pidfile.write_text(str(os.getpid()))  # stop with: kill "$(cat <SITE_DIR>/../serve.pid)"
    for h in hosts:
        print(f"Serving {site} on http://{h}:{port}  (pid {os.getpid()}, stop: kill $(cat {pidfile}))", flush=True)
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    servers[0].serve_forever()


if __name__ == "__main__":
    main()
