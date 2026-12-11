import asyncio
import shutil
import time
import uuid
from pathlib import Path
from typing import Dict, Optional

from config import JOB_TTL_SECONDS, LAYOUT_STYLES, SUBTITLE_STYLES, WORK_DIR
from models import CreateJobUrlRequest, JobStatusResponse
from analyzer import analyze_stream
from downloader import DownloadError, download_from_url
from editor import package_clips_zip, render_clip


class JobManager:
    def __init__(self) -> None:
        self.jobs: Dict[str, JobStatusResponse] = {}
        self._tasks: Dict[str, asyncio.Task] = {}

    def cleanup_expired(self) -> None:
        """Delete old /tmp job directories to keep Render Free storage clean."""
        now = time.time()
        expired_ids = [
            jid for jid, job in self.jobs.items() if (now - job.updated_at) > JOB_TTL_SECONDS
        ]
        for jid in expired_ids:
            self.jobs.pop(jid, None)
            self._tasks.pop(jid, None)
            job_dir = WORK_DIR / jid
            if job_dir.exists():
                shutil.rmtree(job_dir, ignore_errors=True)

        if WORK_DIR.exists():
            for child in WORK_DIR.iterdir():
                if child.is_dir() and child.name not in self.jobs:
                    try:
                        age = now - child.stat().st_mtime
                        if age > JOB_TTL_SECONDS:
                            shutil.rmtree(child, ignore_errors=True)
                    except OSError:
                        pass

    def _log(self, job_id: str, msg: str) -> None:
        job = self.jobs.get(job_id)
        if not job:
            return
        ts = time.strftime("%H:%M:%S")
        job.logs.append(f"[{ts}] {msg}")
        job.updated_at = time.time()

    def _update(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        progress: Optional[int] = None,
        stage_label: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        job = self.jobs.get(job_id)
        if not job:
            return
        if status is not None:
            job.status = status  # type: ignore[assignment]
        if progress is not None:
            job.progress = progress
        if stage_label is not None:
            job.stage_label = stage_label
        if error is not None:
            job.error = error
        job.updated_at = time.time()

    def get_job(self, job_id: str) -> Optional[JobStatusResponse]:
        return self.jobs.get(job_id)

    def create_url_job(self, req: CreateJobUrlRequest) -> JobStatusResponse:
        self.cleanup_expired()
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        job = JobStatusResponse(
            job_id=job_id,
            status="queued",
            progress=2,
            stage_label="Задача поставлена в очередь",
            created_at=now,
            updated_at=now,
        )
        self.jobs[job_id] = job
        self._log(job_id, "Создана задача обработки ссылки.")
        task = asyncio.create_task(self._run_url_pipeline(job_id, req))
        self._tasks[job_id] = task
        return job

    def create_upload_job(
        self,
        source_path: Path,
        original_name: str,
        style: str,
        subtitle_style: str,
        facecam_position: str,
        clip_count: int,
        clip_duration: int,
        language: str,
        gemini_api_key: Optional[str] = None,
    ) -> JobStatusResponse:
        self.cleanup_expired()
        job_id = source_path.parent.name
        now = time.time()
        job = JobStatusResponse(
            job_id=job_id,
            status="analyzing",
            progress=35,
            stage_label="Файл загружен, запускаем ИИ-анализ",
            source_title=original_name,
            source_platform="Локальный файл",
            created_at=now,
            updated_at=now,
        )
        self.jobs[job_id] = job
        self._log(job_id, f"Файл «{original_name}» загружен на сервер.")
        task = asyncio.create_task(
            self._run_core_pipeline(
                job_id=job_id,
                source_path=source_path,
                style=style,
                subtitle_style=subtitle_style,
                facecam_position=facecam_position,
                clip_count=clip_count,
                clip_duration=clip_duration,
                language=language,
                gemini_api_key=gemini_api_key,
            )
        )
        self._tasks[job_id] = task
        return job

    async def _run_url_pipeline(self, job_id: str, req: CreateJobUrlRequest) -> None:
        job_dir = WORK_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._update(job_id, status="downloading", progress=6, stage_label="Скачиваем стрим: 0%")

            def _on_dl_progress(dl_pct: int, label: str) -> None:
                # Map download 0..100% smoothly onto overall progress 6..42%
                overall = 6 + int((dl_pct / 100.0) * 36)
                self._update(job_id, status="downloading", progress=overall, stage_label=label)

            source_path, title, platform = await download_from_url(
                url=req.url,
                job_dir=job_dir,
                section_start=req.section_start,
                section_end=req.section_end,
                log_cb=lambda m: self._log(job_id, m),
                progress_cb=_on_dl_progress,
            )
            job = self.jobs[job_id]
            job.source_title = title
            job.source_platform = platform
            await self._run_core_pipeline(
                job_id=job_id,
                source_path=source_path,
                style=req.style,
                subtitle_style=req.subtitle_style,
                facecam_position=req.facecam_position,
                clip_count=req.clip_count,
                clip_duration=req.clip_duration,
                language=req.language,
                gemini_api_key=req.gemini_api_key,
            )
        except DownloadError as exc:
            self._log(job_id, f"Ошибка загрузки: {exc}")
            self._update(job_id, status="failed", progress=100, stage_label="Ошибка загрузки", error=str(exc))
        except Exception as exc:
            self._log(job_id, f"Критическая ошибка: {exc}")
            self._update(job_id, status="failed", progress=100, stage_label="Ошибка обработки", error=str(exc))

    async def _run_core_pipeline(
        self,
        job_id: str,
        source_path: Path,
        style: str,
        subtitle_style: str,
        facecam_position: str,
        clip_count: int,
        clip_duration: int,
        language: str,
        gemini_api_key: Optional[str],
    ) -> None:
        job_dir = WORK_DIR / job_id
        loop = asyncio.get_running_loop()
        try:
            self._update(
                job_id,
                status="analyzing",
                progress=45,
                stage_label="ИИ определяет формат стрима, веб-камеру и хайлайты...",
            )
            analysis, subtitles = await analyze_stream(
                video_path=source_path,
                job_dir=job_dir,
                clip_count=clip_count,
                clip_duration=clip_duration,
                facecam_position=facecam_position,
                language=language,
                gemini_api_key_override=gemini_api_key,
                log_cb=lambda m: self._log(job_id, m),
            )
            job = self.jobs[job_id]
            job.analysis = analysis

            chosen_style = (
                analysis.recommended_style
                if (style == "auto" or style not in LAYOUT_STYLES)
                else style
            )
            chosen_subs = (
                analysis.recommended_subtitles
                if (subtitle_style == "auto" or subtitle_style not in SUBTITLE_STYLES)
                else subtitle_style
            )

            self._log(
                job_id,
                f"Формат: {analysis.stream_type_label}. Выбран стиль «{LAYOUT_STYLES[chosen_style]['name']}», "
                f"субтитры «{SUBTITLE_STYLES[chosen_subs]['name']}». Найдено моментов: {len(analysis.moments)}.",
            )

            self._update(
                job_id,
                status="rendering",
                progress=58,
                stage_label=f"Монтируем клипы ({len(analysis.moments)} шт.) через FFmpeg...",
            )

            rendered = []
            total = max(1, len(analysis.moments))
            for i, moment in enumerate(analysis.moments):
                self._log(
                    job_id,
                    f"Рендерим клип {i + 1}/{total}: «{moment.title}» ({moment.start:.1f}s – {moment.end:.1f}s)...",
                )
                clip = await loop.run_in_executor(
                    None,
                    render_clip,
                    source_path,
                    job_dir,
                    job_id,
                    moment,
                    chosen_style,
                    chosen_subs,
                    analysis.source_width,
                    analysis.source_height,
                    analysis.facecam_box,
                    subtitles,
                )
                rendered.append(clip)
                job.clips = list(rendered)
                pct = 60 + int(((i + 1) / total) * 35)
                self._update(
                    job_id,
                    progress=pct,
                    stage_label=f"Готово клипов: {i + 1} из {total}",
                )

            zip_path = await loop.run_in_executor(None, package_clips_zip, job_dir, rendered)
            if zip_path.exists():
                job.zip_url = f"/api/jobs/{job_id}/archive.zip"

            try:
                if source_path.exists():
                    source_path.unlink()
            except OSError:
                pass

            self._log(job_id, f"Монтаж завершён! Собрано {len(rendered)} клипов и ZIP-архив.")
            self._update(job_id, status="completed", progress=100, stage_label="Монтаж завершён!")

        except Exception as exc:
            self._log(job_id, f"Ошибка монтажа: {exc}")
            self._update(job_id, status="failed", progress=100, stage_label="Ошибка монтажа", error=str(exc))


job_manager = JobManager()