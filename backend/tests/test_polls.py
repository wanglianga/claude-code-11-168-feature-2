"""Anonymous questionnaire rules + API boundary tests.

Covers the task's mandated verification matrix:
  * unified 20-qualified / 10-answer event sample (live protocol: six versions,
    60% at t=30 -> final 40% approve / 60% oppose, 10 unanswered not counted);
  * multi-choice private tally (2 answerers x 2 picks -> 4 selections) hidden
    below the 5-answer threshold, with the keyed controlled totals channel;
  * out-of-qualification members (late joiner, waiting member, other meeting);
  * dual-window same-token replay -> same receipt, one counted person;
  * no change after first acceptance; unknown receipt only queries;
  * <5 answers hides option counts everywhere ordinary;
  * stale old snapshot arriving late is rejected by the version guard;
  * option-text edit via draft + withdraw/reopen (new qid/roster/tokens,
    old random number cannot vote on the new question);
  * removed member still answers with the issued token after their cookie dies;
  * the host/business API surface never maps a person to an answer.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import db, polls, state
from app.routers.polls import DEFAULT_INTERNAL_KEY

T0 = 1_700_000_000.0  # fixed schedule origin; injected clock keeps tests deterministic


# ----------------------------------------------------------------- fixtures
@pytest.fixture()
def world(app_client):
    """A meeting with host + 20 admitted participant members."""
    app, host = app_client
    r = host.post("/api/meetings", json={"title": "匿名问卷统一样例"})
    assert r.status_code == 200
    code = r.json()["data"]["meeting"]["inviteCode"]
    mid = host.get("/api/me").json()["data"]["meeting"]["id"]
    host_id = host.get("/api/me").json()["data"]["me"]["id"]

    members = []
    for i in range(20):
        cl = TestClient(app)
        name = f"合格成员{i:02d}"
        jr = cl.post("/api/join", json={"inviteCode": code, "name": name})
        assert jr.status_code == 200, jr.text
        pid = cl.get("/api/me").json()["data"]["me"]["id"]
        ar = host.post(f"/api/members/{pid}/approve")
        assert ar.status_code == 200, ar.text
        members.append({"client": cl, "pid": pid, "name": name})
    return {"app": app, "host": host, "code": code, "mid": mid,
            "host_id": host_id, "members": members}


def open_single(world, title="是否同意本次方案？", kind="SINGLE", at=None,
                options=None, window=120):
    # at=None -> real clock (used by HTTP boundary tests whose requests run now);
    # deterministic timeline tests pass the fixed T0 base explicitly.
    options = options or [{"text": "赞成"}, {"text": "反对"}]
    res = polls.create_poll(world["mid"], world["host_id"], title, kind,
                            options, window_seconds=window, at=at)
    return res["pollId"]


def claim_tokens(world, qid, indexes, at=T0 + 1):
    """Identity end over the real cookie session (one token per qualified user)."""
    out = {}
    for i in indexes:
        cl = world["members"][i]["client"]
        r = cl.post(f"/api/polls/{qid}/identity")
        assert r.status_code == 200, r.text
        out[i] = r.json()["data"]["token"]
    return out


def all_json_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from all_json_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from all_json_strings(v)


def apply_summary_guard(applied_version: int, incoming_version: int) -> int:
    """Mirror of frontend/lib/poll.ts shouldApplySummary: never regress."""
    return incoming_version if incoming_version >= applied_version else applied_version


# ============================================================ unified sample
def test_unified_sample_live_timeline_six_versions_and_final(world):
    qid = open_single(world, at=T0)
    tokens = claim_tokens(world, qid, range(10))

    # First five answers all land at t+30: 3 approve(o1) + 2 oppose(o2).
    first5 = ["o1", "o1", "o1", "o2", "o2"]
    snaps = []
    for k, ch in enumerate(first5):
        polls.submit_answer(qid, tokens[k], [ch], at=T0 + 30)
        snaps.append(polls.public_summary(qid, at=T0 + 30))

    v1 = snaps[-1]
    assert v1["version"] == 1
    assert v1["phase"] == "CURRENT"
    assert v1["validCount"] == 5
    assert v1["unansweredCount"] == 15  # 20 roster - 5 answered at that moment
    assert v1["thresholdMet"] and v1["published"]
    assert v1["earliestAvailableAt"] == pytest.approx(T0 + 30)
    assert v1["revisionCount"] == 0
    c1 = {o["id"]: (o["count"], o["percent"]) for o in v1["distribution"]["options"]}
    assert c1 == {"o1": (3, 60.0), "o2": (2, 40.0)}  # the host's "60%" at second 30

    # Last five at 42/54/66/78/90: 1 approve + 4 oppose.
    last5 = [(42, "o2"), (54, "o2"), (66, "o2"), (78, "o2"), (90, "o1")]
    for k, (off, ch) in enumerate(last5, start=5):
        polls.submit_answer(qid, tokens[k], [ch], at=T0 + off)

    final_live = polls.public_summary(qid, at=T0 + 90)
    assert final_live["version"] == 6
    assert final_live["revisionCount"] == 5  # five revisions after the first version
    assert [v["version"] for v in final_live["versions"]] == [1, 2, 3, 4, 5, 6]
    assert [round(v["at"] - T0) for v in final_live["versions"]] == [30, 42, 54, 66, 78, 90]
    expected = {
        1: {"o1": 3, "o2": 2}, 2: {"o1": 3, "o2": 3}, 3: {"o1": 3, "o2": 4},
        4: {"o1": 3, "o2": 5}, 5: {"o1": 3, "o2": 6}, 6: {"o1": 4, "o2": 6},
    }
    for v in final_live["versions"]:
        assert v["counts"] == expected[v["version"]]

    # Close at the 120s deadline -> one FINAL marker, content unchanged from v6.
    closed = polls.close_poll(qid, world["host_id"], at=T0 + 120)
    assert closed["status"] == "CLOSED" and closed["phase"] == "FINAL"
    assert closed["validCount"] == 10 and closed["rosterSize"] == 20
    assert closed["unansweredCount"] == 10
    final = closed["distribution"]
    assert [(o["id"], o["count"], o["percent"]) for o in final["options"]] == [
        ("o1", 4, 40.0), ("o2", 6, 60.0)]
    # The ten non-answerers are neither oppose nor abstain: counts sum to 10 and
    # percentages are over the 10 valid answers, not over the 20 roster slots.
    assert sum(o["count"] for o in final["options"]) == 10
    assert sum(o["percent"] for o in final["options"]) == pytest.approx(100.0)

    # The host management view records earliest-available + revision count.
    host_view = polls.host_detail(qid, world["host_id"], at=T0 + 120)
    assert host_view["earliestAvailableAt"] == pytest.approx(T0 + 30)
    assert host_view["revisionCount"] == 5
    assert len(host_view["versions"]) == 6


def test_stale_snapshot_late_return_cannot_regress_version(world):
    qid = open_single(world, at=T0)
    tokens = claim_tokens(world, qid, range(10))
    seq = [("o1", 30), ("o1", 30), ("o1", 30), ("o2", 30), ("o2", 30),
           ("o2", 42), ("o2", 54), ("o2", 66), ("o2", 78), ("o1", 90)]
    snapshots = []
    for i, (ch, off) in enumerate(seq):
        polls.submit_answer(qid, tokens[i], [ch], at=T0 + off)
        snapshots.append(polls.public_summary(qid, at=T0 + off))
    v1 = snapshots[4]   # the t=30 "60%" snapshot, delayed in transit
    v6 = snapshots[-1]  # newest authoritative
    assert v1["version"] == 1 and v6["version"] == 6

    # Client applies snapshots as they arrive; the old v1 response arrives LAST.
    applied = 0
    for snap in [s for s in snapshots if s["version"] >= 1]:  # v1..v6 in order
        applied = apply_summary_guard(applied, snap["version"])
    assert applied == 6
    # Late old snapshot is dropped by the guard (same rule as frontend lib/poll).
    applied_after_stale = apply_summary_guard(applied, v1["version"])
    assert applied_after_stale == 6
    # And the server's authoritative current payload is still v6 with 4/6.
    cur = polls.public_summary(qid)
    assert cur["version"] == 6 and cur["distribution"]["options"][0]["count"] == 4


# ============================================================ multi-choice
def test_multi_choice_two_picks_each_private_tally_hidden(world):
    qid = open_single(world, title="多选：希望讨论哪些议题？", kind="MULTI", at=T0,
                      options=[{"text": "进度"}, {"text": "风险"}])
    t0 = claim_tokens(world, qid, [0])[0]
    t1 = claim_tokens(world, qid, [1])[1]
    polls.submit_answer(qid, t0, ["o1", "o2"], at=T0 + 10)
    polls.submit_answer(qid, t1, ["o1", "o2"], at=T0 + 12)

    # Below threshold: ordinary public AND host views expose NO option counts.
    pub = polls.public_summary(qid, at=T0 + 13)
    assert pub["validCount"] == 2 and pub["published"] is False
    assert pub["publishReason"] == "below_threshold" and pub["distribution"] is None
    host = polls.host_detail(qid, world["host_id"], at=T0 + 13)
    assert host["distribution"] is None  # threshold gates the host view too

    # Controlled backend totals verify the private tally: 2 answerers, 4 picks.
    totals = polls.internal_totals(qid)
    assert totals["answererCount"] == 2
    assert totals["selectionTotal"] == 4
    assert {o["optionId"]: o["count"] for o in totals["optionCounts"]} == {"o1": 2, "o2": 2}
    assert totals["mappingExposed"] is False

    # Via HTTP: key required; keyed response has no identity fields.
    anon = TestClient(world["app"])
    assert anon.get(f"/api/polls/{qid}/internal/totals").status_code == 401
    r = anon.get(f"/api/polls/{qid}/internal/totals",
                 headers={"X-Internal-Key": DEFAULT_INTERNAL_KEY})
    assert r.status_code == 200
    body = r.json()["data"]
    assert body["answererCount"] == 2 and body["selectionTotal"] == 4
    blob = json.dumps(body, ensure_ascii=False)
    assert "token" not in blob and "user_id" not in blob and "userId" not in blob

    # Multi percentages are per-answerer and are never forced to sum to 100.
    # Three more distinct qualified members pick only o1 -> 5 answerers total.
    for i in range(2, 5):
        tk = claim_tokens(world, qid, [i])[i]
        polls.submit_answer(qid, tk, ["o1"], at=T0 + 20 + i)
    pub5 = polls.public_summary(qid, at=T0 + 40)
    assert pub5["published"] is True
    dist = pub5["distribution"]
    assert dist["kind"] == "MULTI" and dist["answererCount"] == 5
    by = {o["id"]: o for o in dist["options"]}
    assert by["o1"]["count"] == 5 and by["o1"]["percentOfAnswerers"] == 100.0
    assert by["o2"]["count"] == 2 and by["o2"]["percentOfAnswerers"] == 40.0
    assert round(sum(o["percentOfAnswerers"] for o in dist["options"]), 1) == 140.0


# ============================================================ qualification
def test_late_joiner_and_waiting_member_cannot_claim(world):
    qid = open_single(world)
    # A brand-new participant joins AFTER opening and is approved -> late.
    late = TestClient(world["app"])
    lr = late.post("/api/join", json={"inviteCode": world["code"], "name": "开题后新人"})
    late_pid = late.get("/api/me").json()["data"]["me"]["id"]
    world["host"].post(f"/api/members/{late_pid}/approve")
    r = late.post(f"/api/polls/{qid}/identity")
    assert r.status_code == 403
    # Domain-level guard too.
    with pytest.raises(state.Err) as ei:
        polls.claim_identity(qid, late_pid)
    assert ei.value.status == 403

    # A member still in the waiting room at/after open is not qualified.
    wait = TestClient(world["app"])
    wait.post("/api/join", json={"inviteCode": world["code"], "name": "等待区同学"})
    wait_pid = wait.get("/api/me").json()["data"]["me"]["id"]
    r = wait.post(f"/api/polls/{qid}/identity")
    assert r.status_code == 403
    with pytest.raises(state.Err):
        polls.claim_identity(qid, wait_pid)


def test_foreign_meeting_token_cannot_answer(world):
    qid = open_single(world)
    # A second, unrelated meeting with its own poll and token.
    other = TestClient(world["app"])
    cr = other.post("/api/meetings", json={"title": "另一个会议"})
    other_code = cr.json()["data"]["meeting"]["inviteCode"]
    other_host = other
    p2 = TestClient(world["app"])
    p2.post("/api/join", json={"inviteCode": other_code, "name": "外人"})
    p2id = p2.get("/api/me").json()["data"]["me"]["id"]
    other_host.post(f"/api/members/{p2id}/approve")
    q2 = polls.create_poll(cr.json()["data"]["meeting"]["id"],
                            other.get("/api/me").json()["data"]["me"]["id"],
                            "外会问卷", "SINGLE", [{"text": "a"}, {"text": "b"}], at=T0)["pollId"]
    other_token = p2.post(f"/api/polls/{q2}/identity").json()["data"]["token"]

    anon = TestClient(world["app"])
    # Token from the other meeting is not valid for this qid.
    r = anon.post(f"/api/polls/{qid}/answer", json={"token": other_token, "choices": ["o1"]})
    assert r.status_code == 403
    # Random garbage token likewise.
    r = anon.post(f"/api/polls/{qid}/answer",
                  json={"token": "pa_" + "f" * 32, "choices": ["o1"]})
    assert r.status_code == 403
    # Unknown qid.
    assert anon.post("/api/polls/p-doesnotexist/answer",
                     json={"token": other_token, "choices": ["o1"]}).status_code == 404


# ============================================================ replay / lock
def test_dual_window_same_token_replays_same_receipt(world):
    qid = open_single(world)
    tok = claim_tokens(world, qid, [3])[3]
    win_a = TestClient(world["app"])
    win_b = TestClient(world["app"])  # second window, no shared cookie either
    body = {"token": tok, "choices": ["o1"]}
    ra = win_a.post(f"/api/polls/{qid}/answer", json=body)
    rb = win_b.post(f"/api/polls/{qid}/answer", json=body)
    assert ra.status_code == rb.status_code == 200
    da, db_ = ra.json()["data"], rb.json()["data"]
    assert da["receiptId"] == db_["receiptId"]
    assert da["replayed"] is False and db_["replayed"] is True

    # Exactly one answer row for the token and one counted person.
    rows = db.q("SELECT COUNT(*) AS c FROM poll_answers WHERE poll_id=? AND token=?",
                (qid, tok))
    assert rows[0]["c"] == 1
    assert polls.public_summary(qid)["validCount"] == 1

    # A different choice in the second window is refused (no change after accept).
    rc = win_b.post(f"/api/polls/{qid}/answer", json={"token": tok, "choices": ["o2"]})
    assert rc.status_code == 409
    # Original receipt still reports the original choice.
    lookup = win_b.post(f"/api/polls/{qid}/receipt", json={"token": tok}).json()["data"]
    assert lookup["receiptId"] == da["receiptId"]
    assert [c["id"] for c in lookup["choices"]] == ["o1"]
    assert polls.public_summary(qid)["validCount"] == 1


def test_unknown_receipt_only_queries_and_never_issues_identity(world):
    qid = open_single(world)
    before = db.q1("SELECT COUNT(*) AS c FROM poll_identities WHERE poll_id=?", (qid,))["c"]
    anon = TestClient(world["app"])
    r = anon.post(f"/api/polls/{qid}/receipt", json={"token": "pa_" + "0" * 32})
    assert r.status_code == 404
    assert "不会发放新身份" in r.json()["detail"]
    after = db.q1("SELECT COUNT(*) AS c FROM poll_identities WHERE poll_id=?", (qid,))["c"]
    assert before == after  # lookup created nothing

    # A valid issued token whose owner has not answered -> "no receipt yet".
    tok = claim_tokens(world, qid, [7])[7]
    r = anon.post(f"/api/polls/{qid}/receipt", json={"token": tok})
    assert r.status_code == 404 and "尚未提交答案" in r.json()["detail"]
    assert db.q1("SELECT COUNT(*) AS c FROM poll_answers WHERE poll_id=?", (qid,))["c"] == 0


# ============================================================ threshold gate
def test_fewer_than_five_answers_hides_distribution_then_publishes(world):
    qid = open_single(world)
    tokens = claim_tokens(world, qid, range(6))
    for i in range(4):
        polls.submit_answer(qid, tokens[i], ["o1" if i % 2 == 0 else "o2"], at=T0 + i)
    s = polls.public_summary(qid, at=T0 + 10)
    assert s["validCount"] == 4 and s["published"] is False
    assert s["distribution"] is None
    # Counts of people are still shown; option counts are not.
    assert s["rosterSize"] == 20 and s["unansweredCount"] == 16

    # Closing while still below threshold -> "insufficient", no distribution.
    closed = polls.close_poll(qid, world["host_id"], at=T0 + 120)
    assert closed["status"] == "CLOSED" and closed["published"] is False
    assert closed["publishReason"] == "below_threshold" and closed["distribution"] is None
    # Real answers are retained and the controlled channel can still total them.
    assert polls.internal_totals(qid)["answererCount"] == 4


def test_deadline_auto_closes_and_blocks_new_slots(world):
    qid = open_single(world, at=T0, window=10)
    tokens = claim_tokens(world, qid, range(6))
    for i in range(5):
        polls.submit_answer(qid, tokens[i], ["o1"], at=T0 + 1 + i)
    # Reading at/after the deadline auto-finalizes.
    s = polls.public_summary(qid, at=T0 + 10)
    assert s["status"] == "CLOSED" and s["phase"] == "FINAL" and s["published"] is True
    # A fresh (unused) token cannot submit after the window.
    with pytest.raises(state.Err) as ei:
        polls.submit_answer(qid, tokens[5], ["o2"], at=T0 + 11)
    assert ei.value.status == 409


# ============================================================ edit / withdraw / reopen
def test_draft_option_edit_then_open_freezes_text(world):
    app, host = world["app"], world["host"]
    r = host.post("/api/polls", json={
        "title": "草稿题", "kind": "SINGLE",
        "options": [{"text": "原措辞A"}, {"text": "原措辞B"}], "openNow": False})
    assert r.status_code == 200
    qid = r.json()["data"]["pollId"]
    # Edit option wording while still a draft.
    r = host.patch(f"/api/polls/{qid}", json={
        "options": [{"text": "改文A"}, {"text": "改文B"}]})
    assert r.status_code == 200
    assert [o["text"] for o in r.json()["data"]["options"]] == ["改文A", "改文B"]
    # Open -> roster frozen and options locked.
    r = host.post(f"/api/polls/{qid}/open")
    assert r.status_code == 200 and r.json()["data"]["status"] == "OPEN"
    r = host.patch(f"/api/polls/{qid}", json={"title": "开题后想改"})
    assert r.status_code == 409  # frozen after open


def test_withdraw_reopen_new_qid_qualification_and_tokens(world):
    q1 = open_single(world, title="原题措辞",
                      options=[{"text": "赞成旧文"}, {"text": "反对旧文"}])
    tokens = claim_tokens(world, q1, range(3))
    polls.submit_answer(q1, tokens[0], ["o1"], at=T0 + 10)
    polls.submit_answer(q1, tokens[1], ["o2"], at=T0 + 11)

    # Host withdraws -> collection stops; retained restricted record keeps totals/text.
    w = world["host"].post(f"/api/polls/{q1}/withdraw")
    assert w.status_code == 200
    wd = w.json()["data"]
    assert wd["status"] == "WITHDRAWN"
    assert wd["restrictedRecord"]["receivedCount"] == 2
    assert [(o["text"], o["count"]) for o in wd["restrictedRecord"]["options"]] == [
        ("赞成旧文", 1), ("反对旧文", 1)]
    anon = TestClient(world["app"])
    r = anon.post(f"/api/polls/{q1}/answer", json={"token": tokens[0], "choices": ["o1"]})
    # Replay of an existing accepted slot still returns the receipt; a NEW slot is blocked.
    assert r.status_code == 200 and r.json()["data"]["replayed"] is True
    unused = claim_tokens(world, q1, [5])[5]
    r = anon.post(f"/api/polls/{q1}/answer", json={"token": unused, "choices": ["o1"]})
    assert r.status_code == 409

    # Reopen with edited option text -> brand-new question, new seq, new roster/tokens.
    r = world["host"].post(f"/api/polls/{q1}/reopen", json={
        "title": "重开题（选项改文）",
        "options": [{"text": "赞成新文"}, {"text": "反对新文"}]})
    assert r.status_code == 200, r.text
    q2 = r.json()["data"]["pollId"]
    assert q2 != q1 and r.json()["data"]["seq"] == 2
    assert r.json()["data"]["reopenOf"] == q1
    assert r.json()["data"]["rosterSize"] == 20

    # Same account gets a DIFFERENT token for the new question.
    m0 = world["members"][0]["client"]
    t_q2 = m0.post(f"/api/polls/{q2}/identity").json()["data"]["token"]
    assert t_q2 != tokens[0]
    # Old random number cannot continue voting on the new question.
    r = anon.post(f"/api/polls/{q2}/answer", json={"token": tokens[0], "choices": ["o1"]})
    assert r.status_code == 403
    # New token works; new question starts from zero.
    r = anon.post(f"/api/polls/{q2}/answer", json={"token": t_q2, "choices": ["o1"]})
    assert r.status_code == 200
    assert polls.public_summary(q2)["validCount"] == 1
    # Old record is untouched and still carries the OLD wording/counts.
    old_host = polls.host_detail(q1, world["host_id"])
    assert [(o["text"], o["count"]) for o in old_host["restrictedRecord"]["options"]] == [
        ("赞成旧文", 1), ("反对旧文", 1)]


# ============================================================ removed member
def test_removed_member_can_still_answer_with_issued_token(world):
    qid = open_single(world)
    m2 = world["members"][2]
    tok = m2["client"].post(f"/api/polls/{qid}/identity").json()["data"]["token"]
    # Host removes this member: their meeting session is revoked (existing rule).
    rr = world["host"].post(f"/api/members/{m2['pid']}/revoke")
    assert rr.status_code == 200
    assert m2["client"].get("/api/me").status_code == 401
    # Material access is gone too.
    deck = world["host"].post("/api/decks/simulated").json()["data"]["id"]
    assert m2["client"].get(f"/api/decks/{deck}").status_code in (401, 403)
    # But the answer end only needs the random token: the removed member still submits.
    anon = TestClient(world["app"])  # deliberately no meeting cookie
    r = anon.post(f"/api/polls/{qid}/answer", json={"token": tok, "choices": ["o1"]})
    assert r.status_code == 200, r.text
    receipt = r.json()["data"]
    assert receipt["choices"] == [{"id": "o1", "text": "赞成"}]
    # Their dead cookie can no longer call the identity end.
    assert m2["client"].post(f"/api/polls/{qid}/identity").status_code == 401
    # The answer was counted exactly once.
    assert polls.public_summary(qid)["validCount"] == 1


def test_meeting_end_closes_open_polls(world):
    qid = open_single(world)
    r = world["host"].post("/api/meeting/end")
    assert r.status_code == 200
    pub = TestClient(world["app"]).get(f"/api/polls/{qid}/public-summary").json()["data"]
    assert pub["status"] == "CLOSED"
    # Host session is revoked as before.
    assert world["host"].get("/api/me").status_code == 401


# ============================================================ anonymity boundary
def test_no_business_response_maps_identity_to_answer(world):
    qid = open_single(world)
    tokens = claim_tokens(world, qid, range(8))
    for i in range(8):
        polls.submit_answer(qid, tokens[i], ["o1" if i < 5 else "o2"], at=T0 + 30 + i)

    token_set = set(tokens.values())
    anon = TestClient(world["app"])

    def assert_no_token_blob(label, payload):
        blob = json.dumps(payload, ensure_ascii=False, default=str)
        for tk in token_set:
            assert tk not in blob, f"{label} leaked an acceptance token"
        for banned in ("user_id", "userId"):
            assert banned not in blob, f"{label} exposed {banned}"

    # Host list + host detail + public summary + member list (other members).
    host_list = world["host"].get("/api/polls").json()["data"]
    assert_no_token_blob("host list", host_list)
    host_one = world["host"].get(f"/api/polls/{qid}/host").json()["data"]
    assert_no_token_blob("host detail", host_one)
    pub = anon.get(f"/api/polls/{qid}/public-summary").json()["data"]
    assert_no_token_blob("public summary", pub)
    other_member = world["members"][10]["client"]
    mem_list = other_member.get("/api/polls").json()["data"]
    assert_no_token_blob("member list", mem_list)

    # The controlled totals channel is aggregate-only even with the key.
    totals = anon.get(f"/api/polls/{qid}/internal/totals",
                      headers={"X-Internal-Key": DEFAULT_INTERNAL_KEY}).json()["data"]
    assert_no_token_blob("internal totals", totals)

    # There is no answer-listing endpoint on the ordinary API.
    assert anon.get(f"/api/polls/{qid}/answers").status_code == 404
    assert world["host"].get(f"/api/polls/{qid}/answers").status_code == 404

    # The answer table itself has no account column.
    cols = {r["name"] for r in db.q(f"PRAGMA table_info(poll_answers)")}
    assert "user_id" not in cols and "name" not in cols and "account" not in cols
    # The identity table is the only place the mapping lives, and it is not
    # serialized by any poll response above.
    id_cols = {r["name"] for r in db.q("PRAGMA table_info(poll_identities)")}
    assert {"user_id", "token"} <= id_cols


def test_participant_cannot_manage_poll(world):
    qid = open_single(world)
    cl = world["members"][0]["client"]
    assert cl.post("/api/polls", json={"title": "x", "kind": "SINGLE",
                                       "options": ["a", "b"]}).status_code == 403
    assert cl.post(f"/api/polls/{qid}/close").status_code == 403
    assert cl.post(f"/api/polls/{qid}/withdraw").status_code == 403
    assert cl.post(f"/api/polls/{qid}/reopen", json={}).status_code == 403
    assert cl.get(f"/api/polls/{qid}/host").status_code == 403
