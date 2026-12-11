from pathlib import Path
from typing import List, Tuple

from config import SUBTITLE_STYLES
from models import SubtitleSegment, SubtitleWord


def _format_ass_time(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _format_srt_time(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if ms >= 1000:
        ms = 999
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _escape_ass(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("{", "(")
        .replace("}", ")")
        .replace("\n", "\\N")
        .strip()
    )


def _chunk_words(words: List[SubtitleWord], max_words: int = 4) -> List[List[SubtitleWord]]:
    """Group words into punchy 2-4 word mobile-readable subtitle bursts."""
    chunks: List[List[SubtitleWord]] = []
    buf: List[SubtitleWord] = []
    for w in words:
        buf.append(w)
        if len(buf) >= max_words or w.word.endswith((".", "!", "?", "—")):
            chunks.append(buf)
            buf = []
    if buf:
        chunks.append(buf)
    return chunks


def _segments_to_words(segments: List[SubtitleSegment]) -> List[SubtitleWord]:
    words: List[SubtitleWord] = []
    for seg in segments:
        if seg.words:
            words.extend(seg.words)
        else:
            raw_words = [w for w in seg.text.strip().split() if w]
            if not raw_words:
                continue
            dur = max(0.2, seg.end - seg.start)
            step = dur / len(raw_words)
            for idx, token in enumerate(raw_words):
                words.append(
                    SubtitleWord(
                        word=token,
                        start=seg.start + idx * step,
                        end=seg.start + (idx + 1) * step,
                    )
                )
    return words


def slice_segments_for_clip(
    segments: List[SubtitleSegment], clip_start: float, clip_end: float
) -> List[SubtitleSegment]:
    """Shift subtitle timestamps so clip_start becomes 0.0s."""
    clip_dur = max(0.1, clip_end - clip_start)
    result: List[SubtitleSegment] = []
    for seg in segments:
        if seg.end <= clip_start or seg.start >= clip_end:
            continue
        s = max(0.0, seg.start - clip_start)
        e = min(clip_dur, seg.end - clip_start)
        if e - s < 0.08:
            continue
        clipped_words: List[SubtitleWord] = []
        for w in seg.words:
            if w.end <= clip_start or w.start >= clip_end:
                continue
            ws = max(0.0, w.start - clip_start)
            we = min(clip_dur, w.end - clip_start)
            if we > ws:
                clipped_words.append(SubtitleWord(word=w.word, start=ws, end=we))
        result.append(SubtitleSegment(start=s, end=e, text=seg.text, words=clipped_words))
    return result


def generate_subtitle_files(
    segments: List[SubtitleSegment],
    subtitle_style_id: str,
    play_res: Tuple[int, int],
    ass_path: Path,
    srt_path: Path,
) -> Tuple[Path, Path]:
    """
    Generate both styled .ass (with word-by-word active highlight) and standard .srt files.
    """
    width, height = play_res
    style = SUBTITLE_STYLES.get(subtitle_style_id, SUBTITLE_STYLES["hormozi_pop"])

    # Always write clean SRT
    srt_lines: List[str] = []
    for idx, seg in enumerate(segments, start=1):
        srt_lines.append(str(idx))
        srt_lines.append(f"{_format_srt_time(seg.start)} --> {_format_srt_time(seg.end)}")
        srt_lines.append(seg.text.strip())
        srt_lines.append("")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    # Scale font and vertical margin proportionally to target canvas resolution
    scale_factor = height / 1920.0
    if width > height:  # 16:9 widescreen
        font_size = max(36, int(style.get("font_size", 64) * 0.72))
        margin_v = int(height * 0.08)
        alignment = 2  # bottom-center
    elif width == height:  # 1:1 square
        font_size = max(40, int(style.get("font_size", 68) * 0.75))
        margin_v = int(height * 0.12)
        alignment = 2
    else:  # 9:16 vertical split-screen: place right below the split seam or lower-center
        font_size = max(46, int(style.get("font_size", 74) * scale_factor))
        margin_v = int(style.get("margin_v", 400) * scale_factor)
        alignment = 2

    font_name = style.get("font", "DejaVu Sans")
    primary = style.get("primary_color", "&H00FFFFFF")
    highlight = style.get("highlight_color", "&H0000E5FF")
    outline_col = style.get("outline_color", "&H00000000")
    back_col = style.get("back_color", "&H80000000")
    border_style = style.get("border_style", 1)
    outline = style.get("outline", 5)
    shadow = style.get("shadow", 3)
    uppercase = bool(style.get("uppercase", False))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size},{primary},{highlight},{outline_col},{back_col},-1,0,0,0,100,100,0,0,{border_style},{outline},{shadow},{alignment},64,64,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    events: List[str] = []
    if subtitle_style_id != "none" and segments:
        words = _segments_to_words(segments)
        max_words = 3 if width < height else 7
        chunks = _chunk_words(words, max_words=max_words)

        for chunk in chunks:
            if not chunk:
                continue
            # Word-by-word active pop: each word gets a dedicated timed dialogue line
            # where the currently spoken word glows in highlight color and scales slightly up
            for active_i, active_word in enumerate(chunk):
                w_start = active_word.start
                w_end = (
                    chunk[active_i + 1].start
                    if active_i + 1 < len(chunk)
                    else active_word.end
                )
                if w_end <= w_start:
                    w_end = w_start + 0.15

                parts: List[str] = []
                for j, token in enumerate(chunk):
                    txt = token.word.upper() if uppercase else token.word
                    safe_txt = _escape_ass(txt)
                    if j == active_i and highlight != primary:
                        parts.append(
                            f"{{\\c{highlight}\\fscx108\\fscy108}}{safe_txt}{{\\c{primary}\\fscx100\\fscy100}}"
                        )
                    else:
                        parts.append(safe_txt)
                line_text = " ".join(parts)
                events.append(
                    f"Dialogue: 0,{_format_ass_time(w_start)},{_format_ass_time(w_end)},Default,,0,0,0,,{line_text}"
                )

    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return ass_path, srt_path
