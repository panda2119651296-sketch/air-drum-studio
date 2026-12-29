"""Preload six General MIDI drum waveforms from the local Windows sound bank."""

from array import array
import os
from pathlib import Path
import struct

from drum_kit import BY_NOTE


def chunks(data):
    offset = 0
    while offset + 8 <= len(data):
        name, size = struct.unpack_from("<4sI", data, offset)
        end = offset + 8 + size
        if end > len(data):
            raise ValueError("Truncated Windows sound bank")
        payload = data[offset + 8:end]
        if name == b"LIST" and len(payload) >= 4:
            name += payload[:4]
            payload = payload[4:]
        yield name, payload, offset
        offset = end + (size & 1)


def fields(data):
    return {name: payload for name, payload, _ in chunks(data)}


def resample_wave(wave, sample_info, note, output_rate):
    encoding, channels, sample_rate, _, _, bits = struct.unpack_from("<HHIIHH", wave[b"fmt "])
    if (encoding, channels, bits) != (1, 1, 16) or sample_rate == 0:
        raise ValueError("Unsupported local drum sample format")
    source = array("h")
    source.frombytes(wave[b"data"])
    if len(source) < 2:
        raise ValueError("Empty drum sample")
    # A DLS region supplies its own root pitch and fine tuning.
    unity_note, fine_tune = struct.unpack_from("<Hh", sample_info, 4)
    step = (sample_rate / output_rate) * 2 ** ((note - unity_note - fine_tune / 100) / 12)
    frames = int((len(source) - 1) / step)
    if not 10 <= frames <= output_rate * 4:
        raise ValueError("Unexpected drum sample duration")
    center = sum(source) / len(source)
    gain = 21000 / max(1, max(abs(x - center) for x in source))
    fade_in = max(1, int(output_rate * .0005))
    fade_out = max(1, int(output_rate * .022))
    result = array("h")
    for i in range(frames):
        pos = i * step
        base = int(pos)
        frac = pos - base
        value = (source[base] * (1 - frac) + source[base + 1] * frac - center) * gain
        result.append(round(value * min(1, i / fade_in, (frames - i - 1) / fade_out)))
    return result


def load_drums(output_rate):
    path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "gm.dls"
    data = path.read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"DLS ":
        raise ValueError("Windows General MIDI sound bank is not DLS")
    bank = fields(data[12:])
    pool_header, wave_count = struct.unpack_from("<II", bank[b"ptbl"])
    offsets = struct.unpack_from(f"<{wave_count}I", bank[b"ptbl"], pool_header)
    wave_chunks = {offset: payload for name, payload, offset in chunks(bank[b"LISTwvpl"])
                   if name == b"LISTwave"}
    for name, instrument, _ in chunks(bank[b"LISTlins"]):
        if name != b"LISTins ":
            continue
        info = fields(instrument)
        _, midi_bank, program = struct.unpack_from("<III", info[b"insh"])
        if (midi_bank, program) == (0x80000000, 0):
            break
    else:
        raise ValueError("Standard drum kit not found")
    result = {}
    for name, region, _ in chunks(info[b"LISTlrgn"]):
        if name not in (b"LISTrgn ", b"LISTrgn2"):
            continue
        r = fields(region)
        low, high = struct.unpack_from("<HH", r[b"rgnh"])
        for note in BY_NOTE.keys() - result.keys():
            if low <= note <= high:
                index, = struct.unpack_from("<I", r[b"wlnk"], 8)
                wave = fields(wave_chunks[offsets[index]])
                result[note] = resample_wave(wave, r.get(b"wsmp") or wave[b"wsmp"], note, output_rate)
    if len(result) != len(BY_NOTE):
        raise ValueError("A drum sample is missing from the local sound bank")
    return result
