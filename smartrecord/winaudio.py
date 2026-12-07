"""Windows Core Audio helpers.

* SessionMeter  - live peak level of every app that plays sound (e.g. only Zoom), on every output device.
* AudioCapture  - records what an output device plays (WASAPI loopback) as 48 kHz stereo float32,
                  padding silence so the stream stays aligned with the wall clock (Windows sends
                  no data at all while nothing is playing).
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import POINTER, c_byte, c_uint32, c_uint64, c_void_p
from ctypes.wintypes import DWORD

import comtypes
import psutil
from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, COMError, IUnknown
from pycaw.constants import CLSID_MMDeviceEnumerator
from pycaw.pycaw import (
    AudioUtilities,
    IAudioClient,
    IAudioMeterInformation,
    IAudioSessionControl2,
    IAudioSessionManager2,
    IMMDeviceEnumerator,
    WAVEFORMATEX,
)

log = logging.getLogger(__name__)

E_RENDER, E_CAPTURE = 0, 1
E_CONSOLE = 0
DEVICE_STATE_ACTIVE = 0x1

AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR = 0x4
WAVE_FORMAT_IEEE_FLOAT = 3

# Format we ask Windows to deliver (it converts from whatever the device uses).
RATE = 48000
CHANNELS = 2
BYTES_PER_FRAME = 4 * CHANNELS  # float32
FFMPEG_INPUT_ARGS = ["-f", "f32le", "-ar", str(RATE), "-ac", str(CHANNELS)]


class IAudioCaptureClient(IUnknown):
    _iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
    _methods_ = (
        COMMETHOD(
            [],
            HRESULT,
            "GetBuffer",
            (["out"], POINTER(POINTER(c_byte)), "ppData"),
            (["out"], POINTER(c_uint32), "pNumFramesToRead"),
            (["out"], POINTER(DWORD), "pdwFlags"),
            (["out"], POINTER(c_uint64), "pu64DevicePosition"),
            (["out"], POINTER(c_uint64), "pu64QPCPosition"),
        ),
        COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "NumFramesRead")),
        COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32), "pNumFramesInNextPacket")),
    )


def _enumerator():
    return comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)


def _active_devices(enumerator, flow=E_RENDER) -> list:
    collection = enumerator.EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE)
    return [collection.Item(i) for i in range(collection.GetCount())]


_device_names: dict[str, str] = {}


def device_name(device_id: str | None) -> str:
    """Human-readable name of an audio device ("default" if None)."""
    if not device_id:
        return "default device"
    if device_id not in _device_names:
        try:
            dev = _enumerator().GetDevice(device_id)
            _device_names[device_id] = AudioUtilities.CreateDevice(dev).FriendlyName or device_id
        except Exception:  # noqa: BLE001 - purely cosmetic
            return device_id
    return _device_names[device_id]


def output_device_names() -> list[str]:
    names = []
    for dev in _active_devices(_enumerator()):
        try:
            names.append(AudioUtilities.CreateDevice(dev).FriendlyName or "?")
        except Exception:  # noqa: BLE001
            names.append("?")
    return names


class SessionMeter:
    """Peak level (0..1) of each app's sound, across all active output devices.

    Must be used from the thread that created it (COM apartment rules).
    """

    def __init__(self, refresh_seconds: float = 0.5):  # a refresh costs ~1-2 ms
        self._enum = _enumerator()
        self._refresh_seconds = refresh_seconds
        self._last_refresh = -1e9
        self._devices: list = []
        self._sessions: list[tuple[int, int, object]] = []  # (device index, pid, meter)
        self._names: dict[int, str] = {}

    def _refresh(self) -> None:
        devices, sessions = [], []
        try:
            devices = _active_devices(self._enum)
        except COMError as exc:
            log.debug("Cannot list audio devices: %s", exc)
        for index, dev in enumerate(devices):
            try:
                manager = dev.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None)
                manager = manager.QueryInterface(IAudioSessionManager2)
                session_list = manager.GetSessionEnumerator()
                for i in range(session_list.GetCount()):
                    control = session_list.GetSession(i)
                    pid = control.QueryInterface(IAudioSessionControl2).GetProcessId()
                    sessions.append((index, pid, control.QueryInterface(IAudioMeterInformation)))
            except COMError as exc:
                log.debug("Skipping audio device %d: %s", index, exc)
        self._devices, self._sessions = devices, sessions
        self._last_refresh = time.monotonic()

    def process_name(self, pid: int) -> str:
        if pid not in self._names:
            if pid == 0:
                self._names[pid] = "system sounds"
            else:
                try:
                    self._names[pid] = psutil.Process(pid).name().lower()
                except psutil.Error:
                    return "?"
        return self._names[pid]

    def read(self) -> list[tuple[str, int, float]]:
        """[(process name, device index, peak)] for every audio session."""
        if time.monotonic() - self._last_refresh > self._refresh_seconds:
            self._refresh()
        out = []
        for index, pid, meter in self._sessions:
            try:
                peak = meter.GetPeakValue()
            except COMError:
                continue
            out.append((self.process_name(pid), index, peak))
        return out

    def level(self, processes: set[str] | None) -> tuple[float, int | None, bool]:
        """Loudest peak among the given apps (None = any app).

        Returns (peak, device index of that sound, whether any session of those apps exists).
        """
        best, best_device, found = 0.0, None, False
        for name, index, peak in self.read():
            if processes is None or name in processes:
                found = True
                if peak > best or best_device is None:
                    best, best_device = peak, index
        return best, best_device, found

    def device_id(self, index: int | None) -> str | None:
        if index is None or index >= len(self._devices):
            return None
        try:
            return self._devices[index].GetId()
        except COMError:
            return None


class AudioCapture(threading.Thread):
    """Streams the sound played on an output device (loopback) to `sink(bytes)`.

    Output: raw 48 kHz stereo float32 (see FFMPEG_INPUT_ARGS). Frame k of the stream corresponds to
    wall-clock time `start_epoch + k / RATE`; silence is inserted whenever Windows delivers nothing.
    """

    def __init__(self, sink, device_id: str | None = None, loopback: bool = True):
        super().__init__(name="AudioCapture", daemon=True)
        self.sink = sink
        self.device_id = device_id
        self.loopback = loopback
        self.start_perf: float | None = None
        self.start_epoch: float | None = None
        self.frames = 0
        self.error: Exception | None = None
        self.ready = threading.Event()
        self._stop_event = threading.Event()

    # -- public ---------------------------------------------------------------
    def stop(self, timeout: float = 10.0) -> None:
        self._stop_event.set()
        self.join(timeout)

    # -- internals ------------------------------------------------------------
    def _frames_due(self) -> int:
        return int((time.perf_counter() - self.start_perf) * RATE)

    def _silence(self, frames: int) -> None:
        while frames > 0:
            n = min(frames, RATE)
            self.sink(bytes(n * BYTES_PER_FRAME))
            self.frames += n
            frames -= n

    def _open(self):
        enumerator = _enumerator()
        flow = E_RENDER if self.loopback else E_CAPTURE
        device = None
        if self.device_id:
            try:
                device = enumerator.GetDevice(self.device_id)
                if device.GetState() != DEVICE_STATE_ACTIVE:
                    device = None
            except COMError:
                device = None
        if device is None:
            device = enumerator.GetDefaultAudioEndpoint(flow, E_CONSOLE)
        client = device.Activate(IAudioClient._iid_, CLSCTX_ALL, None).QueryInterface(IAudioClient)
        fmt = WAVEFORMATEX(
            wFormatTag=WAVE_FORMAT_IEEE_FLOAT,
            nChannels=CHANNELS,
            nSamplesPerSec=RATE,
            nAvgBytesPerSec=RATE * BYTES_PER_FRAME,
            nBlockAlign=BYTES_PER_FRAME,
            wBitsPerSample=32,
            cbSize=0,
        )
        flags = AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY
        if self.loopback:
            flags |= AUDCLNT_STREAMFLAGS_LOOPBACK
        client.Initialize(0, flags, 10_000_000, 0, ctypes.byref(fmt), None)  # shared mode, 1 s buffer
        capture = client.GetService(IAudioCaptureClient._iid_).QueryInterface(IAudioCaptureClient)
        client.Start()
        return client, capture

    def _pump(self, capture) -> None:
        tolerance = RATE // 50  # 20 ms
        while not self._stop_event.is_set():
            if not capture.GetNextPacketSize():
                behind = self._frames_due() - self.frames
                if behind > RATE // 10:  # nothing playing: keep the timeline going with silence
                    self._silence(behind - RATE // 20)
                self._stop_event.wait(0.01)
                continue
            data, frames, flags, _position, qpc = capture.GetBuffer()
            try:
                skip = 0
                now = time.perf_counter()
                when = qpc * 1e-7 if qpc and not flags & AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR else None
                if when is not None and now - 5 < when < now + 1:
                    position = round((when - self.start_perf) * RATE)
                    if position > self.frames + tolerance:
                        self._silence(position - self.frames)
                    elif position < self.frames - tolerance:
                        skip = min(frames, self.frames - position)
                count = frames - skip
                if count > 0:
                    if flags & AUDCLNT_BUFFERFLAGS_SILENT or not data:
                        chunk = bytes(count * BYTES_PER_FRAME)
                    else:
                        address = ctypes.cast(data, c_void_p).value + skip * BYTES_PER_FRAME
                        chunk = ctypes.string_at(address, count * BYTES_PER_FRAME)
                    self.sink(chunk)
                    self.frames += count
            finally:
                capture.ReleaseBuffer(frames)

    def run(self) -> None:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        try:
            while not self._stop_event.is_set():
                try:
                    client, capture = self._open()
                except (COMError, OSError) as exc:
                    if self.start_perf is None:  # could not start at all
                        self.error = exc
                        return
                    log.warning("Audio device unavailable (%s); retrying", exc)
                    self._stop_event.wait(1.0)
                    self._silence(self._frames_due() - self.frames)
                    continue
                if self.start_perf is None:
                    self.start_perf, self.start_epoch = time.perf_counter(), time.time()
                    self.ready.set()
                try:
                    self._pump(capture)
                except COMError as exc:
                    log.warning("Audio device changed or lost (%s); reopening", exc)
                finally:
                    try:
                        client.Stop()
                    except COMError:
                        pass
                    del capture, client
            self._silence(self._frames_due() - self.frames)
        except (OSError, ValueError) as exc:  # the consumer (ffmpeg) went away
            self.error = exc
            log.error("Audio capture stopped: %s", exc)
        finally:
            self.ready.set()
            comtypes.CoUninitialize()
