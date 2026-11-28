# -*- coding: utf-8 -*-
"""对比本地 云运动脚本 与 GitHub 上游（master / develop），只读不改文件。

用途：以后想知道「上游有没有我能拿的新东西」时，跑这个脚本。
判定规则：
  SAME          上游与本地逻辑一致（忽略行尾/空白）
  BEHIND        上游独有逻辑行 > 本地独有 → 可能有新功能值得合并
  LOCAL-AHEAD   本地独有 > 上游独有 → 你已改过，无需合并
  UPSTREAM-ONLY 本地没有这个文件

用法：
  py -3 -X utf8 tools/check_upstream.py [develop|master]
"""
import difflib
import os
import sys
import urllib.request

REPO = "Zirconium233/yunForNewVersion"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FILES = [
    "main.py", "web.py", "yun_http.py", "yun_route.py", "yun_face.py",
    "accounts.py", "devinfo.py", "live_probe.py", "history.py", "map.json",
    "config.ini", "requirements.txt", "requirements-dev.txt", "README.md",
    "tools/Login.py", "tools/getUrl_Id.py", "tools/proxy.py", "tools/drift.py",
    "tools/pace_changer.py", "tools/generate_route.py",
]


def fetch(branch, path):
    url = f"https://raw.githubusercontent.com/{REPO}/{branch}/{path}"
    try:
        with urllib.request.urlopen(url, timeout=25) as resp:
            return resp.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        return f"__ERROR__ {type(exc).__name__}: {exc}"


def norm(text):
    return [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]


def main():
    branch = sys.argv[1] if len(sys.argv) > 1 else "develop"
    print(f"对比基准: {REPO}@{branch}\n")
    rows, behind = [], []
    for path in FILES:
        local_path = os.path.join(ROOT, path)
        remote = fetch(branch, path)
        if remote.startswith("__ERROR__"):
            rows.append((path, "FETCH-FAIL", remote[:60], ""))
            continue
        if not os.path.exists(local_path):
            rows.append((path, "UPSTREAM-ONLY", "-", "-"))
            continue
        with open(local_path, encoding="utf-8", errors="replace") as f:
            local = f.read()
        a, b = norm(remote), norm(local)
        if a == b:
            rows.append((path, "SAME", "0", "0"))
            continue
        sm = difflib.SequenceMatcher(None, a, b)
        up_only = loc_only = 0
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag in ("replace", "delete"):
                up_only += i2 - i1
            if tag in ("replace", "insert"):
                loc_only += j2 - j1
        state = "BEHIND" if up_only > loc_only else "LOCAL-AHEAD"
        if state == "BEHIND":
            behind.append(path)
        rows.append((path, state, str(up_only), str(loc_only)))

    w = max(len(r[0]) for r in rows) + 2
    print(f"{'文件'.ljust(w)}{'状态':<15}{'上游独有行':>10}{'本地独有行':>10}")
    print("-" * (w + 37))
    for path, state, u, l in rows:
        print(f"{path.ljust(w)}{state:<15}{u:>10}{l:>10}")
    print()
    if behind:
        print("需要关注（上游可能领先）:")
        for path in behind:
            print("  -", path)
    else:
        print("上游没有领先于本地的文件，无需合并。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
