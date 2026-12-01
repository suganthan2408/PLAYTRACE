import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.exceptions import ValidationError
from django.utils import timezone

from shorts.models import Short


MAX_SHORT_DURATION_SECONDS = 60


class ShortProcessingError(Exception):
    pass


def _run_media_command(command):
    try:
        return subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=settings.PLAYTRACE_SHORT_PROCESSING_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise ShortProcessingError(
            "FFmpeg and ffprobe must be installed on the media worker."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ShortProcessingError(
            "Media processing exceeded the configured time limit."
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise ShortProcessingError(
            "The media worker could not validate or transcode this clip."
        ) from exc


def _probe_media(path):
    result = _run_media_command([
        settings.PLAYTRACE_FFPROBE_BINARY,
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe,crypto,data",
        "-show_entries",
        "format=duration:stream=codec_name,codec_type",
        "-of",
        "json",
        str(path),
    ])
    try:
        metadata = json.loads(result.stdout)
        duration = float(metadata["format"]["duration"])
        streams = metadata["streams"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ShortProcessingError("The clip has invalid media metadata.") from exc
    if not any(stream.get("codec_type") == "video" for stream in streams):
        raise ShortProcessingError("The clip must contain a video stream.")
    if duration <= 0 or duration > MAX_SHORT_DURATION_SECONDS:
        raise ShortProcessingError(
            f"Short videos must be longer than zero and no more than "
            f"{MAX_SHORT_DURATION_SECONDS} seconds."
        )
    return streams


def process_short_media(short):
    if short.is_published:
        raise ShortProcessingError("Unpublish the clip before processing its media.")
    if not short.video:
        raise ShortProcessingError("Upload a source video before processing.")

    old_video_name = short.video.name
    old_thumbnail_name = short.thumbnail.name
    stored_video = short.video.storage
    stored_thumbnail = short.thumbnail.storage
    try:
        with tempfile.TemporaryDirectory(prefix="playtrace-short-") as workdir:
            workdir = Path(workdir)
            input_path = workdir / "source"
            output_path = workdir / "processed.mp4"
            thumbnail_path = workdir / "poster.jpg"
            with short.video.open("rb") as source, input_path.open("wb") as target:
                shutil.copyfileobj(source, target)

            _probe_media(input_path)
            _run_media_command([
                settings.PLAYTRACE_FFMPEG_BINARY,
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-protocol_whitelist",
                "file,pipe,crypto,data",
                "-i",
                str(input_path),
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-vf",
                "scale=1920:1920:force_original_aspect_ratio=decrease:force_divisible_by=2",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-threads",
                "2",
                "-movflags",
                "+faststart",
                "-f",
                "mp4",
                str(output_path),
            ])
            _run_media_command([
                settings.PLAYTRACE_FFMPEG_BINARY,
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-protocol_whitelist",
                "file,pipe,crypto,data",
                "-i",
                str(input_path),
                "-ss",
                "1",
                "-frames:v",
                "1",
                "-vf",
                "scale=360:640:force_original_aspect_ratio=decrease:force_divisible_by=2",
                "-q:v",
                "3",
                str(thumbnail_path),
            ])
            if not output_path.is_file() or output_path.stat().st_size == 0:
                raise ShortProcessingError("The media worker did not produce an MP4 output.")
            if not thumbnail_path.is_file() or thumbnail_path.stat().st_size == 0:
                raise ShortProcessingError("The media worker did not produce a poster thumbnail.")
            output_streams = _probe_media(output_path)
            if not any(
                stream.get("codec_type") == "video"
                and stream.get("codec_name") == "h264"
                for stream in output_streams
            ):
                raise ShortProcessingError("The processed output is not H.264 video.")
            if any(
                stream.get("codec_type") == "audio"
                and stream.get("codec_name") != "aac"
                for stream in output_streams
            ):
                raise ShortProcessingError("The processed output audio is not AAC.")

            with output_path.open("rb") as output_file:
                short.video.save(
                    f"processed/{short.pk}.mp4",
                    File(output_file),
                    save=False,
                )
            new_video_name = short.video.name
            try:
                with thumbnail_path.open("rb") as thumbnail_file:
                    short.thumbnail.save(
                        f"processed/{short.pk}.jpg",
                        File(thumbnail_file),
                        save=False,
                    )
                short.processing_status = Short.ProcessingStatus.READY
                short.processing_error = ""
                short.processed_at = timezone.now()
                short.save(update_fields=(
                    "video",
                    "thumbnail",
                    "processing_status",
                    "processing_error",
                    "processed_at",
                    "updated_at",
                ))
            except Exception:
                stored_video.delete(new_video_name)
                if short.thumbnail.name and short.thumbnail.name != old_thumbnail_name:
                    stored_thumbnail.delete(short.thumbnail.name)
                raise

    except ValidationError as exc:
        raise ShortProcessingError("The source clip failed media validation.") from exc
    except OSError as exc:
        raise ShortProcessingError("The media worker could not read or store the clip.") from exc

    if old_video_name and old_video_name != short.video.name:
        stored_video.delete(old_video_name)
    if old_thumbnail_name and old_thumbnail_name != short.thumbnail.name:
        stored_thumbnail.delete(old_thumbnail_name)
    return short
