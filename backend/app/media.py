import array
import io
import math
from dataclasses import dataclass

import av

from .config import AUDIO_BYTES, AUDIO_SECONDS
from .errors import PracticeError

FORMATS = {
    "wav": ("wav", "audio/wav"),
    "mp3": ("mp3", "audio/mpeg"),
    "ogg": ("ogg", "audio/ogg"),
    "flac": ("flac", "audio/flac"),
    "mov": ("m4a", "audio/mp4"),
    "matroska": ("webm", "audio/webm"),
}


@dataclass(frozen=True)
class Audio:
    content: bytes
    extension: str
    mime: str
    seconds: float


def inspect_audio(content: bytes) -> Audio:
    if len(content) > AUDIO_BYTES:
        raise PracticeError("audio_size", 413)
    try:
        with av.open(io.BytesIO(content), mode="r", container_options={
            "probesize": "1048576", "analyzeduration": "3000000",
        }) as container:
            format_name = container.format.name.split(",")[0]
            if (format_name not in FORMATS or len(container.streams.audio) != 1
                    or container.streams.video
                    or (format_name == "matroska" and b"webm" not in content[:1024])):
                raise PracticeError("invalid_audio", 415)
            stream = container.streams.audio[0]
            if stream.codec_context.channels > 8 or stream.codec_context.sample_rate > 192000:
                raise PracticeError("invalid_audio", 415)
            resampler = av.AudioResampler(format="s16", layout="mono", rate=8000)
            seconds = 0.0
            peak = 0
            energy = 0
            samples = 0
            for frame in container.decode(stream):
                seconds += frame.samples / frame.sample_rate
                if seconds > AUDIO_SECONDS + 0.1:
                    raise PracticeError("audio_duration", 422)
                for mono in resampler.resample(frame):
                    values = array.array("h", bytes(mono.planes[0])[:mono.samples * 2])
                    if values:
                        peak = max(peak, max(values), -min(values))
                        energy += sum(sample * sample for sample in values)
                        samples += len(values)
            if not samples or seconds < 0.15 or peak < 200 or math.sqrt(energy / samples) < 25:
                raise PracticeError("silent_audio", 422)
            extension, mime = FORMATS[format_name]
            return Audio(content, extension, mime, seconds)
    except (av.error.FFmpegError, ValueError, ZeroDivisionError, OverflowError) as exc:
        raise PracticeError("invalid_audio", 415) from exc
