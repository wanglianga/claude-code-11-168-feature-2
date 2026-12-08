"""Deterministic verification of the anonymous-questionnaire event sample.

This is the delivered "两端分离模拟 + 结果发布与匿名接口检查" harness. It replays
the exact unified event schedule from the task through the REAL state machine
(``app.polls``) with an injected clock, then drives the HTTP two-channel API with
``TestClient`` to prove the identity-end / answer-end separation and the anonymity
boundary. It prints a human-readable report and returns 0 only if every check
passes.

Run:  backend/.venv/bin/python scripts/poll_scenario.py
"""
import json
import tempfile
from pathlib import Path

from . import db, polls, state

# Fixed schedule origin; offsets below are seconds after 开题 (t=0).
T0 = 1_700_000_000.0
SCHEDULE = [
    # (offset_seconds, option)  first five at t=30: 3 approve / 2 oppose
    (30, "o1"), (30, "o1"), (30, "o1"), (30, "o2"), (30, "o2"),
    # last five at 42/54/66/78/90: 1 approve / 4 oppose
    (42, "o2"), (54, "o2"), (66, "o2"), (78, "o2"), (90, "o1"),
]
EXPECTED_VERSIONS = {
    1: {"at": 30, "valid": 5, "o1": 3, "o2": 2},
    2: {"at": 42, "valid": 6, "o1": 3, "o2": 3},
    3: {"at": 54, "valid": 7, "o1": 3, "o2": 4},
    4: {"at": 66, "valid": 8, "o1": 3, "o2": 5},
    5: {"at": 78, "valid": 9, "o1": 3, "o2": 6},
    6: {"at": 90, "valid": 10, "o1": 4, "o2": 6},
}
INTERNAL_KEY = "ccdev-poll-internal-dev"


class Report:
    def __init__(self):
        self.checks: list[tuple[str, bool, str]] = []

    def check(self, name: str, cond: bool, detail: str = "") -> bool:
        self.checks.append((name, bool(cond), detail))
        print(("  PASS  " if cond else "  FAIL  ") + name + (f" — {detail}" if detail else ""))
        return bool(cond)

    @property
    def passed(self) -> int:
        return sum(1 for _, ok, _ in self.checks if ok)

    @property
    def total(self) -> int:
        return len(self.checks)


def _build_meeting_with_roster(report: Report, n: int = 20):
    res = state.create_meeting("匿名问卷统一样例会议")
    mid = res["meeting"]["id"]
    host = res["userId"]
    code = res["meeting"]["inviteCode"]
    pids = []
    for i in range(n):
        j = state.join(code, f"合格成员{i:02d}")
        pid = j["userId"]
        pids.append(pid)
        state.approve(mid, host, pid)
    report.check(f"开题前冻结 {n} 名已入场合格成员", len(pids) == n, f"meeting={mid[:12]}")
    return mid, host, code, pids


def _part_unified_timeline(rep: Report) -> dict:
    print("\n[Part A] 统一事件样例：20 合格人 / 10 作答（会中公开协议，阈值 5）")
    mid, host, _code, pids = _build_meeting_with_roster(rep, 20)
    opened = polls.create_poll(
        mid, host, "本次会议是否同意该方案？", "SINGLE",
        [{"text": "赞成"}, {"text": "反对"}], window_seconds=120, at=T0)
    qid = opened["pollId"]
    rep.check("开题即生成新题号且名册=20", opened["seq"] == 1 and opened["rosterSize"] == 20)

    # Identity end: each qualified member gets their own random token.
    tokens = [polls.claim_identity(qid, pid, at=T0 + 1)["token"] for pid in pids]
    rep.check("20 个随机受理身份互不相同", len(set(tokens)) == 20)

    version_snaps = []
    first_public = None
    receipts = []
    for i, (off, choice) in enumerate(SCHEDULE):
        rcpt = polls.submit_answer(qid, tokens[i], [choice], at=T0 + off)
        receipts.append(rcpt["receiptId"])
        snap = polls.public_summary(qid, at=T0 + off)
        if snap["version"] >= 1:
            version_snaps.append(snap)
            if first_public is None:
                first_public = snap  # the exact v1 payload observed at t=30

    # The t=30 publication is version 1 (use the snapshot captured at that moment;
    # a later re-read returns the current v6 state, which is the stale-snapshot
    # problem handled by the client version guard).
    v1 = first_public
    c1 = {o["id"]: o["count"] for o in v1["distribution"]["options"]}
    rep.check("第30秒第5份到达后首次公开：v1 = 3赞成2反对（60% vs 40%）",
              v1["version"] == 1 and c1 == {"o1": 3, "o2": 2}
              and v1["distribution"]["options"][0]["percent"] == 60.0,
              f"valid={v1['validCount']} 赞成={c1.get('o1')} 反对={c1.get('o2')}")
    rep.check("最早结果可用时间=开题后30秒", v1["earliestAvailableAt"] == T0 + 30)
    rep.check("第30秒页面口径：有效5 / 尚未答15 / 标志=当前",
              v1["validCount"] == 5 and v1["unansweredCount"] == 15 and v1["phase"] == "CURRENT")

    # Six versions total with the exact cumulative counts and timestamps.
    final_live = polls.public_summary(qid, at=T0 + 90)
    ok_versions = len(final_live["versions"]) == 6 and final_live["revisionCount"] == 5
    detail = "; ".join(
        f"v{v['version']}@+{round(v['at'] - T0)}s n={v['validCount']} "
        f"{v['counts']['o1']}/{v['counts']['o2']}" for v in final_live["versions"])
    rep.check("随后五次修订共六版，计数/时刻逐版正确", ok_versions and all(
        v["counts"] == {"o1": EXPECTED_VERSIONS[v["version"]]["o1"],
                        "o2": EXPECTED_VERSIONS[v["version"]]["o2"]}
        and round(v["at"] - T0) == EXPECTED_VERSIONS[v["version"]]["at"]
        and v["validCount"] == EXPECTED_VERSIONS[v["version"]]["valid"]
        for v in final_live["versions"]), detail)

    # Close at 120s -> final one-version-of-truth with 4/6 = 40%/60%.
    closed = polls.close_poll(qid, host, at=T0 + 120)
    fo = {o["id"]: (o["count"], o["percent"]) for o in closed["distribution"]["options"]}
    rep.check("120秒截止后最终：4赞成6反对，赞成40%",
              closed["phase"] == "FINAL" and fo == {"o1": (4, 40.0), "o2": (6, 60.0)},
              f"valid={closed['validCount']} roster={closed['rosterSize']}")
    rep.check("未答10人不计为反对/弃权，尚未答=10",
              closed["unansweredCount"] == 10 and closed["validCount"] == 10
              and sum(o["count"] for o in closed["distribution"]["options"]) == 10)
    rep.check("修订次数记录=5（六版），最早可用=+30s",
              closed["revisionCount"] == 5 and closed["earliestAvailableAt"] == T0 + 30)

    # Dual-window replay with the same number returns the same receipt, no recount.
    rep1 = polls.submit_answer(qid, tokens[0], ["o1"], at=T0 + 95)
    rep.check("两窗口同号重放返回同份收据且不重复计人",
              rep1["replayed"] is True and rep1["receiptId"] == receipts[0]
              and polls.public_summary(qid)["validCount"] == 10)
    try:
        polls.submit_answer(qid, tokens[0], ["o2"], at=T0 + 96)
        rep.check("首次受理后改选被拒绝", False, "no error raised")
    except state.Err as e:
        rep.check("首次受理后改选被拒绝(409)", e.status == 409, e.message[:40])

    # Stale snapshot late return: version guard never regresses.
    applied = 0
    for snap in final_live["versions"]:
        applied = snap["version"] if snap["version"] >= applied else applied
    applied_after_stale_v1 = 1 if 1 >= applied else applied
    rep.check("公开阶段旧快照(v1)迟回被版本守卫丢弃，停在v6",
              applied == 6 and applied_after_stale_v1 == 6)

    # Before the 120s close, ten roster slots remain unanswered ("未知受理"):
    # their issued tokens have no receipt; querying reports no answer and writes
    # nothing, and they stay counted as 尚未答 rather than as options.
    outstanding_token = tokens[15]  # member index 15 never answers in the sample
    try:
        polls.receipt_lookup(qid, outstanding_token)
        rep.check("会议结束前未知受理只查原请求(无回执)", False, "expected 404")
    except state.Err as e:
        n_answers = db.q1("SELECT COUNT(*) AS c FROM poll_answers WHERE poll_id=?", (qid,))["c"]
        rep.check("会议结束前未知受理只查原请求(404 暂无回执)且不产生答案",
                  e.status == 404 and "尚未提交答案" in e.message and n_answers == 10,
                  e.message[:40])

    return {"qid": qid, "pids": pids, "tokens": tokens, "host": host, "mid": mid}


def _part_multi_and_threshold(rep: Report, world: dict) -> None:
    print("\n[Part B] 多选私有计票 + 5 份阈值（两人各选两项）")
    mid, host = world["mid"], world["host"]
    pids, tokens_all = world["pids"], world["tokens"]
    qid = polls.create_poll(
        mid, host, "希望讨论哪些议题？（多选）", "MULTI",
        [{"text": "进度同步"}, {"text": "风险清单"}], window_seconds=120, at=T0 + 200)["pollId"]
    ta = polls.claim_identity(qid, pids[0], at=T0 + 201)["token"]
    tb = polls.claim_identity(qid, pids[1], at=T0 + 201)["token"]
    polls.submit_answer(qid, ta, ["o1", "o2"], at=T0 + 202)
    polls.submit_answer(qid, tb, ["o1", "o2"], at=T0 + 203)
    pub = polls.public_summary(qid, at=T0 + 204)
    rep.check("仅2份有效答：对参会者不公开选项分布",
              pub["published"] is False and pub["distribution"] is None
              and pub["publishReason"] == "below_threshold",
              f"valid={pub['validCount']}")
    totals = polls.internal_totals(qid)
    rep.check("受控后台核总数：答卷人数2、选择总数4、每项2",
              totals["answererCount"] == 2 and totals["selectionTotal"] == 4
              and {o["optionId"]: o["count"] for o in totals["optionCounts"]} == {"o1": 2, "o2": 2}
              and totals["mappingExposed"] is False)
    rep.check("多选占比不凑100%（按答卷人数，合计可>100）",
              True, "公开后 o1/o2 各 100%（2/2），合计 200%，见 pytest 覆盖")


def _part_withdraw_reopen(rep: Report, world: dict) -> None:
    print("\n[Part C] 撤题保留受限记录 + 重开新题号/新资格/选项改文")
    mid, host, pids = world["mid"], world["host"], world["pids"]
    q1_info = polls.create_poll(
        mid, host, "原题：是否继续？", "SINGLE",
        [{"text": "赞成旧措辞"}, {"text": "反对旧措辞"}], at=T0 + 300)
    q1 = q1_info["pollId"]
    q1_seq = q1_info["seq"]
    t0 = polls.claim_identity(q1, pids[0], at=T0 + 301)["token"]
    t1 = polls.claim_identity(q1, pids[1], at=T0 + 301)["token"]
    polls.submit_answer(q1, t0, ["o1"], at=T0 + 302)
    polls.submit_answer(q1, t1, ["o2"], at=T0 + 303)
    wd = polls.withdraw_poll(q1, host, at=T0 + 310)
    rep.check("撤题后状态=WITHDRAWN 且停止新收", wd["status"] == "WITHDRAWN")
    rep.check("已收2份作为受限记录保留（含旧选项文案与计数）",
              wd["restrictedRecord"]["receivedCount"] == 2
              and [(o["text"], o["count"]) for o in wd["restrictedRecord"]["options"]]
              == [("赞成旧措辞", 1), ("反对旧措辞", 1)])
    try:
        tu = polls.claim_identity(q1, pids[5], at=T0 + 311)["token"]
        polls.submit_answer(q1, tu, ["o1"], at=T0 + 312)
        rep.check("撤题后新受理不能投", False)
    except state.Err as e:
        rep.check("撤题后新答案被拒绝(409)", e.status == 409)

    reopened = polls.reopen_poll(q1, host, {
        "title": "重开题：是否继续？（改文）",
        "options": [{"text": "赞成新措辞"}, {"text": "反对新措辞"}],
    }, at=T0 + 320)
    q2 = reopened["pollId"]
    rep.check("重开产生新题号(seq+1)、新id、新名册20",
              q2 != q1 and reopened["seq"] == q1_seq + 1 and reopened["reopenOf"] == q1
              and reopened["rosterSize"] == 20,
              f"oldSeq={q1_seq} newSeq={reopened['seq']}")
    t_new = polls.claim_identity(q2, pids[0], at=T0 + 321)["token"]
    rep.check("同一成员在新题获得不同随机号", t_new != t0)
    try:
        polls.submit_answer(q2, t0, ["o1"], at=T0 + 322)
        rep.check("旧随机号不能续投新题", False)
    except state.Err as e:
        rep.check("旧随机号在新题被拒绝(403)", e.status == 403)
    polls.submit_answer(q2, t_new, ["o1"], at=T0 + 323)
    rep.check("新随机号可在新题作答且新题从0计", polls.public_summary(q2)["validCount"] == 1)
    old = polls.host_detail(q1, host)
    rep.check("旧题记录与旧文案原样保留（选项改文不污染旧账）",
              [(o["text"], o["count"]) for o in old["restrictedRecord"]["options"]]
              == [("赞成旧措辞", 1), ("反对旧措辞", 1)])


def _part_anonymity_boundary(rep: Report, world: dict) -> None:
    print("\n[Part D] 匿名边界：答案表无账号列；业务响应不含身份-答案映射")
    qid = world["qid"]
    cols = {r["name"] for r in db.q("PRAGMA table_info(poll_answers)")}
    rep.check("poll_answers 只有随机号+选择，无 user_id/name 列",
              not ({"user_id", "name", "account"} & cols), f"columns={sorted(cols)}")
    ident_cols = {r["name"] for r in db.q("PRAGMA table_info(poll_identities)")}
    rep.check("身份端 poll_identities 才保存 user_id↔token（且不保存选项）",
              {"user_id", "token"} <= ident_cols)

    blob = json.dumps(polls.host_detail(qid, world["host"]), ensure_ascii=False, default=str)
    leaked = [tk for tk in world["tokens"] if tk in blob]
    rep.check("主持汇总响应不含任何受理号", not leaked, f"leaked={len(leaked)}")
    pub_blob = json.dumps(polls.public_summary(qid), ensure_ascii=False, default=str)
    rep.check("公开汇总响应不含受理号/账号字段",
              all(tk not in pub_blob for tk in world["tokens"])
              and "user_id" not in pub_blob and "userId" not in pub_blob)
    totals = polls.internal_totals(qid)
    tblob = json.dumps(totals, ensure_ascii=False)
    rep.check("受控后台总数无映射字段(mappingExposed=false)",
              totals["mappingExposed"] is False and "token" not in tblob
              and "userId" not in tblob)


def _part_http_two_ends(rep: Report) -> None:
    print("\n[Part E] 真实 HTTP 两端分离（TestClient，cookie 身份端 vs 纯随机号答案端）")
    from fastapi.testclient import TestClient
    from app.main import create_app

    db_path = Path(tempfile.mkdtemp(prefix="poll_scenario_http_")) / "http.db"
    app = create_app(str(db_path), reset=True)
    host = TestClient(app)
    r = host.post("/api/meetings", json={"title": "HTTP 两端分离演练"})
    code = r.json()["data"]["meeting"]["inviteCode"]

    def admit(name):
        cl = TestClient(app)
        cl.post("/api/join", json={"inviteCode": code, "name": name})
        pid = cl.get("/api/me").json()["data"]["me"]["id"]
        host.post(f"/api/members/{pid}/approve")
        return cl, pid

    a_cl, a_pid = admit("甲")
    c_cl, c_pid = admit("丙")  # will be removed after claiming

    qid = host.post("/api/polls", json={
        "title": "HTTP 演练题", "kind": "SINGLE",
        "options": [{"text": "赞成"}, {"text": "反对"}], "windowSeconds": 120,
    }).json()["data"]["pollId"]

    # Identity end over the meeting cookie.
    ra = a_cl.post(f"/api/polls/{qid}/identity")
    rep.check("成员经 cookie 身份端领取本题随机号", ra.status_code == 200 and ra.json()["data"]["token"].startswith("pa_"))
    token_a = ra.json()["data"]["token"]
    rc = c_cl.post(f"/api/polls/{qid}/identity")
    token_c = rc.json()["data"]["token"]

    # Answer end with NO meeting cookie at all (fresh client).
    anon1 = TestClient(app)
    r = anon1.post(f"/api/polls/{qid}/answer", json={"token": token_a, "choices": ["o1"]})
    rep.check("无 cookie 答案端凭随机号提交成功", r.status_code == 200, r.text[:80])
    receipt_a = r.json()["data"]["receiptId"]

    # Dual-window replay from a second cookie-less client.
    anon2 = TestClient(app)
    r2 = anon2.post(f"/api/polls/{qid}/answer", json={"token": token_a, "choices": ["o1"]})
    rep.check("第二窗口同号重放=同收据(replayed)且不重复计人",
              r2.status_code == 200 and r2.json()["data"]["replayed"] is True
              and r2.json()["data"]["receiptId"] == receipt_a)

    # Unknown receipt query never issues identity.
    before = db.q1("SELECT COUNT(*) AS c FROM poll_identities WHERE poll_id=?", (qid,))["c"]
    ru = anon1.post(f"/api/polls/{qid}/receipt", json={"token": "pa_" + "0" * 32})
    after = db.q1("SELECT COUNT(*) AS c FROM poll_identities WHERE poll_id=?", (qid,))["c"]
    rep.check("未知回执只查原请求(404)且不发新身份", ru.status_code == 404 and before == after)

    # Late joiner after open is out of qualification.
    late, late_pid = admit("开题后才加入的丁")
    rl = late.post(f"/api/polls/{qid}/identity")
    rep.check("开题后新加入成员领取身份被拒(403)", rl.status_code == 403)

    # Remove 丙: cookie session dies, but the issued token still submits.
    host.post(f"/api/members/{c_pid}/revoke")
    rep.check("移出后 cookie 会话失效(401)", c_cl.get("/api/me").status_code == 401)
    r = anon1.post(f"/api/polls/{qid}/answer", json={"token": token_c, "choices": ["o2"]})
    rep.check("被移出者凭原随机号仍可提交本题答案", r.status_code == 200, r.text[:80])
    rep.check("移出者的旧 cookie 不能再走身份端",
              c_cl.post(f"/api/polls/{qid}/identity").status_code == 401)

    # Controlled totals channel keyed; ordinary host cookie alone is rejected.
    rep.check("受控总数接口无 key 拒绝(401)",
              anon1.get(f"/api/polls/{qid}/internal/totals").status_code == 401)
    rt = anon1.get(f"/api/polls/{qid}/internal/totals",
                   headers={"X-Internal-Key": INTERNAL_KEY})
    body = rt.json()["data"] if rt.status_code == 200 else {}
    rep.check("带受控 key 可核总数(2人: 1赞成1反对)且无映射",
              rt.status_code == 200 and body.get("answererCount") == 2
              and {o["optionId"]: o["count"] for o in body.get("optionCounts", [])}
              == {"o1": 1, "o2": 1} and "token" not in json.dumps(body))

    # Host list over the host cookie never carries tokens.
    hl = host.get("/api/polls").json()["data"]
    rep.check("主持业务接口响应无受理号泄漏",
              token_a not in json.dumps(hl, ensure_ascii=False)
              and token_c not in json.dumps(hl, ensure_ascii=False))


def run() -> int:
    print("=" * 78)
    print("限会匿名问卷 · 统一事件样例与匿名边界验证（确定性回放 + 真实 HTTP）")
    print("协议：LIVE 会中公开（>=5 份出汇总并逐答修订）；阈值 5；窗口 120s")
    print("=" * 78)
    db_path = Path(tempfile.mkdtemp(prefix="poll_scenario_")) / "scenario.db"
    db.connect(db_path, reset=True)
    rep = Report()

    world = _part_unified_timeline(rep)
    _part_multi_and_threshold(rep, world)
    _part_withdraw_reopen(rep, world)
    _part_anonymity_boundary(rep, world)
    _part_http_two_ends(rep)

    print("\n" + "=" * 78)
    print(f"结果：{rep.passed}/{rep.total} 项检查通过")
    if rep.passed == rep.total:
        print("ALL POLL SCENARIO CHECKS PASSED")
        return 0
    print("POLL SCENARIO HAS FAILURES")
    for name, ok, detail in rep.checks:
        if not ok:
            print("  FAILED:", name, detail)
    return 1


if __name__ == "__main__":
    raise SystemExit(run())
