import base64
import json
import subprocess
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import cv2
import httpx
import numpy as np

from config import GEMINI_API_KEY, GEMINI_MODEL, LAYOUT_STYLES, STREAM_TYPES, SUBTITLE_STYLES
from models import (
    BoundingBox,
    HighlightMoment,
    StreamAnalysis,
    SubtitleSegment,
    SubtitleWord,
)


def probe_video(video_path: Path) -> Tuple[int, int, float, float, bool]:
    """Return (width, height, duration_sec, fps, has_audio) via ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe не смог прочитать видео: {res.stderr[:200]}")

    data = json.loads(res.stdout)
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream:
        raise RuntimeError("В файле не найдена видеодорожка.")

    width = int(v_stream.get("width") or 1920)
    height = int(v_stream.get("height") or 1080)
    duration = float(
        data.get("format", {}).get("duration") or v_stream.get("duration") or 0.0
    )

    fps = 30.0
    fps_raw = v_stream.get("r_frame_rate") or v_stream.get("avg_frame_rate") or "30/1"
    if "/" in fps_raw:
        num, den = fps_raw.split("/", 1)
        if float(den) > 0:
            fps = round(float(num) / float(den), 2)
    else:
        fps = float(fps_raw)

    return width, height, duration, fps, (a_stream is not None)


def extract_audio_energy_curve(video_path: Path, duration: float) -> np.ndarray:
    """Extract 1-second RMS audio loudness curve using FFmpeg + NumPy."""
    if duration <= 0:
        return np.zeros(1, dtype=np.float32)

    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-ac",
        "1",
        "-ar",
        "8000",
        "-f",
        "s16le",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=180)
    if res.returncode != 0 or not res.stdout:
        return np.ones(max(1, int(duration)), dtype=np.float32) * 0.5

    samples = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    sec_len = 8000
    num_secs = max(1, len(samples) // sec_len)
    trimmed = samples[: num_secs * sec_len].reshape(num_secs, sec_len)
    rms = np.sqrt(np.mean(trimmed ** 2, axis=1) + 1e-9)
    max_val = float(np.max(rms)) if len(rms) else 1.0
    if max_val > 0:
        rms = rms / max_val
    return rms


def pick_energy_highlights(
    energy: np.ndarray,
    duration: float,
    clip_count: int,
    clip_duration: int,
) -> List[HighlightMoment]:
    """Select top non-overlapping high-energy highlight windows from audio RMS curve."""
    if duration <= 2.0:
        return [
            HighlightMoment(
                index=1,
                start=0.0,
                end=max(1.0, duration),
                duration=max(1.0, duration),
                title="Главный момент стрима",
                hook="Самый яркий фрагмент",
                reason="Полный фрагмент видео",
                viral_score=82,
                energy_peak=1.0,
            )
        ]

    target_dur = min(float(clip_duration), max(5.0, duration))
    if duration <= target_dur * 1.15:
        return [
            HighlightMoment(
                index=1,
                start=0.0,
                end=round(duration, 2),
                duration=round(duration, 2),
                title="Ключевой момент стрима",
                hook="Динамичный отрывок",
                reason="Высокая звуковая активность и плотность речи",
                viral_score=86,
                energy_peak=float(np.max(energy)) if len(energy) else 0.8,
            )
        ]

    n = len(energy)
    win = max(3, min(int(target_dur), n))
    # Moving average + peak boost score for every starting second
    scores = []
    for s in range(0, max(1, n - win + 1)):
        seg = energy[s : s + win]
        score = float(0.55 * np.mean(seg) + 0.45 * np.max(seg))
        scores.append((score, s))
    scores.sort(key=lambda x: x[0], reverse=True)

    selected: List[Tuple[float, float, float]] = []
    min_gap = max(3.0, target_dur * 0.65)
    for sc, start_s in scores:
        if len(selected) >= clip_count:
            break
        if all(abs(start_s - prev_s) >= min_gap for _, prev_s, _ in selected):
            end_s = min(duration, float(start_s) + target_dur)
            selected.append((sc, float(start_s), end_s))

    # Guarantee at least 1 clip even if audio was flat
    if not selected:
        selected.append((0.7, 0.0, min(duration, target_dur)))

    # Sort chronologically
    selected.sort(key=lambda x: x[1])
    max_sc = max(s[0] for s in selected) or 1.0

    titles = [
        "Пик эмоций на стриме",
        "Взрывной момент и реакция",
        "Клатч / ключевая сцена",
        "Самый громкий хайлайт",
        "Неожиданный поворот",
        "Лучший момент эфира",
        "Хайп-фрагмент стрима",
        "Финальный аккорд",
    ]
    moments: List[HighlightMoment] = []
    for idx, (sc, start_s, end_s) in enumerate(selected, start=1):
        viral = int(min(98, max(72, 74 + (sc / max_sc) * 22)))
        moments.append(
            HighlightMoment(
                index=idx,
                start=round(start_s, 2),
                end=round(end_s, 2),
                duration=round(end_s - start_s, 2),
                title=titles[(idx - 1) % len(titles)],
                hook="Всплеск громкости и живых эмоций",
                reason="Обнаружен пик аудио-энергии (речь, смех или экшен)",
                viral_score=viral,
                energy_peak=round(sc, 3),
            )
        )
    return moments


def preset_facecam_box(position: str) -> Optional[BoundingBox]:
    if position == "none":
        return None
    mapping = {
        "top_left": BoundingBox(x=0.01, y=0.02, w=0.28, h=0.30, corner="top_left", confidence=1.0, detected_by="manual"),
        "top_right": BoundingBox(x=0.71, y=0.02, w=0.28, h=0.30, corner="top_right", confidence=1.0, detected_by="manual"),
        "bottom_left": BoundingBox(x=0.01, y=0.68, w=0.28, h=0.30, corner="bottom_left", confidence=1.0, detected_by="manual"),
        "bottom_right": BoundingBox(x=0.71, y=0.68, w=0.28, h=0.30, corner="bottom_right", confidence=1.0, detected_by="manual"),
    }
    return mapping.get(position)


def detect_facecam_opencv(video_path: Path, duration: float) -> Tuple[Optional[BoundingBox], bool]:
    """
    Sample 5 frames and run OpenCV Haar frontal face detection to find the streamer's webcam box.
    Returns (BoundingBox | None, is_fullscreen_face).
    """
    cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    if not cascade_path.exists():
        return None, False

    face_cascade = cv2.CascadeClassifier(str(cascade_path))
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return None, False

    detections = []
    frame_w, frame_h = 0, 0
    sample_points = [0.15, 0.32, 0.50, 0.68, 0.85]
    for frac in sample_points:
        t_ms = max(0.0, duration * frac * 1000.0)
        cap.set(cv2.CAP_PROP_POS_MSEC, t_ms)
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        frame_h, frame_w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(
            gray, scaleFactor=1.12, minNeighbors=5, minSize=(42, 42)
        )
        for (fx, fy, fw, fh) in faces:
            detections.append(
                (fx / frame_w, fy / frame_h, fw / frame_w, fh / frame_h)
            )
    cap.release()

    if not detections:
        return None, False

    # Check if face is large and centered (Just Chatting / full-screen webcam)
    med_x = float(np.median([d[0] + d[2] / 2 for d in detections]))
    med_y = float(np.median([d[1] + d[3] / 2 for d in detections]))
    med_w = float(np.median([d[2] for d in detections]))
    med_h = float(np.median([d[3] for d in detections]))

    if 0.30 <= med_x <= 0.70 and med_w >= 0.16:
        box = BoundingBox(
            x=max(0.0, med_x - 0.25),
            y=max(0.0, med_y - 0.30),
            w=min(1.0, 0.50),
            h=min(1.0, 0.60),
            corner="center",
            confidence=0.82,
            detected_by="opencv_haar",
        )
        return box, True

    # Corner webcam overlay: expand around detected face to include shoulders & webcam frame
    cam_w = min(0.38, max(0.24, med_w * 2.6))
    cam_h = min(0.42, max(0.26, med_h * 2.3))
    bx = max(0.0, min(1.0 - cam_w, med_x - cam_w / 2))
    by = max(0.0, min(1.0 - cam_h, med_y - cam_h * 0.42))

    horiz = "left" if med_x < 0.5 else "right"
    vert = "top" if med_y < 0.5 else "bottom"
    corner = f"{vert}_{horiz}"

    return (
        BoundingBox(
            x=round(bx, 3),
            y=round(by, 3),
            w=round(cam_w, 3),
            h=round(cam_h, 3),
            corner=corner,
            confidence=0.85,
            detected_by="opencv_haar",
        ),
        False,
    )


def _extract_keyframes_b64(video_path: Path, duration: float, job_dir: Path, count: int = 4) -> List[str]:
    frames_b64: List[str] = []
    for i in range(count):
        t = max(0.5, duration * ((i + 1) / (count + 1)))
        out_img = job_dir / f"kf_{i}.jpg"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-ss",
                f"{t:.2f}",
                "-i",
                str(video_path),
                "-vframes",
                "1",
                "-vf",
                "scale=640:-2",
                "-q:v",
                "5",
                str(out_img),
            ],
            capture_output=True,
            timeout=20,
        )
        if out_img.exists():
            frames_b64.append(base64.b64encode(out_img.read_bytes()).decode("ascii"))
    return frames_b64


def _extract_compact_audio_b64(video_path: Path, job_dir: Path, max_seconds: int = 480) -> Optional[str]:
    """Extract low-bitrate mono MP3 (up to 8 min ~ 2 MB) for Gemini multimodal audio analysis & transcription."""
    out_mp3 = job_dir / "analysis_audio.mp3"
    res = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(video_path),
            "-t",
            str(max_seconds),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "32k",
            str(out_mp3),
        ],
        capture_output=True,
        timeout=90,
    )
    if res.returncode != 0 or not out_mp3.exists():
        return None
    if out_mp3.stat().st_size > 14 * 1024 * 1024:
        return None
    return base64.b64encode(out_mp3.read_bytes()).decode("ascii")


async def _call_gemini_analysis(
    api_key: str,
    frames_b64: List[str],
    audio_b64: Optional[str],
    duration: float,
    clip_count: int,
    clip_duration: int,
    language: str,
) -> Optional[dict]:
    """Call Gemini 2.5 Flash multimodal API to classify stream, locate facecam, pick highlights & transcribe."""
    prompt = f"""Ты профессиональный ИИ-монтажёр стримов Twitch и YouTube.
Проанализируй приложенные кадры и аудиодорожку стрима (длительность видео: {duration:.1f} сек).

Верни СТРОГО валидный JSON без markdown-обёртки со следующей структурой:
{{
  "stream_type": "gaming" | "reaction" | "movie_watch" | "just_chatting" | "podcast" | "esports",
  "summary": "Краткое описание на русском (1-2 предложения), что происходит на стриме",
  "has_facecam": true | false,
  "facecam_box": {{"x": 0.0..1.0, "y": 0.0..1.0, "w": 0.1..1.0, "h": 0.1..1.0, "corner": "top_left"|"top_right"|"bottom_left"|"bottom_right"|"center"}},
  "recommended_style": "split_cam_top" | "split_cam_top_50" | "gamer_hud_neon" | "pip_blur_bg" | "full_gameplay_pip" | "just_chatting_zoom" | "podcast_dual" | "retro_vhs_clip" | "square_feed" | "cinematic_widescreen",
  "recommended_subtitles": "hormozi_pop" | "neon_twitch" | "rage_bold" | "karaoke_box" | "cinema_clean",
  "moments": [
    {{
      "start": 0.0,
      "end": 30.0,
      "title": "Короткий цепляющий заголовок на русском",
      "hook": "Первая фраза или суть момента",
      "reason": "Почему момент вирусный",
      "viral_score": 88
    }}
  ],
  "subtitles": [
    {{"start": 0.0, "end": 2.4, "text": "Точная расшифровка речи на языке {language}"}}
  ]
}}

Требования:
1. Выбери до {clip_count} лучших непересекающихся моментов длиной примерно {clip_duration} сек в пределах [0, {duration:.1f}].
2. Если в кадре есть веб-камера поверх игры/фильма/реакции, укажи точные нормализованные координаты facecam_box и выбери split_cam_top / split_cam_top_50 / gamer_hud_neon / pip_blur_bg.
3. Расшифруй речь (subtitles) максимально точно для выбранных моментов с короткими сегментами по 1.5-3.5 сек."""

    parts: List[dict] = [{"text": prompt}]
    for img in frames_b64:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": img}})
    if audio_b64:
        parts.append({"inline_data": {"mime_type": "audio/mp3", "data": audio_b64}})

    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.25,
            "responseMimeType": "application/json",
        },
    }

    async with httpx.AsyncClient(timeout=95.0) as client:
        resp = await client.post(endpoint, json=payload)
        if resp.status_code != 200:
            return None
        body = resp.json()
        candidates = body.get("candidates") or []
        if not candidates:
            return None
        text = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
        text = text.strip()
        if text.startswith("```"):
            text = text.strip("`").lstrip("json").strip()
        return json.loads(text)


async def analyze_stream(
    video_path: Path,
    job_dir: Path,
    clip_count: int = 3,
    clip_duration: int = 35,
    facecam_position: str = "auto",
    language: str = "ru",
    gemini_api_key_override: Optional[str] = None,
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[StreamAnalysis, List[SubtitleSegment]]:
    """
    Full automated stream analyzer:
    1. ffprobe video metrics
    2. Audio RMS energy peak analysis
    3. OpenCV facecam detection
    4. Optional Gemini 2.5 Flash multimodal stream classification, highlight selection & transcription
    """
    src_w, src_h, duration, fps, has_audio = probe_video(video_path)
    if log_cb:
        log_cb(f"Параметры видео: {src_w}×{src_h}, {fps} FPS, длительность {duration:.1f} сек.")

    energy = extract_audio_energy_curve(video_path, duration) if has_audio else np.ones(max(1, int(duration))) * 0.5
    local_moments = pick_energy_highlights(energy, duration, clip_count, clip_duration)

    # Detect facecam via manual override or OpenCV
    manual_box = preset_facecam_box(facecam_position) if facecam_position != "auto" else None
    cv_box, is_fullscreen_face = (None, False)
    if facecam_position == "auto":
        cv_box, is_fullscreen_face = detect_facecam_opencv(video_path, duration)

    active_key = (gemini_api_key_override or GEMINI_API_KEY or "").strip()
    gemini_data = None
    if active_key:
        if log_cb:
            log_cb("Отправляем ключевые кадры и аудио в Gemini 2.5 Flash для ИИ-анализа и субтитров...")
        try:
            frames = _extract_keyframes_b64(video_path, duration, job_dir, count=4)
            audio_b64 = _extract_compact_audio_b64(video_path, job_dir) if has_audio else None
            gemini_data = await _call_gemini_analysis(
                active_key, frames, audio_b64, duration, clip_count, clip_duration, language
            )
            if gemini_data and log_cb:
                log_cb("Gemini 2.5 Flash успешно определил формат стрима, хайлайты и расшифровал речь.")
        except Exception as exc:
            if log_cb:
                log_cb(f"Gemini API недоступен ({str(exc)[:90]}), используем локальный анализ OpenCV + аудио.")
            gemini_data = None
    else:
        if log_cb:
            log_cb("GEMINI_API_KEY не задан: используем локальный анализ аудио-пиков + OpenCV детектор веб-камеры.")

    # Merge Gemini + local results
    stream_type = "just_chatting" if is_fullscreen_face else "gaming"
    summary = (
        "Обнаружен формат общения крупным планом (Just Chatting)."
        if is_fullscreen_face
        else "Обнаружен широкоформатный стрим (игра/реакция/видео). Отобраны самые динамичные фрагменты по аудио-пикам."
    )
    has_facecam = (facecam_position != "none")
    facecam_box = manual_box or cv_box
    recommended_style = STREAM_TYPES[stream_type]["default_style"]
    recommended_subtitles = STREAM_TYPES[stream_type]["default_subtitles"]
    moments = local_moments
    subtitles: List[SubtitleSegment] = []
    engine = "local_cv_audio"

    if gemini_data:
        engine = "gemini_2.5_flash"
        st = gemini_data.get("stream_type", stream_type)
        if st in STREAM_TYPES:
            stream_type = st
        summary = gemini_data.get("summary") or summary
        if facecam_position == "auto":
            has_facecam = bool(gemini_data.get("has_facecam", True))
            fb = gemini_data.get("facecam_box")
            if isinstance(fb, dict) and all(k in fb for k in ("x", "y", "w", "h")):
                try:
                    facecam_box = BoundingBox(
                        x=max(0.0, min(0.95, float(fb["x"]))),
                        y=max(0.0, min(0.95, float(fb["y"]))),
                        w=max(0.10, min(1.0, float(fb["w"]))),
                        h=max(0.10, min(1.0, float(fb["h"]))),
                        corner=str(fb.get("corner", "top_right")),
                        confidence=0.92,
                        detected_by="gemini_vision",
                    )
                except Exception:
                    pass

        rec_st = gemini_data.get("recommended_style")
        if rec_st in LAYOUT_STYLES and rec_st != "auto":
            recommended_style = rec_st
        else:
            recommended_style = STREAM_TYPES[stream_type]["default_style"]

        rec_sub = gemini_data.get("recommended_subtitles")
        if rec_sub in SUBTITLE_STYLES:
            recommended_subtitles = rec_sub

        # Parse Gemini highlight moments
        raw_moments = gemini_data.get("moments") or []
        parsed_moments: List[HighlightMoment] = []
        for idx, m in enumerate(raw_moments[:clip_count], start=1):
            try:
                ms = max(0.0, min(duration - 1.0, float(m.get("start", 0.0))))
                me = max(ms + 2.0, min(duration, float(m.get("end", ms + clip_duration))))
                parsed_moments.append(
                    HighlightMoment(
                        index=idx,
                        start=round(ms, 2),
                        end=round(me, 2),
                        duration=round(me - ms, 2),
                        title=str(m.get("title") or f"Момент #{idx}")[:80],
                        hook=str(m.get("hook") or "")[:120],
                        reason=str(m.get("reason") or "Выбран ИИ как самый интересный фрагмент")[:160],
                        viral_score=int(min(100, max(50, int(m.get("viral_score", 88))))),
                    )
                )
            except Exception:
                continue
        if parsed_moments:
            moments = parsed_moments

        # Parse Gemini speech transcription
        for seg in gemini_data.get("subtitles") or []:
            try:
                txt = str(seg.get("text") or "").strip()
                if not txt:
                    continue
                ss = max(0.0, float(seg.get("start", 0.0)))
                se = max(ss + 0.2, float(seg.get("end", ss + 2.0)))
                words_raw = txt.split()
                step = (se - ss) / max(1, len(words_raw))
                words = [
                    SubtitleWord(word=w, start=ss + i * step, end=ss + (i + 1) * step)
                    for i, w in enumerate(words_raw)
                ]
                subtitles.append(SubtitleSegment(start=ss, end=se, text=txt, words=words))
            except Exception:
                continue

    # If still no facecam box and user didn't disable it, use standard top-right streamer webcam fallback
    if has_facecam and facecam_box is None:
        facecam_box = BoundingBox(
            x=0.71, y=0.02, w=0.28, h=0.30, corner="top_right", confidence=0.5, detected_by="default_corner"
        )

    analysis = StreamAnalysis(
        stream_type=stream_type,
        stream_type_label=STREAM_TYPES.get(stream_type, STREAM_TYPES["gaming"])["label"],
        recommended_style=recommended_style,
        recommended_subtitles=recommended_subtitles,
        summary=summary,
        has_facecam=has_facecam,
        facecam_box=facecam_box,
        source_width=src_w,
        source_height=src_h,
        source_duration=round(duration, 2),
        source_fps=fps,
        analysis_engine=engine,
        moments=moments,
    )
    return analysis, subtitles
