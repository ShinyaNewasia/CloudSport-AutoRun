# -*- coding: utf-8 -*-
"""只读诊断：直接用各账户自己的身份请求 /login/getStudentInfo，打印真实异常。

WebUI 的资料刷新把异常统一成了「请检查网络和账户配置」，真实类型被吞掉，
这里绕开它，按账户逐个打印底层错误。
"""
import configparser
import copy
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import accounts as account_store          # noqa: E402
from web import _read_config              # noqa: E402
from yun_http import YunClient, profile_from_conf  # noqa: E402

store = json.load(open(os.path.join(BASE, "accounts.json"), encoding="utf-8"))
limit = int(sys.argv[1]) if len(sys.argv) > 1 else 3

for item in store["accounts"][:limit]:
    cp = _read_config()
    account_store.write_account_conf(cp, item)
    host = cp.get("Yun", "school_host", fallback="")
    token = (item.get("token") or "")[:8]
    t0 = time.time()
    try:
        obj = YunClient(profile_from_conf(cp), base_url=host).post_json(
            "/login/getStudentInfo", "", raise_on_business_code=True)
        print(f"[OK  ] {item['username']} {item.get('name','')} "
              f"{round(time.time()-t0,2)}s code={obj.get('code')}")
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] {item['username']} {item.get('name','')} token={token}… "
              f"{round(time.time()-t0,2)}s {type(exc).__name__}: {str(exc)[:220]}")