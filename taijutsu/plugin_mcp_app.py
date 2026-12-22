"""Native Antigravity Plugin MCP App Server for Taijutsu.

Runs as an Antigravity MCP server (stdio) and:
1. Launches the Taijutsu FastAPI + WebSocket server on a free loopback port (`127.0.0.1:<PORT>`)
   in a background daemon thread.
2. Serves `ui://taijutsu/app.html` (`text/html;profile=mcp-app`) with CSP pointing to the live local
   origin (+ Google Fonts), rendering the full 6-step Taijutsu Studio UI inside Antigravity's side
   pane or left sidebar.
3. Exposes MCP tools (`open_taijutsu`, `get_taijutsu_state`, `prep_wave`, `record_clip_result`,
   `taijutsu_action`) so Antigravity orchestrates Nano Banana, Higgsfield, and Kling AI while
   updating the live Taijutsu UI in real time.
"""
from __future__ import annotations

import argparse
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from taijutsu import media
from taijutsu.api import create_app
from taijutsu.state import TaijutsuState

APP_URI = "ui://taijutsu/app.html"


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


_UI_PORT: int = int(os.environ.get("TAIJUTSU_EMBED_PORT") or _pick_free_port())
_UI_ORIGIN: str = f"http://127.0.0.1:{_UI_PORT}"
_WS_ORIGIN: str = f"ws://127.0.0.1:{_UI_PORT}"

PANE_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Taijutsu", "hideFloatingComposer": True},
            {"type": "global", "title": "Taijutsu"},
        ]
    },
}

RESOURCE_META = {
    "ui": {
        "prefersBorder": False,
        "csp": {
            "frameDomains": [_UI_ORIGIN],
            "connectDomains": [_UI_ORIGIN, _WS_ORIGIN],
            "resourceDomains": [
                _UI_ORIGIN,
                "https://fonts.googleapis.com",
                "https://fonts.gstatic.com",
            ],
        },
    }
}

_STATE: TaijutsuState | None = None
_SERVER_STARTED = False
_LOCK = threading.Lock()


def _resolve_data_dir() -> Path:
    root = Path(__file__).resolve().parents[1]
    return Path(os.environ.get("TAIJUTSU_DATA_DIR") or (root / "data")).resolve()


def _get_runtime() -> TaijutsuState:
    global _STATE, _SERVER_STARTED
    with _LOCK:
        if _STATE is None:
            ws_env = os.environ.get("TAIJUTSU_WORKSPACE", "").strip()
            _STATE = TaijutsuState(
                data_dir=_resolve_data_dir(),
                workspace=Path(ws_env) if ws_env else None,
            )
        if not _SERVER_STARTED:
            _SERVER_STARTED = True
            fastapi_app = create_app(_STATE, title="Taijutsu")
            config = uvicorn.Config(
                fastapi_app,
                host="127.0.0.1",
                port=_UI_PORT,
                log_level="warning",
                access_log=False,
            )
            server = uvicorn.Server(config)
            threading.Thread(target=server.run, name="TaijutsuEmbeddedUI", daemon=True).start()
            deadline = time.time() + 5.0
            while time.time() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", _UI_PORT), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.05)
        return _STATE


def _app_html_path() -> Path:
    override = os.environ.get("TAIJUTSU_APP_HTML", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / "plugin_ui" / "app.html"


mcp = MCPServer("taijutsu")


@mcp.resource(
    APP_URI,
    name="Taijutsu Studio",
    description="Taijutsu — Bulk episode video-to-video restyling pipeline UI embedded inside Antigravity.",
    mime_type="text/html;profile=mcp-app",
    meta=RESOURCE_META,
)
def taijutsu_app_html() -> str:
    _get_runtime()
    html_path = _app_html_path()
    if not html_path.is_file():
        return (
            "<!doctype html><html><body style='background:#0E0F12;color:#E5E7EB;font-family:sans-serif;padding:24px'>"
            f"<h2>Taijutsu UI wrapper missing at {html_path}</h2></body></html>"
        )
    html_text = html_path.read_text(encoding="utf-8")
    return html_text.replace("__TAIJUTSU_UI_ORIGIN__", _UI_ORIGIN)


@mcp.tool(name="open_taijutsu", title="Taijutsu", meta=PANE_META)
def open_taijutsu(workspace: str | None = None) -> CallToolResult:
    """Open the Taijutsu Studio UI in Antigravity (side pane or left sidebar).

    Args:
        workspace: Optional episode workspace directory path to switch to before opening.
    """
    state = _get_runtime()
    if workspace and workspace.strip():
        state.set_workspace(workspace.strip(), create=False)
    snap = state.snapshot(refresh=True)
    s = snap["summary"]
    ui_url = f"{_UI_ORIGIN}/"
    summary = (
        f"Opened Taijutsu Studio on '{snap['workspaceName']}' "
        f"({s['totalClips']} clips: {s['completed']} completed, {s['skippedResume']} resume-skipped, "
        f"{s['pending']} pending, {s['blocked']} blocked)."
    )
    return CallToolResult(
        content=[TextContent(type="text", text=summary)],
        structured_content={"uiUrl": ui_url, "workspace": snap["workspace"]},
    )


@mcp.tool(name="get_taijutsu_state", title="Get Taijutsu Workspace State")
def get_taijutsu_state(refresh: bool = True, include_clips: bool = True) -> dict[str, Any]:
    """Read the current Taijutsu episode workspace state (folders, settings, waves, credits, cast, assets, clips).

    Args:
        refresh: Re-scan disk folders before returning state.
        include_clips: Include per-clip array (set False for a compact summary on 200+ clip episodes).
    """
    state = _get_runtime()
    snap = state.snapshot(refresh=refresh)
    if not include_clips:
        snap = dict(snap)
        snap["clips"] = []
    return snap


@mcp.tool(name="prep_wave", title="Prep Taijutsu Proxy & Candidate Frames")
def prep_wave(
    stems: list[str] | None = None,
    resolution: str | None = None,
    use_gpu: bool = True,
    fast_bootstrap: bool = False,
) -> dict[str, Any]:
    """Run smart match-resolution FFmpeg proxy prep + 9-frame candidate contact sheets for a wave of clips.

    Args:
        stems: Optional list of clip stems to prep. If omitted, preps pending clips matching active waveSize.
        resolution: Target resolution ('480p', '720p', '1080p', '4k'). Defaults to workspace setting.
        use_gpu: Use CUDA/NVENC hardware encoding when available (auto-fallback to libx264).
        fast_bootstrap: If True, skips proxy encoding and extracts 3 quick keyframes for Step-2 Auto-Scan.
    """
    state = _get_runtime()
    snap = state.snapshot(refresh=True)
    raw_dir = state.workspace / "RAW FILES"
    target_res = resolution or snap["settings"].get("resolution", "1080p")

    if stems:
        wanted = set(stems)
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

    def _on_prog(done: int, total: int, stem: str, res: dict[str, Any]) -> None:
        state.update_clip(stem, res, notify=False)
        state.notify("prep_progress", {"done": done, "total": total, "stem": stem, "status": res.get("status")})

    results = media.prep_wave(
        raw_paths,
        work_dir=work_dir,
        target_res=target_res,
        use_gpu=use_gpu,
        max_workers=4,
        fast_bootstrap=fast_bootstrap,
        on_progress=_on_prog,
    )
    new_snap = state.snapshot(refresh=True)
    state.notify("state", new_snap)
    return {
        "ok": True,
        "processed": len(results),
        "results": results,
        "summary": new_snap["summary"],
    }


@mcp.tool(name="record_clip_result", title="Record Taijutsu Clip Result")
def record_clip_result(
    stem: str,
    status: str,
    generation_id: str = "",
    task_trace_id: str = "",
    kling_credits: float = 0.0,
    higgsfield_credits: float = 0.0,
    render_seconds: float = 0.0,
    styled_engine: str = "",
    error_message: str = "",
    restyled_video_path: str = "",
    trim_to_source: bool = False,
) -> dict[str, Any]:
    """Atomically record a clip's submission, completion, credit usage, or failure and broadcast to live UI.

    Always call with status='submitted' immediately after submitting a Kling job (zero double-billing),
    and again with status='completed' (or 'blocked'/'failed') once downloaded/resolved.
    If trim_to_source=True and restyled_video_path is provided, trims/conforms FPS + original audio into OUTPT/.
    """
    state = _get_runtime()
    patch: dict[str, Any] = {"status": status}
    if generation_id:
        patch["generationId"] = generation_id
    if task_trace_id:
        patch["taskTraceId"] = task_trace_id
    if kling_credits:
        patch["klingCredits"] = float(kling_credits)
    if higgsfield_credits:
        patch["higgsfieldCredits"] = float(higgsfield_credits)
    if render_seconds:
        patch["renderSeconds"] = float(render_seconds)
    if styled_engine:
        patch["styledEngine"] = styled_engine
    if error_message:
        patch["errorMessage"] = error_message

    conform_info: dict[str, Any] | None = None
    if trim_to_source and restyled_video_path:
        raw_dir = state.workspace / "RAW FILES"
        src_candidates = [p for p in raw_dir.glob(f"{stem}.*") if p.is_file()]
        if src_candidates:
            out_mp4 = state.workspace / "OUTPT" / f"{stem}.mp4"
            keep_audio = bool(state.snapshot(refresh=False)["settings"].get("keepOriginalSound", True))
            conform_info = media.trim_and_conform(
                src_video=src_candidates[0],
                restyled_video=Path(restyled_video_path),
                out_path=out_mp4,
                keep_source_audio=keep_audio,
            )

    clip_obj = state.update_clip(stem, patch, notify=True)
    return {"ok": True, "clip": clip_obj, "conform": conform_info}


@mcp.tool(name="taijutsu_action", title="Taijutsu Action")
def taijutsu_action(action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run a Taijutsu workspace/pipeline action (updates the live UI immediately).

    Supported actions:
    - set_workspace: {"path": "<dir>", "create": false}
    - init_folders: {}
    - update_settings: {partial settings, activeWaveId, newWave, wavePaused, credits, modelCatalog}
    - update_models: {"imageModels": [...], "videoModels": [...], "providers": {...}}
    - update_clip: {"stem": "<stem>", ...clip_meta fields}
    - update_cast: {"action": "upsert"|"delete"|"backup_pivot"|"update_scale", ...}
    - put_url_cache: {"filename": "...", "url": "...", "elementId": "..."}
    - check_url_cache: {"filename": "..."}
    - build_composite_board: {"images": ["<rel_or_abs>", ...], "outPath": "<rel_or_abs>", "labels": [...]}
    - trim_and_conform: {"srcVideo": "...", "restyledVideo": "...", "outPath": "...", "keepSourceAudio": true}
    - clean_work: {}
    - export_report: {"format": "markdown"|"csv"|"html"}
    """
    state = _get_runtime()
    args = dict(arguments or {})
    act = action.strip().lower()

    if act == "set_workspace":
        snap = state.set_workspace(str(args["path"]), create=bool(args.get("create", False)))
        return {"ok": True, "workspace": snap["workspace"], "summary": snap["summary"]}
    if act == "init_folders":
        folders = state.init_folders()
        return {"ok": True, "folders": folders}
    if act == "update_settings":
        snap = state.update_settings(args)
        return {"ok": True, "settings": snap["settings"], "activeWaveId": snap["activeWaveId"], "wavePaused": snap["wavePaused"], "modelCatalog": snap.get("modelCatalog", {})}
    if act == "update_models":
        snap = state.update_models(args)
        mc = snap.get("modelCatalog", {})
        return {"ok": True, "imageCount": len(mc.get("imageModels") or []), "videoCount": len(mc.get("videoModels") or []), "modelCatalog": mc}
    if act == "update_clip":
        stem = str(args.pop("stem"))
        clip_obj = state.update_clip(stem, args, notify=True)
        return {"ok": True, "clip": clip_obj}
    if act == "update_cast":
        snap = state.update_cast(args)
        return {"ok": True, "cast": snap["cast"], "scaleSheets": snap["scaleSheets"]}
    if act == "put_url_cache":
        entry = state.put_url_cache(str(args["filename"]), str(args["url"]), args.get("elementId"))
        return {"ok": True, "entry": entry}
    if act == "check_url_cache":
        return {"ok": True, **state.check_url_cache(str(args["filename"]))}
    if act == "build_composite_board":
        imgs = [state.resolve_safe_path(str(p)) for p in (args.get("images") or [])]
        out_p = state.resolve_safe_path(str(args["outPath"]))
        res_p = media.build_composite_ref_board(imgs, out_p, labels=args.get("labels"))
        return {"ok": True, "path": str(res_p)}
    if act == "trim_and_conform":
        src_p = state.resolve_safe_path(str(args["srcVideo"]))
        rst_p = Path(str(args["restyledVideo"])).resolve()
        out_p = state.resolve_safe_path(str(args["outPath"]))
        res = media.trim_and_conform(src_p, rst_p, out_p, keep_source_audio=bool(args.get("keepSourceAudio", True)))
        return {"ok": True, **res}
    if act == "clean_work":
        res = state.clean_approved_work()
        return {"ok": True, "cleanedClips": res["cleanedClips"], "freedBytes": res["freedBytes"]}
    if act == "export_report":
        res = state.export_report(str(args.get("format", "markdown")))
        return {"ok": True, **res}

    return {"ok": False, "error": f"Unknown taijutsu_action: {action}"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Taijutsu Antigravity MCP App Server")
    parser.add_argument("--data-dir", dest="data_dir", default=None)
    parser.add_argument("--workspace", dest="workspace", default=None)
    parser.add_argument("--app-html", dest="app_html", default=None)
    args, _ = parser.parse_known_args()
    if args.data_dir:
        os.environ["TAIJUTSU_DATA_DIR"] = args.data_dir
    if args.workspace:
        os.environ["TAIJUTSU_WORKSPACE"] = args.workspace
    if args.app_html:
        os.environ["TAIJUTSU_APP_HTML"] = args.app_html
    _get_runtime()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
