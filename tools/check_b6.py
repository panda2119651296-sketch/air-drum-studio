"""Check a synchronized HIT log from ten intended two-stick strikes."""

import argparse
from pathlib import Path

from studio_acceptance import check_b6, read_hits


def main():
    parser = argparse.ArgumentParser(description="按 50 ms 窗口检查十次双槌合击的 HIT 日志")
    parser.add_argument("log", type=Path, help="通过工作室验收模式保存的 HIT 日志")
    args = parser.parse_args()
    try:
        result = check_b6(read_hits(args.log))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"无法判定：{exc}\n")
    print(result.summary())
    for i, (left, right) in enumerate(result.pairs, 1):
        print(f"{i:2d}  左槌 {left.time_ms:5d} ms  右槌 {right.time_ms:5d} ms"
              f"  时差 {abs(left.time_ms - right.time_ms):2d} ms"
              f"  {left.zone} / {right.zone}")
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
