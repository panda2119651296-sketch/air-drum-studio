"""Low-buffer Windows PCM output for the workbench's six MIDI drum notes."""

from array import array
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Event, Thread
import time

from studio_samples import load_drums


SAMPLE_RATE = 48000
FALLBACK_BLOCK_FRAMES = 480
FALLBACK_BUFFER_COUNT = 5
MAX_VOICES = 20
LIMIT_KNEE = 25000
LIMIT_RANGE = 7000
WAVE_MAPPER = 0xFFFFFFFF
CALLBACK_EVENT = 0x00050000
WHDR_DONE = 0x00000001


class WaveFormat(ct.Structure):
    _fields_ = [
        ("format", wt.WORD), ("channels", wt.WORD), ("rate", wt.DWORD),
        ("bytes_per_second", wt.DWORD), ("alignment", wt.WORD),
        ("bits", wt.WORD), ("extra_size", wt.WORD),
    ]


class WaveHeader(ct.Structure):
    _fields_ = [
        ("data", ct.c_void_p), ("length", wt.DWORD), ("recorded", wt.DWORD),
        ("user", ct.c_size_t), ("flags", wt.DWORD), ("loops", wt.DWORD),
        ("next", ct.c_void_p), ("reserved", ct.c_size_t),
    ]


winmm = ct.WinDLL("winmm")
kernel = ct.WinDLL("kernel32")


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.argtypes = arguments
    function.restype = result
    return function


create_event = bind(kernel, "CreateEventW", wt.HANDLE, ct.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR)
wait_event = bind(kernel, "WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
close_event = bind(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
wave_open = bind(winmm, "waveOutOpen", wt.UINT, ct.POINTER(wt.HANDLE), wt.UINT,
                 ct.POINTER(WaveFormat), ct.c_size_t, ct.c_size_t, wt.DWORD)
wave_prepare = bind(winmm, "waveOutPrepareHeader", wt.UINT,
                    wt.HANDLE, ct.POINTER(WaveHeader), wt.UINT)
wave_write = bind(winmm, "waveOutWrite", wt.UINT, wt.HANDLE, ct.POINTER(WaveHeader), wt.UINT)
wave_unprepare = bind(winmm, "waveOutUnprepareHeader", wt.UINT,
                      wt.HANDLE, ct.POINTER(WaveHeader), wt.UINT)
wave_reset = bind(winmm, "waveOutReset", wt.UINT, wt.HANDLE)
wave_close = bind(winmm, "waveOutClose", wt.UINT, wt.HANDLE)
begin_timer = bind(winmm, "timeBeginPeriod", wt.UINT, wt.UINT)
end_timer = bind(winmm, "timeEndPeriod", wt.UINT, wt.UINT)


def check(result, operation):
    if result:
        raise RuntimeError(f"{operation} (Windows 音频错误 {result})")


def soft_limit(value):
    excess = abs(value) - LIMIT_KNEE
    if excess <= 0:
        return value
    magnitude = LIMIT_KNEE + LIMIT_RANGE * excess // (LIMIT_RANGE + excess)
    return magnitude if value > 0 else -magnitude


@dataclass
class Voice:
    note: int
    offset: int
    gain: float
    release: int | None = None


class DrumAudio:
    def __init__(self):
        self.handle = None
        self.backend = "正在启动"
        self.underruns = 0
        self.device_latency_ms = None
        self.error = None
        self.inbox = SimpleQueue()
        self.stop = Event()
        self.voices = []
        self.release_frames = round(SAMPLE_RATE * .008)
        self.rendered_hits = 0
        self.last_mix_wait_ms = 0.0
        self.max_mix_wait_ms = 0.0
        self.worker = Thread(target=self._run, daemon=True, name="drum-pcm")
        self.worker.start()

    def play(self, note, velocity):
        if self.error is not None:
            raise RuntimeError(self.error)
        self.inbox.put((note, velocity, time.perf_counter()))

    def close(self):
        self.stop.set()
        self.worker.join(timeout=.3)

    def _mix(self, drums, frames, channels):
        while True:
            try:
                note, velocity, request_time = self.inbox.get_nowait()
            except Empty:
                break
            if note not in drums:
                continue
            if note == 42:
                for voice in self.voices:
                    if voice.note == 46 and voice.release is None:
                        voice.release = self.release_frames
            if len(self.voices) >= MAX_VOICES:
                self.voices.pop(0)
            gain = .82 * (max(1, min(127, velocity)) / 127) ** 1.5
            self.voices.append(Voice(note, 0, gain))
            self.rendered_hits += 1
            self.last_mix_wait_ms = (time.perf_counter() - request_time) * 1000
            self.max_mix_wait_ms = max(self.max_mix_wait_ms, self.last_mix_wait_ms)
        mixed = [0] * frames
        following = []
        for voice in self.voices:
            sample = drums[voice.note]
            count = min(frames, len(sample) - voice.offset)
            if voice.release is None:
                for index in range(count):
                    mixed[index] += int(sample[voice.offset + index] * voice.gain)
            else:
                count = min(count, voice.release)
                for index in range(count):
                    ramp = (voice.release - index) / self.release_frames
                    mixed[index] += int(sample[voice.offset + index] * voice.gain * ramp)
                voice.release -= count
            voice.offset += count
            if voice.offset < len(sample) and voice.release != 0:
                following.append(voice)
        self.voices = following
        mono = array("h", map(soft_limit, mixed))
        if channels == 1:
            return mono.tobytes()
        stereo = array("h", [0]) * (frames * 2)
        stereo[::2] = mono
        stereo[1::2] = mono
        return stereo.tobytes()

    def _run_wasapi(self):
        dependencies = Path(__file__).with_name("_audio_deps")
        if dependencies.is_dir() and str(dependencies) not in sys.path:
            sys.path.insert(0, str(dependencies))
        import sounddevice as sd

        device = next((api["default_output_device"] for api in sd.query_hostapis()
                       if api["name"] == "Windows WASAPI"), -1)
        if device < 0:
            raise RuntimeError("找不到 WASAPI 默认扬声器")
        info = sd.query_devices(device, "output")
        rate = round(info["default_samplerate"])
        channels = min(2, info["max_output_channels"])
        drums = load_drums(rate)
        self.release_frames = round(rate * .008)

        def callback(outdata, frames, timing, status):
            if status.output_underflow:
                self.underruns += 1
            outdata[:] = self._mix(drums, frames, channels)

        # Let the Windows audio engine choose its frame period. A fixed
        # smaller callback period can force PortAudio to buffer an extra block.
        with sd.RawOutputStream(device=device, samplerate=rate, channels=channels, dtype="int16",
                                blocksize=0, latency="low", callback=callback,
                                extra_settings=sd.WasapiSettings(auto_convert=True)) as stream:
            self.backend = "WASAPI"
            self.device_latency_ms = stream.latency * 1000
            self.handle = stream
            try:
                while not self.stop.wait(.1):
                    if not stream.active:
                        raise RuntimeError("WASAPI 播放已停止")
            finally:
                self.handle = None

    def _run_waveout(self):
        handle = wt.HANDLE()
        event = None
        buffers = []
        try:
            self.voices.clear()
            self.release_frames = round(SAMPLE_RATE * .008)
            drums = load_drums(SAMPLE_RATE)
            event = create_event(None, False, False, None)
            if not event:
                raise RuntimeError("无法创建音频缓冲事件")
            format_info = WaveFormat(1, 1, SAMPLE_RATE, SAMPLE_RATE * 2, 2, 16, 0)
            check(wave_open(ct.byref(handle), WAVE_MAPPER, ct.byref(format_info), event, 0, CALLBACK_EVENT),
                  "无法打开默认扬声器")
            self.backend = "兼容 PCM"
            self.device_latency_ms = None
            self.handle = handle
            header_size = ct.sizeof(WaveHeader)
            # Keep enough blocks queued for WaveOut drivers that report
            # several buffer completions together.
            for _ in range(FALLBACK_BUFFER_COUNT):
                block = ct.create_string_buffer(FALLBACK_BLOCK_FRAMES * 2)
                header = WaveHeader(ct.addressof(block), ct.sizeof(block))
                check(wave_prepare(handle, ct.byref(header), header_size), "无法准备 PCM 缓冲")
                buffers.append((block, header))
                check(wave_write(handle, ct.byref(header), header_size), "无法启动 PCM 播放")
            while not self.stop.is_set():
                wait_event(event, 12)
                for block, header in buffers:
                    if header.flags & WHDR_DONE and not self.stop.is_set():
                        data = self._mix(drums, FALLBACK_BLOCK_FRAMES, 1)
                        ct.memmove(block, data, len(data))
                        check(wave_write(handle, ct.byref(header), header_size), "无法提交 PCM 数据")
        finally:
            self.handle = None
            if handle:
                wave_reset(handle)
                for _, header in buffers:
                    wave_unprepare(handle, ct.byref(header), ct.sizeof(WaveHeader))
                wave_close(handle)
            if event:
                close_event(event)

    def _run(self):
        timer_set = begin_timer(1) == 0
        try:
            try:
                self._run_wasapi()
            except Exception as primary:
                if not self.stop.is_set():
                    try:
                        self._run_waveout()
                    except Exception as fallback:
                        raise RuntimeError(f"{primary}；兼容播放也无法启动：{fallback}") from fallback
        except Exception as exc:
            self.error = str(exc)
        finally:
            if timer_set:
                end_timer(1)
