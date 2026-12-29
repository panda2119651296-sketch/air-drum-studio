"""Serial link for the Air Drum Studio firmware."""

from dataclasses import dataclass, field, replace
from queue import Empty, SimpleQueue
from threading import Event, Thread
import time

import serial
from serial.tools.list_ports import comports
from studio_clock import BoardClock


@dataclass(frozen=True)
class DrumPort:
    port: str
    identity: str


def studio_devices():
    devices = []
    for port in comports():
        if (port.vid, port.pid) == (0x303A, 0x4009):
            identity = port.serial_number or f"USB:{port.location or port.device}"
            devices.append(DrumPort(port.device, identity.upper()))
    return sorted(devices, key=lambda device: (device.identity, device.port))


def studio_ports():
    return [device.port for device in studio_devices()]


@dataclass(frozen=True)
class Sample:
    ms: int
    ax: int
    ay: int
    az: int
    gx: int
    gy: int
    gz: int
    speed: int
    dynamic: int
    peak: int
    brake: int
    phase: int


@dataclass(frozen=True)
class Status:
    protocol: int
    note: int
    start: int
    drop: int
    brake: int
    cooldown: int
    chip: int

    @property
    def tuning(self):
        return self.start, self.drop, self.brake, self.cooldown


@dataclass(frozen=True)
class Hit:
    ms: int
    note: int
    velocity: int
    source: str
    received_at: float | None = field(default=None, compare=False)
    aligned_ns: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Direction:
    mode: int
    x: int
    y: int
    z: int


@dataclass(frozen=True)
class AngleStatus:
    phase: int
    azimuth_tenths: int
    pitch_tenths: int
    note: int
    error: int

    @property
    def active(self):
        return self.phase == 4


@dataclass(frozen=True)
class ClockReply:
    sequence: int
    board_us: int


def decode(line):
    try:
        kind, *args = line.decode("ascii").strip().split(",")
        if kind == "S" and len(args) == 12:
            return Sample(*map(int, args))
        if kind == "A" and len(args) == 7:
            return Status(*map(int, args))
        if kind == "D" and len(args) == 4:
            return Direction(*map(int, args))
        if kind == "Z" and len(args) == 5:
            status = AngleStatus(*map(int, args))
            return status if 0 <= status.phase <= 5 else None
        if kind == "T" and len(args) == 2:
            reply = ClockReply(*map(int, args))
            return reply if reply.sequence >= 0 and reply.board_us >= 0 else None
        if kind == "F" and len(args) == 1:
            return ("filtered", int(args[0]))
        if kind == "H" and len(args) == 4 and args[3] in ("G", "B"):
            ms, note, velocity = map(int, args[:3])
            if 35 <= note <= 81 and 1 <= velocity <= 127:
                return Hit(ms, note, velocity, args[3], time.perf_counter())
        if kind == "E":
            return ("board_error", "开发板拒绝了这条指令，请检查阈值范围。")
    except (ValueError, UnicodeError):
        pass
    return None


class StudioLink:
    def __init__(self, port):
        self.port = port
        self.events = SimpleQueue()
        self.commands = SimpleQueue()
        self.stop = Event()
        self.clock_supported = False
        self.clock_estimate = None
        self.thread = Thread(target=self._run, daemon=True)
        self.thread.start()

    def send(self, command):
        self.commands.put((command + "\n").encode("ascii"))

    def close(self):
        self.stop.set()
        self.thread.join(timeout=0.35)

    def _run(self):
        pending = bytearray()
        clock = BoardClock()
        sequence = 0
        sent_ns = 0
        next_probe_ns = 0
        try:
            with serial.Serial(self.port, 115200, timeout=0.005, write_timeout=0.2) as connection:
                connection.write(b"P\n")
                while not self.stop.is_set():
                    while True:
                        try:
                            command = self.commands.get_nowait()
                        except Empty:
                            break
                        connection.write(command)
                    now_ns = time.perf_counter_ns()
                    self.clock_estimate = clock.estimate(now_ns)
                    if self.clock_supported and now_ns >= next_probe_ns:
                        sequence += 1
                        request = f"T,{sequence}\n".encode("ascii")
                        # Timestamp immediately before handing the request to the driver.
                        sent_ns = time.perf_counter_ns()
                        connection.write(request)
                        next_probe_ns = sent_ns + (400_000_000 if self.clock_estimate else 200_000_000)
                    pending.extend(connection.read(max(1, min(4096, connection.in_waiting))))
                    received_ns = time.perf_counter_ns()
                    lines = pending.split(b"\n")
                    pending = lines.pop()
                    if len(pending) > 512:
                        pending.clear()
                    for line in lines:
                        event = decode(line)
                        if isinstance(event, ClockReply):
                            if event.sequence == 0:
                                self.clock_supported = True
                            elif event.sequence == sequence and sent_ns:
                                clock.observe(sent_ns, received_ns, event.board_us)
                                self.clock_estimate = clock.estimate(received_ns)
                                sent_ns = 0
                            continue
                        if isinstance(event, Hit):
                            estimate = self.clock_estimate
                            aligned = (estimate.host_time_ns(event.ms)
                                       if estimate and not estimate.expired(received_ns) else None)
                            event = replace(event, received_at=received_ns / 1e9, aligned_ns=aligned)
                        if event is not None:
                            self.events.put(event)
        except (serial.SerialException, OSError) as exc:
            if not self.stop.is_set():
                self.events.put(("disconnected", str(exc)))
