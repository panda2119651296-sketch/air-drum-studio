"""Record and evaluate the assignment's B2–B6 trials."""

import csv
import json
from dataclasses import dataclass
from pathlib import Path


B6_TRIALS = 10
B6_MIN_PAIRS = 8
B6_WINDOW_MS = 50
TEST_MODES = {
    "HIT": "自由记录",
    "B2_20": "B2 检出率 · 20 击",
    "B2_50": "B2 检出率 · 50 击",
    "B3": "B3 误触发 · 60 秒",
    "B4_LIGHT": "B4 力度 · 轻击 10 次",
    "B4_MEDIUM": "B4 力度 · 中击 10 次",
    "B4_HEAVY": "B4 力度 · 重击 10 次",
    "B5": "B5 单槌滚奏",
    "B6": "B6 双槌合击 · 10 次",
}
B4_MODES = ("B4_LIGHT", "B4_MEDIUM", "B4_HEAVY")


def test_duration_ms(mode):
    if mode in B4_MODES or mode == "B6":
        return 10_000
    return {"B2_20": 20_000, "B2_50": 50_000, "B3": 60_000}.get(mode)


@dataclass(frozen=True)
class HitRow:
    stick: int
    time_ms: int
    velocity: int
    zone: str


class AcceptanceCapture:
    def __init__(self, start_ns, mode="HIT", stick=None):
        self.start_ns = start_ns
        self.mode = mode
        self.stick = stick
        self.duration_ms = test_duration_ms(mode)
        self.end_ns = start_ns + self.duration_ms * 1_000_000 if self.duration_ms else None
        self.rows = []
        self.counts = {1: 0, 2: 0}
        self.other_hits = 0
        self.error = None

    def invalidate(self, reason):
        if self.error is None:
            self.error = reason

    def record(self, stick, aligned_ns, velocity, zone):
        if self.error:
            return
        if self.stick is not None and stick != self.stick:
            if aligned_ns is not None and aligned_ns >= self.start_ns:
                self.other_hits += 1
            return
        if aligned_ns is None:
            self.invalidate(f"{stick} 号槌的击打缺少同步时间戳")
            return
        if aligned_ns < self.start_ns or (self.end_ns is not None and aligned_ns >= self.end_ns):
            return
        timestamp_ms = (aligned_ns - self.start_ns + 500_000) // 1_000_000
        if self.duration_ms is not None:
            timestamp_ms = min(timestamp_ms, self.duration_ms - 1)
        self.rows.append(HitRow(stick, timestamp_ms, velocity, zone))
        self.counts[stick] += 1

    def save(self, path):
        if self.error:
            raise ValueError(self.error)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        with temporary.open("x", newline="", encoding="utf-8") as output:
            writer = csv.writer(output, lineterminator="\n")
            for hit in sorted(self.rows, key=lambda row: row.time_ms):
                writer.writerow(("HIT", hit.stick, hit.time_ms, hit.velocity, hit.zone))
        temporary.replace(path)
        if self.mode != "HIT":
            meta = {"mode": self.mode, "stick": self.stick, "duration_ms": self.duration_ms}
            temporary_meta = path.with_suffix(".json.tmp")
            with temporary_meta.open("x", encoding="utf-8") as output:
                json.dump(meta, output)
            temporary_meta.replace(path.with_suffix(".json"))


def read_hits(path: Path):
    hits = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for line_no, row in enumerate(csv.reader(stream), 1):
            if not row:
                continue
            try:
                if len(row) != 5 or row[0] != "HIT" or not row[4].strip():
                    raise ValueError
                stick, time_ms, velocity = map(int, row[1:4])
                if stick not in (1, 2) or time_ms < 0 or not 0 <= velocity <= 127:
                    raise ValueError
            except ValueError as exc:
                raise ValueError(f"第 {line_no} 行不符合 HIT 日志格式") from exc
            hits.append(HitRow(stick, time_ms, velocity, row[4]))
    return hits


@dataclass(frozen=True)
class B6Result:
    left_count: int
    right_count: int
    pairs: tuple[tuple[HitRow, HitRow], ...]

    @property
    def passed(self):
        return len(self.pairs) >= B6_MIN_PAIRS

    def summary(self):
        result = "达到日志门槛" if self.passed else "未达到日志门槛"
        return (f"B6 配对 {len(self.pairs)}/{B6_TRIALS}，{result}"
                f"（左 {self.left_count} 条，右 {self.right_count} 条，允许时差 {B6_WINDOW_MS} ms）")


def pair_b6(hits):
    left = sorted((hit for hit in hits if hit.stick == 1), key=lambda hit: hit.time_ms)
    right = sorted((hit for hit in hits if hit.stick == 2), key=lambda hit: hit.time_ms)
    pairs = []
    i = j = 0
    while i < len(left) and j < len(right):
        difference = left[i].time_ms - right[j].time_ms
        if abs(difference) <= B6_WINDOW_MS:
            pairs.append((left[i], right[j]))
            i += 1
            j += 1
        elif difference < 0:
            i += 1
        else:
            j += 1
    return B6Result(len(left), len(right), tuple(pairs))


def check_b6(hits):
    result = pair_b6(hits)
    if max(result.left_count, result.right_count) > B6_TRIALS:
        raise ValueError(f"左 {result.left_count} 击，右 {result.right_count} 击，匹配 {len(result.pairs)} 对。"
                         f"单槌超过 {B6_TRIALS} 击，请按十拍重测。")
    return result


def check_b2(hits, trials):
    times = sorted(hit.time_ms for hit in hits)
    unique_times = []
    duplicates = 0
    previous = None
    for time_ms in times:
        if previous is not None and time_ms - previous < 300:
            duplicates += 1
        else:
            unique_times.append(time_ms)
        previous = time_ms
    if not unique_times:
        return trials, duplicates
    gaps = sum(max(0, round((end - start) / 1000) - 1)
               for start, end in zip(unique_times, unique_times[1:]))
    # The metronome's first beat is at 500 ms and each beat has a 1 s slot.
    # The recording boundaries also expose missed first or last beats.
    edges = unique_times[0] // 1000 + trials - 1 - unique_times[-1] // 1000
    return min(trials, gaps + edges), duplicates


def _result(passed):
    return "达标" if passed else "未达标"


def evaluate_directory(directory):
    """Evaluate the latest saved round of each test per tested stick."""
    runs = {}
    for path in sorted(directory.glob("HIT_*.json"), reverse=True):
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
            mode, stick = meta["mode"], meta["stick"]
            if mode not in TEST_MODES or mode == "HIT":
                raise ValueError("未知测试项目")
            solo = mode.startswith(("B2_", "B4_")) or mode == "B5"
            if (solo and stick not in (1, 2)) or (not solo and stick is not None):
                raise ValueError("槌编号与测试类型不匹配")
            key = mode, stick
            if key in runs:
                continue
            duration_ms = test_duration_ms(mode)
            # Older B4 and B6 sessions were stopped manually.
            if meta["duration_ms"] is None and (mode in B4_MODES or mode == "B6"):
                duration_ms = None
            if meta["duration_ms"] != duration_ms:
                raise ValueError("记录时长不符合测试协议")
            hits = read_hits(path.with_suffix(".log"))
            if duration_ms is not None and any(hit.time_ms >= duration_ms for hit in hits):
                raise ValueError("存在超出测试时段的击打")
            runs[key] = [hit for hit in hits if stick is None or hit.stick == stick]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{path.name}：{exc}") from exc

    lines = []
    duplicate_counts = {}
    for (mode, stick), hits in runs.items():
        if mode.startswith("B2_"):
            trials = test_duration_ms(mode) // 1000
            missed, duplicates = check_b2(hits, trials)
            rate = (trials - missed) / trials
            duplicate_counts.setdefault(stick, duplicates)
            excess = max(0, len(hits) - duplicates - trials)
            verdict = f"另有 {excess} 击超量，请跟拍复测" if excess else _result(rate >= .90)
            lines.append(f"B2 · {stick} 号槌 · {trials} 击：{rate:.0%}，漏 {missed}，重复 {duplicates}，{verdict}（实录 {len(hits)}）")
    if not duplicate_counts:
        lines.append("B2 · 待录制")

    quiet = runs.get(("B3", None))
    if quiet is None:
        lines.append("B3 · 待录制")
    else:
        count = len(quiet)
        left = sum(hit.stick == 1 for hit in quiet)
        duplicates = sum(duplicate_counts.values())
        if duplicate_counts:
            lines.append(f"B3 · 60 秒：误触发 {count}＋B2 重复 {duplicates}，合计 {count + duplicates}，{_result(count + duplicates <= 3)}")
        else:
            lines.append(f"B3 · 60 秒：误触发 {count}，本段{_result(count <= 3)}，B2 重复待计入")
        lines[-1] += f"（左 {left}，右 {count - left}）"

    for stick in (1, 2):
        levels = [runs.get((mode, stick)) for mode in B4_MODES]
        if all(level is None for level in levels):
            continue
        counts = [len(level or []) for level in levels]
        if counts != [10, 10, 10]:
            repeat = "、".join(name for name, count in zip(("轻", "中", "重"), counts) if count != 10)
            lines.append(f"B4 · {stick} 号槌：轻/中/重已录 {counts}，请录制{repeat}档，各 10 击")
            continue
        light, medium, heavy = (sum(hit.velocity for hit in level) / 10 for level in levels)
        lines.append(f"B4 · {stick} 号槌：轻 {light:.1f}／中 {medium:.1f}／重 {heavy:.1f}，{_result(light < medium < heavy)}")
    if not any(line.startswith("B4") for line in lines):
        lines.append("B4 · 待录制轻、中、重三档")

    for stick in (1, 2):
        hits = runs.get(("B5", stick))
        if hits is None:
            continue
        times = [hit.time_ms for hit in hits]
        if len(times) < 2 or max(times) == min(times):
            lines.append(f"B5 · {stick} 号槌：只录到 {len(times)} 击，请确认顶栏选槌并连续快敲")
            continue
        speed = (len(times) - 1) * 1000 / (max(times) - min(times))
        lines.append(f"B5 · {stick} 号槌：{speed:.2f} 击/秒（{len(times)} 击），{_result(speed >= 4)}")
    if not any(line.startswith("B5") for line in lines):
        lines.append("B5 · 待录制")

    together = runs.get(("B6", None))
    if together is None:
        lines.append("B6 · 待录制")
    else:
        try:
            lines.append(check_b6(together).summary() + "。双路实际出声需现场核对。")
        except ValueError as exc:
            lines.append(f"B6 · 本轮无效。{exc}")
    return lines
