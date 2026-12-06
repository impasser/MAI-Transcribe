"""FFmpeg and ffprobe helpers for video/audio inspection and audio extraction."""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MediaInfo:
    duration_seconds: float
    has_video: bool
    has_audio: bool


async def probe_media(file_path: Path) -> MediaInfo:
    """Inspect a media file using ffprobe to determine duration and stream types."""
    proc = await asyncio.create_subprocess_exec(
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"無法解析媒體檔案 (ffprobe 失敗): {stderr.decode('utf-8', errors='ignore')[:300]}")

    data = json.loads(stdout.decode("utf-8", errors="replace"))
    streams = data.get("streams", [])
    has_video = any(s.get("codec_type") == "video" for s in streams)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    if not has_audio:
        raise RuntimeError("檔案中找不到音訊軌道，無法進行語音轉文字。")

    duration = float(data.get("format", {}).get("duration") or 0)
    if duration <= 0:
        for stream in streams:
            if stream.get("duration"):
                duration = float(stream["duration"])
                break
    if duration <= 0:
        raise RuntimeError("無法取得有效的音訊長度。")

    return MediaInfo(duration_seconds=duration, has_video=has_video, has_audio=has_audio)


async def extract_audio_mp3(input_path: Path, output_path: Path) -> Path:
    """Extract and normalize audio to 16kHz mono MP3 using FFmpeg."""
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-acodec",
        "libmp3lame",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-b:a",
        "64k",
        str(output_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0 or not output_path.exists():
        raise RuntimeError(f"FFmpeg 音訊提取失敗: {stderr.decode('utf-8', errors='ignore')[:300]}")
    return output_path
