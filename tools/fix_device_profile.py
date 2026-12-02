# -*- coding: utf-8 -*-
"""把本地账户的设备信息补齐成「真机形态」。

修的问题：
  1. device_name 只有裸品牌名（"Xiaomi" / "OPPO"），真机永远是 "Brand(Model)" 格式，
     这种写法一眼是脚本造的；
  2. brand / model 为空，云端资料与本地设备对不上；
  3. serial 缺失（仅本地记录用，headers 与 finish 体都不发，补上只为数据完整）。

不动的：
  * device_id / uuid —— 服务端把 token 绑在 deviceId 上，改了所有账户都要重登；
  * sys_edition —— 按账户原有值保留（苍家旺 15 / 何新阳 16），不强行拉齐；
  * 已有正确 Brand(Model) 的账户 —— 原样保留。

幂等：重复执行不会改第二次。
"""
import json
import re
import secrets
import shutil

ACCOUNTS = "accounts.json"
CONFIG = "config.ini"

# (学号 -> (device_name, brand, model, 说明))；只给 device_name 不合格的账户分配
HARDWARE = {
    "0401260445": ("Xiaomi(24129PN74C)", "Xiaomi", "24129PN74C", "Xiaomi 15 / 出厂 Android 15"),
    "0401260440": ("OPPO(PKJ110)", "OPPO", "PKJ110", "OPPO Find X8 Ultra / ColorOS 16"),
}

PATTERN = re.compile(r"^([^(]+)\(([^)]+)\)$")


def main():
    shutil.copy(ACCOUNTS, ACCOUNTS + ".bak-devinfo")
    shutil.copy(CONFIG, CONFIG + ".bak-devinfo")

    with open(ACCOUNTS, encoding="utf-8") as f:
        store = json.load(f)

    changed = []
    for item in store["accounts"]:
        user = item["username"]
        name = str(item.get("device_name") or "")
        m = PATTERN.match(name)

        if not m and user in HARDWARE:
            new_name, brand, model, note = HARDWARE[user]
            item["device_name"] = new_name
            item["brand"] = brand
            item["model"] = model
            changed.append((user, item.get("name"), f"{name!r} -> {new_name}（{note}）"))
        elif m:
            # 已是 Brand(Model)：只补空字段，不改写法
            brand, model = m.group(1).strip(), m.group(2).strip()
            if not item.get("brand"):
                item["brand"] = brand
                changed.append((user, item.get("name"), f"补 brand={brand}"))
            if not item.get("model"):
                item["model"] = model
                changed.append((user, item.get("name"), f"补 model={model}"))
        elif not m and user not in HARDWARE:
            changed.append((user, item.get("name"), f"!! 未登记机型，跳过：{name!r}"))

        if not item.get("android_id"):
            item["android_id"] = secrets.token_hex(8)
            changed.append((user, item.get("name"), f"补 android_id={item['android_id']}"))
        if not item.get("serial"):
            item["serial"] = secrets.token_hex(4).upper()
            changed.append((user, item.get("name"), f"补 serial={item['serial']}"))
        if not item.get("sys_version"):
            item["sys_version"] = item.get("sys_edition", "")
            changed.append((user, item.get("name"), f"补 sys_version={item['sys_version']}"))

    with open(ACCOUNTS, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)
        f.write("\n")

    # config.ini 的 [User] 段跟当前选用账户保持一致
    cur = store.get("current")
    picked = next((a for a in store["accounts"] if a["username"] == cur), None)
    if picked:
        import configparser
        cp = configparser.ConfigParser()
        cp.read(CONFIG, encoding="utf-8")
        if cp.has_section("User"):
            for key in ("device_name", "brand", "model", "android_id", "serial", "sys_version"):
                if key in picked:
                    cp.set("User", key, str(picked[key]))
            with open(CONFIG, "w", encoding="utf-8") as f:
                cp.write(f)
            changed.append((cur, "config.ini", "[User] 段已同步"))

    print(f"改动 {len(changed)} 项：")
    for user, name, what in changed:
        print(f"  {user} {name or '':<6} {what}")

    # 校验
    ids = [a.get("device_id") for a in store["accounts"]]
    names = {a["username"]: a.get("device_name") for a in store["accounts"]}
    bad = [u for u, n in names.items() if not PATTERN.match(str(n or ""))]
    print()
    print("device_id 唯一:", len(set(ids)) == len(ids))
    print("device_name 全部为 Brand(Model):", not bad, bad or "")


if __name__ == "__main__":
    main()