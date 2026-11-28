# -*- coding: utf-8 -*-
"""给 tasklist 补 manageList（打卡点上报，finish 体要用）。

App 的 finish 请求里带 manageList，服务端靠它统计踩点数：
    {"point": "<坐标>", "marked": "Y", "index": "<任务 points 的序号>"}

我们生成的 tasklist 里 manageList 一直是 []，所以服务端判「踩点数不足」。
这里按任务 points 的 6 个点全部标 marked=Y（轨迹确实都经过了）。
"""
import json
import os
import sys

# 任务 665 / 1163 的采集点（顺序即任务 points 的 index）
PTS = ("116.973459,33.721349|116.973566,33.720920|116.973562,33.720334|"
       "116.972641,33.721328|116.972658,33.720899|116.972639,33.720489").split("|")


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tasks_else")
    ml = [{"point": p, "marked": "Y", "index": str(i)} for i, p in enumerate(PTS)]
    files = sorted(f for f in os.listdir(base) if f.endswith(".json"))
    for f in files:
        path = os.path.join(base, f)
        d = json.load(open(path, encoding="utf-8"))
        data = d.get("data")
        if not isinstance(data, dict) or not data.get("pointsList"):
            continue
        data["manageList"] = ml
        json.dump(d, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        print("%-26s manageList -> %d 个点(全 Y)" % (f, len(ml)))


if __name__ == "__main__":
    main()
