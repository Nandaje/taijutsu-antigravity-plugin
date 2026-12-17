"""FFmpeg + Pillow media pipeline for Taijutsu (GPU proxy prep, candidate sheets, composite boards, trim/conform)."""
from __future__ import annotations

import math
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFilter, ImageStat

RES_HEIGHT_MAP: dict[str, int] = {
    "480p": 480,
    "720p": 720,
    "1080p": 1080,
    "4k": 2160,
}

_GPU_CACHE: dict[str, Any] | None = None
_GPU_LOCK = threading.Lock()


def get_ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run_cmd(args: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    creationflags = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0  # hide console on Windows
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=creationflags,
    )


def probe_cuda_nvenc() -> dict[str, Any]:
    """Probe whether CUDA hwaccel and h264_nvenc are available; cache result for process lifetime."""
    global _GPU_CACHE
    with _GPU_LOCK:
        if _GPU_CACHE is not None:
            return dict(_GPU_CACHE)
        ffmpeg = get_ffmpeg_exe()
        has_nvenc = False
        has_cuda = False
        try:
            enc_proc = _run_cmd([ffmpeg, "-hide_banner", "-encoders"], timeout=15)
            if "h264_nvenc" in (enc_proc.stdout or ""):
                # Quick 1-frame null test to verify an actual NVENC GPU is usable
                test_proc = _run_cmd(
                    [
                        ffmpeg, "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.04",
                        "-c:v", "h264_nvenc", "-f", "null", "-",
                    ],
                    timeout=15,
                )
                if test_proc.returncode == 0:
                    has_nvenc = True
                    has_cuda = True
        except Exception:
            has_nvenc = False
            has_cuda = False

        _GPU_CACHE = {
            "cuda": has_cuda,
            "nvenc": has_nvenc,
            "encoder": "h264_nvenc" if has_nvenc else "libx264",
        }
        return dict(_GPU_CACHE)


def probe_video(path: Path) -> dict[str, Any]:
    """Probe video metadata using ffmpeg -i (no external ffprobe required)."""
    ffmpeg = get_ffmpeg_exe()
    proc = _run_cmd([ffmpeg, "-hide_banner", "-i", str(path)], timeout=30)
    stderr = proc.stderr or ""

    duration = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m_dur:
        duration = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

    width = 0
    height = 0
    fps = 24.0
    vcodec = ""
    acodec = ""
    has_audio = False

    for line in stderr.splitlines():
        if "Video:" in line and not vcodec:
            m_vc = re.search(r"Video:\s*([a-zA-Z0-9_]+)", line)
            if m_vc:
                vcodec = m_vc.group(1).lower()
            m_dim = re.search(r",\s*(\d{2,5})x(\d{2,5})(?:\s|\[|,)", line)
            if m_dim:
                width = int(m_dim.group(1))
                height = int(m_dim.group(2))
            m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
            if m_fps:
                fps = float(m_fps.group(1))
        elif "Audio:" in line and not acodec:
            has_audio = True
            m_ac = re.search(r"Audio:\s*([a-zA-Z0-9_]+)", line)
            if m_ac:
                acodec = m_ac.group(1).lower()

    size_mb = round(path.stat().st_size / (1024 * 1024), 2) if path.is_file() else 0.0
    return {
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "vcodec": vcodec,
        "acodec": acodec,
        "has_audio": has_audio,
        "size_mb": size_mb,
    }


def _compute_sharpness(img: Image.Image) -> float:
    """Fast Pillow edge-variance sharpness metric (0..100 scale)."""
    gray = img.convert("L")
    gray.thumbnail((320, 180))
    edges = gray.filter(ImageFilter.FIND_EDGES)
    stat = ImageStat.Stat(edges)
    return round(min(100.0, float(stat.stddev[0]) * 1.6), 1)


def extract_candidates(
    video_path: Path,
    cand_dir: Path,
    duration: float,
    count: int = 9,
    build_sheet: bool = True,
) -> dict[str, Any]:
    """Extract `count` evenly spaced candidate frames and a labeled 3x3 contact sheet."""
    ffmpeg = get_ffmpeg_exe()
    cand_dir.mkdir(parents=True, exist_ok=True)
    dur = max(duration, 0.2)
    sharpness_map: dict[str, float] = {}
    extracted: list[tuple[int, Path, float]] = []

    for idx in range(1, count + 1):
        # Evenly spaced across [5% .. 95%] of clip duration
        frac = (idx - 0.5) / count
        ts = max(0.0, min(dur - 0.04, dur * frac))
        out_jpg = cand_dir / f"cand_{idx}.jpg"
        _run_cmd(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{ts:.3f}",
                "-i", str(video_path),
                "-frames:v", "1",
                "-q:v", "3",
                str(out_jpg),
            ],
            timeout=30,
        )
        if out_jpg.is_file():
            try:
                with Image.open(out_jpg) as im:
                    sharp = _compute_sharpness(im)
            except Exception:
                sharp = 0.0
            sharpness_map[str(idx)] = sharp
            extracted.append((idx, out_jpg, sharp))

    sheet_path: Path | None = None
    if build_sheet and extracted:
        cols = 3
        rows = math.ceil(len(extracted) / cols)
        tile_w, tile_h = 426, 240
        pad = 6
        canvas_w = cols * tile_w + (cols + 1) * pad
        canvas_h = rows * tile_h + (rows + 1) * pad
        canvas = Image.new("RGB", (canvas_w, canvas_h), (14, 15, 18))
        draw = ImageDraw.Draw(canvas)

        for pos, (idx, img_path, sharp) in enumerate(extracted):
            r = pos // cols
            c = pos % cols
            x0 = pad + c * (tile_w + pad)
            y0 = pad + r * (tile_h + pad)
            try:
                with Image.open(img_path) as im:
                    im_rgb = im.convert("RGB")
                    im_rgb.thumbnail((tile_w, tile_h), Image.Resampling.LANCZOS)
                    ox = x0 + (tile_w - im_rgb.width) // 2
                    oy = y0 + (tile_h - im_rgb.height) // 2
                    canvas.paste(im_rgb, (ox, oy))
            except Exception:
                pass
            # Subtle dark pill label (#1..#9 + sharpness)
            label = f"#{idx}  S:{sharp:.0f}"
            draw.rectangle([x0 + 6, y0 + 6, x0 + 96, y0 + 28], fill=(17, 18, 23))
            draw.text((x0 + 12, y0 + 11), label, fill=(235, 238, 248))

        sheet_path = cand_dir / "cand_sheet.jpg"
        canvas.save(sheet_path, "JPEG", quality=88)

    # Pick top 3 sharpest spread across timeline as suggested defaults
    suggested = [1, 5, 9] if len(extracted) >= 9 else [e[0] for e in extracted[:3]]
    if len(extracted) >= 3:
        thirds = [extracted[0:3], extracted[3:6], extracted[6:9]]
        best = []
        for grp in thirds:
            if grp:
                best.append(max(grp, key=lambda x: x[2])[0])
        if len(best) >= 3:
            suggested = sorted(best)

    return {
        "count": len(extracted),
        "sheetPath": str(sheet_path) if sheet_path else None,
        "sharpness": sharpness_map,
        "suggestedPicks": suggested,
    }


def prep_clip(
    raw_path: Path,
    work_clip_dir: Path,
    target_res: str = "1080p",
    use_gpu: bool = True,
    fast_bootstrap: bool = False,
) -> dict[str, Any]:
    """Run smart match-resolution proxy prep + candidate frame extraction on one clip."""
    work_clip_dir.mkdir(parents=True, exist_ok=True)
    info = probe_video(raw_path)
    duration = info["duration"]
    height = info["height"]
    width = info["width"]
    fps = info["fps"] or 24.0
    size_mb = info["size_mb"]

    target_key = target_res.lower().strip()
    target_h = RES_HEIGHT_MAP.get(target_key, 1080)
    flagged_long = duration > 30.0
    needs_pad = 0.0 < duration < 3.00
    billed_sec = 3.04 if needs_pad else round(duration, 2)

    # Fast Step-2 bootstrap: only grab 3 quick keyframes, skip heavy proxy encode
    if fast_bootstrap:
        cand = extract_candidates(
            raw_path,
            work_clip_dir / "candidates",
            duration=duration,
            count=3,
            build_sheet=False,
        )
        return {
            "stem": raw_path.stem,
            "proxyMode": "pending",
            "proxyPath": None,
            "durationSec": duration,
            "billedSec": billed_sec,
            "padded": needs_pad,
            "flaggedLong": flagged_long,
            "resolution": f"{width}x{height}" if width and height else "",
            "fps": fps,
            "sizeMb": size_mb,
            "candidateSharpness": cand["sharpness"],
            "pickedFrames": cand["suggestedPicks"],
            "status": "prepped",
        }

    # Smart auto-proxy bypass check
    clean_mp4 = (
        raw_path.suffix.lower() == ".mp4"
        and info["vcodec"] == "h264"
        and info["acodec"] in ("aac", "")
        and size_mb < 25.0
        and (height == 0 or height <= target_h)
        and not needs_pad
    )

    proxy_path: Path | None = None
    proxy_mode = "bypass"

    if not clean_mp4:
        gpu = probe_cuda_nvenc() if use_gpu else {"cuda": False, "nvenc": False, "encoder": "libx264"}
        encoder = gpu["encoder"]
        ffmpeg = get_ffmpeg_exe()
        proxy_path = work_clip_dir / f"proxy_{target_key}.mp4"

        vf_parts: list[str] = []
        if height > target_h:
            vf_parts.append(f"scale=-2:{target_h}")
        if needs_pad:
            pad_extra = max(0.05, 3.04 - duration)
            vf_parts.append(f"tpad=stop_mode=clone:stop_duration={pad_extra:.3f}")

        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        if gpu["cuda"]:
            cmd += ["-hwaccel", "cuda"]
        cmd += ["-i", str(raw_path)]
        if vf_parts:
            cmd += ["-vf", ",".join(vf_parts)]
        if encoder == "h264_nvenc":
            cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-pix_fmt", "yuv420p"]
        else:
            cmd += ["-c:v", "libx264", "-preset", "fast", "-crf", "21", "-pix_fmt", "yuv420p"]

        if info["has_audio"]:
            if needs_pad:
                cmd += ["-af", "apad=whole_dur=3.04", "-c:a", "aac", "-b:a", "128k"]
            else:
                cmd += ["-c:a", "aac", "-b:a", "128k"]
        else:
            cmd += ["-an"]

        if needs_pad:
            cmd += ["-t", "3.04"]
        cmd += ["-movflags", "+faststart", str(proxy_path)]

        proc = _run_cmd(cmd, timeout=300)
        if proc.returncode != 0 and encoder == "h264_nvenc":
            # Automatic fallback to libx264 if NVENC fails on unusual pixel format/input
            cmd_cpu = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(raw_path),
            ]
            if vf_parts:
                cmd_cpu += ["-vf", ",".join(vf_parts)]
            cmd_cpu += ["-c:v", "libx264", "-preset", "fast", "-crf", "21", "-pix_fmt", "yuv420p"]
            if info["has_audio"]:
                if needs_pad:
                    cmd_cpu += ["-af", "apad=whole_dur=3.04", "-c:a", "aac", "-b:a", "128k"]
                else:
                    cmd_cpu += ["-c:a", "aac", "-b:a", "128k"]
            else:
                cmd_cpu += ["-an"]
            if needs_pad:
                cmd_cpu += ["-t", "3.04"]
            cmd_cpu += ["-movflags", "+faststart", str(proxy_path)]
            proc = _run_cmd(cmd_cpu, timeout=300)

        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg proxy failed for {raw_path.name}: {proc.stderr.strip()[:400]}")

        proxy_mode = "padded" if needs_pad else "encoded"

    source_for_cands = proxy_path if (proxy_path and proxy_path.is_file()) else raw_path
    cand = extract_candidates(
        source_for_cands,
        work_clip_dir / "candidates",
        duration=billed_sec if needs_pad else duration,
        count=9,
        build_sheet=True,
    )

    return {
        "stem": raw_path.stem,
        "proxyMode": proxy_mode,
        "proxyPath": str(proxy_path) if proxy_path else None,
        "durationSec": duration,
        "billedSec": billed_sec,
        "padded": needs_pad,
        "flaggedLong": flagged_long,
        "resolution": f"{width}x{height}" if width and height else "",
        "fps": fps,
        "sizeMb": size_mb,
        "candidateSharpness": cand["sharpness"],
        "pickedFrames": cand["suggestedPicks"],
        "anchorFrame": cand["suggestedPicks"][0] if cand["suggestedPicks"] else 1,
        "status": "prepped",
    }


def prep_wave(
    raw_paths: list[Path],
    work_dir: Path,
    target_res: str = "1080p",
    use_gpu: bool = True,
    max_workers: int = 4,
    fast_bootstrap: bool = False,
    on_progress: Callable[[int, int, str, dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Run prep_clip across a list of raw videos concurrently via ThreadPoolExecutor."""
    results: list[dict[str, Any]] = []
    total = len(raw_paths)
    if not total:
        return results

    workers = max(1, min(max_workers, total))
    done_count = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(
                prep_clip,
                rp,
                work_dir / rp.stem,
                target_res,
                use_gpu,
                fast_bootstrap,
            ): rp
            for rp in raw_paths
        }
        for fut in as_completed(future_map):
            rp = future_map[fut]
            done_count += 1
            try:
                res = fut.result()
            except Exception as exc:
                res = {"stem": rp.stem, "status": "failed", "errorMessage": str(exc)}
            results.append(res)
            if on_progress:
                try:
                    on_progress(done_count, total, rp.stem, res)
                except Exception:
                    pass
    return results


def build_composite_ref_board(
    image_paths: list[Path],
    out_path: Path,
    labels: list[str] | None = None,
    canvas_size: tuple[int, int] = (1920, 1080),
) -> Path:
    """Stitch 2+ cast sheets + scale sheet into 1 clean PIL reference board (for Nano Banana's 3-image cap)."""
    valid = [Path(p) for p in image_paths if Path(p).is_file()]
    if not valid:
        raise FileNotFoundError("No valid reference images provided for composite board.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    n = len(valid)
    cols = 2 if n > 1 else 1
    rows = math.ceil(n / cols)
    pad = 12
    header_h = 28
    cw, ch = canvas_size
    tile_w = (cw - (cols + 1) * pad) // cols
    tile_h = (ch - (rows + 1) * pad) // rows

    board = Image.new("RGB", (cw, ch), (14, 15, 18))
    draw = ImageDraw.Draw(board)

    for idx, img_path in enumerate(valid):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (tile_w + pad)
        y0 = pad + r * (tile_h + pad)
        draw.rectangle([x0, y0, x0 + tile_w, y0 + header_h], fill=(23, 24, 30))
        lbl = labels[idx] if (labels and idx < len(labels)) else img_path.stem
        draw.text((x0 + 10, y0 + 7), str(lbl)[:60], fill=(229, 231, 235))

        with Image.open(img_path) as im:
            im_rgb = im.convert("RGB")
            im_rgb.thumbnail((tile_w, tile_h - header_h), Image.Resampling.LANCZOS)
            ox = x0 + (tile_w - im_rgb.width) // 2
            oy = y0 + header_h + ((tile_h - header_h) - im_rgb.height) // 2
            board.paste(im_rgb, (ox, oy))

    board.save(out_path, "JPEG", quality=92)
    return out_path


def trim_and_conform(
    src_video: Path,
    restyled_video: Path,
    out_path: Path,
    keep_source_audio: bool = True,
) -> dict[str, Any]:
    """Trim restyled video to exact source duration, conform FPS, and optionally remux original source audio."""
    ffmpeg = get_ffmpeg_exe()
    src_info = probe_video(src_video)
    orig_dur = src_info["duration"]
    orig_fps = src_info["fps"] or 24.0
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(restyled_video)]
    use_src_audio = keep_source_audio and src_info["has_audio"]
    if use_src_audio:
        cmd += ["-i", str(src_video)]

    cmd += [
        "-map", "0:v:0",
        "-r", f"{orig_fps:.3f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
    ]
    if use_src_audio:
        cmd += ["-map", "1:a:0?", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "192k"]

    if orig_dur > 0.0:
        cmd += ["-t", f"{orig_dur:.3f}"]
    cmd += ["-shortest", "-movflags", "+faststart", str(out_path)]

    proc = _run_cmd(cmd, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg trim/conform failed: {proc.stderr.strip()[:400]}")

    out_info = probe_video(out_path)
    return {
        "outPath": str(out_path),
        "durationSec": out_info["duration"],
        "fps": out_info["fps"],
        "sizeMb": out_info["size_mb"],
    }
