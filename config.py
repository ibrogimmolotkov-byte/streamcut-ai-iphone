import os
from pathlib import Path
from typing import Dict, Any

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR

# Use /tmp on Render Free tier (no paid persistent disk needed)
WORK_DIR = Path(os.getenv("STREAMCUT_WORK_DIR", "/tmp/streamcut_jobs"))
WORK_DIR.mkdir(parents=True, exist_ok=True)

# Limits tuned for Render Free (512 MB RAM, ephemeral /tmp)
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "250"))
MAX_DOWNLOAD_MINUTES = int(os.getenv("MAX_DOWNLOAD_MINUTES", "25"))
JOB_TTL_SECONDS = int(os.getenv("JOB_TTL_SECONDS", "3600"))
MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "2"))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

# All 10 real FFmpeg editing & layout styles
LAYOUT_STYLES: Dict[str, Dict[str, Any]] = {
    "auto": {
        "id": "auto",
        "name": "Автовыбор ИИ",
        "short": "Авто ИИ",
        "aspect": "auto",
        "resolution": "1080x1920",
        "description": "ИИ сам определяет жанр стрима, ищет вебку и подбирает лучший формат монтажа.",
        "badge": "Рекомендуется",
        "category": "ai",
    },
    "split_cam_top": {
        "id": "split_cam_top",
        "name": "Лицо сверху / Экран снизу",
        "short": "Лицо + Экран",
        "aspect": "9:16",
        "resolution": "1080x1920",
        "cam_ratio": 0.40,
        "description": "Классический вертикальный формат: веб-камера сверху (40%), игра, фильм или реакция снизу (60%).",
        "badge": "Топ для Twitch",
        "category": "split",
    },
    "split_cam_top_50": {
        "id": "split_cam_top_50",
        "name": "Реакция 50/50",
        "short": "Реакция 50/50",
        "aspect": "9:16",
        "resolution": "1080x1920",
        "cam_ratio": 0.50,
        "description": "Равное разделение экрана: крупные эмоции стримера сверху (50%) и видео/фильм снизу (50%).",
        "badge": "Реакции",
        "category": "split",
    },
    "gamer_hud_neon": {
        "id": "gamer_hud_neon",
        "name": "Неон Киберспорт",
        "short": "Неон HUD",
        "aspect": "9:16",
        "resolution": "1080x1920",
        "cam_ratio": 0.36,
        "description": "Сплит-скрин с неоновой фиолетово-циановой полосой, усиленным контрастом и резким фокусом на экшене.",
        "badge": "Игры / FPS",
        "category": "styled",
    },
    "pip_blur_bg": {
        "id": "pip_blur_bg",
        "name": "Киноэкран + Размытый фон",
        "short": "Кино + Вебка",
        "aspect": "9:16",
        "resolution": "1080x1920",
        "description": "Полный 16:9 экран игры или фильма по центру на размытом фоне, а веб-камера аккуратно вынесена сверху.",
        "badge": "Фильмы / Обзоры",
        "category": "pip",
    },
    "full_gameplay_pip": {
        "id": "full_gameplay_pip",
        "name": "Полный геймплей + Мини-вебка",
        "short": "Геймплей + PiP",
        "aspect": "9:16",
        "resolution": "1080x1920",
        "description": "Максимальный вертикальный фокус на центре геймплея с компактным окном веб-камеры вверху.",
        "badge": "Экшен",
        "category": "pip",
    },
    "just_chatting_zoom": {
        "id": "just_chatting_zoom",
        "name": "Just Chatting / Крупный план",
        "short": "Just Chatting",
        "aspect": "9:16",
        "resolution": "1080x1920",
        "description": "Умный вертикальный кроп по лицу стримера с плавным динамическим приближением на эмоциях.",
        "badge": "Общение / IRL",
        "category": "single",
    },
    "podcast_dual": {
        "id": "podcast_dual",
        "name": "Подкаст / Два спикера",
        "short": "Два спикера",
        "aspect": "9:16",
        "resolution": "1080x1920",
        "description": "Левая часть кадра сверху, правая часть снизу — идеально для совместных стримов, Discord и интервью.",
        "badge": "Коллаб",
        "category": "split",
    },
    "retro_vhs_clip": {
        "id": "retro_vhs_clip",
        "name": "VHS / Фонк Эдит",
        "short": "VHS Эдит",
        "aspect": "9:16",
        "resolution": "1080x1920",
        "cam_ratio": 0.38,
        "description": "Стилизованный ретро-цветокор с виньеткой, зернистостью и контрастным сплит-скрином.",
        "badge": "Стиль",
        "category": "styled",
    },
    "square_feed": {
        "id": "square_feed",
        "name": "Квадрат 1:1 (Telegram / VK)",
        "short": "Квадрат 1:1",
        "aspect": "1:1",
        "resolution": "1080x1080",
        "cam_ratio": 0.42,
        "description": "Квадратный формат 1080×1080 для Telegram-каналов и лент соцсетей с лицом сверху и экраном снизу.",
        "badge": "Telegram",
        "category": "social",
    },
    "cinematic_widescreen": {
        "id": "cinematic_widescreen",
        "name": "YouTube 16:9 Кинематограф",
        "short": "YouTube 16:9",
        "aspect": "16:9",
        "resolution": "1920x1080",
        "description": "Широкоформатная нарезка 16:9 с цветокоррекцией, нормализацией звука и чистыми субтитрами.",
        "badge": "YouTube",
        "category": "wide",
    },
}

# 6 real ASS subtitle styles
SUBTITLE_STYLES: Dict[str, Dict[str, Any]] = {
    "hormozi_pop": {
        "id": "hormozi_pop",
        "name": "Вирусные (TikTok / Shorts)",
        "description": "Крупные белые слова с жёлтой подсветкой активного слова и плотной чёрной обводкой.",
        "font": "DejaVu Sans",
        "font_size": 78,
        "primary_color": "&H00FFFFFF",      # White (ASS BGR)
        "highlight_color": "&H0000E5FF",    # Yellow-gold
        "outline_color": "&H00000000",
        "back_color": "&H80000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 3,
        "uppercase": True,
        "margin_v": 420,
    },
    "neon_twitch": {
        "id": "neon_twitch",
        "name": "Неон Twitch",
        "description": "Фирменное фиолетовое свечение и циановый акцент на ключевых словах.",
        "font": "DejaVu Sans",
        "font_size": 74,
        "primary_color": "&H00FFFFFF",
        "highlight_color": "&H00FFFF00",    # Cyan in BGR
        "outline_color": "&H00FF4691",      # Twitch purple in BGR (#9146FF -> FF4691)
        "back_color": "&H90000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 2,
        "uppercase": True,
        "margin_v": 420,
    },
    "rage_bold": {
        "id": "rage_bold",
        "name": "Хайп / Рейдж",
        "description": "Агрессивные жёлто-красные субтитры для смешных, громких и игровых моментов.",
        "font": "DejaVu Sans",
        "font_size": 84,
        "primary_color": "&H0000FFFF",      # Yellow
        "highlight_color": "&H002626FF",    # Bright red-orange
        "outline_color": "&H00000000",
        "back_color": "&HA0000000",
        "border_style": 1,
        "outline": 6,
        "shadow": 4,
        "uppercase": True,
        "margin_v": 410,
    },
    "karaoke_box": {
        "id": "karaoke_box",
        "name": "Тёмная плашка",
        "description": "Максимально читаемые субтитры на полупрозрачной тёмной подложке.",
        "font": "DejaVu Sans",
        "font_size": 64,
        "primary_color": "&H00FFFFFF",
        "highlight_color": "&H0080FF00",    # Mint green
        "outline_color": "&H00121218",
        "back_color": "&HC0101018",
        "border_style": 3,
        "outline": 12,
        "shadow": 0,
        "uppercase": False,
        "margin_v": 380,
    },
    "cinema_clean": {
        "id": "cinema_clean",
        "name": "Кино / Минимал",
        "description": "Аккуратные белые субтитры без лишнего шума — подходят для фильмов и подкастов.",
        "font": "DejaVu Sans",
        "font_size": 58,
        "primary_color": "&H00F4F4F6",
        "highlight_color": "&H00FFFFFF",
        "outline_color": "&H00000000",
        "back_color": "&H70000000",
        "border_style": 1,
        "outline": 3,
        "shadow": 2,
        "uppercase": False,
        "margin_v": 320,
    },
    "none": {
        "id": "none",
        "name": "Без субтитров",
        "description": "Чистый видеоряд без наложения текста.",
        "font": "DejaVu Sans",
        "font_size": 0,
    },
}

STREAM_TYPES = {
    "gaming": {
        "label": "Игровой стрим",
        "default_style": "split_cam_top",
        "default_subtitles": "hormozi_pop",
    },
    "reaction": {
        "label": "Реакция на видео / клипы",
        "default_style": "split_cam_top_50",
        "default_subtitles": "neon_twitch",
    },
    "movie_watch": {
        "label": "Просмотр фильма / аниме",
        "default_style": "pip_blur_bg",
        "default_subtitles": "cinema_clean",
    },
    "just_chatting": {
        "label": "Just Chatting / Общение",
        "default_style": "just_chatting_zoom",
        "default_subtitles": "hormozi_pop",
    },
    "podcast": {
        "label": "Подкаст / Совместный стрим",
        "default_style": "podcast_dual",
        "default_subtitles": "karaoke_box",
    },
    "esports": {
        "label": "Киберспорт / Шутер",
        "default_style": "gamer_hud_neon",
        "default_subtitles": "rage_bold",
    },
}
