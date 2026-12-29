"""Independent state and persistent left/right assignments for USB drumsticks."""

from collections import deque
from dataclasses import dataclass, field
import json
from pathlib import Path

from studio_link import AngleStatus, Direction, Hit, Sample, Status, StudioLink
from studio_pose import PoseSelector


ROLE_NAMES = {"L": "左槌", "R": "右槌"}
ROLE_FILE = Path(__file__).resolve().parent.parent / ".board_roles.json"


@dataclass
class Stick:
    role: str
    link: StudioLink | None = None
    connected_at: float = 0.0
    status: Status | None = None
    aim: AngleStatus | None = None
    direction: Direction | None = None
    selected: int = 38
    pending_note: int | None = None
    pending_note_deadline: float = 0.0
    last_live_sample_at: float = 0.0
    pose: PoseSelector = field(default_factory=PoseSelector)
    samples: deque[Sample] = field(default_factory=lambda: deque(maxlen=3000))
    markers: deque[Hit] = field(default_factory=lambda: deque(maxlen=250))
    paused: tuple | None = None
    hit_count: int = 0
    previous_hit_ms: int | None = None
    hit_interval_ms: int | None = None
    filtered_count: int = 0
    last_hit: str = "暂无击打"
    last_miss: str = ""
    draft: tuple[int, ...] | None = None


def load_roles(path=ROLE_FILE):
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if (not isinstance(saved, dict) or not all(role in ROLE_NAMES and isinstance(identity, str)
                                              and identity for role, identity in saved.items())
            or len(set(saved.values())) != len(saved)):
        raise ValueError("左右槌配置无效")
    return saved


def save_roles(roles, path=ROLE_FILE):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(roles, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def assign_ports(devices, roles):
    by_identity = {device.identity: device for device in devices}
    if len(by_identity) != len(devices):
        raise ValueError("检测到重复的 USB 序列号，请给两块板烧录双槌版固件。")
    roles = dict(roles)
    unassigned = [device.identity for device in devices if device.identity not in roles.values()]
    for role in ROLE_NAMES:
        if role not in roles and unassigned:
            roles[role] = unassigned.pop(0)
    active = {role: by_identity[identity] for role, identity in roles.items() if identity in by_identity}
    return active, roles
