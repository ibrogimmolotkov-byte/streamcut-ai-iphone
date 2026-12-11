from typing import List, Optional, Literal
from pydantic import BaseModel, Field


class BoundingBox(BaseModel):
    """Normalized [0..1] bounding box for facecam or content region."""
    x: float = Field(..., ge=0.0, le=1.0)
    y: float = Field(..., ge=0.0, le=1.0)
    w: float = Field(..., gt=0.0, le=1.0)
    h: float = Field(..., gt=0.0, le=1.0)
    corner: str = "top_right"
    confidence: float = 0.0
    detected_by: str = "heuristic"


class SubtitleWord(BaseModel):
    word: str
    start: float
    end: float


class SubtitleSegment(BaseModel):
    start: float
    end: float
    text: str
    words: List[SubtitleWord] = Field(default_factory=list)


class HighlightMoment(BaseModel):
    index: int
    start: float
    end: float
    duration: float
    title: str
    hook: str = ""
    reason: str = ""
    viral_score: int = Field(default=80, ge=1, le=100)
    energy_peak: float = 0.0


class StreamAnalysis(BaseModel):
    stream_type: str = "gaming"
    stream_type_label: str = "Игровой стрим"
    recommended_style: str = "split_cam_top"
    recommended_subtitles: str = "hormozi_pop"
    summary: str = ""
    has_facecam: bool = True
    facecam_box: Optional[BoundingBox] = None
    content_box: Optional[BoundingBox] = None
    source_width: int = 1920
    source_height: int = 1080
    source_duration: float = 0.0
    source_fps: float = 30.0
    analysis_engine: str = "local_cv_audio"
    moments: List[HighlightMoment] = Field(default_factory=list)


class RenderedClip(BaseModel):
    index: int
    clip_id: str
    title: str
    hook: str = ""
    reason: str = ""
    viral_score: int = 80
    start: float
    end: float
    duration: float
    style_used: str
    subtitle_style_used: str
    video_url: str
    download_url: str
    thumbnail_url: Optional[str] = None
    srt_url: Optional[str] = None
    file_size_mb: float = 0.0


class CreateJobUrlRequest(BaseModel):
    url: str = Field(..., min_length=5, description="Twitch VOD, Twitch Clip, YouTube or direct MP4 URL")
    style: str = Field(default="auto")
    subtitle_style: str = Field(default="auto")
    facecam_position: Literal["auto", "top_left", "top_right", "bottom_left", "bottom_right", "none"] = "auto"
    clip_count: int = Field(default=3, ge=1, le=8)
    clip_duration: int = Field(default=35, ge=10, le=90)
    language: str = Field(default="ru")
    section_start: Optional[str] = Field(default=None, description="Optional HH:MM:SS start for long Twitch VODs")
    section_end: Optional[str] = Field(default=None, description="Optional HH:MM:SS end for long Twitch VODs")
    gemini_api_key: Optional[str] = Field(default=None, description="Optional user Gemini API key override")


class JobStatusResponse(BaseModel):
    job_id: str
    status: Literal["queued", "downloading", "analyzing", "transcribing", "rendering", "completed", "failed"]
    progress: int = Field(default=0, ge=0, le=100)
    stage_label: str = "В очереди"
    source_title: str = ""
    source_platform: str = ""
    created_at: float
    updated_at: float
    error: Optional[str] = None
    analysis: Optional[StreamAnalysis] = None
    clips: List[RenderedClip] = Field(default_factory=list)
    zip_url: Optional[str] = None
    logs: List[str] = Field(default_factory=list)
