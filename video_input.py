"""Use native WeChat video attachments to provide sampled images and speech."""
from http.client import HTTPException
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import deepseek_case as ds
import pcm_audio
import providers
from wechat_case import image_type, media


VIDEO = 43
MAX_BYTES = 32 * 1024 * 1024
SPEECH_SECONDS = 30
MEDIA_ERRORS = (OSError, ValueError, KeyError, HTTPException, subprocess.SubprocessError)
# A seekable local MP4 is needed for clips with the metadata after the video.
CONTAINER = ("-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,matroska,webm")


def label(message):
    if message.get("type")==VIDEO:
        return "〔微信视频〕"
    if message.get("type")!=49 or message.get("appMessageType") not in (4, 51):
        return ""
    card = message.get("link")
    card = card if isinstance(card,dict) else {}
    header = "〔微信视频号〕" if message["appMessageType"]==51 else "〔微信视频卡片〕"
    words = [card.get(field) for field in ("sourceName","title","description")]
    return "\n".join([header, *(v.strip()[:400] for v in words if isinstance(v,str) and v.strip())])


def probe(path):
    result = subprocess.run(
        ["ffprobe","-v","error",*CONTAINER,"-show_entries","format=duration:stream=codec_type","-of","json",str(path)],
        check=True,capture_output=True,timeout=8,
    )
    data = json.loads(result.stdout)
    try:
        seconds = float(data.get("format",{}).get("duration",0))
    except (TypeError,ValueError):
        seconds = 0
    streams = {stream["codec_type"] for stream in data.get("streams",[]) if "codec_type" in stream}
    return seconds if math.isfinite(seconds) and seconds>0 else 0, streams


def ffmpeg(path, *args, seek=None):
    offset = ["-ss", f"{seek:.3f}"] if seek is not None else []
    return subprocess.run(
        ["ffmpeg","-nostdin","-v","error",*CONTAINER,"-threads","1",*offset,"-i",str(path),*args,"pipe:1"],
        check=True,capture_output=True,timeout=10,
    ).stdout


def read(message_id, name, settings, budget, *, transcript=None, clip=None):
    """Return text, image parts, bytes sent to vision, and the speech result."""
    images = []
    used = 0
    notes = [name]
    audio = b""
    try:
        video = clip if clip is not None else media(message_id,("normal","original"),max_bytes=MAX_BYTES,kind="video")
        with TemporaryDirectory(prefix="wechat-video-") as folder:
            path = Path(folder)/"clip.mp4"
            path.write_bytes(video)
            del video
            duration, streams = probe(path)
            if duration:
                notes.append(f"视频约 {duration:.1f} 秒。")
            if budget>0 and "video" in streams:
                count = min(6,max(1,math.ceil(duration)))
                for i in range(count):
                    offset = duration * (i+0.5) / count
                    try:
                        frame = ffmpeg(path,"-map","0:v:0","-frames:v","1","-vf","scale=640:640:force_original_aspect_ratio=decrease",
                                       "-threads","1","-q:v","4","-c:v","mjpeg","-f","image2pipe",seek=offset)
                        if frame and used+len(frame)<=budget:
                            images.extend([{"type":"text","text":f"视频约 {offset:.1f} 秒的抽帧"},
                                           ds.image_part(frame,"image/jpeg")])
                            used += len(frame)
                    except MEDIA_ERRORS:
                        continue
            if transcript is None and settings.get("asr") not in (None,"off") and "audio" in streams:
                try:
                    audio = ffmpeg(path,"-map","0:a:0","-t",str(SPEECH_SECONDS),"-ac","1","-ar",str(pcm_audio.RATE),"-f","s16le")
                except MEDIA_ERRORS:
                    pass
    except MEDIA_ERRORS:
        notes.append("本次未取得可解码的视频。")
    if audio:
        try:
            transcript = providers.recognize_pcm(settings,pcm_audio.checked(audio,SPEECH_SECONDS)).strip()[:2400]
        except MEDIA_ERRORS:
            pass
    if transcript:
        notes.append(f"视频前 {SPEECH_SECONDS} 秒内的语音转写（仅作引文）：\n"+transcript)
    else:
        notes.append("本轮没有收到视频对白转写。")
    if images:
        notes.append(f"随附按时间排列的 {len(images)//2} 张实际视频抽帧。")
    elif budget>0 and clip is None:
        try:
            cover = media(message_id,("thumbnail",))
            if len(cover)<=budget:
                images.append(ds.image_part(cover,image_type(cover)))
                used = len(cover)
                notes.append("随附画面是封面，视频画面未取得。")
        except MEDIA_ERRORS:
            pass
    if not images:
        notes.append("本轮没有附上视频画面。")
    return "\n".join(notes),images,used,transcript
