import subprocess
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

from config import LAYOUT_STYLES
from models import BoundingBox, HighlightMoment, RenderedClip, SubtitleSegment
from subtitles import generate_subtitle_files, slice_segments_for_clip


def _parse_resolution(res_str: str) -> Tuple[int, int]:
    w, h = res_str.lower().split("x")
    return int(w), int(h)


def _escape_ffmpeg_path(path: Path) -> str:
    """Escape path for FFmpeg libass filter argument."""
    raw = str(path.resolve()).replace("\\", "/")
    raw = raw.replace(":", "\\:").replace("'", "\\'")
    return raw


def _pixel_box(box: BoundingBox, src_w: int, src_h: int) -> Tuple[int, int, int, int]:
    """Convert normalized BoundingBox into clamped even pixel coordinates (x, y, w, h)."""
    w = max(64, int(round(box.w * src_w)))
    h = max(64, int(round(box.h * src_h)))
    x = max(0, int(round(box.x * src_w)))
    y = max(0, int(round(box.y * src_h)))
    if x + w > src_w:
        x = max(0, src_w - w)
    if y + h > src_h:
        y = max(0, src_h - h)
    # Force even dimensions for yuv420p
    w = max(64, w - (w % 2))
    h = max(64, h - (h % 2))
    x = x - (x % 2)
    y = y - (y % 2)
    return x, y, w, h


def _default_facecam_box(corner: str = "top_right") -> BoundingBox:
    presets = {
        "top_left": BoundingBox(x=0.01, y=0.02, w=0.28, h=0.30, corner="top_left"),
        "top_right": BoundingBox(x=0.71, y=0.02, w=0.28, h=0.30, corner="top_right"),
        "bottom_left": BoundingBox(x=0.01, y=0.68, w=0.28, h=0.30, corner="bottom_left"),
        "bottom_right": BoundingBox(x=0.71, y=0.68, w=0.28, h=0.30, corner="bottom_right"),
    }
    return presets.get(corner, presets["top_right"])


def build_filter_complex(
    style_id: str,
    src_w: int,
    src_h: int,
    facecam_box: Optional[BoundingBox],
    ass_path: Optional[Path],
    subtitle_style_id: str,
) -> Tuple[str, Tuple[int, int]]:
    """
    Build real FFmpeg filter_complex graph for any of the 10 StreamCut AI layout styles.
    """
    style = LAYOUT_STYLES.get(style_id, LAYOUT_STYLES["split_cam_top"])
    out_w, out_h = _parse_resolution(style.get("resolution", "1080x1920"))

    cam_box = facecam_box or _default_facecam_box("top_right")
    cx, cy, cw, ch = _pixel_box(cam_box, src_w, src_h)

    sub_filter = ""
    if ass_path is not None and subtitle_style_id != "none" and ass_path.exists():
        sub_filter = f",ass='{_escape_ffmpeg_path(ass_path)}'"

    # 1 & 2: Classic Facecam Top / Game-Movie-Reaction Bottom (40/60 or 50/50)
    if style_id in ("split_cam_top", "split_cam_top_50"):
        cam_ratio = float(style.get("cam_ratio", 0.40))
        top_h = int(round(out_h * cam_ratio))
        top_h -= top_h % 2
        bot_h = out_h - top_h

        graph = (
            f"[0:v]split=2[vcam][vmain];"
            f"[vcam]crop={cw}:{ch}:{cx}:{cy},"
            f"scale={out_w}:{top_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{top_h},setsar=1[top];"
            f"[vmain]scale={out_w}:{bot_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{bot_h},setsar=1[bot];"
            f"[top][bot]vstack=inputs=2,"
            f"drawbox=x=0:y={top_h - 3}:w={out_w}:h=6:color=0x9146FF@0.95:t=fill"
            f"{sub_filter}[vout]"
        )
        return graph, (out_w, out_h)

    # 3: Neon Esports HUD (split screen + high-contrast color grade + dual neon bar)
    if style_id == "gamer_hud_neon":
        top_h = 690
        bot_h = out_h - top_h
        graph = (
            f"[0:v]split=2[vcam][vmain];"
            f"[vcam]crop={cw}:{ch}:{cx}:{cy},"
            f"scale={out_w}:{top_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{top_h},eq=contrast=1.08:saturation=1.18,setsar=1[top];"
            f"[vmain]scale={out_w}:{bot_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{bot_h},eq=contrast=1.12:saturation=1.24:brightness=0.01,setsar=1[bot];"
            f"[top][bot]vstack=inputs=2,"
            f"drawbox=x=0:y={top_h - 5}:w={out_w}:h=5:color=0x9146FF@1.0:t=fill,"
            f"drawbox=x=0:y={top_h}:w={out_w}:h=4:color=0x00E5FF@1.0:t=fill,"
            f"drawbox=x=0:y=0:w={out_w}:h=8:color=0x9146FF@0.9:t=fill"
            f"{sub_filter}[vout]"
        )
        return graph, (out_w, out_h)

    # 4: Cinema Screen + Blurred Background + Floating Top Facecam (ideal for movie/anime/reactions)
    if style_id == "pip_blur_bg":
        cam_w = 640
        cam_h = 460
        cam_x = (out_w - cam_w) // 2
        cam_y = 140
        main_h = 608  # exact 16:9 at width 1080
        main_y = 740
        graph = (
            f"[0:v]split=3[vbg][vcam][vmain];"
            f"[vbg]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{out_h},boxblur=24:6,eq=brightness=-0.16,setsar=1[bg];"
            f"[vcam]crop={cw}:{ch}:{cx}:{cy},"
            f"scale={cam_w}:{cam_h}:force_original_aspect_ratio=increase,"
            f"crop={cam_w}:{cam_h},pad={cam_w + 10}:{cam_h + 10}:5:5:color=0x9146FF,setsar=1[cam];"
            f"[vmain]scale={out_w}:{main_h}:force_original_aspect_ratio=decrease,"
            f"pad={out_w}:{main_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[main];"
            f"[bg][main]overlay=0:{main_y}[bg1];"
            f"[bg1][cam]overlay={cam_x - 5}:{cam_y}"
            f"{sub_filter}[vout]"
        )
        return graph, (out_w, out_h)

    # 5: Full Vertical Gameplay + Compact PiP Facecam Box at top
    if style_id == "full_gameplay_pip":
        pip_w, pip_h = 360, 270
        pip_x = (out_w - pip_w) // 2
        pip_y = 90
        graph = (
            f"[0:v]split=2[vmain][vcam];"
            f"[vmain]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{out_h},setsar=1[main];"
            f"[vcam]crop={cw}:{ch}:{cx}:{cy},"
            f"scale={pip_w}:{pip_h}:force_original_aspect_ratio=increase,"
            f"crop={pip_w}:{pip_h},pad={pip_w + 8}:{pip_h + 8}:4:4:color=0x00E5FF,setsar=1[pip];"
            f"[main][pip]overlay={pip_x - 4}:{pip_y}"
            f"{sub_filter}[vout]"
        )
        return graph, (out_w, out_h)

    # 6: Just Chatting / Face Close-Up (smart vertical crop centered on face/center)
    if style_id == "just_chatting_zoom":
        # Center crop horizontally around detected facecam center (or frame center)
        target_crop_w = min(src_w, int(round(src_h * (9 / 16))))
        target_crop_w -= target_crop_w % 2
        center_x = cx + cw // 2 if facecam_box else src_w // 2
        crop_x = max(0, min(src_w - target_crop_w, center_x - target_crop_w // 2))
        crop_x -= crop_x % 2
        graph = (
            f"[0:v]crop={target_crop_w}:{src_h}:{crop_x}:0,"
            f"scale={out_w}:{out_h}:flags=lanczos,eq=contrast=1.04:saturation=1.08,setsar=1"
            f"{sub_filter}[vout]"
        )
        return graph, (out_w, out_h)

    # 7: Podcast / Dual Speakers (left half top, right half bottom)
    if style_id == "podcast_dual":
        half_w = (src_w // 2) - ((src_w // 2) % 2)
        half_out_h = out_h // 2
        graph = (
            f"[0:v]split=2[vleft][vright];"
            f"[vleft]crop={half_w}:{src_h}:0:0,"
            f"scale={out_w}:{half_out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{half_out_h},setsar=1[top];"
            f"[vright]crop={half_w}:{src_h}:{half_w}:0,"
            f"scale={out_w}:{half_out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{half_out_h},setsar=1[bot];"
            f"[top][bot]vstack=inputs=2,"
            f"drawbox=x=0:y={half_out_h - 3}:w={out_w}:h=6:color=0xFFFFFF@0.85:t=fill"
            f"{sub_filter}[vout]"
        )
        return graph, (out_w, out_h)

    # 8: Retro VHS / Phonk Edit (split screen + retro color grade + subtle noise + vignette)
    if style_id == "retro_vhs_clip":
        top_h = 730
        bot_h = out_h - top_h
        graph = (
            f"[0:v]split=2[vcam][vmain];"
            f"[vcam]crop={cw}:{ch}:{cx}:{cy},"
            f"scale={out_w}:{top_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{top_h},setsar=1[top];"
            f"[vmain]scale={out_w}:{bot_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{bot_h},setsar=1[bot];"
            f"[top][bot]vstack=inputs=2,"
            f"eq=contrast=1.18:saturation=1.30:gamma_r=1.06:gamma_b=1.08,"
            f"noise=alls=8:allf=t,vignette=PI/5,"
            f"drawbox=x=0:y={top_h - 2}:w={out_w}:h=4:color=0xFF2A85@0.9:t=fill"
            f"{sub_filter}[vout]"
        )
        return graph, (out_w, out_h)

    # 9: Square 1:1 (Telegram / VK) with facecam top & screen bottom
    if style_id == "square_feed":
        top_h = 454
        bot_h = out_h - top_h
        graph = (
            f"[0:v]split=2[vcam][vmain];"
            f"[vcam]crop={cw}:{ch}:{cx}:{cy},"
            f"scale={out_w}:{top_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{top_h},setsar=1[top];"
            f"[vmain]scale={out_w}:{bot_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{bot_h},setsar=1[bot];"
            f"[top][bot]vstack=inputs=2,"
            f"drawbox=x=0:y={top_h - 2}:w={out_w}:h=4:color=0x9146FF@0.9:t=fill"
            f"{sub_filter}[vout]"
        )
        return graph, (out_w, out_h)

    # 10: Cinematic 16:9 YouTube Highlight
    graph = (
        f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,"
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"eq=contrast=1.05:saturation=1.10,setsar=1"
        f"{sub_filter}[vout]"
    )
    return graph, (out_w, out_h)


def render_clip(
    source_path: Path,
    job_dir: Path,
    job_id: str,
    moment: HighlightMoment,
    style_id: str,
    subtitle_style_id: str,
    src_w: int,
    src_h: int,
    facecam_box: Optional[BoundingBox],
    all_subtitles: List[SubtitleSegment],
) -> RenderedClip:
    """
    Render a single highlight clip using FFmpeg with layout filter_complex,
    burned-in styled ASS subtitles, normalized audio, and iPhone-Safari-safe H.264.
    """
    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    clip_id = f"clip_{moment.index:02d}"
    out_mp4 = clips_dir / f"{clip_id}.mp4"
    out_jpg = clips_dir / f"{clip_id}.jpg"
    out_ass = clips_dir / f"{clip_id}.ass"
    out_srt = clips_dir / f"{clip_id}.srt"

    style = LAYOUT_STYLES.get(style_id, LAYOUT_STYLES["split_cam_top"])
    play_res = _parse_resolution(style.get("resolution", "1080x1920"))

    clip_subs = slice_segments_for_clip(all_subtitles, moment.start, moment.end)
    generate_subtitle_files(clip_subs, subtitle_style_id, play_res, out_ass, out_srt)

    filter_graph, _ = build_filter_complex(
        style_id=style_id,
        src_w=src_w,
        src_h=src_h,
        facecam_box=facecam_box,
        ass_path=out_ass if clip_subs else None,
        subtitle_style_id=subtitle_style_id,
    )

    clip_dur = max(1.0, moment.end - moment.start)

    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{moment.start:.3f}",
        "-t",
        f"{clip_dur:.3f}",
        "-i",
        str(source_path),
        "-filter_complex",
        filter_graph,
        "-map",
        "[vout]",
        "-map",
        "0:a?",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "30",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-af",
        "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]

    res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if res.returncode != 0 or not out_mp4.exists():
        # Fallback without loudnorm (e.g., silent video without audio stream)
        cmd_no_af = [c for c in cmd if c not in ("-af", "loudnorm=I=-14:TP=-1.5:LRA=11")]
        res2 = subprocess.run(cmd_no_af, capture_output=True, text=True, timeout=300)
        if res2.returncode != 0 or not out_mp4.exists():
            err_tail = (res2.stderr or res.stderr)[-400:]
            raise RuntimeError(f"Ошибка рендера клипа {clip_id}: {err_tail}")

    # Generate thumbnail frame at 25% of clip
    thumb_t = min(max(0.5, clip_dur * 0.25), max(0.5, clip_dur - 0.5))
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{thumb_t:.2f}",
            "-i",
            str(out_mp4),
            "-vframes",
            "1",
            "-q:v",
            "4",
            str(out_jpg),
        ],
        capture_output=True,
        timeout=30,
    )

    size_mb = round(out_mp4.stat().st_size / (1024 * 1024), 2)
    return RenderedClip(
        index=moment.index,
        clip_id=clip_id,
        title=moment.title,
        hook=moment.hook,
        reason=moment.reason,
        viral_score=moment.viral_score,
        start=round(moment.start, 2),
        end=round(moment.end, 2),
        duration=round(clip_dur, 2),
        style_used=style_id,
        subtitle_style_used=subtitle_style_id,
        video_url=f"/api/jobs/{job_id}/clips/{clip_id}.mp4",
        download_url=f"/api/jobs/{job_id}/clips/{clip_id}.mp4?download=1",
        thumbnail_url=f"/api/jobs/{job_id}/clips/{clip_id}.jpg" if out_jpg.exists() else None,
        srt_url=f"/api/jobs/{job_id}/clips/{clip_id}.srt" if out_srt.exists() else None,
        file_size_mb=size_mb,
    )


def package_clips_zip(job_dir: Path, clips: List[RenderedClip]) -> Path:
    """Create a downloadable ZIP bundle of all rendered MP4 clips and SRT subtitles."""
    zip_path = job_dir / "streamcut_clips.zip"
    clips_dir = job_dir / "clips"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for clip in clips:
            mp4 = clips_dir / f"{clip.clip_id}.mp4"
            srt = clips_dir / f"{clip.clip_id}.srt"
            if mp4.exists():
                zf.write(mp4, arcname=f"{clip.clip_id}_{clip.style_used}.mp4")
            if srt.exists() and srt.stat().st_size > 0:
                zf.write(srt, arcname=f"{clip.clip_id}.srt")
    return zip_path
