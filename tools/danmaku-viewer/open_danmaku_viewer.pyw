"""Zero-window launcher that opens a local danmaku XML in Microsoft Edge using danmaku_viewer.html
and provides a lightweight local bridge to seek/open matching videos in MPV."""
import ctypes
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser

VIDEO_EXTS = (".mp4", ".flv", ".mkv", ".ts", ".m4s")
def find_mpv_exe() -> str:
    for var in ("BLREC_MPV_PATH", "MPV_PATH"):
        env_path = os.environ.get(var, "").strip().strip('"')
        if env_path and os.path.isfile(env_path):
            return env_path
    found = shutil.which("mpv")
    if found and os.path.isfile(found):
        return found
    return ""


def find_matching_video(xml_path: str) -> str:
    stem, _ = os.path.splitext(xml_path)
    for ext in VIDEO_EXTS:
        cand = stem + ext
        if os.path.isfile(cand):
            return cand
    # Also check compressed naming like "<stem> cmp.mp4"
    for suffix in (" cmp", "_cmp", "-cmp"):
        for ext in VIDEO_EXTS:
            cand = stem + suffix + ext
            if os.path.isfile(cand):
                return cand
    return ""


def open_in_edge(url: str) -> None:
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for exe in candidates:
        if exe and os.path.isfile(exe):
            subprocess.Popen([exe, url])
            return
    webbrowser.open(url)


class MpvController:
    def __init__(self, mpv_exe: str, pipe_name: str) -> None:
        self.mpv_exe = mpv_exe
        self.pipe_name = pipe_name
        self.lock = threading.Lock()
        self.proc = None
        self.loaded_video = ""

    def _pipe_exists(self) -> bool:
        if os.name != "nt":
            return os.path.exists(self.pipe_name)
        try:
            # WaitNamedPipeW returns non-zero if a pipe instance is available
            res = ctypes.windll.kernel32.WaitNamedPipeW(self.pipe_name, 150)
            return bool(res)
        except Exception:
            return False

    def _send_ipc(self, payload: dict) -> bool:
        if not self._pipe_exists():
            return False
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with open(self.pipe_name, "w+b", buffering=0) as f:
                f.write(raw)
                f.flush()
            return True
        except OSError:
            return False

    def _is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def seek(self, seconds: float, video_path: str) -> tuple[bool, str]:
        sec = max(0.0, float(seconds))
        vpath = os.path.abspath(video_path.strip().strip('"')) if video_path and video_path.strip() else ""
        if not vpath or not os.path.isfile(vpath):
            return False, "找不到對應的影片檔，請在頁面上方手動指定影片路徑。"
        if not self.mpv_exe or not os.path.isfile(self.mpv_exe):
            return False, "找不到 mpv.exe（請將 mpv 加入系統 PATH，或設定環境變數 BLREC_MPV_PATH / MPV_PATH）。"

        with self.lock:
            same_video = bool(
                self.loaded_video and os.path.normcase(self.loaded_video) == os.path.normcase(vpath)
            )
            if self._is_running() and same_video:
                if self._send_ipc({"command": ["seek", sec, "absolute", "exact"]}):
                    return True, f"MPV 已跳轉至 {sec:.1f} 秒"
            elif self._is_running() and not same_video:
                # Switch file in running MPV instance, then seek
                if self._send_ipc({"command": ["loadfile", vpath, "replace"]}):
                    self.loaded_video = vpath
                    time.sleep(0.25)
                    self._send_ipc({"command": ["seek", sec, "absolute", "exact"]})
                    return True, f"MPV 已切換影片並跳轉至 {sec:.1f} 秒"

            # Launch a new MPV instance with IPC server enabled
            cmd = [
                self.mpv_exe,
                f"--input-ipc-server={self.pipe_name}",
                f"--start={sec:.3f}",
                "--force-window=yes",
                "--keep-open=yes",
                vpath,
            ]
            try:
                self.proc = subprocess.Popen(cmd, cwd=os.path.dirname(self.mpv_exe))
                self.loaded_video = vpath
                return True, f"已啟動 MPV 並跳轉至 {sec:.1f} 秒"
            except OSError as exc:
                return False, f"啟動 MPV 失敗：{exc}"


def main() -> None:
    tool_dir = os.path.dirname(os.path.abspath(__file__))
    viewer_path = os.path.join(tool_dir, "danmaku_viewer.html")

    if len(sys.argv) < 2 or not os.path.isfile(sys.argv[1]):
        open_in_edge("file:///" + viewer_path.replace("\\", "/"))
        return

    xml_path = os.path.abspath(sys.argv[1])
    xml_name = os.path.basename(xml_path)
    default_video = find_matching_video(xml_path)
    mpv_exe = find_mpv_exe()

    last_activity = [time.monotonic()]
    shutdown_event = threading.Event()
    controller_box: list[MpvController] = []

    def touch() -> None:
        last_activity[0] = time.monotonic()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_json(self, code: int, obj: dict) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            touch()
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                data = open(viewer_path, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            elif path == "/meta.json":
                self._send_json(
                    200,
                    {
                        "name": xml_name,
                        "xml_path": xml_path,
                        "video_path": default_video,
                        "mpv_ready": bool(mpv_exe),
                        "mpv_path": mpv_exe,
                        "bridge": True,
                    },
                )
            elif path == "/file.xml":
                size = os.path.getsize(xml_path)
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(size))
                self.end_headers()
                with open(xml_path, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, length=1024 * 1024)
            elif path == "/ping":
                self._send_json(200, {"ok": True})
            else:
                self.send_error(404)

        def do_POST(self):
            touch()
            path = self.path.split("?", 1)[0]
            if path == "/shutdown":
                self._send_json(200, {"ok": True})
                shutdown_event.set()
                return
            if path == "/mpv/seek":
                try:
                    length = int(self.headers.get("Content-Length") or "0")
                    body = self.rfile.read(length) if length > 0 else b"{}"
                    req = json.loads(body.decode("utf-8"))
                except Exception:
                    self._send_json(400, {"ok": False, "error": "無效的請求格式"})
                    return
                sec = req.get("seconds", 0)
                vpath = req.get("video_path") or default_video
                ok, msg = controller_box[0].seek(sec, vpath)
                self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                return
            self.send_error(404)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    pipe_name = rf"\\.\pipe\blrec-danmaku-mpv-{os.getpid()}-{port}"
    controller_box.append(MpvController(mpv_exe, pipe_name))

    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    open_in_edge(f"http://127.0.0.1:{port}/?autoload=1")

    # Keep local MPV bridge alive while the Edge tab sends periodic /ping heartbeats;
    # exit cleanly once the tab closes or stays idle > 75 seconds (no lingering process).
    idle_limit_sec = 75.0
    while not shutdown_event.is_set():
        if time.monotonic() - last_activity[0] > idle_limit_sec:
            break
        shutdown_event.wait(timeout=2.0)

    server.shutdown()
    server.server_close()


if __name__ == "__main__":
    main()
