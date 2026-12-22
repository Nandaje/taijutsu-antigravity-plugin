"""Workspace state, disk scanner, per-clip metadata, URL TTL cache, and report exporter for Taijutsu."""
from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

DEFAULT_WORKSPACE = Path(r"F:\PROJECT 2026\DENY MANUSIA IKAN\EXPORT TO GRAFIS eps 65\AGYtoKLING")

WORKSPACE_FOLDERS: list[str] = [
    "RAW FILES",
    "REF",
    "CHARACTER_SHEETS",
    "CHARACTER_SCALE",
    "ASSET_SHEETS",
    "LANDSCAPE_SHEETS",
    "WORK",
    "OUTPT",
]

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
URL_TTL_SECONDS = 4 * 3600  # 4-hour Kling signed URL TTL

DEFAULT_SETTINGS: dict[str, Any] = {
    "episodePriorityPrompt": "",
    "resolution": "1080p",
    "aspectRatio": "16:9",
    "waveSize": 25,
    "swarmWorkers": 3,
    "maxConcurrentKling": 4,
    "framesPerClip": 3,
    "keepOriginalSound": True,
    "lipSyncLock": True,
    "resumeSafe": True,
    "gpuProxy": True,
    "autoReturnNanoBanana": True,
    "styledFrameGate": False,
    "autoUpdateScale": True,
    "imagePrimary": "nano-banana",
    "imageFallback": "hf-nb3",
    "videoModel": "kling-video-v4_0",
    "i2vFallbackModel": "kling-video-v4_5_preview",
}

_LEGACY_MODEL_IDS = {
    "nano_banana": "nano-banana",
    "higgsfield_nano_banana_3": "hf-nb3",
}


def _normalize_settings(settings: dict[str, Any]) -> dict[str, Any]:
    # Normalize waveSize
    ws = settings.get("waveSize", 25)
    if ws == "first10":
        settings["waveSize"] = 10
    elif ws == "next25":
        settings["waveSize"] = 25
    elif ws == "all":
        settings["waveSize"] = "all"
    elif isinstance(ws, (int, float)) and not isinstance(ws, bool) and int(ws) > 0:
        settings["waveSize"] = int(ws)
    elif isinstance(ws, str) and ws.strip().isdigit() and int(ws.strip()) > 0:
        settings["waveSize"] = int(ws.strip())
    else:
        settings["waveSize"] = 25

    # Normalize styledFrameGate
    gate = settings.get("styledFrameGate", False)
    if isinstance(gate, str):
        settings["styledFrameGate"] = gate.strip().lower() in ("review", "manual", "true", "1", "on")
    else:
        settings["styledFrameGate"] = bool(gate)

    # Normalize legacy image model IDs
    for k in ("imagePrimary", "imageFallback"):
        val = settings.get(k)
        if val in _LEGACY_MODEL_IDS:
            settings[k] = _LEGACY_MODEL_IDS[val]

    return settings


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _natural_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    data = json.dumps(payload, indent=2, ensure_ascii=False)
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)


def _read_json_safe(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _media_url(rel_path: str) -> str:
    norm = rel_path.replace("\\", "/").lstrip("/")
    return f"/api/media?path={quote(norm, safe='/')}"


def _clean_display_name(stem: str) -> str:
    cleaned = re.sub(r"^\d+[_\-\s]+", "", stem)
    cleaned = re.sub(r"[_\-\s]*(Sheet|AssetSheet|Scale_Sheet)$", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace("_", " ").strip()
    return cleaned or stem


def _default_credits() -> dict[str, Any]:
    return {
        "kling": {"balance": None, "used": 0.0, "preBatch1": None},
        "higgsfield": {"balance": None, "used": 0.0, "preBatch1": None},
        "nanoBananaCount": 0,
        "totalWallSeconds": 0.0,
        "authErrorStreak": 0,
    }


def _default_wave() -> dict[str, Any]:
    return {
        "id": "wave-1",
        "name": "Wave 1",
        "status": "active",
        "step": 1,
        "clipStems": [],
        "createdAt": _now_iso(),
    }


class TaijutsuState:
    """Thread-safe workspace state manager backed by WORK/_taijutsu_state.json and WORK/<stem>/clip_meta.json."""

    def __init__(self, data_dir: Path | None = None, workspace: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._listeners: list[Callable[[str, dict[str, Any]], None]] = []
        root = Path(__file__).resolve().parents[1]
        self.data_dir = (
            Path(data_dir)
            if data_dir
            else Path(os.environ.get("TAIJUTSU_DATA_DIR") or (root / "data"))
        ).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._config_path = self.data_dir / "config.json"

        self.workspace: Path = self._resolve_initial_workspace(workspace)
        self._master: dict[str, Any] = {}
        self._gpu_info: dict[str, Any] = {"cuda": False, "nvenc": False, "encoder": "libx264"}
        self._load_master()

    def _resolve_initial_workspace(self, explicit: Path | None) -> Path:
        if explicit and Path(explicit).exists():
            return Path(explicit).resolve()
        env_ws = os.environ.get("TAIJUTSU_WORKSPACE", "").strip()
        if env_ws and Path(env_ws).exists():
            return Path(env_ws).resolve()
        cfg = _read_json_safe(self._config_path)
        saved = cfg.get("workspace")
        if saved and Path(saved).exists():
            return Path(saved).resolve()
        if DEFAULT_WORKSPACE.exists():
            return DEFAULT_WORKSPACE.resolve()
        cwd = Path.cwd().resolve()
        if (cwd / "RAW FILES").is_dir():
            return cwd
        fallback = (self.data_dir / "workspace").resolve()
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    def set_gpu_info(self, info: dict[str, Any]) -> None:
        with self._lock:
            self._gpu_info = dict(info)

    def add_listener(self, cb: Callable[[str, dict[str, Any]], None]) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[str, dict[str, Any]], None]) -> None:
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def notify(self, event_type: str = "state", payload: dict[str, Any] | None = None) -> None:
        with self._lock:
            listeners = list(self._listeners)
            data = payload if payload is not None else self.snapshot(refresh=False)
        for cb in listeners:
            try:
                cb(event_type, data)
            except Exception:
                pass

    @property
    def master_state_path(self) -> Path:
        return self.workspace / "WORK" / "_taijutsu_state.json"

    def clip_dir(self, stem: str) -> Path:
        return self.workspace / "WORK" / stem

    def clip_meta_path(self, stem: str) -> Path:
        return self.clip_dir(stem) / "clip_meta.json"

    def _load_master(self) -> None:
        with self._lock:
            raw = _read_json_safe(self.master_state_path)
            settings = dict(DEFAULT_SETTINGS)
            if isinstance(raw.get("settings"), dict):
                settings.update(raw["settings"])
            _normalize_settings(settings)
            credits = _default_credits()
            if isinstance(raw.get("credits"), dict):
                for k in ("kling", "higgsfield"):
                    if isinstance(raw["credits"].get(k), dict):
                        credits[k].update(raw["credits"][k])
                for k in ("nanoBananaCount", "totalWallSeconds", "authErrorStreak"):
                    if k in raw["credits"]:
                        credits[k] = raw["credits"][k]
            waves = raw.get("waves")
            if not isinstance(waves, list) or not waves:
                waves = [_default_wave()]
            active_wave_id = raw.get("activeWaveId") or waves[0]["id"]
            self._master = {
                "workspace": str(self.workspace),
                "settings": settings,
                "waves": waves,
                "activeWaveId": active_wave_id,
                "wavePaused": bool(raw.get("wavePaused", False)),
                "credits": credits,
                "urlCache": raw.get("urlCache") if isinstance(raw.get("urlCache"), dict) else {},
                "castMeta": raw.get("castMeta") if isinstance(raw.get("castMeta"), dict) else {},
                "assetMeta": raw.get("assetMeta") if isinstance(raw.get("assetMeta"), dict) else {},
                "landscapeMeta": raw.get("landscapeMeta") if isinstance(raw.get("landscapeMeta"), dict) else {},
                "scaleMeta": raw.get("scaleMeta") if isinstance(raw.get("scaleMeta"), dict) else {},
                "modelCatalog": raw.get("modelCatalog") if isinstance(raw.get("modelCatalog"), dict) else {},
                "updatedAt": raw.get("updatedAt") or _now_iso(),
            }

    def _save_master(self) -> None:
        with self._lock:
            self._master["workspace"] = str(self.workspace)
            self._master["updatedAt"] = _now_iso()
            _atomic_write_json(self.master_state_path, self._master)

    def set_workspace(self, path_str: str, create: bool = False) -> dict[str, Any]:
        target = Path(path_str).expanduser().resolve()
        if not target.exists():
            if create:
                target.mkdir(parents=True, exist_ok=True)
            else:
                raise FileNotFoundError(f"Workspace path does not exist: {target}")
        if not target.is_dir():
            raise NotADirectoryError(f"Workspace path is not a directory: {target}")
        with self._lock:
            self.workspace = target
            _atomic_write_json(self._config_path, {"workspace": str(target), "updatedAt": _now_iso()})
            self._load_master()
            snap = self.snapshot(refresh=True)
        self.notify("state", snap)
        return snap

    def init_folders(self) -> list[dict[str, Any]]:
        with self._lock:
            for folder in WORKSPACE_FOLDERS:
                (self.workspace / folder).mkdir(parents=True, exist_ok=True)
            self._save_master()
            snap = self.snapshot(refresh=True)
        self.notify("state", snap)
        return snap["folders"]

    def resolve_safe_path(self, rel_or_abs: str) -> Path:
        """Resolve a path and enforce it stays strictly inside active workspace."""
        ws_root = self.workspace.resolve()
        raw = Path(rel_or_abs)
        candidate = raw.resolve() if raw.is_absolute() else (ws_root / rel_or_abs).resolve()
        try:
            candidate.relative_to(ws_root)
        except ValueError as exc:
            raise PermissionError(f"Path outside active workspace: {rel_or_abs}") from exc
        return candidate

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            settings = self._master["settings"]
            for key in DEFAULT_SETTINGS:
                if key in patch:
                    settings[key] = patch[key]
            _normalize_settings(settings)
            # Clamp framesPerClip to 3..9
            try:
                settings["framesPerClip"] = max(3, min(9, int(settings.get("framesPerClip", 3))))
            except (TypeError, ValueError):
                settings["framesPerClip"] = 3
            try:
                settings["maxConcurrentKling"] = max(1, min(6, int(settings.get("maxConcurrentKling", 4))))
            except (TypeError, ValueError):
                settings["maxConcurrentKling"] = 4

            if "wavePaused" in patch:
                self._master["wavePaused"] = bool(patch["wavePaused"])
            if "activeWaveId" in patch and patch["activeWaveId"]:
                self._master["activeWaveId"] = str(patch["activeWaveId"])
            if "waveStep" in patch:
                step_val = max(1, min(6, int(patch["waveStep"])))
                for w in self._master["waves"]:
                    if w["id"] == self._master["activeWaveId"]:
                        w["step"] = step_val
                        break
            if patch.get("newWave"):
                idx = len(self._master["waves"]) + 1
                name = str(patch["newWave"]).strip() if isinstance(patch["newWave"], str) else f"Wave {idx}"
                if not name or name.lower() == "true":
                    name = f"Wave {idx}"
                wid = f"wave-{idx}"
                for w in self._master["waves"]:
                    if w["status"] == "active":
                        w["status"] = "completed"
                self._master["waves"].append({
                    "id": wid,
                    "name": name,
                    "status": "active",
                    "step": 1,
                    "clipStems": [],
                    "createdAt": _now_iso(),
                })
                self._master["activeWaveId"] = wid

            if isinstance(patch.get("credits"), dict):
                c_patch = patch["credits"]
                for prov in ("kling", "higgsfield"):
                    if isinstance(c_patch.get(prov), dict):
                        self._master["credits"][prov].update(c_patch[prov])
                        # Auto-capture preBatch1 if balance provided for first time
                        if (
                            self._master["credits"][prov].get("preBatch1") is None
                            and self._master["credits"][prov].get("balance") is not None
                        ):
                            self._master["credits"][prov]["preBatch1"] = self._master["credits"][prov]["balance"]
                for k in ("nanoBananaCount", "totalWallSeconds", "authErrorStreak"):
                    if k in c_patch:
                        self._master["credits"][k] = c_patch[k]

            if isinstance(patch.get("modelCatalog"), dict):
                mc = patch["modelCatalog"]
                cat = dict(self._master.get("modelCatalog") or {})
                if isinstance(mc.get("imageModels"), list):
                    cat["imageModels"] = mc["imageModels"]
                if isinstance(mc.get("videoModels"), list):
                    cat["videoModels"] = mc["videoModels"]
                if isinstance(mc.get("providers"), dict):
                    cat["providers"] = mc["providers"]
                cat["updatedAt"] = _now_iso()
                self._master["modelCatalog"] = cat

            self._save_master()
            snap = self.snapshot(refresh=False)
        self.notify("state", snap)
        return snap

    def update_models(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Persist merged live model catalog (imageModels & videoModels) into WORK/_taijutsu_state.json."""
        return self.update_settings({"modelCatalog": payload})

    # ── URL TTL Cache (4 hours) ─────────────────────────────────────────────

    def put_url_cache(self, filename: str, url: str, element_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            entry = {
                "url": url,
                "uploadedAt": time.time(),
                "elementId": element_id or self._master["urlCache"].get(filename, {}).get("elementId"),
            }
            self._master["urlCache"][filename] = entry
            self._save_master()
            return entry

    def check_url_cache(self, filename: str, ttl_seconds: int = URL_TTL_SECONDS) -> dict[str, Any]:
        with self._lock:
            entry = self._master["urlCache"].get(filename)
            if not entry:
                return {"fresh": False, "url": None, "elementId": None, "ageSeconds": None}
            age = max(0.0, time.time() - float(entry.get("uploadedAt", 0.0)))
            fresh = bool(entry.get("url")) and age < ttl_seconds
            return {
                "fresh": fresh,
                "url": entry.get("url") if fresh else None,
                "elementId": entry.get("elementId"),
                "ageSeconds": round(age, 1),
            }

    # ── Per-Clip Metadata (collision-free for /swarm) ───────────────────────

    def read_clip_meta(self, stem: str) -> dict[str, Any]:
        with self._lock:
            return _read_json_safe(self.clip_meta_path(stem))

    def update_clip(self, stem: str, patch: dict[str, Any], notify: bool = True) -> dict[str, Any]:
        with self._lock:
            meta_path = self.clip_meta_path(stem)
            meta = _read_json_safe(meta_path)
            meta["stem"] = stem
            allowed = {
                "filename", "proxyMode", "durationSec", "billedSec", "padded", "flaggedLong",
                "resolution", "fps", "sizeMb", "status", "qcStatus", "qcFlags",
                "pickedFrames", "anchorFrame", "castIds", "assetIds", "landscapeIds",
                "attachScale", "talking", "matchPrevShot", "sceneNotes", "promptOverride",
                "styledEngine", "generationId", "taskTraceId",
                "klingCredits", "higgsfieldCredits", "renderSeconds",
                "errorMessage", "recoveryAction", "candidateSharpness",
            }
            for k, v in patch.items():
                if k in allowed:
                    meta[k] = v

            # Enforce 3..9 picked frames when explicitly provided
            if "pickedFrames" in patch and isinstance(meta.get("pickedFrames"), list):
                cleaned = sorted({int(x) for x in meta["pickedFrames"] if 1 <= int(x) <= 9})
                meta["pickedFrames"] = cleaned[:9]

            # Auto-enable attachScale when 2+ characters tagged unless explicitly overridden
            if "castIds" in patch and "attachScale" not in patch:
                if len(meta.get("castIds") or []) >= 2:
                    meta["attachScale"] = True

            meta["updatedAt"] = _now_iso()
            _atomic_write_json(meta_path, meta)

            # Update aggregate credits & circuit breaker if credit/status fields supplied
            status_val = str(patch.get("status", "")).lower()
            if status_val in ("completed", "blocked", "failed"):
                if patch.get("klingCredits"):
                    self._master["credits"]["kling"]["used"] = round(
                        float(self._master["credits"]["kling"].get("used", 0.0)) + float(patch["klingCredits"]), 4
                    )
                if patch.get("higgsfieldCredits"):
                    self._master["credits"]["higgsfield"]["used"] = round(
                        float(self._master["credits"]["higgsfield"].get("used", 0.0)) + float(patch["higgsfieldCredits"]), 4
                    )
                if patch.get("renderSeconds"):
                    self._master["credits"]["totalWallSeconds"] = round(
                        float(self._master["credits"].get("totalWallSeconds", 0.0)) + float(patch["renderSeconds"]), 2
                    )
                if status_val == "completed":
                    self._master["credits"]["authErrorStreak"] = 0
                elif status_val == "failed":
                    err_l = str(patch.get("errorMessage", "")).lower()
                    if any(tok in err_l for tok in ("auth", "401", "403", "token", "unauthorized", "login")):
                        self._master["credits"]["authErrorStreak"] = int(
                            self._master["credits"].get("authErrorStreak", 0)
                        ) + 1
                        if self._master["credits"]["authErrorStreak"] >= 2:
                            self._master["wavePaused"] = True
                self._save_master()

            snap = self.snapshot(refresh=False)
            clip_obj = next((c for c in snap["clips"] if c["stem"] == stem), meta)
        if notify:
            self.notify("state", snap)
        return clip_obj

    # ── Cast, Assets, Scale Updates ─────────────────────────────────────────

    def update_cast(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "upsert").lower()
        with self._lock:
            if action == "backup_pivot":
                src_dir = self.workspace / "CHARACTER_SHEETS"
                if src_dir.is_dir():
                    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    backup_dir = src_dir / f"_BACKUP_STYLE_{stamp}"
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    for item in src_dir.iterdir():
                        if item.is_file() and item.suffix.lower() in IMAGE_EXTS:
                            shutil.copy2(item, backup_dir / item.name)
            elif action == "update_scale":
                heights = payload.get("heights")
                if isinstance(heights, dict):
                    self._master["scaleMeta"]["heights"] = {
                        str(k): int(v) for k, v in heights.items() if str(v).isdigit()
                    }
                    for cid, h_val in self._master["scaleMeta"]["heights"].items():
                        self._master["castMeta"].setdefault(cid, {})["heightCm"] = h_val
            elif action == "delete":
                cid = str(payload.get("id") or "")
                if cid:
                    self._master["castMeta"].pop(cid, None)
            else:
                cid = str(payload.get("id") or payload.get("name") or "").strip()
                if cid:
                    entry = self._master["castMeta"].setdefault(cid, {})
                    for k in ("name", "age", "heightCm", "role", "version", "locked", "bible", "elementId", "views"):
                        if k in payload:
                            entry[k] = payload[k]
            self._save_master()
            snap = self.snapshot(refresh=False)
        self.notify("state", snap)
        return snap

    # ── Safe Clean Approved WORK/ Cache ─────────────────────────────────────

    def clean_approved_work(self) -> dict[str, Any]:
        cleaned: list[str] = []
        freed_bytes = 0
        with self._lock:
            snap = self.snapshot(refresh=True)
            for clip in snap["clips"]:
                if clip.get("qcStatus") != "approved" or not clip.get("outptRelPath"):
                    continue
                cdir = self.clip_dir(clip["stem"])
                if not cdir.is_dir():
                    continue
                removed_any = False
                for p in cdir.glob("proxy_*.mp4"):
                    try:
                        freed_bytes += p.stat().st_size
                        p.unlink()
                        removed_any = True
                    except OSError:
                        pass
                cand_dir = cdir / "candidates"
                if cand_dir.is_dir():
                    for f in cand_dir.rglob("*"):
                        if f.is_file():
                            try:
                                freed_bytes += f.stat().st_size
                            except OSError:
                                pass
                    shutil.rmtree(cand_dir, ignore_errors=True)
                    removed_any = True
                if removed_any:
                    cleaned.append(clip["stem"])
            new_snap = self.snapshot(refresh=True)
        self.notify("state", new_snap)
        return {"cleanedClips": cleaned, "freedBytes": freed_bytes, "state": new_snap}

    # ── Disk Scanner & Snapshot ─────────────────────────────────────────────

    def _list_images(self, folder: Path) -> list[Path]:
        if not folder.is_dir():
            return []
        files = [
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS and not p.name.startswith(".")
        ]
        files.sort(key=lambda p: _natural_key(p.name))
        return files

    def _scan_folders(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name in WORKSPACE_FOLDERS:
            p = self.workspace / name
            exists = p.is_dir()
            count = 0
            if exists:
                try:
                    if name in ("RAW FILES", "OUTPT"):
                        count = sum(1 for x in p.iterdir() if x.is_file() and x.suffix.lower() in VIDEO_EXTS)
                    elif name == "WORK":
                        count = sum(1 for x in p.iterdir() if x.is_dir() and not x.name.startswith("_"))
                    else:
                        count = sum(
                            1 for x in p.iterdir()
                            if x.is_file() and x.suffix.lower() in IMAGE_EXTS and not x.name.startswith("_")
                        )
                except OSError:
                    count = 0
            out.append({
                "key": name,
                "name": name,
                "path": str(p),
                "exists": exists,
                "count": count,
            })
        return out

    def snapshot(self, refresh: bool = True) -> dict[str, Any]:
        with self._lock:
            if refresh and self.master_state_path.is_file():
                self._load_master()

            folders = self._scan_folders()

            # 1. REF images
            refs = []
            for p in self._list_images(self.workspace / "REF"):
                rel = f"REF/{p.name}"
                refs.append({"name": p.name, "relPath": rel, "url": _media_url(rel)})

            # 2. Scale, Asset, Landscape, and Cast sheets
            scale_sheets: list[dict[str, Any]] = []
            assets: list[dict[str, Any]] = []
            landscapes: list[dict[str, Any]] = []
            cast: list[dict[str, Any]] = []
            seen_scale_names: set[str] = set()
            seen_asset_names: set[str] = set()

            for p in self._list_images(self.workspace / "CHARACTER_SCALE"):
                rel = f"CHARACTER_SCALE/{p.name}"
                seen_scale_names.add(p.name.lower())
                scale_sheets.append({
                    "id": p.stem,
                    "name": _clean_display_name(p.stem),
                    "file": p.name,
                    "relPath": rel,
                    "url": _media_url(rel),
                    "heights": dict(self._master["scaleMeta"].get("heights") or {}),
                })

            for p in self._list_images(self.workspace / "ASSET_SHEETS"):
                rel = f"ASSET_SHEETS/{p.name}"
                seen_asset_names.add(p.name.lower())
                ameta = self._master["assetMeta"].get(p.stem, {})
                assets.append({
                    "id": p.stem,
                    "name": ameta.get("name") or _clean_display_name(p.stem),
                    "category": ameta.get("category") or "Prop / Env",
                    "file": p.name,
                    "relPath": rel,
                    "url": _media_url(rel),
                    "description": ameta.get("description") or "",
                    "cached": self.check_url_cache(p.name)["fresh"],
                })

            for p in self._list_images(self.workspace / "LANDSCAPE_SHEETS"):
                rel = f"LANDSCAPE_SHEETS/{p.name}"
                lmeta = self._master["landscapeMeta"].get(p.stem, {})
                landscapes.append({
                    "id": p.stem,
                    "name": lmeta.get("name") or _clean_display_name(p.stem),
                    "file": p.name,
                    "relPath": rel,
                    "url": _media_url(rel),
                    "description": lmeta.get("description") or "",
                    "cached": self.check_url_cache(p.name)["fresh"],
                })

            for p in self._list_images(self.workspace / "CHARACTER_SHEETS"):
                low = p.name.lower()
                rel = f"CHARACTER_SHEETS/{p.name}"
                # Gracefully classify legacy Scale_Sheet / AssetSheet files located in CHARACTER_SHEETS
                if "scale_sheet" in low or "scale sheet" in low:
                    if low not in seen_scale_names:
                        scale_sheets.append({
                            "id": p.stem,
                            "name": _clean_display_name(p.stem),
                            "file": p.name,
                            "relPath": rel,
                            "url": _media_url(rel),
                            "heights": dict(self._master["scaleMeta"].get("heights") or {}),
                        })
                    continue
                if "assetsheet" in low or "asset_sheet" in low:
                    if low not in seen_asset_names:
                        ameta = self._master["assetMeta"].get(p.stem, {})
                        assets.append({
                            "id": p.stem,
                            "name": ameta.get("name") or _clean_display_name(p.stem),
                            "category": ameta.get("category") or "Prop / Env",
                            "file": p.name,
                            "relPath": rel,
                            "url": _media_url(rel),
                            "description": ameta.get("description") or "",
                            "cached": self.check_url_cache(p.name)["fresh"],
                        })
                    continue

                cmeta = self._master["castMeta"].get(p.stem, {})
                cache_info = self.check_url_cache(p.name)
                views = cmeta.get("views") or [{"label": "4-View Turnaround", "relPath": rel, "url": _media_url(rel)}]
                cast.append({
                    "id": p.stem,
                    "name": cmeta.get("name") or _clean_display_name(p.stem),
                    "file": p.name,
                    "relPath": rel,
                    "url": _media_url(rel),
                    "age": str(cmeta.get("age", "")),
                    "heightCm": int(cmeta.get("heightCm", 140)),
                    "role": str(cmeta.get("role", "Cast")),
                    "version": str(cmeta.get("version", "v1")),
                    "locked": bool(cmeta.get("locked", False)),
                    "bible": str(cmeta.get("bible", "")),
                    "views": views,
                    "elementId": str(cmeta.get("elementId") or cache_info.get("elementId") or ""),
                    "cached": bool(cache_info["fresh"] or cmeta.get("elementId")),
                    "clipCount": 0,
                })

            # 3. Clips scan (RAW FILES + WORK + OUTPT)
            raw_dir = self.workspace / "RAW FILES"
            outpt_dir = self.workspace / "OUTPT"
            outpt_map: dict[str, Path] = {}
            if outpt_dir.is_dir():
                for op in outpt_dir.iterdir():
                    if op.is_file() and op.suffix.lower() in VIDEO_EXTS:
                        outpt_map[op.stem] = op

            raw_files: list[Path] = []
            if raw_dir.is_dir():
                raw_files = [
                    rp for rp in raw_dir.iterdir()
                    if rp.is_file() and rp.suffix.lower() in VIDEO_EXTS
                ]
                raw_files.sort(key=lambda p: _natural_key(p.name))

            cast_counts: dict[str, int] = {}
            clips: list[dict[str, Any]] = []
            blocked_queue: list[str] = []

            for rp in raw_files:
                stem = rp.stem
                meta = _read_json_safe(self.clip_meta_path(stem))
                cdir = self.clip_dir(stem)

                raw_rel = f"RAW FILES/{rp.name}"
                op = outpt_map.get(stem)
                outpt_rel = f"OUTPT/{op.name}" if op else None

                # Detect proxy
                proxy_rel = None
                if cdir.is_dir():
                    proxies = sorted(cdir.glob("proxy_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
                    if proxies:
                        proxy_rel = f"WORK/{stem}/{proxies[0].name}"

                # Detect candidates, selected, styled
                cand_sheet_url = None
                candidates: list[dict[str, Any]] = []
                cand_dir = cdir / "candidates"
                sharp_map = meta.get("candidateSharpness") if isinstance(meta.get("candidateSharpness"), dict) else {}
                if cand_dir.is_dir():
                    sheet = cand_dir / "cand_sheet.jpg"
                    if sheet.is_file():
                        cand_sheet_url = _media_url(f"WORK/{stem}/candidates/cand_sheet.jpg")
                    c_files = sorted(
                        [f for f in cand_dir.iterdir() if f.is_file() and f.name.startswith("cand_") and f.name != "cand_sheet.jpg"],
                        key=lambda f: _natural_key(f.name),
                    )
                    for idx, cf in enumerate(c_files, start=1):
                        m = re.search(r"(\d+)", cf.stem)
                        fidx = int(m.group(1)) if m else idx
                        crel = f"WORK/{stem}/candidates/{cf.name}"
                        candidates.append({
                            "index": fidx,
                            "relPath": crel,
                            "url": _media_url(crel),
                            "sharpness": float(sharp_map.get(str(fidx), 0.0)),
                        })

                selected: list[dict[str, Any]] = []
                sel_dir = cdir / "selected"
                if sel_dir.is_dir():
                    s_files = sorted(
                        [f for f in sel_dir.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS],
                        key=lambda f: _natural_key(f.name),
                    )
                    for idx, sf in enumerate(s_files, start=1):
                        srel = f"WORK/{stem}/selected/{sf.name}"
                        selected.append({"index": idx, "relPath": srel, "url": _media_url(srel)})

                styled: list[dict[str, Any]] = []
                sty_dir = cdir / "styled"
                if sty_dir.is_dir():
                    st_files = sorted(
                        [f for f in sty_dir.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS],
                        key=lambda f: _natural_key(f.name),
                    )
                    for idx, stf in enumerate(st_files, start=1):
                        strel = f"WORK/{stem}/styled/{stf.name}"
                        styled.append({"index": idx, "relPath": strel, "url": _media_url(strel)})

                # Infer status cleanly (resume-safe)
                status = meta.get("status")
                if not status:
                    if outpt_rel:
                        status = "skipped_resume"
                    elif styled:
                        status = "styled"
                    elif candidates or proxy_rel:
                        status = "prepped"
                    else:
                        status = "pending"
                elif outpt_rel and status in ("pending", "prepped", "styled", "submitted"):
                    status = "completed"

                if status in ("blocked", "failed"):
                    blocked_queue.append(stem)

                cast_ids = list(meta.get("castIds") or [])
                for cid in cast_ids:
                    cast_counts[cid] = cast_counts.get(cid, 0) + 1

                try:
                    size_mb = float(meta.get("sizeMb") or round(rp.stat().st_size / (1024 * 1024), 2))
                except OSError:
                    size_mb = 0.0

                picked = meta.get("pickedFrames")
                if not isinstance(picked, list) or not picked:
                    picked = [1, 4, 7] if len(candidates) >= 7 else [c["index"] for c in candidates[:3]]

                clips.append({
                    "stem": stem,
                    "filename": rp.name,
                    "rawRelPath": raw_rel,
                    "rawUrl": _media_url(raw_rel),
                    "outptRelPath": outpt_rel,
                    "outptUrl": _media_url(outpt_rel) if outpt_rel else None,
                    "proxyRelPath": proxy_rel,
                    "proxyUrl": _media_url(proxy_rel) if proxy_rel else None,
                    "proxyMode": meta.get("proxyMode") or ("encoded" if proxy_rel else "pending"),
                    "durationSec": float(meta.get("durationSec") or 0.0),
                    "billedSec": float(meta.get("billedSec") or meta.get("durationSec") or 0.0),
                    "padded": bool(meta.get("padded", False)),
                    "flaggedLong": bool(meta.get("flaggedLong", False)),
                    "resolution": str(meta.get("resolution") or ""),
                    "fps": float(meta.get("fps") or 0.0),
                    "sizeMb": size_mb,
                    "candSheetUrl": cand_sheet_url,
                    "candidates": candidates,
                    "selected": selected,
                    "styled": styled,
                    "status": status,
                    "qcStatus": meta.get("qcStatus") or "unreviewed",
                    "qcFlags": list(meta.get("qcFlags") or []),
                    "pickedFrames": picked,
                    "anchorFrame": int(meta.get("anchorFrame") or (picked[0] if picked else 1)),
                    "castIds": cast_ids,
                    "assetIds": list(meta.get("assetIds") or []),
                    "landscapeIds": list(meta.get("landscapeIds") or []),
                    "attachScale": bool(meta.get("attachScale", len(cast_ids) >= 2)),
                    "talking": bool(meta.get("talking", False)),
                    "matchPrevShot": bool(meta.get("matchPrevShot", False)),
                    "sceneNotes": str(meta.get("sceneNotes") or ""),
                    "promptOverride": str(meta.get("promptOverride") or ""),
                    "styledEngine": str(meta.get("styledEngine") or ""),
                    "generationId": str(meta.get("generationId") or ""),
                    "taskTraceId": str(meta.get("taskTraceId") or ""),
                    "klingCredits": float(meta.get("klingCredits") or 0.0),
                    "higgsfieldCredits": float(meta.get("higgsfieldCredits") or 0.0),
                    "renderSeconds": float(meta.get("renderSeconds") or 0.0),
                    "errorMessage": str(meta.get("errorMessage") or ""),
                    "recoveryAction": str(meta.get("recoveryAction") or ""),
                })

            for c in cast:
                c["clipCount"] = cast_counts.get(c["id"], 0)

            # Summary metrics
            completed_clips = [c for c in clips if c["status"] == "completed"]
            skipped_clips = [c for c in clips if c["status"] == "skipped_resume"]
            pending_clips = [c for c in clips if c["status"] == "pending"]
            prepped_clips = [c for c in clips if c["status"] == "prepped"]
            active_clips = [c for c in clips if c["status"] in ("styling", "styled", "submitted")]
            approved_clips = [c for c in clips if c["qcStatus"] == "approved"]
            flagged_clips = [c for c in clips if c["qcStatus"] == "flagged"]

            total_kling = round(
                max(
                    float(self._master["credits"]["kling"].get("used", 0.0)),
                    sum(c["klingCredits"] for c in clips),
                ),
                3,
            )
            total_hf = round(
                max(
                    float(self._master["credits"]["higgsfield"].get("used", 0.0)),
                    sum(c["higgsfieldCredits"] for c in clips),
                ),
                3,
            )
            paid_count = len([c for c in clips if c["klingCredits"] > 0])
            total_billed = round(sum(c["billedSec"] for c in clips if c["klingCredits"] > 0), 2)

            summary = {
                "totalClips": len(clips),
                "completed": len(completed_clips),
                "skippedResume": len(skipped_clips),
                "pending": len(pending_clips),
                "prepped": len(prepped_clips),
                "active": len(active_clips),
                "blocked": len(blocked_queue),
                "approved": len(approved_clips),
                "flagged": len(flagged_clips),
                "totalKlingCredits": total_kling,
                "totalHiggsfieldCredits": total_hf,
                "avgCreditsPerClip": round(total_kling / paid_count, 2) if paid_count else 0.0,
                "avgCreditsPerBilledSec": round(total_kling / total_billed, 3) if total_billed else 0.0,
                "totalBilledSec": total_billed,
            }

            return {
                "workspace": str(self.workspace),
                "workspaceName": self.workspace.name,
                "folders": folders,
                "settings": dict(self._master["settings"]),
                "waves": list(self._master["waves"]),
                "activeWaveId": self._master["activeWaveId"],
                "wavePaused": bool(self._master["wavePaused"]),
                "credits": json.loads(json.dumps(self._master["credits"])),
                "refs": refs,
                "cast": cast,
                "assets": assets,
                "landscapes": landscapes,
                "scaleSheets": scale_sheets,
                "clips": clips,
                "blockedQueue": blocked_queue,
                "summary": summary,
                "gpu": dict(self._gpu_info),
                "modelCatalog": json.loads(json.dumps(self._master.get("modelCatalog") or {})),
            }

    # ── Report Exporters (Markdown / CSV / Self-Contained HTML) ─────────────

    def export_report(self, fmt: str = "markdown") -> dict[str, Any]:
        fmt_norm = fmt.lower().strip()
        if fmt_norm in ("md", "markdown"):
            fmt_norm = "markdown"
        elif fmt_norm in ("html", "pdf"):
            fmt_norm = "html"
        elif fmt_norm != "csv":
            raise ValueError(f"Unsupported report format: {fmt}")

        snap = self.snapshot(refresh=False)
        work_dir = self.workspace / "WORK"
        work_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        s = snap["summary"]
        c = snap["credits"]

        if fmt_norm == "markdown":
            lines = [
                f"# Taijutsu Production & Credit Report — {snap['workspaceName']}",
                f"- **Generated:** {_now_iso()}",
                f"- **Workspace:** `{snap['workspace']}`",
                f"- **Clips:** {s['totalClips']} total | {s['completed']} completed | {s['skippedResume']} skipped (resume) | {s['blocked']} blocked/failed | {s['approved']} approved",
                f"- **Kling Credits:** {s['totalKlingCredits']} used (Pre-Batch-1: {c['kling'].get('preBatch1')}, Balance: {c['kling'].get('balance')})",
                f"- **Higgsfield Credits:** {s['totalHiggsfieldCredits']} used (Balance: {c['higgsfield'].get('balance')})",
                f"- **Efficiency:** {s['avgCreditsPerClip']} cr/clip | {s['avgCreditsPerBilledSec']} cr/billed sec | Wall time: {c.get('totalWallSeconds', 0)}s",
                "",
                "## Per-Clip Credit Usage Ledger",
                "",
                "| Clip | Status | QC | Src -> Billed (s) | Engine | Cast | Generation ID | Render (s) | Kling Cr |",
                "|---|---|---|---|---|---|---|---:|---:|",
            ]
            for cl in snap["clips"]:
                pad_tag = " (pad+trim)" if cl["padded"] else ""
                lines.append(
                    f"| {cl['stem']} | {cl['status']} | {cl['qcStatus']} | "
                    f"{cl['durationSec']:.2f} -> {cl['billedSec']:.2f}{pad_tag} | "
                    f"{cl['styledEngine'] or '-'} | {len(cl['castIds'])} | "
                    f"{cl['generationId'] or '-'} | {cl['renderSeconds']:.1f} | {cl['klingCredits']:.2f} |"
                )
            lines.append(f"| **TOTAL** | | | **{s['totalBilledSec']:.2f}s** | | | | | **{s['totalKlingCredits']:.2f}** |")
            content = "\n".join(lines) + "\n"
            out_path = work_dir / f"taijutsu_report_{stamp}.md"
            out_path.write_text(content, encoding="utf-8")
            return {"format": "markdown", "path": str(out_path), "filename": out_path.name, "content": content}

        if fmt_norm == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow([
                "stem", "filename", "status", "qcStatus", "qcFlags",
                "durationSec", "billedSec", "padded", "styledEngine",
                "castCount", "generationId", "renderSeconds", "klingCredits", "higgsfieldCredits",
            ])
            for cl in snap["clips"]:
                writer.writerow([
                    cl["stem"], cl["filename"], cl["status"], cl["qcStatus"], ";".join(cl["qcFlags"]),
                    cl["durationSec"], cl["billedSec"], cl["padded"], cl["styledEngine"],
                    len(cl["castIds"]), cl["generationId"], cl["renderSeconds"], cl["klingCredits"], cl["higgsfieldCredits"],
                ])
            content = buf.getvalue()
            out_path = work_dir / f"taijutsu_report_{stamp}.csv"
            out_path.write_text(content, encoding="utf-8")
            return {"format": "csv", "path": str(out_path), "filename": out_path.name, "content": content}

        # Self-contained printable HTML (for Export PDF / browser print)
        rows_html = []
        for cl in snap["clips"]:
            pad_badge = " <span class='tag'>pad+trim</span>" if cl["padded"] else ""
            rows_html.append(
                "<tr>"
                f"<td>{html.escape(cl['stem'])}</td>"
                f"<td>{html.escape(cl['status'])}</td>"
                f"<td>{html.escape(cl['qcStatus'])}</td>"
                f"<td>{cl['durationSec']:.2f}s &rarr; {cl['billedSec']:.2f}s{pad_badge}</td>"
                f"<td>{html.escape(cl['styledEngine'] or '-')}</td>"
                f"<td><code>{html.escape(cl['generationId'] or '-')}</code></td>"
                f"<td style='text-align:right'>{cl['renderSeconds']:.1f}s</td>"
                f"<td style='text-align:right'>{cl['klingCredits']:.2f}</td>"
                "</tr>"
            )
        content = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Taijutsu Report — {html.escape(snap['workspaceName'])}</title>
<style>
body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#0e0f12;color:#e5e7eb;padding:32px;margin:0}}
h1{{margin:0 0 8px;font-size:22px;color:#fff}}
.meta{{color:#9ca3af;font-size:13px;margin-bottom:20px}}
.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:24px}}
.card{{background:#17181e;border:1px solid #262833;border-radius:10px;padding:14px}}
.card .k{{font-size:11px;color:#9ca3af;text-transform:uppercase}}
.card .v{{font-size:20px;font-weight:700;color:#fff;margin-top:4px}}
table{{width:100%;border-collapse:collapse;background:#17181e;border:1px solid #262833;font-size:12px}}
th,td{{padding:8px 10px;border-bottom:1px solid #262833;text-align:left}}
th{{background:#111217;color:#a5b4fc;font-weight:600}}
.tag{{background:#4f46e5;color:#fff;border-radius:4px;padding:1px 5px;font-size:10px}}
@media print{{body{{background:#fff;color:#111}}.card,table,th{{background:#fff;color:#111;border-color:#ddd}}}}
</style></head><body>
<h1>Taijutsu Production Report &mdash; {html.escape(snap['workspaceName'])}</h1>
<div class="meta">Generated {_now_iso()} &bull; Workspace: {html.escape(snap['workspace'])}</div>
<div class="cards">
  <div class="card"><div class="k">Total Clips</div><div class="v">{s['totalClips']} ({s['completed']} done)</div></div>
  <div class="card"><div class="k">Kling Credits</div><div class="v">{s['totalKlingCredits']:.2f}</div></div>
  <div class="card"><div class="k">Higgsfield Credits</div><div class="v">{s['totalHiggsfieldCredits']:.2f}</div></div>
  <div class="card"><div class="k">Avg Cr / Clip</div><div class="v">{s['avgCreditsPerClip']:.2f}</div></div>
</div>
<table><thead><tr>
  <th>Clip</th><th>Status</th><th>QC</th><th>Duration</th><th>Engine</th><th>Generation ID</th><th style="text-align:right">Render</th><th style="text-align:right">Kling Cr</th>
</tr></thead><tbody>{''.join(rows_html)}</tbody></table>
</body></html>"""
        out_path = work_dir / f"taijutsu_report_{stamp}.html"
        out_path.write_text(content, encoding="utf-8")
        return {"format": "html", "path": str(out_path), "filename": out_path.name, "content": content}
