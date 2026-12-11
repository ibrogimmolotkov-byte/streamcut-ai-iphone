import asyncio
import json
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional, Tuple
from urllib.parse import urlparse

from config import MAX_DOWNLOAD_MINUTES, MAX_UPLOAD_MB

# Fast default slice for long Twitch VODs on Render Free (512 MB RAM, 0.1 vCPU)
FAST_DEFAULT_VOD_MINUTES = 8

_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)%")
_FFMPEG_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")
_SPEED_RE = re.compile(r"at\s+([^\s]+/s)")


class DownloadError(RuntimeError):
    """User-facing download error with clear Russian explanation."""


def detect_platform(url: str) -> str:
    host = (urlparse(url).netloc or "").lower()
    if "twitch.tv" in host:
        if "/clip/" in url.lower() or "clips.twitch.tv" in host:
            return "Twitch Clip"
        return "Twitch VOD"
    if "youtube.com" in host or "youtu.be" in host:
        return "YouTube"
    if "kick.com" in host:
        return "Kick"
    if url.lower().split("?")[0].endswith((".mp4", ".mov", ".mkv", ".webm")):
        return "Прямая ссылка"
    return "Видео по ссылке"


def _parse_hhmmss(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    parts = raw.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 1:
        return max(0, nums[0])
    if len(nums) == 2:
        return max(0, nums[0] * 60 + nums[1])
    if len(nums) == 3:
        return max(0, nums[0] * 3600 + nums[1] * 60 + nums[2])
    return None


def _friendly_ytdlp_error(stderr: str, platform: str) -> str:
    low = stderr.lower()
    if "subscriber-only" in low or "sub-only" in low or "authentication" in low or "login" in low:
        return (
            f"{platform}: видео доступно только подписчикам или требует авторизацию. "
            "Откройте публичный VOD/клип или загрузите файл напрямую."
        )
    if "drm" in low or "encrypted" in low:
        return f"{platform}: видео защищено DRM и не может быть скачано сервером."
    if "404" in low or "not found" in low or "does not exist" in low or "removed" in low:
        return f"{platform}: видео не найдено или удалено. Проверьте ссылку."
    if "is live" in low or "live stream" in low:
        return (
            f"{platform}: сейчас идёт прямой эфир. Для нарезки дождитесь сохранения записи (VOD) "
            "или вставьте ссылку на готовый Twitch-клип."
        )
    if "geo" in low or "not available in your country" in low:
        return f"{platform}: видео ограничено по региону на сервере."
    if "sign in to confirm you’re not a bot" in low or "confirm you're not a bot" in low:
        return (
            "YouTube запросил антибот-проверку на облачном IP. Попробуйте ссылку с Twitch "
            "или загрузите видеофайлом напрямую."
        )
    short = stderr.strip().splitlines()[-1] if stderr.strip() else "неизвестная ошибка"
    return f"Не удалось скачать видео ({platform}): {short[:220]}"


def probe_remote_metadata(url: str) -> dict:
    """Fast yt-dlp metadata probe without downloading video."""
    cmd = [
        "yt-dlp",
        "--dump-single-json",
        "--no-playlist",
        "--no-warnings",
        "--socket-timeout",
        "15",
        url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
    if res.returncode != 0:
        raise DownloadError(_friendly_ytdlp_error(res.stderr, detect_platform(url)))
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise DownloadError(f"Не удалось прочитать метаданные видео: {exc}")


async def _run_ytdlp_with_progress(
    cmd: list[str],
    expected_duration: float,
    progress_cb: Optional[Callable[[int, str], None]],
    timeout_sec: int = 360,
) -> Tuple[int, str]:
    """Run yt-dlp asynchronously and stream real download % (from yt-dlp or ffmpeg time=) to progress_cb."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    tail_lines: list[str] = []
    last_pct = -1

    async def _read_stream() -> None:
        nonlocal last_pct
        assert proc.stdout is not None
        buf = b""
        while True:
            chunk = await proc.stdout.read(256)
            if not chunk:
                break
            buf += chunk
            # Split on either \n or \r (ffmpeg uses \r for progress updates)
            while b"\n" in buf or b"\r" in buf:
                n_idx = buf.find(b"\n")
                r_idx = buf.find(b"\r")
                idxs = [i for i in (n_idx, r_idx) if i != -1]
                cut = min(idxs)
                raw_line = buf[:cut].decode("utf-8", errors="ignore").strip()
                buf = buf[cut + 1 :]
                if not raw_line:
                    continue
                tail_lines.append(raw_line)
                if len(tail_lines) > 40:
                    tail_lines.pop(0)

                if not progress_cb:
                    continue

                # 1. yt-dlp native percentage line: "[download]  43.2% of ~120MiB at 4.1MiB/s"
                if "[download]" in raw_line:
                    m_pct = _PCT_RE.search(raw_line)
                    if m_pct:
                        pct = int(min(100, max(0, float(m_pct.group(1)))))
                        if pct != last_pct:
                            last_pct = pct
                            m_spd = _SPEED_RE.search(raw_line)
                            spd = f" ({m_spd.group(1)})" if m_spd else ""
                            progress_cb(pct, f"Скачиваем стрим: {pct}%{spd}")
                        continue

                # 2. ffmpeg section-download progress: "frame=... time=00:02:14.20 ..."
                m_time = _FFMPEG_TIME_RE.search(raw_line)
                if m_time and expected_duration > 1.0:
                    cur_s = (
                        int(m_time.group(1)) * 3600
                        + int(m_time.group(2)) * 60
                        + float(m_time.group(3))
                    )
                    pct = int(min(99, max(1, (cur_s / expected_duration) * 100.0)))
                    if pct != last_pct:
                        last_pct = pct
                        mm, ss = divmod(int(cur_s), 60)
                        tot_m, tot_s = divmod(int(expected_duration), 60)
                        progress_cb(
                            pct,
                            f"Скачиваем стрим: {pct}% ({mm:02d}:{ss:02d} / {tot_m:02d}:{tot_s:02d})",
                        )

    try:
        await asyncio.wait_for(_read_stream(), timeout=timeout_sec)
        rc = await asyncio.wait_for(proc.wait(), timeout=15)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        return 1, "Превышено время скачивания. Попробуйте указать более короткий отрезок (например, 5 минут)."

    return rc, "\n".join(tail_lines)


async def download_from_url(
    url: str,
    job_dir: Path,
    section_start: Optional[str] = None,
    section_end: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Tuple[Path, str, str]:
    """
    Fast stream-copy downloader with real-time percentage updates for Twitch VOD, Twitch Clip,
    YouTube, or direct MP4 URLs.
    """
    platform = detect_platform(url)
    if log_cb:
        log_cb(f"Определена платформа: {platform}. Получаем метаданные...")

    loop = asyncio.get_running_loop()
    title = "Стрим"
    duration = 0.0

    # Direct MP4/MOV/MKV URL fast-path
    if platform == "Прямая ссылка":
        out_path = job_dir / "source.mp4"
        cmd = [
            "yt-dlp",
            "--no-playlist",
            "--no-part",
            "--newline",
            "--progress",
            "-o",
            str(out_path),
            url,
        ]
        rc, out_log = await _run_ytdlp_with_progress(cmd, 0.0, progress_cb, timeout_sec=240)
        if rc != 0 or not out_path.exists():
            raise DownloadError(_friendly_ytdlp_error(out_log, platform))
        return out_path, Path(urlparse(url).path).stem or "Видео по ссылке", platform

    # Probe metadata first for Twitch/YouTube/Kick
    try:
        meta = await loop.run_in_executor(None, probe_remote_metadata, url)
        title = meta.get("title") or meta.get("fulltitle") or "Стрим"
        duration = float(meta.get("duration") or 0.0)
        if meta.get("is_live"):
            raise DownloadError(
                f"{platform}: это активный прямой эфир. Вставьте ссылку на запись (VOD) или Twitch-клип."
            )
    except DownloadError:
        raise
    except Exception as exc:
        if log_cb:
            log_cb(f"Предупреждение метаданных: {exc}. Пробуем прямое скачивание...")

    # Calculate fast download window for long streams
    start_sec = _parse_hhmmss(section_start)
    end_sec = _parse_hhmmss(section_end)
    hard_max_sec = min(MAX_DOWNLOAD_MINUTES, 15) * 60
    default_sec = min(FAST_DEFAULT_VOD_MINUTES * 60, hard_max_sec)

    section_arg: Optional[str] = None
    expected_dur = duration
    if start_sec is not None or end_sec is not None:
        s = start_sec or 0
        e = end_sec if (end_sec is not None and end_sec > s) else (s + default_sec)
        if e - s > hard_max_sec:
            e = s + hard_max_sec
            if log_cb:
                log_cb(
                    f"Отрезок ограничен до {hard_max_sec // 60} мин для быстрой работы на Render Free."
                )
        section_arg = f"*{s}-{e}"
        expected_dur = float(e - s)
    elif duration > default_sec:
        s = 30 if duration > (default_sec + 60) else 0
        e = s + default_sec
        section_arg = f"*{s}-{e}"
        expected_dur = float(e - s)
        if log_cb:
            log_cb(
                f"Стрим длинный ({int(duration // 60)} мин). Быстро скачиваем {FAST_DEFAULT_VOD_MINUTES}-минутный фрагмент "
                "(можно задать свой таймкод в полях Начало/Конец)."
            )

    out_template = str(job_dir / "source.%(ext)s")
    format_selector = (
        "best[height<=720][ext=mp4]/"
        "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
        "best[height<=720]/"
        "bestvideo[height<=720]+bestaudio/"
        "best"
    )

    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--no-warnings",
        "--no-part",
        "--newline",
        "--progress",
        "--concurrent-fragments",
        "8",
        "--merge-output-format",
        "mp4",
        "-f",
        format_selector,
        "-o",
        out_template,
    ]
    if section_arg:
        cmd.extend(["--download-sections", section_arg])
    cmd.append(url)

    if log_cb:
        log_cb(f"Быстрая загрузка (720p, без перекодировки) «{title[:55]}»...")

    rc, out_log = await _run_ytdlp_with_progress(cmd, expected_dur, progress_cb, timeout_sec=360)
    if rc != 0:
        raise DownloadError(_friendly_ytdlp_error(out_log, platform))

    candidates = sorted(job_dir.glob("source.*"), key=lambda p: p.stat().st_size, reverse=True)
    video_files = [p for p in candidates if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov", ".ts"}]
    if not video_files:
        raise DownloadError("Файл после скачивания не найден. Попробуйте другую ссылку.")

    final_path = video_files[0]
    size_mb = final_path.stat().st_size / (1024 * 1024)
    if progress_cb:
        progress_cb(100, f"Скачано ({size_mb:.1f} МБ)")
    if log_cb:
        log_cb(f"Видео загружено ({size_mb:.1f} МБ). Переходим к ИИ-анализу.")
    return final_path, title, platform


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w\-.А-Яа-яЁё ]+", "_", name).strip()
    return cleaned[:80] or "stream_upload.mp4"


def validate_upload_size(byte_count: int) -> None:
    limit = MAX_UPLOAD_MB * 1024 * 1024
    if byte_count > limit:
        raise DownloadError(
            f"Файл превышает лимит сервера ({MAX_UPLOAD_MB} МБ). "
            "Сожмите файл или загрузите фрагмент стрима."
        )