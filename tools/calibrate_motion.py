"""Extract aggregate calibration from a single observer JSONL, offline."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yun_motion import calibrate_observer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('recording', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    profile = calibrate_observer(args.recording)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print('已保存聚合参数；未复制原始位置、账户、请求或响应。')


if __name__ == '__main__':
    main()
