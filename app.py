import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse

from config import (
    FRONTEND_DIR,
    GEMINI_API_KEY,
    LAYOUT_STYLES,
    MAX_DOWNLOAD_MINUTES,
    MAX_UPLOAD_MB,
    STREAM_TYPES,
    SUBTITLE_STYLES,
    WORK_DIR,
)
from models import CreateJobUrlRequest, JobStatusResponse
from downloader import DownloadError, sanitize_filename, validate_upload_size
from job_manager import job_manager

app = FastAPI(
    title="StreamCut AI",
    description="Автоматический ИИ-монтаж стримов с Twitch, YouTube и локальных видео",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", response_class=HTMLResponse)
async def serve_frontend():
    index_file = FRONTEND_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h1>StreamCut AI API запущен</h1>", status_code=200)
    return HTMLResponse(index_file.read_text(encoding="utf-8"))


@app.get("/api/health")
async def health():
    ffmpeg_ok = shutil.which("ffmpeg") is not None
    ytdlp_ok = shutil.which("yt-dlp") is not None
    return {
        "status": "ok",
        "service": "StreamCut AI",
        "ffmpeg": ffmpeg_ok,
        "yt_dlp": ytdlp_ok,
        "gemini_configured": bool(GEMINI_API_KEY),
        "max_upload_mb": MAX_UPLOAD_MB,
        "max_download_minutes": MAX_DOWNLOAD_MINUTES,
    }


@app.get("/api/presets")
async def get_presets():
    return {
        "layout_styles": list(LAYOUT_STYLES.values()),
        "subtitle_styles": list(SUBTITLE_STYLES.values()),
        "stream_types": STREAM_TYPES,
    }


@app.post("/api/jobs/url", response_model=JobStatusResponse)
async def create_job_from_url(req: CreateJobUrlRequest):
    if not req.url.strip().startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400,
            detail="Укажите корректную ссылку, начинающуюся с https:// (Twitch VOD, Twitch Clip, YouTube или MP4).",
        )
    return job_manager.create_url_job(req)


@app.post("/api/jobs/upload", response_model=JobStatusResponse)
async def create_job_from_upload(
    file: UploadFile = File(...),
    style: str = Form("auto"),
    subtitle_style: str = Form("auto"),
    facecam_position: str = Form("auto"),
    clip_count: int = Form(3),
    clip_duration: int = Form(35),
    language: str = Form("ru"),
    gemini_api_key: Optional[str] = Form(None),
):
    job_id = uuid.uuid4().hex[:12]
    job_dir = WORK_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    orig_name = sanitize_filename(file.filename or "stream.mp4")
    ext = Path(orig_name).suffix.lower() or ".mp4"
    if ext not in {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}:
        ext = ".mp4"
    dest = job_dir / f"source{ext}"

    total_bytes = 0
    try:
        with dest.open("wb") as out_f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                validate_upload_size(total_bytes)
                out_f.write(chunk)
    except DownloadError as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(status_code=413, detail=str(exc))
    except Exception as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Ошибка сохранения файла: {exc}")

    return job_manager.create_upload_job(
        source_path=dest,
        original_name=orig_name,
        style=style,
        subtitle_style=subtitle_style,
        facecam_position=facecam_position,
        clip_count=max(1, min(8, clip_count)),
        clip_duration=max(10, min(90, clip_duration)),
        language=language,
        gemini_api_key=gemini_api_key,
    )


@app.get("/api/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(job_id: str):
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена или срок хранения истёк.")
    return job


@app.get("/api/jobs/{job_id}/clips/{filename}")
async def get_clip_file(
    job_id: str,
    filename: str,
    download: int = Query(default=0),
):
    safe_name = Path(filename).name
    target = WORK_DIR / job_id / "clips" / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Файл клипа не найден.")

    media_type = "video/mp4"
    if safe_name.endswith(".jpg"):
        media_type = "image/jpeg"
    elif safe_name.endswith(".srt"):
        media_type = "text/plain; charset=utf-8"

    headers = {}
    if download == 1:
        headers["Content-Disposition"] = f'attachment; filename="streamcut_{safe_name}"'
    return FileResponse(path=target, media_type=media_type, headers=headers)


@app.get("/api/jobs/{job_id}/archive.zip")
async def download_job_archive(job_id: str):
    zip_path = WORK_DIR / job_id / "streamcut_clips.zip"
    if not zip_path.exists():
        raise HTTPException(status_code=404, detail="ZIP-архив ещё не готов или удалён.")
    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=f"streamcut_{job_id}.zip",
    )
