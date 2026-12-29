"""Compute B2–B6 from Studio's recorded test runs."""

import argparse
from pathlib import Path

from studio_acceptance import evaluate_directory


def main():
    parser = argparse.ArgumentParser(description="计算空气鼓 B2–B6 验收结果")
    parser.add_argument("directory", type=Path, help="包含 HIT 日志和 JSON 测试记录的目录")
    args = parser.parse_args()
    if not args.directory.is_dir():
        parser.error(f"找不到日志目录 {args.directory}")
    try:
        print("\n".join(evaluate_directory(args.directory)))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"无法评估：{exc}\n")


if __name__ == "__main__":
    main()
