"""Real-browser E2E for the anonymous in-meeting questionnaire.

Runs against an already-started server (default http://127.0.0.1:8000). It drives
the actual React UI in Chromium for the host create flow, the member claim/vote/
receipt flow, the live aggregate rendering (60% at 5 answers), and the standalone
token-only /anon answer page in a cookieless context. Bulk qualified members and
their scheduled answers are set up through the real HTTP API with httpx (the same
state machine the UI uses).

Run (from backend/):
    .venv/bin/python ../e2e/run_poll.py
"""
import os
import re
import sys

import httpx
from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8000")
INTERNAL_KEY = os.environ.get("POLL_INTERNAL_KEY", "ccdev-poll-internal-dev")
# Optional overrides for containers where Playwright's bundled browser cannot find
# system libraries: point CHROME_EXECUTABLE at a working Chromium/Chrome and
# optionally prepend CHROME_LD_LIBRARY_PATH to the dynamic loader path.
if os.environ.get("CHROME_LD_LIBRARY_PATH"):
    os.environ["LD_LIBRARY_PATH"] = (
        os.environ["CHROME_LD_LIBRARY_PATH"] + ":" + os.environ.get("LD_LIBRARY_PATH", "")
    )
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + ((" — " + str(detail)) if detail else ""))
    return bool(cond)


def invite_code(page):
    txt = page.inner_text(".meeting-meta .sub")
    m = re.search(r"邀请码\s*([A-Z0-9]+)", txt)
    return m.group(1) if m else None


def main():
    with sync_playwright() as pw:
        launch_kwargs = {"args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"]}
        if os.environ.get("CHROME_EXECUTABLE"):
            launch_kwargs["executable_path"] = os.environ["CHROME_EXECUTABLE"]
        browser = pw.chromium.launch(**launch_kwargs)
        host_ctx = browser.new_context(viewport={"width": 1500, "height": 1000})
        member_ctx = browser.new_context(viewport={"width": 1500, "height": 1000})
        anon_ctx = browser.new_context(viewport={"width": 1100, "height": 900})
        host = host_ctx.new_page()
        member = member_ctx.new_page()
        anon = anon_ctx.new_page()
        for p in (host, member, anon):
            p.on("pageerror", lambda e: print("PAGEERR:", str(e)[:200]))

        # ---- 1. Host creates the meeting through the real lobby UI
        host.goto(BASE)
        host.click(".tabs button:has-text('发起会议')")
        host.fill("input[placeholder='产品评审会']", "匿名问卷 E2E")
        host.click(".lobby-card button.primary")
        host.wait_for_selector(".app-header", timeout=15000)
        code = invite_code(host)
        check("host creates meeting via UI", bool(code), code)

        host_sid = {c["name"]: c["value"] for c in host.context.cookies(BASE)}.get("ms_session")
        H = httpx.Client(base_url=BASE, cookies={"ms_session": host_sid}, timeout=10)

        # ---- 2. Five bulk qualified members join+approved BEFORE 开题 (API)
        bulk = []
        for i in range(5):
            c = httpx.Client(base_url=BASE, timeout=10)
            c.post("/api/join", json={"inviteCode": code, "name": f"批量成员{i}"})
            pid = c.get("/api/me").json()["data"]["me"]["id"]
            H.post(f"/api/members/{pid}/approve")
            bulk.append((c, pid))

        # ---- 3. One UI member joins via the browser and is approved by the host UI
        member.goto(BASE)
        member.fill("input[placeholder='例如 R1A2B3']", code)
        member.fill("input[placeholder='参会者姓名']", "问卷小李")
        member.click(".lobby-card button.primary")
        member.wait_for_function("() => document.body.innerText.includes('等待')", timeout=15000)
        host.wait_for_selector(".member:has-text('问卷小李')", timeout=10000)
        host.click(".member:has-text('问卷小李') button:has-text('批准入场')")
        member.wait_for_selector(".room-body", timeout=15000)
        check("UI member admitted into room", member.locator(".room-body").count() == 1)

        # ---- 4. Host creates the SINGLE poll through the PollPanel form
        panel = host.locator(".poll-panel").first
        panel.scroll_into_view_if_needed(timeout=10000)
        host.locator(".poll-create .poll-input").first.fill("E2E：是否同意该方案？")
        # default kind=单选 and options 赞成/反对 already filled; submit
        host.locator(".poll-create button.poll-submit").click()
        host.wait_for_selector(".poll-card .poll-result", timeout=15000)
        qid = H.get("/api/polls").json()["data"][0]["pollId"]
        check("host UI opens poll and card renders", qid.startswith("p-"), qid)
        gate_txt = host.locator(".poll-card .poll-gate").first.inner_text()
        check("before 5 answers host sees threshold gate (no option counts)",
              "未达 5 份" in gate_txt and "选项数暂不公开" in gate_txt, gate_txt[:60])

        # ---- 5. UI member claims token and votes 赞成 through the browser
        mpanel = member.locator(".poll-panel").first
        mpanel.scroll_into_view_if_needed(timeout=10000)
        member.locator(".poll-card button:has-text('领取我的匿名受理号')").click()
        member.wait_for_selector(".poll-token-value", timeout=10000)
        ui_token = member.locator(".poll-token-value").inner_text().strip()
        check("member receives random token in UI", ui_token.startswith("pa_"), ui_token[:14])
        member.locator(".poll-vote-option:has-text('赞成')").click()
        member.locator(".poll-vote button.poll-submit").click()
        member.wait_for_selector(".poll-receipt", timeout=15000)
        receipt_txt = member.locator(".poll-receipt").inner_text()
        check("member sees receipt with chosen option and no edit",
              "受理回执" in receipt_txt and "赞成" in receipt_txt and "不可改选" in receipt_txt)

        # ---- 6. Four bulk members answer via API: two 赞成(two more) + two 反对
        # UI member already gave 赞成 -> totals after these 4 + UI = 3 赞 / 2 反 = 60/40 at n=5.
        plan = ["o1", "o1", "o2", "o2"]  # bulk[0..3]; bulk[4] stays unanswered
        bulk_tokens = []
        for i, ch in enumerate(plan):
            c, pid = bulk[i]
            tk = c.post(f"/api/polls/{qid}/identity").json()["data"]["token"]
            bulk_tokens.append(tk)
            r = httpx.post(f"{BASE}/api/polls/{qid}/answer", json={"token": tk, "choices": [ch]}, timeout=10)
            check(f"bulk member {i} answer {ch}", r.status_code == 200, r.status_code)
        # bulk[4] claims but does not answer -> the one "尚未答"
        tk5 = bulk[4][0].post(f"/api/polls/{qid}/identity").json()["data"]["token"]

        # ---- 7. Both UIs render the live 60% aggregate with real counts/flags
        host.wait_for_function(
            "() => document.querySelector('.poll-card .poll-bars') !== null", timeout=15000)
        host.wait_for_timeout(800)  # let the 2s poll + render settle
        host_body = host.locator(".poll-card").first.inner_text()
        check("HOST UI shows 60% 赞成 / 40% 反对", "60%" in host_body and "40%" in host_body,
              host_body.replace("\n", " ")[:160])
        check("HOST UI shows valid=5 and not-yet=1",
              "有效答" in host_body and "5" in host_body and "尚未答" in host_body and "1" in host_body)
        check("HOST UI shows 当前 flag and update time", "当前" in host_body and "更新" in host_body)
        check("HOST basis banner limits host to the 5 received",
              "只能依据已收的 5 份" in host_body and "不是全体意见已齐" in host_body)

        member.wait_for_function(
            "() => document.querySelector('.poll-panel .poll-bars') !== null", timeout=15000)
        member.wait_for_timeout(800)
        mbody = member.locator(".poll-panel").first.inner_text()
        check("MEMBER UI also shows live 60/40 and current flag", "60%" in mbody and "当前" in mbody)
        check("MEMBER UI keeps its receipt", member.locator(".poll-receipt").count() == 1)

        # ---- 8. Standalone cookieless /anon page: deep link with the UI token
        anon.goto(f"{BASE}/anon?poll={qid}&token={ui_token}")
        anon.wait_for_selector(".anon-card", timeout=15000)
        anon.wait_for_selector(".poll-receipt", timeout=15000)
        abody = anon.locator(".anon-card").inner_text()
        check("/anon restores the same receipt from token only (no cookie)",
              "受理回执" in abody and "赞成" in abody and "匿名答案端" in abody)
        check("/anon page shows public aggregate", "60%" in anon.locator(".anon-card").inner_text())

        # ---- 9. /anon with an unanswered bulk token votes in the standalone page
        anon2_ctx = browser.new_context(viewport={"width": 1100, "height": 900})
        anon2 = anon2_ctx.new_page()
        anon2.goto(f"{BASE}/anon?poll={qid}&token={tk5}")
        anon2.wait_for_selector(".anon-card", timeout=15000)
        anon2.wait_for_selector(".poll-vote-option", timeout=10000)
        anon2.locator(".poll-vote-option:has-text('反对')").click()
        anon2.locator(".poll-vote button.poll-submit").click()
        anon2.wait_for_selector(".poll-receipt", timeout=15000)
        check("/anon first-time token vote produces receipt",
              "受理回执" in anon2.locator(".anon-card").inner_text() and "反对" in anon2.locator(".poll-receipt").inner_text())

        # ---- 10. Anonymity boundary in the rendered host DOM: no token strings
        host_html = host.locator(".poll-panel").inner_html()
        check("host PollPanel DOM never renders any acceptance token",
              ui_token not in host_html and all(t not in host_html for t in bulk_tokens))

        host.screenshot(path="/tmp/poll_host_e2e.png", full_page=False)
        anon.screenshot(path="/tmp/poll_anon_e2e.png", full_page=False)
        browser.close()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} poll E2E checks passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
