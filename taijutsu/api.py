"""FastAPI web & media server for Taijutsu Antigravity Plugin."""
from __future__ import annotations

import asyncio
import mimetypes
import os
import re
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from taijutsu import media
from taijutsu.state import TaijutsuState

WEB_DIR = Path(__file__).resolve().parent / "web"
ASSETS_DIR = Path(__file__).resolve().parents[1] / "assets"
RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


class WorkspaceRequest(BaseModel):
    path: str
    create: bool = False


class FolderOpenRequest(BaseModel):
    folder: str = ""


class PrepRequest(BaseModel):
    stems: list[str] | None = None
    resolution: str | None = None
    useGpu: bool = True
    fastBootstrap: bool = False
    background: bool = True


class ReportExportRequest(BaseModel):
    format: str = Field(default="markdown")


class _WSManager:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        if self._loop is None:
            self._loop = asyncio.get_running_loop()

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast_async(self, event_type: str, data: dict[str, Any]) -> None:
        if not self._clients:
            return
        msg = {"type": event_type, "data": data}
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    def broadcast_threadsafe(self, event_type: str, data: dict[str, Any]) -> None:
        loop = self._loop
        if loop and loop.is_running() and self._clients:
            asyncio.run_coroutine_threadsafe(self.broadcast_async(event_type, data), loop)


def _open_in_os_explorer(target: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


def _stream_file_range(file_path: Path, request: Request) -> StreamingResponse | FileResponse:
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail=f"Media file not found: {file_path.name}")

    file_size = file_path.stat().st_size
    content_type, _ = mimetypes.guess_type(str(file_path))
    if not content_type:
        ext = file_path.suffix.lower()
        content_type = {
            ".mp4": "video/mp4",
            ".mov": "video/quicktime",
            ".webm": "video/webm",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }.get(ext, "application/octet-stream")

    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(
            path=str(file_path),
            media_type=content_type,
            headers={"Accept-Ranges": "bytes", "Cache-Control": "no-cache"},
        )

    match = RANGE_RE.match(range_header.strip())
    if not match:
        raise HTTPException(status_code=416, detail="Invalid Range header")

    start_str, end_str = match.groups()
    if start_str == "" and end_str == "":
        raise HTTPException(status_code=416, detail="Invalid Range bounds")

    if start_str == "":
        suffix_len = int(end_str)
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1

    if start >= file_size or end < start:
        raise HTTPException(
            status_code=416,
            detail="Requested Range Not Satisfiable",
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    end = min(end, file_size - 1)
    chunk_len = end - start + 1

    def _iter_bytes():
        with file_path.open("rb") as fh:
            fh.seek(start)
            remaining = chunk_len
            while remaining > 0:
                buf = fh.read(min(65536, remaining))
                if not buf:
                    break
                remaining -= len(buf)
                yield buf

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(chunk_len),
        "Cache-Control": "no-cache",
    }
    return StreamingResponse(_iter_bytes(), status_code=206, media_type=content_type, headers=headers)


def create_app(state: TaijutsuState, title: str = "Taijutsu") -> FastAPI:
    ws_mgr = _WSManager()

    def _on_state_change(event_type: str, payload: dict[str, Any]) -> None:
        ws_mgr.broadcast_threadsafe(event_type, payload)

    state.add_listener(_on_state_change)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ws_mgr.set_loop(asyncio.get_running_loop())
        # Probe GPU/NVENC asynchronously in background so startup stays instant
        def _probe_gpu() -> None:
            try:
                info = media.probe_cuda_nvenc()
                state.set_gpu_info(info)
            except Exception:
                pass
        threading.Thread(target=_probe_gpu, name="TaijutsuGPUProbe", daemon=True).start()
        yield
        state.remove_listener(_on_state_change)

    app = FastAPI(title=title, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if (WEB_DIR / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(WEB_DIR / "assets")), name="web-assets")
    elif ASSETS_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="plugin-assets")

    @app.get("/favicon.ico")
    async def favicon():
        ico = ASSETS_DIR / "taijutsu.ico"
        if ico.is_file():
            return FileResponse(str(ico), media_type="image/x-icon")
        png = ASSETS_DIR / "logo.png"
        if png.is_file():
            return FileResponse(str(png), media_type="image/png")
        raise HTTPException(status_code=404, detail="Favicon not found")

    @app.get("/", response_class=HTMLResponse)
    async def index():
        idx = WEB_DIR / "index.html"
        if not idx.is_file():
            return HTMLResponse(
                "<!doctype html><html><body style='background:#0E0F12;color:#E5E7EB;font-family:sans-serif;padding:32px'>"
                "<h2>Taijutsu UI not found</h2><p>Expected <code>taijutsu/web/index.html</code>.</p></body></html>",
                status_code=200,
            )
        return FileResponse(str(idx), media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/health")
    async def health():
        return {"ok": True, "workspace": str(state.workspace)}

    @app.get("/api/state")
    async def get_state(refresh: int = Query(default=1)):
        return JSONResponse(state.snapshot(refresh=bool(refresh)))

    @app.post("/api/workspace")
    async def set_workspace(req: WorkspaceRequest):
        try:
            snap = state.set_workspace(req.path, create=req.create)
            return {"ok": True, "state": snap}
        except (FileNotFoundError, NotADirectoryError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/folders/init")
    async def init_folders():
        folders = state.init_folders()
        return {"ok": True, "folders": folders, "state": state.snapshot(refresh=False)}

    @app.post("/api/folders/open")
    async def open_folder(req: FolderOpenRequest):
        try:
            target = state.workspace.resolve() if not req.folder.strip() else state.resolve_safe_path(req.folder.strip())
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not target.exists():
            target.mkdir(parents=True, exist_ok=True)
        try:
            _open_in_os_explorer(target)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to open Explorer: {exc}") from exc
        return {"ok": True, "opened": str(target)}

    @app.post("/api/settings")
    async def update_settings(payload: dict[str, Any]):
        snap = state.update_settings(payload)
        return {"ok": True, "state": snap}

    @app.post("/api/prep")
    async def prep_clips(req: PrepRequest):
        snap = state.snapshot(refresh=True)
        raw_dir = state.workspace / "RAW FILES"
        target_res = req.resolution or snap["settings"].get("resolution", "1080p")
        use_gpu = req.useGpu and bool(snap["settings"].get("gpuProxy", True))

        if req.stems:
            wanted = set(req.stems)
            clip_entries = [c for c in snap["clips"] if c["stem"] in wanted]
        else:
            clip_entries = [c for c in snap["clips"] if c["status"] == "pending"]
            wave_size = snap["settings"].get("waveSize", "next25")
            if wave_size == "first10":
                clip_entries = clip_entries[:10]
            elif wave_size == "next25":
                clip_entries = clip_entries[:25]
            elif (isinstance(wave_size, (int, float)) and not isinstance(wave_size, bool)) or (isinstance(wave_size, str) and wave_size.isdigit()):
                n = int(wave_size)
                if n > 0:
                    clip_entries = clip_entries[:n]

        raw_paths = [raw_dir / c["filename"] for c in clip_entries if (raw_dir / c["filename"]).is_file()]
        work_dir = state.workspace / "WORK"

        def _on_progress(done: int, total: int, stem: str, res: dict[str, Any]) -> None:
            state.update_clip(stem, res, notify=False)
            ws_mgr.broadcast_threadsafe("prep_progress", {"done": done, "total": total, "stem": stem, "status": res.get("status")})

        def _run_job() -> list[dict[str, Any]]:
            results = media.prep_wave(
                raw_paths,
                work_dir=work_dir,
                target_res=target_res,
                use_gpu=use_gpu,
                max_workers=4,
                fast_bootstrap=req.fastBootstrap,
                on_progress=_on_progress,
            )
            state.notify("state", state.snapshot(refresh=True))
            return results

        if req.background:
            threading.Thread(target=_run_job, name="TaijutsuPrepWave", daemon=True).start()
            return {"ok": True, "queued": len(raw_paths), "state": state.snapshot(refresh=False)}

        results = await asyncio.to_thread(_run_job)
        return {"ok": True, "queued": len(raw_paths), "results": results, "state": state.snapshot(refresh=False)}

    @app.post("/api/clip/{stem}")
    async def update_clip(stem: str, payload: dict[str, Any]):
        clip_obj = state.update_clip(stem, payload, notify=True)
        return {"ok": True, "clip": clip_obj, "state": state.snapshot(refresh=False)}

    @app.post("/api/cast/update")
    async def update_cast(payload: dict[str, Any]):
        snap = state.update_cast(payload)
        return {"ok": True, "state": snap}

    @app.post("/api/work/clean")
    async def clean_work():
        res = state.clean_approved_work()
        return {"ok": True, **res}

    @app.post("/api/report/export")
    async def export_report(req: ReportExportRequest):
        try:
            res = state.export_report(req.format)
            return {"ok": True, **res}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/media")
    async def get_media_query(request: Request, path: str = Query(...)):
        try:
            target = state.resolve_safe_path(path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return _stream_file_range(target, request)

    @app.get("/api/media/{rel_path:path}")
    async def get_media_path(request: Request, rel_path: str):
        try:
            target = state.resolve_safe_path(rel_path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return _stream_file_range(target, request)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws_mgr.connect(ws)
        try:
            await ws.send_json({"type": "state", "data": state.snapshot(refresh=False)})
            while True:
                msg = await ws.receive_text()
                if msg.strip().lower() == "refresh":
                    await ws.send_json({"type": "state", "data": state.snapshot(refresh=True)})
        except WebSocketDisconnect:
            ws_mgr.disconnect(ws)
        except Exception:
            ws_mgr.disconnect(ws)

    return app
