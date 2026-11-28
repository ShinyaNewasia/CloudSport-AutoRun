#!/usr/bin/env python3
"""Browser regression and screenshot capture for the WebUI redesign.

Run only after the frontend is ready:
  python app/tests/browser_redesign.py

The HTTP server and routes use the real application. Config, account storage,
run outputs, and the dry-run fixture are isolated in a TemporaryDirectory.
Login and school-history requests are intercepted at their Python service edges.
"""
from __future__ import annotations

import configparser
import json
import re
from pathlib import Path
import sys
import tempfile
import threading
import time

from playwright.sync_api import expect, sync_playwright


APP = Path(__file__).resolve().parents[1]
ARTIFACTS = APP / "work_dir" / "accounts-qa"


def setup_app(temp: Path):
    sys.path.insert(0, str(APP))
    import web
    import web_accounts
    from yun_http import BusinessException, YunClient

    # Keep the real BASE_DIR, UI_DIR, ROUTES_DIR, tasks, examples, and main.py.
    web.CONFIG_PATH = str(temp / "config.ini")
    web.ACC_FILE = str(temp / "accounts.json")
    web.SEND_DIR = str(temp / "send")
    web.DRILL_FIXTURE = str(temp / "dry-home-drill.json")

    cp = configparser.ConfigParser(interpolation=None)
    cp.read(APP / "tests" / "fixtures" / "test_config.ini", encoding="utf-8")
    cp.set("Yun", "school_name", "QA school")
    cp.set("Run", "cadence_min_offset", "0")
    cp.set("Run", "cadence_max_offset", "0")
    accounts = [
        {"username": f"qa-{name}", "name": f"QA {name.title()}",
         "password": f"qa-{name}-password", "token": f"qa-{name}-token",
         "device_id": device, "device_name": f"QA {name.title()} Phone",
         "sys_edition": "14", "sys_version": "14", "uuid": device, "last_used": "",
         "school_name": "Fixture School", "fac_name": "Fixture Faculty", "class_name": "Fixture Class"}
        for name, device in (("alice", "1111111111111111"),
                             ("bob", "2222222222222222"),
                             ("carol", "3333333333333333"))
    ]
    web.account_store.write_account_conf(cp, accounts[0])
    Path(web.CONFIG_PATH).write_text("", encoding="utf-8")
    with open(web.CONFIG_PATH, "w", encoding="utf-8") as stream:
        cp.write(stream)
    Path(web.ACC_FILE).write_text(json.dumps({"accounts": accounts, "current": "qa-alice"}), encoding="utf-8")

    login_calls = []

    def fake_login_exchange(item, conf):
        login_calls.append(item["username"])
        time.sleep(0.12)
        if item.get("password") == "wrong-password":
            raise web.PanelError("登录失败，请核对学号、密码和学校配置")
        web.account_store.write_account_conf(conf, item)
        conf.set("User", "token", "qa-new-session-" + item["username"])
        return conf, {"userName": item["username"], "realName": item.get("name", "QA User"),
                      "className": "QA Class"}

    web._login_exchange = fake_login_exchange

    history_calls = []
    username_by_device = {account["device_id"]: account["username"] for account in accounts}

    def fake_history_post(self, router, body="", **kwargs):
        profile = self.profile
        username = username_by_device[profile.device_id]
        history_calls.append((username, router))
        if router == "/login/getStudentInfo":
            return {"code": 200, "data": {"userName": username, "realName": "Cloud " + username,
                    "schoolName": "QA Cloud School", "facName": "QA Cloud Faculty",
                    "className": "QA Cloud Class"}}
        if router.endswith("listXnYearXqByStudentId"):
            return {"code": 200, "data": [
                {"value": "qa-term", "key": "2026 秋季学期", "sjd": "2026-09~2027-01"},
                {"value": "qa-empty", "key": "空学期"}]}
        payload = json.loads(body) if body else {}
        if router.endswith("crsReocordInfoList"):
            rows = [] if payload.get("tableName") == "qa-empty" else [{
                "id": "qa-record", "recordStartTime": "2026-10-01 08:00:00",
                "recordEndTime": "2026-10-01 08:13:00", "recordMileage": 2.1,
                "recodePace": 6.2, "recodeCadence": 168, "duration": 780,
                "recodeDislikes": 2, "isStandard": "合格"}]
            return {"code": 200, "data": {"rank": [{"year": "2026", "month": "10", "rankList": rows}]}}
        if router.endswith("crsReocordInfo"):
            return {"code": 200, "data": {
                "id": payload.get("id", "qa-record"), "recordStartTime": "2026-10-01 08:00:00",
                "recordEndTime": "2026-10-01 08:13:00", "recordMileage": 2.1,
                "recodePace": 6.2, "recodeCadence": 168, "duration": 780,
                "recodeDislikes": 2, "isStandard": "合格", "token": "must-not-export",
                "pointsList": [{"point": "116.970,33.720"}, {"point": "116.971,33.721"},
                               {"point": "116.972,33.720"}]}}
        raise AssertionError("Unexpected intercepted service request: " + router)

    YunClient.post_json = fake_history_post
    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.H)
    return web, web_accounts, server, accounts, login_calls, history_calls, BusinessException


def assert_no_horizontal_overflow(page, label: str) -> None:
    size = page.evaluate("({width:innerWidth,scroll:document.documentElement.scrollWidth})")
    assert size["scroll"] <= size["width"] + 1, f"horizontal overflow at {label}: {size}"


def queue_ids(page):
    return page.locator("#batchQueue .queue-row").evaluate_all(
        "rows => rows.map(row => row.dataset.accountId)")


def queue_usernames(page):
    return page.locator("#batchQueue .queue-account span").all_text_contents()


def preview_batch(page):
    with page.expect_response(lambda response: response.url.endswith("/api/batch/preview")) as response:
        page.locator("#batchPreview").click()
    result = response.value.json()
    request = json.loads(response.value.request.post_data or "{}")
    assert request["ids"] == queue_ids(page), request
    assert "jobs" in result, f"batch preview failed for {request}: {result}; message={page.locator('#batchMsg').inner_text()}"
    assert [job["username"] for job in result["jobs"]] == queue_usernames(page)
    return result


def capture(page, filename: str) -> None:
    # Full-page Chromium captures otherwise place sticky/fixed elements at the
    # current scroll offset, which can misrepresent the sidebar's actual layout.
    page.evaluate("window.scrollTo(0,0)")
    page.screenshot(path=str(ARTIFACTS / filename), full_page=True)


def verify_scrolled_layouts(page) -> None:
    for width, height in ((1440, 1000), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        for index in range(6):
            page.locator(f"#tab{index}").click()
            if index == 1:
                page.locator("#accountSettingsTab").click()
            extent = page.evaluate("document.documentElement.scrollHeight")
            for y in range(0, extent, height - 200):
                page.evaluate("y=>window.scrollTo(0,y)", y)
                page.wait_for_timeout(40)
                assert_no_horizontal_overflow(page, f"scroll-{width}-tab{index}-{y}")
                if width >= 768:
                    assert abs(page.locator(".sidebar").bounding_box()["y"]) < 1
                if index == 1:
                    bar = page.locator(".actionbar").bounding_box()
                    settings = page.locator(".settings-surface").bounding_box()
                    assert bar and settings, (bar, settings)
                    assert bar["y"] >= settings["y"]
                    assert bar["y"] + bar["height"] <= settings["y"] + settings["height"]
            if index == 1:
                capture(page, f"scrolled-{width}-tab1-settings.png")
                page.locator("#accountManageTab").click()
            capture(page, f"scrolled-{width}-tab{index}.png")


def verify_navigation_states(page, origin: str) -> None:
    """Exercise the redesigned navigation, focus, themes and recovery states."""
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.goto(origin + "#routes")
    expect(page.locator("#p2")).to_be_visible()
    page.locator("#tab3").click()
    expect(page.locator("#p3")).to_be_visible()
    assert page.url.endswith("#execution")
    expect(page.locator("#workspaceTitle")).to_have_text("运行与日志")
    page.go_back()
    expect(page.locator("#p2")).to_be_visible()
    page.go_forward()
    expect(page.locator("#p3")).to_be_visible()
    page.locator("#tab4").click()
    page.evaluate("location.hash='mainContent'")
    expect(page.locator("#p4")).to_be_visible()

    page.locator("#themeSelect").select_option("dark")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.emulate_media(color_scheme="dark", reduced_motion="reduce")
    page.locator("#themeSelect").select_option("system")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.emulate_media(color_scheme="light", reduced_motion="reduce")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    assert page.locator("#tab0").evaluate("e=>getComputedStyle(e).transitionDuration") == "0s"
    page.locator("#themeSelect").select_option("light")

    page.locator("#tab1").click()
    card = page.locator(".account-card").first
    login_button = card.locator("[data-account-login]")
    login_button.click()
    expect(page.locator("#loginDialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#loginDialog")).to_be_hidden()
    expect(login_button).to_be_focused()
    card.locator(".account-menu summary").click()
    card.get_by_role("button", name="编辑", exact=True).click()
    expect(page.locator("#editAccountDialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#editAccountDialog")).to_be_hidden()
    expect(card.locator(".account-menu summary")).to_be_focused()

    page.locator("#tab0").click()
    expect(page.locator("#dashboardCurrentAccount")).to_have_text(" - ")
    last_automatic = page.locator("#autoRefreshLast").inner_text()
    def fail_dashboard(route):
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"error": "QA forced dashboard failure"}))
    page.route("**/api/dashboard", fail_dashboard)
    with page.expect_response(lambda response: response.url.endswith("/api/dashboard")):
        page.locator("#refreshNowButton").click()
    expect(page.locator("#dashboardError")).to_be_visible()
    expect(page.locator("#dashboardCurrentAccount")).to_have_text(" - ")
    expect(page.locator("#autoRefreshLast")).to_have_text(last_automatic)
    capture(page, "error-dashboard.png")
    page.unroute("**/api/dashboard", fail_dashboard)
    with page.expect_response(lambda response: response.url.endswith("/api/dashboard")):
        page.locator("#refreshNowButton").click()
    expect(page.locator("#dashboardError")).to_be_hidden()

    page.locator("#tab2").click()
    page.locator("#scheme").select_option("deform")
    page.locator("#deformMin").fill("4000")
    page.locator("#deformMax").fill("2000")
    page.locator("#previewButton").click()
    expect(page.locator("#pvinfo")).to_contain_text("最短里程不能大于最长里程")
    expect(page.locator("#runButton")).to_be_disabled()
    capture(page, "error-preview.png")
    page.locator("#scheme").select_option("base")
    page.locator("#previewButton").click()
    expect(page.locator("#runButton")).to_be_enabled()

    for width in (320, 390, 900, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        for index in range(6):
            page.locator(f"#tab{index}").click()
            assert_no_horizontal_overflow(page, f"final-{width}-tab{index}")
        if width < 768:
            for index in range(6):
                bounds = page.locator(f"#tab{index}").bounding_box()
                assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width


def main() -> int:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    checks, page_errors, console_errors, external_requests = [], [], [], []
    with tempfile.TemporaryDirectory(prefix="cloudsport-redesign-") as directory:
        temp = Path(directory)
        web, web_accounts, server, accounts, login_calls, history_calls, _ = setup_app(temp)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        origin = f"http://127.0.0.1:{server.server_port}/"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
                context = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True)

                def route_request(route):
                    if route.request.url.startswith(origin):
                        route.continue_()
                    else:
                        external_requests.append(route.request.url)
                        route.abort()

                context.route("**/*", route_request)
                page = context.new_page()
                request_paths = []
                page.on("request", lambda request: request_paths.append(
                    request.url[len(origin):].split("?", 1)[0]) if request.url.startswith(origin) else None)
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                cancel_dialog = [False]

                def handle_dialog(dialog):
                    if cancel_dialog[0]:
                        cancel_dialog[0] = False
                        dialog.dismiss()
                    else:
                        dialog.accept()

                page.on("dialog", handle_dialog)
                page.goto(origin, wait_until="domcontentloaded")
                expect(page.locator("#accountList .account-card")).to_have_count(3)
                expect(page.locator("#connectionStatus")).to_have_text("后端已连接")
                expect(page.locator("#projectVersion")).to_have_text("v1.0.0")
                page.wait_for_function("() => document.getElementById('runCmd').value.includes('main.py')")
                assert not login_calls, "page load must not start a login"
                assert not external_requests, external_requests
                for removed in ("dashboardLog", "dashboardRouteNote", "dashboardSessionHint", "continueToRun",
                                "dashboardRefresh", "dashboardUpdated", "selflink", "bar"):
                    assert page.locator("#" + removed).count() == 0, f"removed overview control returned: {removed}"
                map_box = page.locator("#dashboardRouteSvg").bounding_box()
                assert map_box and abs(map_box["width"] / map_box["height"] - 1000 / 560) < .03, map_box

                expect(page.locator("#autoRefreshToggle")).to_be_checked()
                expect(page.locator("#autoRefreshInterval")).to_have_value("3")
                expect(page.locator("#autoRefreshLast")).to_have_text("尚未自动刷新")
                page.wait_for_function("() => !window.cloudsportRefresh.getState().running")
                initial_local = len(request_paths)
                page.locator("#autoRefreshInterval").select_option("1")
                expect(page.locator("#autoRefreshLast")).to_have_text(re.compile(r"^\d{2}:\d{2}:\d{2}$"), timeout=5_000)
                automatic_time = page.locator("#autoRefreshLast").inner_text()
                assert len(request_paths) > initial_local

                page.locator("#autoRefreshToggle").uncheck()
                page.wait_for_function("() => !window.cloudsportRefresh.getState().running")
                paused_count = len(request_paths)
                page.wait_for_timeout(1300)
                assert len(request_paths) == paused_count, "local status requests continued while auto-refresh was paused"
                manual_time = page.locator("#autoRefreshLast").inner_text()
                with page.expect_response(lambda response: response.url.endswith("/api/dashboard")):
                    page.locator("#refreshNowButton").click()
                page.wait_for_function("() => !window.cloudsportRefresh.getState().running")
                assert len(request_paths) > paused_count
                expect(page.locator("#autoRefreshLast")).to_have_text(manual_time)
                page.wait_for_timeout(1100)
                page.locator("#autoRefreshToggle").check()
                expect(page.locator("#autoRefreshLast")).to_have_text(re.compile(r"^\d{2}:\d{2}:\d{2}$"), timeout=5_000)
                page.reload()
                expect(page.locator("#autoRefreshToggle")).to_be_checked()
                expect(page.locator("#autoRefreshInterval")).to_have_value("1")
                expect(page.locator("#accountList .account-card")).to_have_count(3)
                expect(page.locator("#autoRefreshLast")).to_have_text(re.compile(r"^\d{2}:\d{2}:\d{2}$"), timeout=5_000)
                checks.append("global refresh defaults, automatic timestamp, pause/resume, manual refresh without timestamp change, and persisted preferences")

                # Initial-state matrix: every tab, theme, and viewport is captured
                # before interactions change the state. Theme/viewport checks apply
                # to the redesigned presentation, without palette-specific asserts.
                for viewport_name, width, height in (("desktop", 1440, 1000), ("compact-desktop", 900, 900),
                                                     ("mobile", 390, 844), ("small-mobile", 320, 800)):
                    page.set_viewport_size({"width": width, "height": height})
                    for theme in ("dark", "light"):
                        page.locator("#themeSelect").select_option(theme)
                        for tab_index in range(6):
                            page.locator(f"#tab{tab_index}").click()
                            assert_no_horizontal_overflow(page, f"{viewport_name}-{theme}-tab{tab_index}")
                            capture(page, f"initial-{viewport_name}-{theme}-tab{tab_index}.png")
                checks.append("captured all six initial tabs at four widths in both themes")

                # The current tab order is overview, preview, run, batch, history,
                # accounts. Keyboard behavior follows the visual/order in the DOM.
                page.locator("#tab0").focus()
                page.keyboard.press("ArrowRight")
                expect(page.locator("#tab2")).to_have_attribute("aria-selected", "true")
                page.keyboard.press("End")
                expect(page.locator("#tab1")).to_have_attribute("aria-selected", "true")
                page.keyboard.press("Home")
                expect(page.locator("#tab0")).to_have_attribute("aria-selected", "true")
                checks.append("arrow, Home, and End keyboard tab navigation")

                # Account add, edit and switch; canceled, failed and successful login.
                page.locator("#tab1").click()
                expect(page.locator("#accountManagementPanel")).to_be_visible()
                page.locator("#accountSettingsTab").click()
                expect(page.locator("#accountSettingsPanel")).to_be_visible()
                expect(page.locator("input[data-sec='Run'][data-key='min_distance']")).to_be_visible()
                page.locator("#accountManageTab").click()
                expect(page.locator("#accountSettingsPanel")).to_be_hidden()
                page.locator("#openAddAccount").click()
                expect(page.locator("#addAccountDialog")).to_be_visible()
                capture(page, "add-account-dialog.png")
                page.locator("#accountUsername").fill("qa-new")
                page.locator("#accountName").fill("QA New")
                page.locator("#accountPassword").fill("qa-new-password")
                page.locator("#addAccountForm button[type=submit]").click()
                expect(page.locator("#accountList .account-card")).to_have_count(4)
                card = page.locator(".account-card").filter(has_text="qa-new")
                expect(page.locator("#addAccountDialog")).to_be_hidden()
                card.locator(".account-menu summary").click()
                card.get_by_role("button", name="编辑", exact=True).click()
                expect(page.locator("#editAccountDialog")).to_be_visible()
                capture(page, "edit-account-dialog.png")
                page.locator("#editAccountName").fill("QA New Edited")
                page.locator("#editAccountForm button[type=submit]").click()
                expect(page.locator("#accountMsg")).to_contain_text("账户已保存")
                expect(page.locator("#editAccountDialog")).to_be_hidden()
                bob = page.locator(".account-card").filter(has_text="qa-bob")
                bob.get_by_role("button", name="切换", exact=True).click()
                expect(page.locator("#currentAccount")).to_contain_text("qa-bob")
                bob = page.locator(".account-card").filter(has_text="qa-bob")
                login_button = bob.locator("[data-account-login]")
                login_button.click()
                expect(page.locator("#loginDialog")).to_be_visible()
                capture(page, "login-account-dialog.png")
                page.locator("#loginPassword").fill("qa-bob-password")
                cancel_dialog[0] = True
                page.locator("#loginForm button[type=submit]").click()
                expect(page.locator("#loginDialog")).to_be_visible()
                assert "qa-bob" not in login_calls
                page.locator("#loginPassword").fill("wrong-password")
                page.locator("#loginForm button[type=submit]").click()
                expect(page.locator("#accountMsg")).to_contain_text("登录失败", timeout=10_000)
                # Login status closes the native dialog after a failed attempt; reopen it.
                bob = page.locator(".account-card").filter(has_text="qa-bob")
                bob.locator("[data-account-login]").click()
                page.locator("#loginPassword").fill("qa-bob-password")
                page.locator("#loginForm button[type=submit]").click()
                expect(page.locator("#accountMsg")).to_contain_text("登录成功", timeout=10_000)
                expect(page.locator("#loginPassword")).to_have_value("")
                checks.append("account inner navigation, native add/edit/login dialogs, switch, and canceled/failed/successful mocked login")

                # Search, session filters, and selection are local operations. A
                # scoped refresh calls only the selected accounts and leaves the
                # active account unchanged.
                history_before_selection = len(history_calls)
                logins_before_selection = list(login_calls)
                page.locator("#accountSearch").fill("qa-bob")
                expect(page.locator("#accountList [role=listitem]")).to_have_count(1)
                bob = page.locator("#accountList [role=listitem]").filter(has_text="qa-bob")
                bob.get_by_role("checkbox", name="选择 qa-bob").check()
                page.locator("#accountSearch").fill("")
                expect(page.locator("#accountList [role=listitem]")).to_have_count(4)
                assert page.locator("#accountSelectVisible").evaluate("e=>e.indeterminate")
                page.locator("#accountSessionFilter").select_option("missing")
                expect(page.locator("#accountList [role=listitem]")).to_have_count(1)
                expect(page.locator("#accountSelectedCount")).to_contain_text("已选 1 个 · 隐藏 1 个")
                page.locator("#accountSelectVisible").check()
                expect(page.locator("#accountSelectedCount")).to_contain_text("已选 2 个 · 隐藏 1 个")
                page.locator("#accountSessionFilter").select_option("all")
                page.locator("#clearAccountSelection").click()
                expect(page.locator("#accountSelectedCount")).to_have_text("已选 0 个")
                assert len(history_calls) == history_before_selection
                assert login_calls == logins_before_selection

                alice = page.locator("#accountList [role=listitem]").filter(has_text="qa-alice")
                bob = page.locator("#accountList [role=listitem]").filter(has_text="qa-bob")
                alice.get_by_role("checkbox", name="选择 qa-alice").check()
                bob.get_by_role("checkbox", name="选择 qa-bob").check()
                expected_selected = [alice.get_attribute("data-account-id"), bob.get_attribute("data-account-id")]
                with page.expect_request(lambda request: request.url.endswith("/api/accounts/refresh")
                                         and request.method == "POST") as refresh_request:
                    page.locator("#refreshSelectedAccounts").click()
                refresh_payload = json.loads(refresh_request.value.post_data or "{}")
                assert refresh_payload["ids"] == expected_selected, refresh_payload
                expect(page.locator("#accountRefreshResults .workflow-result")).to_have_count(2, timeout=10_000)
                expect(alice.locator(".account-cloud")).to_contain_text("QA Cloud School")
                expect(alice.locator(".account-cloud")).to_contain_text("QA Cloud Faculty")
                expect(alice.locator(".account-cloud")).to_contain_text("QA Cloud Class")
                expect(page.locator("#currentAccount")).to_contain_text("qa-bob")
                assert login_calls == logins_before_selection
                assert sum(router == "/login/getStudentInfo" for _, router in history_calls) == 2

                previews_before_handoff = request_paths.count("/api/batch/preview")
                page.locator("#queueSelectedAccounts").click()
                expect(page.locator("#p5")).to_be_visible()
                assert queue_ids(page) == expected_selected
                assert request_paths.count("/api/batch/preview") == previews_before_handoff
                expect(page.locator("#batchPreview")).to_be_enabled()
                expect(page.locator("#batchStart")).to_be_disabled()
                page.locator("#tab1").click()
                checks.append("client-only search/filter, hidden selection counts, visible master/clear, scoped profile refresh, and review-only queue handoff")

                # Config save and route-preview modes. Each route flow is reached by
                # its actual tab; the execution command lives in a collapsed disclosure.
                page.locator("#accountSettingsTab").click()
                capture(page, "account-settings-local.png")
                field = page.locator('input[data-sec="Run"][data-key="min_distance"]')
                field.fill("1.1")
                page.locator("#saveConfig").click()
                expect(page.locator("#cfgmsg")).to_contain_text("配置已保存")
                page.locator("#tab2").click()
                page.locator("#scheme").select_option("base")
                expect(page.locator("#runButton")).to_be_enabled()
                expect(page.locator("#routeSvg polyline")).to_have_count(2)
                expect(page.locator("#runButton")).to_be_enabled()
                page.locator("#task").select_option("tasklist_suzhou_1.json")
                expect(page.locator("#runButton")).to_be_enabled(timeout=10_000)
                expect(page.locator("#pvinfo")).to_contain_text("tasklist_suzhou_1.json")
                # Rapid selections must leave the latest source and accepted plan intact.
                for filename in ("tasklist_suzhou_2.json", "tasklist_suzhou_0.json", "tasklist_suzhou_1.json"):
                    page.locator("#task").select_option(filename)
                expect(page.locator("#runButton")).to_be_enabled(timeout=10_000)
                expect(page.locator("#pvinfo")).to_contain_text("tasklist_suzhou_1.json")
                page.locator("#scheme").select_option("config")
                page.locator("#routeConfig").select_option("deform_suzhou_a_2km.json")
                expect(page.locator("#runButton")).to_be_enabled(timeout=10_000)
                expect(page.locator("#routeSvg polyline")).to_have_count(2)
                page.locator("#scheme").select_option("deform")
                page.locator("#srcSel").select_option("tasks_else/tasklist_suzhou_0.json")
                page.locator("#deformSeed").fill("123")
                page.locator("#previewButton").click()
                expect(page.locator("#routeSvg polyline")).to_have_count(2)
                svg_before = page.locator("#routeSvg g").get_attribute("transform")
                page.locator("#zoomIn").click()
                svg_zoomed = page.locator("#routeSvg g").get_attribute("transform")
                assert svg_before != svg_zoomed, (svg_before, svg_zoomed)
                page.locator("#fitMap").click()
                assert page.locator("#routeSvg g").get_attribute("transform") == svg_before
                capture(page, "populated-desktop-dark-tab2.png")
                checks.append("config save; base/config/deform previews; plan invalidation; route zoom and fit")

                # Actual project main.py dry-run and real run/log plumbing. The
                # second process is intentionally slow only to exercise stop.
                page.locator("#tab3").click()
                page.locator(".command-details summary").click()
                expect(page.locator("#runCmd")).to_have_value(__import__("re").compile(r"main.py"))
                page.locator("#runButton").click()
                expect(page.locator("#runState")).to_contain_text("执行成功", timeout=45_000)
                expect(page.locator("#log")).to_have_value(__import__("re").compile(r"\[dry-run 完成\]"))
                page.locator("#tab0").click()
                task_button = page.locator("#dashboardTasks .dashboard-task button").first
                expect(task_button).to_be_visible()
                task_button.focus()
                page.evaluate("window.qaRouteOption=document.getElementById('dashboardRouteSelect').firstElementChild")
                page.wait_for_timeout(1800)
                expect(task_button).to_be_focused()
                assert page.evaluate("window.qaRouteOption===document.getElementById('dashboardRouteSelect').firstElementChild")
                page.locator("#tab3").click()
                with page.expect_download() as download:
                    page.locator("#downloadLog").click()
                download.value.save_as(ARTIFACTS / "single-run.log")

                real_popen = web.subprocess.Popen

                def slow_popen(cmd, **kwargs):
                    return real_popen([sys.executable, "-u", "-c",
                                       "import time; print('[progress] current=5 total=10',flush=True); time.sleep(30)"], **kwargs)

                web.subprocess.Popen = slow_popen
                page.locator("#tab2").click()
                page.locator("#previewButton").click()
                expect(page.locator("#runButton")).to_be_enabled()
                page.locator("#tab3").click()
                page.locator("#runButton").click()
                expect(page.locator("#stopButton")).to_be_enabled()
                page.locator("#tab0").click()
                expect(page.locator("#dashboardCurrentAccount")).to_contain_text("qa-bob", timeout=10_000)
                expect(page.locator("#dashboardProgress")).to_have_js_property("value", 50, timeout=10_000)
                page.locator("#tab3").click()
                page.locator("#stopButton").click()
                expect(page.locator("#runState")).to_contain_text("已停止", timeout=10_000)
                page.locator("#tab0").click()
                expect(page.locator("#dashboardCurrentAccount")).to_have_text(" - ", timeout=10_000)
                expect(page.locator("#dashboardProgress")).to_have_js_property("value", 50)
                web.subprocess.Popen = real_popen
                checks.append("actual project dry-run process, run-log download, and stop path")

                # Actual HistoryService is exercised through its YunClient boundary.
                page.locator("#tab4").click()
                page.locator("#historyTermsButton").click()
                expect(page.locator("#historyTerm")).to_have_value("qa-term")
                page.locator("#historyRecordsButton").click()
                expect(page.locator("#historyRecords .history-record")).to_have_count(1)
                page.locator("#historyRecords").get_by_role("button", name="查看详情").click()
                expect(page.locator("#historyDetailPanel")).to_be_visible()
                expect(page.locator("#historyRoute polyline")).to_have_count(1)
                with page.expect_download() as download:
                    page.locator("#historyExport").click()
                export_path = ARTIFACTS / "history-export.json"
                download.value.save_as(export_path)
                exported = json.loads(export_path.read_text(encoding="utf-8"))
                assert exported["data"]["id"] == "qa-record"
                assert "token" not in exported["data"]
                assert any(path.endswith("crsReocordInfo") for _, path in history_calls)
                capture(page, "populated-desktop-dark-tab4.png")
                checks.append("real HistoryService term/list/detail/route/export contract with offline YunClient")

                # Batch dry-run uses AccountWorkflows and the real main.py child
                # process for each assigned track, followed by per-job log/stop.
                page.locator("#tab5").click()
                page.locator("#batchSelectAll").click()
                page.locator("#batchCampus").select_option("tasks_else")
                page.locator("#batchConcurrency").fill("3")
                page.locator("#batchStagger").fill("0")
                page.locator("#batchTimeout").fill("60")
                before_shuffle = sorted(queue_ids(page))
                before = queue_ids(page)
                page.locator("#batchQueue .queue-row").nth(0).get_by_role("button", name=re.compile("下移")).click()
                expect(page.locator("#batchQueue .queue-row").nth(0)).to_have_attribute("data-account-id", before[1])
                page.locator("#batchShuffle").click()
                assert sorted(queue_ids(page)) == before_shuffle
                page.locator("#batchMode").select_option("sequential")
                expect(page.locator("#batchConcurrency")).to_be_disabled()
                base_plan = preview_batch(page)
                assert base_plan["settings"]["concurrency"] == 1
                expect(page.locator("#batchJobs .batch-job")).to_have_count(4)
                page.locator("#batchStart").click()
                expect(page.locator("#batchState")).to_contain_text("已完成", timeout=60_000)
                page.locator("#batchJobs .batch-job").first.get_by_role("button", name="查看日志").click()
                page.wait_for_function("() => document.getElementById('batchLog').value.includes('[dry-run 完成]')")
                with page.expect_download() as download:
                    page.locator("#batchDownloadLog").click()
                download.value.save_as(ARTIFACTS / "batch-run.log")
                capture(page, "populated-desktop-dark-tab5.png")
                # Generated routes use deterministic adjacent per-account seeds and
                # real route files, configs, and main.py dry-run children.
                page.locator("#batchScheme").select_option("config")
                page.locator("#batchRouteConfig").select_option("deform_suzhou_a_2km.json")
                page.locator("#batchConfigSeed").fill("812")
                page.locator("#batchMode").select_option("parallel")
                page.locator("#batchConcurrency").fill("2")
                config_plan = preview_batch(page)
                assert [job["seed"] for job in config_plan["jobs"]] == [812, 813, 814, 815]
                assert all(job["scheme"] == "config" for job in config_plan["jobs"])
                expect(page.locator("#batchConcurrency")).to_be_enabled()
                page.locator("#batchStart").click()
                expect(page.locator("#batchState")).to_contain_text("已完成", timeout=60_000)

                page.locator("#batchScheme").select_option("deform")
                page.locator("#batchSource").select_option("tasks_else/tasklist_suzhou_0.json")
                page.locator("#batchSeed").fill("123")
                page.locator("#batchInterval").fill("2")
                deform_plan = preview_batch(page)
                assert [job["seed"] for job in deform_plan["jobs"]] == [123, 124, 125, 126]
                assert all(job["scheme"] == "deform" for job in deform_plan["jobs"])
                page.locator("#batchStart").click()
                expect(page.locator("#batchState")).to_contain_text("已完成", timeout=60_000)
                checks.append("queue reorder/shuffle, sequential and parallel controls, base/config/deform plans, generated multi-account dry-runs and per-job logs")

                # Stop path for an active/queued batch. Only the subprocess factory
                # is held open; app admission, scheduling, status, and cleanup remain real.
                import web_accounts as account_workflows_module
                workflow_popen = account_workflows_module.subprocess.Popen
                account_workflows_module.subprocess.Popen = slow_popen
                page.locator("#batchConcurrency").fill("1")
                page.locator("#batchPreview").click()
                page.locator("#batchStart").click()
                expect(page.locator("#batchStop")).to_be_enabled()
                page.locator("#batchStop").click()
                expect(page.locator("#batchState")).to_contain_text("已停止", timeout=15_000)
                account_workflows_module.subprocess.Popen = workflow_popen
                checks.append("batch stop terminates the active child and cancels queued jobs")

                # Populated history state is recaptured in the remaining viewport
                # and theme combinations to make visual comparisons available.
                page.locator("#tab4").click()
                for viewport_name, width, height in (("desktop", 1440, 1000), ("compact-desktop", 900, 900),
                                                     ("mobile", 390, 844), ("small-mobile", 320, 800)):
                    page.set_viewport_size({"width": width, "height": height})
                    for theme in ("dark", "light"):
                        page.locator("#themeSelect").select_option(theme)
                        for tab_index in range(6):
                            page.locator(f"#tab{tab_index}").click()
                            assert_no_horizontal_overflow(page, f"populated-{viewport_name}-{theme}-tab{tab_index}")
                            capture(page, f"populated-{viewport_name}-{theme}-tab{tab_index}.png")

                assert not page_errors, page_errors
                assert not console_errors, console_errors
                assert not external_requests, external_requests
                assert login_calls, "mock login boundary was not exercised"
                assert history_calls, "mock history boundary was not exercised"
                checks.append("no JavaScript exceptions or external requests; populated layout matrix has no horizontal overflow")
                verify_navigation_states(page, origin)
                checks.append("bookmarks/back/forward, Escape focus return, persisted/system themes, reduced motion, error recovery, 320/390/900/1440px layouts")
                verify_scrolled_layouts(page)
                checks.append("scrolled every workspace at desktop/mobile sizes; sticky save controls remain within settings")
                assert not page_errors, page_errors
                browser.close()
        finally:
            if web.run_status()["running"]:
                web.stop_run()
            web.WORKFLOWS.shutdown()
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=2)

    report = {"checks": checks, "page_errors": page_errors, "console_errors": console_errors,
              "external_requests": external_requests, "captures": len(list(ARTIFACTS.glob("*.png"))),
              "artifacts": str(ARTIFACTS)}
    (ARTIFACTS / "browser-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if page_errors or console_errors or external_requests else 0


if __name__ == "__main__":
    raise SystemExit(main())
