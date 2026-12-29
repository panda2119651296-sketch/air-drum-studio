"""Listen to Air Drum MIDI and optionally play it on the Windows GM synth."""

import argparse
from contextlib import ExitStack
import ctypes as ct
from ctypes import wintypes as wt
import queue
import time

from drum_kit import BY_NOTE

class MidiInCaps(ct.Structure):
    _fields_ = [
        ("manufacturer", wt.WORD),
        ("product", wt.WORD),
        ("driver_version", wt.DWORD),
        ("name", wt.WCHAR * 32),
        ("support", wt.DWORD),
    ]


class MidiOutCaps(ct.Structure):
    _fields_ = MidiInCaps._fields_[:-1] + [
        ("technology", wt.WORD),
        ("voices", wt.WORD),
        ("notes", wt.WORD),
        ("channels", wt.WORD),
        ("support", wt.DWORD),
    ]


MIDI_INPUT_CALLBACK = ct.WINFUNCTYPE(
    None, wt.HANDLE, wt.UINT, ct.c_size_t, ct.c_size_t, ct.c_size_t
)
MIM_DATA = 0x3C3
CALLBACK_FUNCTION = 0x30000
CHANNEL_10 = 9

winmm = ct.WinDLL("winmm")


def winmm_function(name, *argtypes):
    function = getattr(winmm, name)
    function.argtypes = argtypes
    function.restype = wt.UINT
    return function


midi_in_count = winmm_function("midiInGetNumDevs")
midi_out_count = winmm_function("midiOutGetNumDevs")
midi_in_caps = winmm_function("midiInGetDevCapsW", ct.c_size_t, ct.POINTER(MidiInCaps), wt.UINT)
midi_out_caps = winmm_function("midiOutGetDevCapsW", ct.c_size_t, ct.POINTER(MidiOutCaps), wt.UINT)
midi_in_open = winmm_function(
    "midiInOpen", ct.POINTER(wt.HANDLE), wt.UINT, MIDI_INPUT_CALLBACK, ct.c_size_t, wt.DWORD
)
midi_out_open = winmm_function(
    "midiOutOpen", ct.POINTER(wt.HANDLE), wt.UINT, ct.c_size_t, ct.c_size_t, wt.DWORD
)
midi_in_start = winmm_function("midiInStart", wt.HANDLE)
midi_in_stop = winmm_function("midiInStop", wt.HANDLE)
midi_in_close = winmm_function("midiInClose", wt.HANDLE)
midi_out_short = winmm_function("midiOutShortMsg", wt.HANDLE, wt.DWORD)
midi_out_reset = winmm_function("midiOutReset", wt.HANDLE)
midi_out_close = winmm_function("midiOutClose", wt.HANDLE)


def check(result, operation):
    if result == 4:
        raise RuntimeError(f"{operation}: device is already in use; close other MIDI programs")
    if result:
        raise RuntimeError(f"{operation} failed (WinMM code {result})")


def ports(count, caps_type, read_caps):
    result = {}
    for index in range(count()):
        caps = caps_type()
        check(read_caps(index, ct.byref(caps), ct.sizeof(caps)), "Read MIDI port name")
        result[index] = caps.name
    return result


def named_port(available, name, direction):
    matches = [index for index, label in available.items() if name.casefold() in label.casefold()]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one MIDI {direction} matching {name!r}; available: {available}")
    return matches[0]


def run(args):
    inputs = ports(midi_in_count, MidiInCaps, midi_in_caps)
    outputs = ports(midi_out_count, MidiOutCaps, midi_out_caps)
    if args.list:
        print("Inputs:", inputs)
        print("Outputs:", outputs)
        return

    source = named_port(inputs, args.device, "input")
    dest = None if args.listen_only else named_port(outputs, "GS Wavetable Synth", "output")
    inbox = queue.SimpleQueue()

    @MIDI_INPUT_CALLBACK
    def receive(_, message, _instance, packed, timestamp):
        # WinMM calls this on a driver thread. Defer playback and I/O.
        if message == MIM_DATA:
            inbox.put((packed, timestamp))

    with ExitStack() as close:
        incoming = wt.HANDLE()
        outgoing = wt.HANDLE()
        if dest is not None:
            check(midi_out_open(ct.byref(outgoing), dest, 0, 0, 0), "Open Windows MIDI synth")
            close.callback(midi_out_close, outgoing)
            close.callback(midi_out_reset, outgoing)

        check(midi_in_open(ct.byref(incoming), source, receive, 0, CALLBACK_FUNCTION), "Open MIDI input")
        close.callback(midi_in_close, incoming)
        check(midi_in_start(incoming), "Start MIDI input")
        close.callback(midi_in_stop, incoming)

        print(f"Input: {inputs[source]}", flush=True)
        print(f"Output: {outputs[dest] if dest is not None else 'off'}", flush=True)
        print("Ready. Tap BOOT or swing and stop. Ctrl+C to exit.", flush=True)

        deadline = time.monotonic() + args.seconds if args.seconds is not None else None
        while deadline is None or time.monotonic() < deadline:
            try:
                packed, timestamp = inbox.get(timeout=0.2)
            except queue.Empty:
                continue
            status, note, velocity = packed & 0xFF, (packed >> 8) & 0x7F, (packed >> 16) & 0x7F
            kind, channel = status & 0xF0, status & 0x0F
            if kind not in (0x80, 0x90) or channel != CHANNEL_10 or note not in BY_NOTE:
                continue
            if dest is not None:
                check(midi_out_short(outgoing, packed & 0xFFFFFF), "Play MIDI drum")
            action = "ON " if kind == 0x90 and velocity else "OFF"
            print(
                f"{timestamp:6} ms  {action}  ch={channel + 1}  "
                f"note={note}  velocity={velocity:3}  {BY_NOTE[note][2].lower()}",
                flush=True,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list Windows MIDI ports")
    parser.add_argument("--device", default="Air Drum MIDI", help="substring of the MIDI input name")
    parser.add_argument("--listen-only", action="store_true", help="log MIDI messages without sound")
    parser.add_argument("--seconds", type=float, help="stop after this many seconds")
    args = parser.parse_args()
    if args.seconds is not None and args.seconds <= 0:
        parser.error("--seconds must be positive")
    try:
        run(args)
    except KeyboardInterrupt:
        return
    except RuntimeError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
