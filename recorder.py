from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import threading
import time
import uuid

import av
import numpy as np
from windows_capture import WindowsCapture


@dataclass(frozen=True)
class Source:
    kind: str
    key: int
    name: str
    bounds: tuple
    process_id: int | None = None


def file_name(folder, prefix):
    return folder / f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.mp4"


def open_encoder(path, width, height, fps, bitrate):
    error = None
    for name, pixel, options in (
        ("h264_nvenc", "yuv420p", {"preset": "p3", "tune": "ll", "bf": "0"}),
        ("libx264", "yuv420p", {"preset": "ultrafast", "tune": "zerolatency"}),
        ("mpeg4", "yuv420p", {}),
    ):
        container = av.open(str(path), "w", format="mp4")
        try:
            stream = container.add_stream(name, rate=fps)
            stream.width, stream.height = width, height
            stream.pix_fmt = pixel
            stream.bit_rate = bitrate * 1_000_000
            stream.codec_context.gop_size = fps * 2
            stream.codec_context.max_b_frames = 0
            stream.options = options
            stream.codec_context.open()
            return container, stream
        except (av.FFmpegError, ValueError, OSError) as exc:
            error = exc
            container.close()
            path.unlink(missing_ok=True)
    raise RuntimeError("无法初始化视频编码器") from error


def merge_segments(segments, destination, fps):
    staged = destination.with_suffix(".tmp")
    try:
        with av.open(str(staged), "w", format="mp4", options={"movflags": "+faststart"}) as output:
            offset = Fraction(0)
            target = None
            for name, frames in segments:
                with av.open(str(name)) as source:
                    video = source.streams.video[0]
                    if target is None:
                        target = output.add_stream_from_template(video)
                    for packet in source.demux(video):
                        if packet.dts is None:
                            continue
                        shift = int(offset / packet.time_base)
                        packet.pts += shift
                        packet.dts += shift
                        packet.stream = target
                        output.mux(packet)
                offset += Fraction(frames, fps)
        staged.replace(destination)
    finally:
        staged.unlink(missing_ok=True)


class Encoder:
    def __init__(self, path, width, height, fps, bitrate):
        self.path = path
        self.container, self.stream = open_encoder(path, width, height, fps, bitrate)
        self.frames = 0
        self.fps = fps

    def write(self, frame):
        frame.pts = self.frames
        frame.time_base = Fraction(1, self.fps)
        for packet in self.stream.encode(frame):
            self.container.mux(packet)
        self.frames += 1

    def close(self):
        try:
            for packet in self.stream.encode():
                self.container.mux(packet)
        finally:
            self.container.close()
        return self.path, self.frames


class Session:
    def __init__(self, source, height, fps, bitrate, replay_seconds, folder, replay, notify):
        self.source = source
        self.height = height
        self.fps = fps
        self.bitrate = bitrate
        self.replay_seconds = replay_seconds
        self.folder = folder
        self.replay = replay
        self.notify = notify
        self.stop_event = threading.Event()
        self.source_closed = threading.Event()
        self.frame_ready = threading.Event()
        self.save_clip = threading.Event()
        self.lock = threading.Lock()
        self.latest = None
        self.accept_after = 0.0
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.frame_ready.set()

    def request_replay(self):
        self.save_clip.set()

    def capture(self):
        source = self.source
        if source.kind == "window":
            import win32gui
            import win32process
            if not win32gui.IsWindow(source.key):
                raise RuntimeError("所选窗口已关闭或变更，请重新选择。")
            if source.process_id is not None:
                if win32process.GetWindowThreadProcessId(source.key)[1] != source.process_id:
                    raise RuntimeError("所选窗口已关闭或变更，请重新选择。")
            elif win32gui.GetWindowText(source.key).strip() != source.name:
                raise RuntimeError("所选窗口已关闭或变更，请重新选择。")
        capture = WindowsCapture(
            window_hwnd=source.key if source.kind == "window" else None,
            monitor_index=source.key if source.kind == "screen" else None,
            cursor_capture=True,
        )

        @capture.event
        def on_frame_arrived(frame, control):
            if self.stop_event.is_set():
                control.stop()
                return
            now = time.monotonic()
            if now < self.accept_after:
                return
            self.accept_after = now + 0.85 / self.fps
            with self.lock:
                self.latest = (frame.frame_buffer, now)
            self.frame_ready.set()

        @capture.event
        def on_closed():
            self.source_closed.set()
            self.frame_ready.set()

        return capture.start_free_threaded()

    def run(self):
        encoder = None
        control = None
        encoded = deque()
        destination = file_name(self.folder, "RainRec")
        pending = destination.with_suffix(".tmp")
        cache = self.folder / (".replay-" + uuid.uuid4().hex)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            if self.replay:
                cache.mkdir()
            control = self.capture()
            self.frame_ready.wait(8)
            if self.stop_event.is_set():
                return
            with self.lock:
                entry = self.latest
            if entry is None:
                raise RuntimeError("未收到画面，请确认来源仍打开且没有最小化。")
            height, width = entry[0].shape[:2]
            target_height = max(2, (self.height or height) // 2 * 2)
            target_width = max(2, int(width * target_height / height) // 2 * 2)
            self.notify("ready", None)
            start = time.monotonic()
            index = 0
            last_frame = None
            last_stamp = None
            chunk = 0
            while not self.stop_event.is_set() and not self.source_closed.is_set():
                delay = start + index / self.fps - time.monotonic()
                if delay > 0 and self.stop_event.wait(delay):
                    break
                with self.lock:
                    pixels, stamp = self.latest
                now = time.monotonic()
                elapsed_index = int((now - start) * self.fps)
                if elapsed_index - index > self.fps * 2:
                    raise RuntimeError("编码跟不上当前设置，请降低分辨率或帧率后重试。")
                if last_stamp != stamp:
                    rgb = np.ascontiguousarray(pixels)
                    captured = av.VideoFrame.from_ndarray(rgb, format="bgra")
                    last_frame = captured.reformat(width=target_width, height=target_height, format="yuv420p")
                    last_stamp = stamp
                if encoder is None:
                    segment = cache / f"{chunk:06d}.mp4" if self.replay else pending
                    encoder = Encoder(segment, target_width, target_height, self.fps, self.bitrate)
                    chunk += 1
                encoder.write(last_frame)
                index += 1
                save_replay = self.replay and self.save_clip.is_set()
                if self.replay and (encoder.frames >= self.fps * 2 or save_replay):
                    self.save_clip.clear()
                    encoded.append(encoder.close())
                    encoder = None
                    total = sum(frames for _, frames in encoded)
                    limit = self.replay_seconds * self.fps
                    while len(encoded) > 1 and total - encoded[0][1] >= limit:
                        old, frames = encoded.popleft()
                        total -= frames
                        old.unlink(missing_ok=True)
                    if save_replay:
                        # Trim whole segments where possible; at most one segment of extra context.
                        clip = file_name(self.folder, "RainRec-Replay")
                        merge_segments(encoded, clip, self.fps)
                        self.notify("saved", clip)
            if encoder is not None:
                current, frames = encoder.close()
                encoder = None
                if not self.replay and frames:
                    current.replace(destination)
                    self.notify("saved", destination)
        except Exception as error:
            self.notify("error", str(error))
        finally:
            self.stop_event.set()
            if encoder is not None:
                try:
                    current, frames = encoder.close()
                    if not self.replay and frames:
                        current.replace(destination)
                        self.notify("saved", destination)
                except Exception:
                    pass
            if control is not None:
                try:
                    control.stop()
                except RuntimeError:
                    pass
            try:
                pending.unlink(missing_ok=True)
                if cache.exists():
                    for file in cache.glob("*.mp4"):
                        file.unlink(missing_ok=True)
                    cache.rmdir()
            except OSError as error:
                self.notify("error", str(error))
            finally:
                self.notify("closed", None)
