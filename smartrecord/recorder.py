"""Screen + sound recorder.

* Video: ffmpeg grabs the whole desktop (gdigrab) into an MKV file (survives crashes).
* Sound: WASAPI loopback (winaudio.AudioCapture) piped into a second ffmpeg that encodes AAC.
* stop(): both are combined into one MP4, aligned using their wall-clock start times and cut
  shortly after the last moment someone was heard.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from pathlib import Path

from . import config
from .winaudio import FFMPEG_INPUT_ARGS, AudioCapture

log = logging.getLogger(__name__)
NO_WINDOW = subprocess.CREATE_NO_WINDOW


def find_ffmpeg(configured: str = "") -> str:
    if configured:
        return configured
    if config.FROZEN:  # the packaged program carries its own ffmpeg (packaging/SmartRecord.spec)
        bundled = sorted((Path(getattr(sys, "_MEIPASS", config.PROGRAM_DIR)) / "ffmpeg").glob("ffmpeg*.exe"))
        if not bundled:
            raise FileNotFoundError("the ffmpeg that comes with SmartRecord is missing")
        return str(bundled[0])
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


class Recording:
    def __init__(self, ffmpeg: str, output: Path, cfg: dict, audio_device_id: str | None = None):
        self.ffmpeg = ffmpeg
        self.output = output  # final .mp4 (or .m4a if only the sound could be recorded)
        self.cfg = cfg
        self.audio_device_id = audio_device_id
        self.temp = output.parent / "_temp"
        stem = output.stem
        self.video_file = self.temp / f"{stem}.video.mkv"
        self.video_log = self.temp / f"{stem}.video.log"
        self.audio_file = self.temp / f"{stem}.audio.mka"
        self.audio_log = self.temp / f"{stem}.audio.log"
        self.video_proc: subprocess.Popen | None = None
        self.audio_proc: subprocess.Popen | None = None
        self.capture: AudioCapture | None = None

    def _ffmpeg(self, args: list[str], log_file: Path) -> subprocess.Popen:
        with open(log_file, "wb") as err:
            return subprocess.Popen(
                [self.ffmpeg, "-hide_banner", "-nostats", *args],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=err,
                creationflags=NO_WINDOW,
            )

    def start(self) -> None:
        self.temp.mkdir(parents=True, exist_ok=True)
        # Sound first, so that it covers the first video frame.
        self.audio_proc = self._ffmpeg(
            ["-loglevel", "warning", *FFMPEG_INPUT_ARGS, "-i", "pipe:0",
             "-c:a", "aac", "-b:a", str(self.cfg["audio_bitrate"]), "-y", str(self.audio_file)],
            self.audio_log,
        )
        self.capture = AudioCapture(self.audio_proc.stdin.write, self.audio_device_id)
        self.capture.start()
        self.capture.ready.wait(5)
        if self.capture.error:
            log.warning("The sound cannot be recorded: %s", self.capture.error)

        fps = int(self.cfg["video_fps"])
        self.video_proc = self._ffmpeg(
            ["-loglevel", "info", "-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", "1", "-i", "desktop",
             "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p", *self.cfg["video_codec_args"],
             "-g", str(fps * 10), "-y", str(self.video_file)],
            self.video_log,
        )

    def video_running(self) -> bool:
        return self.video_proc is not None and self.video_proc.poll() is None

    def stop(self, keep_until: float | None = None) -> Path | None:
        """Stops and writes the final file; `keep_until` (epoch seconds) cuts what comes after it."""
        if self.video_proc and self.video_proc.poll() is None:
            try:
                self.video_proc.stdin.write(b"q")  # ffmpeg's "quit" key: finishes the file properly
                self.video_proc.stdin.flush()
            except OSError:
                pass
            try:
                self.video_proc.wait(30)
            except subprocess.TimeoutExpired:
                self.video_proc.kill()
                self.video_proc.wait()
        if self.capture:
            self.capture.stop()
        if self.audio_proc:
            try:
                self.audio_proc.stdin.close()
            except OSError:
                pass
            try:
                self.audio_proc.wait(60)
            except subprocess.TimeoutExpired:
                self.audio_proc.kill()
                self.audio_proc.wait()
        return self._combine(keep_until)

    def _video_start(self) -> float | None:
        try:
            text = self.video_log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        match = re.search(r"Input #0, gdigrab.*?start: (\d+(?:\.\d+)?)", text, re.S)
        return float(match.group(1)) if match else None

    def _duration(self, path: Path) -> float:
        """Playable length of a media file in seconds (0 if missing or unreadable)."""
        if not _size(path):
            return 0.0
        info = subprocess.run([self.ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True,
                              text=True, errors="replace", creationflags=NO_WINDOW).stderr
        match = re.search(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)", info)
        return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3)) if match else 0.0

    def _combine(self, keep_until: float | None) -> Path | None:
        video_start = self._video_start()
        audio_start = self.capture.start_epoch if self.capture else None
        has_video = video_start is not None and self._duration(self.video_file) > 0
        has_audio = audio_start is not None and self._duration(self.audio_file) > 0
        if not has_video and not has_audio:
            log.error("Nothing could be recorded; see the logs in %s", self.temp)
            return None
        if not has_video:
            log.warning("No video was captured (screen locked?); keeping the sound only")
        origin = video_start if has_video else audio_start

        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        if has_video:
            cmd += ["-i", str(self.video_file)]
        if has_audio:
            offset = origin - audio_start  # > 0: the sound started before the first video frame
            if offset > 0:
                cmd += ["-ss", f"{offset:.3f}"]
            elif offset < 0:
                cmd += ["-itsoffset", f"{-offset:.3f}"]
            cmd += ["-i", str(self.audio_file)]
        if has_video:
            cmd += ["-map", "0:v:0"]
        if has_audio:
            cmd += ["-map", f"{1 if has_video else 0}:a:0"]
        cmd += ["-c", "copy"]
        if keep_until is not None:
            cmd += ["-t", f"{max(1.0, keep_until - origin):.3f}"]
        output = self.output if has_video else self.output.with_suffix(".m4a")
        cmd += ["-movflags", "+faststart", str(output)]

        result = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
        if result.returncode != 0 or _size(output) == 0:
            log.error("Could not create %s (the raw files are kept in %s): %s",
                      output.name, self.temp, result.stderr.strip()[-800:])
            return None
        for path in (self.video_file, self.video_log, self.audio_file, self.audio_log):
            path.unlink(missing_ok=True)
        try:
            self.temp.rmdir()  # only succeeds when empty
        except OSError:
            pass
        return output
