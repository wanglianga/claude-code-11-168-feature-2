"""Anonymous in-meeting questionnaire domain rules.

Privacy architecture (the "two separated ends" the task requires):

* Identity end — ``poll_identities``. At 开题 (open) the qualified roster is
  frozen to the participants who were ADMITTED at that instant. Each gets one
  per-question random acceptance identity (``token``). This table maps the real
  account (``user_id``) to the token and records whether the member fetched it
  (``claimed_at``) — it NEVER stores choices. The token is only revealed to
  that same account via the cookie-authenticated identity endpoint.
* Answer end — ``poll_answers``. Stores ONLY the random token + choices (plus
  receipt metadata). There is deliberately no ``user_id``/name/account column.
  The answer endpoint authenticates the bearer token alone (no meeting session),
  which is why a member removed after 开题 can still submit with the token they
  already hold even though their meeting cookie was revoked.

The token is the conceptual join between the two tables (a raw database
administrator could collude — out of scope per the task). What we guarantee is
the APPLICATION/API boundary: no ordinary host or business response ever
serializes the token↔user mapping or answer rows; host aggregates are
threshold-gated; a separate keyed controlled-backend endpoint returns totals
only, with no identity mapping.

Disclosure protocol shipped here: LIVE revision protocol. Once at least
``threshold`` (default 5) valid answers exist, the current whole-meeting summary
is published and a new appended version is recorded on every later answer; the
last version is marked FINAL when the window closes. Below the threshold no
option counts are published to any ordinary view (the controlled totals
endpoint is the sole exception). Unanswered roster slots are never counted as
oppose/abstain.
"""
import json
import secrets
import sqlite3

from . import db, events
from .state_helpers import Err, now, uid

DEFAULT_WINDOW_SECONDS = 120
DEFAULT_THRESHOLD = 5
MIN_OPTIONS = 2
MAX_OPTIONS = 10
MAX_OPTION_TEXT = 60
MAX_TITLE = 120

STATUS_DRAFT = "DRAFT"
STATUS_OPEN = "OPEN"
STATUS_CLOSED = "CLOSED"
STATUS_WITHDRAWN = "WITHDRAWN"

KIND_SINGLE = "SINGLE"
KIND_MULTI = "MULTI"

# Shown on the create/open surface so the boundary is explained BEFORE 开题.
BOUNDARY_NOTICE = (
    "本题资格在开题瞬间固定为当时已获准入场的参会成员（默认 120 秒收题窗口）："
    "开题后新加入或仍在等待区的成员不能作答；开题后被主持人移出的成员，"
    "仍保留本题原资格——若已领取随机受理号，可凭受理号在独立匿名答案页提交，"
    "但会失去资料等其他会议访问。答案端只存随机受理号与选择，不收账号姓名；"
    "首次受理后不可改选；同号重放只返回同一份收据、不重复计人。"
    "达到至少 5 份有效答后会中公开当前全会汇总并随新答修订；不足 5 份不公布选项数，"
    "截止仍不足则只显示人数不足。匿名不抵抗平台两端管理员串通，"
    "聚合统计也不保证绝不可能被逻辑推断出个人。"
)


# --------------------------------------------------------------------------- time
def _resolve(at: float | None) -> float:
    return float(at) if at is not None else now()


def _emit(mid: str, type_: str, payload: dict) -> None:
    events.publish(mid, type_, payload)


# --------------------------------------------------------------------- options
def normalize_options(raw) -> list[dict]:
    """Accept [str, ...] or [{'text': ...}, ...]; assign stable ids o1..oN."""
    if not isinstance(raw, list) or not (MIN_OPTIONS <= len(raw) <= MAX_OPTIONS):
        raise Err(400, f"选项数量必须在 {MIN_OPTIONS}-{MAX_OPTIONS} 个之间")
    out: list[dict] = []
    seen: set[str] = set()
    for i, item in enumerate(raw, start=1):
        if isinstance(item, str):
            text = item
        elif isinstance(item, dict):
            text = item.get("text", "")
        else:
            raise Err(400, "选项格式无效")
        text = str(text or "").strip()[:MAX_OPTION_TEXT]
        if not text:
            raise Err(400, f"第 {i} 个选项文案为空")
        if text in seen:
            raise Err(400, f"选项文案重复：{text}")
        seen.add(text)
        out.append({"id": f"o{i}", "text": text})
    return out


def _options(poll) -> list[dict]:
    return json.loads(poll["options_json"])


def _validate_choices(kind: str, raw, option_ids: list[str]) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise Err(400, "请至少选择一个选项")
    chosen: list[str] = []
    for c in raw:
        cid = str(c)
        if cid not in option_ids:
            raise Err(400, f"选项 {cid} 不属于本题")
        if cid not in chosen:
            chosen.append(cid)
    if kind == KIND_SINGLE and len(chosen) != 1:
        raise Err(400, "单选题只能选择一个选项")
    if kind == KIND_MULTI and not (1 <= len(chosen) <= len(option_ids)):
        raise Err(400, "多选题选择数量无效")
    return chosen


def _pct(count: int, total: int) -> float:
    return round(count * 100.0 / total, 1) if total else 0.0


# --------------------------------------------------------------------- lookup
def _get(qid: str):
    p = db.q1("SELECT * FROM polls WHERE id=?", (qid,))
    if p is None:
        raise Err(404, "问卷不存在")
    return p


def _meeting(mid: str):
    m = db.q1("SELECT * FROM meetings WHERE id=?", (mid,))
    if m is None:
        raise Err(404, "会议不存在")
    return m


def _require_host(poll, host_uid: str) -> None:
    m = _meeting(poll["meeting_id"])
    if m["host_id"] != host_uid:
        raise Err(403, "只有主持人可以管理该问卷")


def _new_token() -> str:
    return "pa_" + secrets.token_hex(16)


# --------------------------------------------------------------------- roster
def _freeze_roster(mid: str, qid: str, t: float) -> int:
    """Snapshot the qualified participants at open: ADMITTED PARTICIPANTs.

    The host organizes the poll and is not part of the measured member roster.
    Removing a member AFTER this point does not delete their identity row, so
    their original qualification survives for this question.
    """
    users = db.q(
        "SELECT id FROM users WHERE meeting_id=? AND role='PARTICIPANT' "
        "AND status='ADMITTED' ORDER BY joined_at, id",
        (mid,),
    )
    for slot, u in enumerate(users, start=1):
        db.ex(
            "INSERT INTO poll_identities (id,poll_id,meeting_id,user_id,token,slot,"
            "claimed_at,created_at) VALUES (?,?,?,?,?,?,NULL,?)",
            (uid("pi"), qid, mid, u["id"], _new_token(), slot, t),
        )
    return len(users)


def _claimed_count(qid: str) -> int:
    return db.q1(
        "SELECT COUNT(*) AS c FROM poll_identities WHERE poll_id=? AND claimed_at IS NOT NULL",
        (qid,),
    )["c"]


# --------------------------------------------------------------------- tally
def _tally(poll) -> tuple[dict[str, int], int, int]:
    """Return (per-option selection counts, total selections, answerer count).

    For SINGLE, selection total == answerer count. For MULTI the selection total
    can exceed the answerer count (one person may pick several options).
    """
    opts = _options(poll)
    counts = {o["id"]: 0 for o in opts}
    selection_total = 0
    rows = db.q("SELECT choices_json FROM poll_answers WHERE poll_id=?", (poll["id"],))
    for r in rows:
        for cid in json.loads(r["choices_json"]):
            if cid in counts:
                counts[cid] += 1
                selection_total += 1
    answerers = len(rows)
    return counts, selection_total, answerers


def _version_dict(row, opts: list[dict]) -> dict:
    counts = json.loads(row["counts_json"])
    return {
        "version": row["version"],
        "at": row["at"],
        "phase": row["phase"],
        "validCount": row["valid_count"],
        "unansweredCount": row["unanswered_count"],
        "selectionTotal": row["selection_total"],
        "counts": {o["id"]: counts.get(o["id"], 0) for o in opts},
    }


# ------------------------------------------------------------------ summaries
def summary_dict(poll, at: float | None = None) -> dict:
    """Role-neutral public/current summary.

    Counts (roster/valid/unanswered) are always present; option distributions are
    gated by the threshold and by poll status. This payload never contains
    tokens, user ids or answer rows.
    """
    t = _resolve(at)
    poll = _auto_close_if_due(poll, t)
    opts = _options(poll)
    counts, selection_total, valid = _tally(poll)
    roster = int(poll["roster_size"])
    unanswered = max(0, roster - valid)
    threshold = int(poll["threshold"])
    threshold_met = valid >= threshold

    status = poll["status"]
    if status == STATUS_WITHDRAWN:
        published, reason = False, "withdrawn"
    elif status == STATUS_DRAFT:
        published, reason = False, "draft"
    elif not threshold_met:
        published, reason = False, "below_threshold"
    else:
        published, reason = True, None

    phase = {
        STATUS_OPEN: "CURRENT",
        STATUS_CLOSED: "FINAL",
        STATUS_WITHDRAWN: "WITHDRAWN",
        STATUS_DRAFT: "DRAFT",
    }[status]

    distribution = None
    if published:
        if poll["kind"] == KIND_SINGLE:
            distribution = {
                "kind": KIND_SINGLE,
                "percentBasis": "valid_answers",
                "options": [
                    {"id": o["id"], "text": o["text"], "count": counts[o["id"]],
                     "percent": _pct(counts[o["id"]], valid)}
                    for o in opts
                ],
                "answererCount": valid,
                "selectionTotal": valid,
            }
        else:
            # Multi-choice: each option's percent is share of ANSWERERS who
            # picked it; the values are intentionally NOT forced to sum to 100.
            distribution = {
                "kind": KIND_MULTI,
                "percentBasis": "answerers",
                "options": [
                    {"id": o["id"], "text": o["text"], "count": counts[o["id"]],
                     "percentOfAnswerers": _pct(counts[o["id"]], valid)}
                    for o in opts
                ],
                "answererCount": valid,
                "selectionTotal": selection_total,
                "note": "多选各项比例按答卷人数计算，合计可超过 100%；不做凑 100% 归一。",
            }

    vrows = db.q("SELECT * FROM poll_versions WHERE poll_id=? ORDER BY version", (poll["id"],))
    versions = [_version_dict(r, opts) for r in vrows]
    updated_at = versions[-1]["at"] if versions else poll["opens_at"]

    return {
        "pollId": poll["id"],
        "seq": poll["seq"],
        "meetingId": poll["meeting_id"],
        "title": poll["title"],
        "kind": poll["kind"],
        "protocol": poll["protocol"],
        "status": status,
        "phase": phase,
        "options": opts,
        "threshold": threshold,
        "windowSeconds": int(poll["window_seconds"]),
        "opensAt": poll["opens_at"],
        "deadlineAt": poll["deadline_at"],
        "closesAt": poll["closes_at"],
        "withdrawnAt": poll["withdrawn_at"],
        "serverTime": t,
        "rosterSize": roster,
        "validCount": valid,
        "unansweredCount": unanswered,
        "claimedCount": _claimed_count(poll["id"]),
        "thresholdMet": threshold_met,
        "published": published,
        "publishReason": reason,
        "distribution": distribution,
        "version": int(poll["version"]),
        "earliestAvailableAt": poll["earliest_result_at"],
        "revisionCount": int(poll["revision_count"]),
        "updatedAt": updated_at,
        "versions": versions,
        "boundaryNotice": BOUNDARY_NOTICE,
    }


def public_summary(qid: str, at: float | None = None) -> dict:
    """Unauthenticated (qid is the capability) role-neutral public summary."""
    return summary_dict(_get(qid), at)


def host_detail(qid: str, host_uid: str, at: float | None = None) -> dict:
    poll = _get(qid)
    _require_host(poll, host_uid)
    data = summary_dict(poll, at)
    data["viewerRole"] = "HOST"
    data["createdBy"] = poll["created_by"]
    data["reopenOf"] = poll["reopen_of"]
    data["canManage"] = True
    # Participation counts only — never the token/user mapping.
    data["identityCount"] = int(poll["roster_size"])
    if poll["status"] == STATUS_WITHDRAWN:
        # Retained RESTRICTED record for a withdrawn question: the received total
        # and aggregate tally survive (real answers are never deleted), but it is
        # only served to the host management surface / controlled totals endpoint.
        counts, selection_total, valid = _tally(poll)
        data["restrictedRecord"] = {
            "receivedCount": valid,
            "selectionTotal": selection_total,
            "options": [
                {"id": o["id"], "text": o["text"], "count": counts[o["id"]]}
                for o in _options(poll)
            ],
            "withdrawnAt": poll["withdrawn_at"],
            "note": "撤题保留的受限记录：仅聚合总数，不含身份-答案映射；真实已收答案未删除。",
        }
    return data


def list_host(mid: str, host_uid: str) -> list[dict]:
    _meeting(mid)
    rows = db.q("SELECT * FROM polls WHERE meeting_id=? ORDER BY seq DESC", (mid,))
    return [host_detail(p["id"], host_uid) for p in rows]


def list_member(mid: str, user_id: str) -> list[dict]:
    rows = db.q("SELECT * FROM polls WHERE meeting_id=? ORDER BY seq ASC", (mid,))
    out = []
    for p in rows:
        data = summary_dict(p)
        ident = db.q1(
            "SELECT claimed_at FROM poll_identities WHERE poll_id=? AND user_id=?",
            (p["id"], user_id),
        )
        data["myIdentityExists"] = ident is not None
        data["myClaimed"] = bool(ident is not None and ident["claimed_at"] is not None)
        mine = db.q1(
            "SELECT a.id FROM poll_answers a "
            "JOIN poll_identities i ON i.poll_id = a.poll_id AND i.token = a.token "
            "WHERE a.poll_id=? AND i.user_id=?",
            (p["id"], user_id),
        )
        data["myAnswered"] = mine is not None
        data["myReceiptId"] = mine["id"] if mine else None
        data["viewerRole"] = "PARTICIPANT"
        out.append(data)
    return out


def internal_totals(qid: str) -> dict:
    """Controlled-backend audit totals: counts ONLY, no identity/answer mapping."""
    poll = _get(qid)
    counts, selection_total, valid = _tally(poll)
    identity_rows = db.q1(
        "SELECT COUNT(*) AS c FROM poll_identities WHERE poll_id=?", (qid,)
    )["c"]
    return {
        "pollId": qid,
        "meetingId": poll["meeting_id"],
        "title": poll["title"],
        "kind": poll["kind"],
        "status": poll["status"],
        "rosterSize": int(poll["roster_size"]),
        "identityRows": int(identity_rows),
        "answererCount": valid,
        "selectionTotal": selection_total,
        "optionCounts": [
            {"optionId": o["id"], "text": o["text"], "count": counts[o["id"]]}
            for o in _options(poll)
        ],
        "mappingExposed": False,
        "note": "受控后台总数核对：只有聚合总数，不返回受理号、账号或任何个人答案映射。",
    }


# ------------------------------------------------------------------ lifecycle
def _insert_poll(mid: str, host_uid: str, title: str, kind: str, options: list[dict],
                  window_seconds: int, threshold: int, status: str, t: float,
                  reopen_of: str | None = None) -> dict:
    seq_row = db.q1("SELECT COALESCE(MAX(seq),0) AS s FROM polls WHERE meeting_id=?", (mid,))
    seq = int(seq_row["s"]) + 1
    pid = uid("p")
    if status == STATUS_OPEN:
        opens_at, deadline_at = t, t + float(window_seconds)
    else:
        opens_at, deadline_at = 0.0, 0.0
    db.ex(
        "INSERT INTO polls (id,meeting_id,seq,title,kind,options_json,protocol,threshold,"
        "window_seconds,status,roster_size,opens_at,deadline_at,closes_at,withdrawn_at,"
        "created_by,reopen_of,version,revision_count,created_at) "
        "VALUES (?,?,?,?,?,?,'LIVE',?,?,?,0,?,?,NULL,NULL,?,?,0,0,?)",
        (pid, mid, seq, title, kind, json.dumps(options, ensure_ascii=False),
         threshold, window_seconds, status, opens_at, deadline_at,
         host_uid, reopen_of, t),
    )
    roster = 0
    if status == STATUS_OPEN:
        roster = _freeze_roster(mid, pid, t)
        db.ex("UPDATE polls SET roster_size=? WHERE id=?", (roster, pid))
    db.commit()
    _emit(mid, "poll_changed", {"pollId": pid, "seq": seq, "status": status,
                               "rosterSize": roster, "reopenOf": reopen_of})
    return {"id": pid, "seq": seq, "rosterSize": roster}


def create_poll(mid: str, host_uid: str, title: str, kind: str, options_raw,
                 window_seconds: int = DEFAULT_WINDOW_SECONDS,
                 threshold: int = DEFAULT_THRESHOLD,
                 open_now: bool = True, at: float | None = None) -> dict:
    m = _meeting(mid)
    _require_host_on_meeting(m, host_uid)
    title = (title or "").strip()[:MAX_TITLE] or "未命名匿名问卷"
    if kind not in (KIND_SINGLE, KIND_MULTI):
        raise Err(400, "kind 必须是 SINGLE 或 MULTI")
    try:
        window_seconds = int(window_seconds)
        threshold = int(threshold)
    except (TypeError, ValueError):
        raise Err(400, "窗口/阈值参数无效")
    if not (10 <= window_seconds <= 3600):
        raise Err(400, "收题窗口需在 10-3600 秒之间")
    if not (1 <= threshold <= 100):
        raise Err(400, "发布阈值需在 1-100 之间")
    opts = normalize_options(options_raw)
    t = _resolve(at)
    status = STATUS_OPEN if open_now else STATUS_DRAFT
    info = _insert_poll(mid, host_uid, title, kind, opts, window_seconds, threshold,
                        status, t)
    return host_detail(info["id"], host_uid, t)


def _require_host_on_meeting(m, host_uid: str) -> None:
    if m["host_id"] != host_uid:
        raise Err(403, "只有主持人可以管理问卷")


def update_draft(qid: str, host_uid: str, *, title=None, kind=None, options_raw=None,
                 window_seconds=None, threshold=None) -> dict:
    poll = _get(qid)
    _require_host(poll, host_uid)
    if poll["status"] != STATUS_DRAFT:
        raise Err(409, "开题后题目与选项已冻结；如需改文请撤题后重开（生成新题号与新资格）")
    new_title = poll["title"]
    new_kind = poll["kind"]
    new_opts = _options(poll)
    new_window = int(poll["window_seconds"])
    new_threshold = int(poll["threshold"])
    if title is not None:
        new_title = (str(title) or "").strip()[:MAX_TITLE] or new_title
    if kind is not None:
        if kind not in (KIND_SINGLE, KIND_MULTI):
            raise Err(400, "kind 必须是 SINGLE 或 MULTI")
        new_kind = kind
    if options_raw is not None:
        new_opts = normalize_options(options_raw)
    if window_seconds is not None:
        new_window = int(window_seconds)
        if not (10 <= new_window <= 3600):
            raise Err(400, "收题窗口需在 10-3600 秒之间")
    if threshold is not None:
        new_threshold = int(threshold)
        if not (1 <= new_threshold <= 100):
            raise Err(400, "发布阈值需在 1-100 之间")
    db.ex("UPDATE polls SET title=?, kind=?, options_json=?, window_seconds=?, threshold=? "
          "WHERE id=?",
          (new_title, new_kind, json.dumps(new_opts, ensure_ascii=False),
           new_window, new_threshold, qid))
    db.commit()
    _emit(poll["meeting_id"], "poll_changed", {"pollId": qid, "status": STATUS_DRAFT})
    return host_detail(qid, host_uid)


def open_draft(qid: str, host_uid: str, at: float | None = None) -> dict:
    poll = _get(qid)
    _require_host(poll, host_uid)
    if poll["status"] != STATUS_DRAFT:
        raise Err(409, "只有草稿可以开题")
    t = _resolve(at)
    roster = _freeze_roster(poll["meeting_id"], qid, t)
    db.ex("UPDATE polls SET status=?, opens_at=?, deadline_at=?, roster_size=? WHERE id=?",
          (STATUS_OPEN, t, t + float(poll["window_seconds"]), roster, qid))
    db.commit()
    _emit(poll["meeting_id"], "poll_changed",
          {"pollId": qid, "status": STATUS_OPEN, "rosterSize": roster})
    return host_detail(qid, host_uid, t)


def _finalize_version(poll, t: float, phase: str = "FINAL") -> None:
    if int(poll["version"]) > 0:
        db.ex("UPDATE poll_versions SET phase=? WHERE poll_id=? AND version=?",
              (phase, poll["id"], poll["version"]))


def _auto_close_if_due(poll, t: float):
    if poll["status"] == STATUS_OPEN and t >= float(poll["deadline_at"]):
        db.ex("UPDATE polls SET status=?, closes_at=?, final_at=? WHERE id=?",
              (STATUS_CLOSED, t, t, poll["id"]))
        _finalize_version(poll, t, "FINAL")
        db.commit()
        _emit(poll["meeting_id"], "poll_closed", {"pollId": poll["id"], "reason": "deadline"})
        return _get(poll["id"])
    return poll


def close_poll(qid: str, host_uid: str | None = None, at: float | None = None,
               reason: str = "host") -> dict:
    poll = _get(qid)
    if host_uid is not None:
        _require_host(poll, host_uid)
    if poll["status"] == STATUS_DRAFT:
        raise Err(409, "草稿尚未开题，不能收题")
    if poll["status"] == STATUS_WITHDRAWN:
        raise Err(409, "该问卷已撤题，不能再收题")
    if poll["status"] == STATUS_CLOSED:
        return host_detail(qid, host_uid) if host_uid is not None else summary_dict(poll)
    t = _resolve(at)
    db.ex("UPDATE polls SET status=?, closes_at=?, final_at=? WHERE id=?",
          (STATUS_CLOSED, t, t, qid))
    _finalize_version(poll, t, "FINAL")
    db.commit()
    _emit(poll["meeting_id"], "poll_closed", {"pollId": qid, "reason": reason})
    return host_detail(qid, host_uid, t) if host_uid is not None else summary_dict(_get(qid), t)


def withdraw_poll(qid: str, host_uid: str, at: float | None = None) -> dict:
    poll = _get(qid)
    _require_host(poll, host_uid)
    if poll["status"] == STATUS_WITHDRAWN:
        return host_detail(qid, host_uid, at)
    if poll["status"] == STATUS_DRAFT:
        raise Err(409, "草稿尚未开题，无需撤题；可直接删除/忽略")
    if poll["status"] == STATUS_CLOSED:
        raise Err(409, "问卷已正常收题结束；如需重开请新建或对撤题记录操作")
    t = _resolve(at)
    db.ex("UPDATE polls SET status=?, withdrawn_at=? WHERE id=?",
          (STATUS_WITHDRAWN, t, qid))
    db.commit()
    _emit(poll["meeting_id"], "poll_withdrawn",
          {"pollId": qid, "receivedCount": _tally(_get(qid))[2]})
    return host_detail(qid, host_uid, t)


def reopen_poll(qid: str, host_uid: str, overrides: dict | None = None,
                at: float | None = None) -> dict:
    """Re-run a WITHDRAWN question as a brand-new poll.

    New id, new seq (新题号), a freshly frozen qualification roster (新资格) and
    fresh random tokens. Old tokens are scoped to the old poll and cannot vote on
    the new one. Option wording may be edited via overrides (选项改文) without
    touching the retained old record.
    """
    old = _get(qid)
    _require_host(old, host_uid)
    if old["status"] != STATUS_WITHDRAWN:
        raise Err(409, "只有已撤题的问卷可以重开；其它状态请直接新建问卷")
    overrides = overrides or {}
    title = overrides.get("title") or old["title"]
    kind = overrides.get("kind") or old["kind"]
    options_raw = overrides.get("options") if overrides.get("options") is not None else _options(old)
    window = overrides.get("windowSeconds") or int(old["window_seconds"])
    threshold = overrides.get("threshold") or int(old["threshold"])
    opts = normalize_options(options_raw)
    t = _resolve(at)
    info = _insert_poll(old["meeting_id"], host_uid, str(title), kind, opts,
                        int(window), int(threshold), STATUS_OPEN, t, reopen_of=qid)
    return host_detail(info["id"], host_uid, t)


def close_open_for_meeting(mid: str, at: float | None = None) -> None:
    """Called when a meeting ends: stop every still-open questionnaire."""
    for p in db.q("SELECT id FROM polls WHERE meeting_id=? AND status=?", (mid, STATUS_OPEN)):
        close_poll(p["id"], host_uid=None, at=at, reason="meeting_ended")


# ------------------------------------------------------------- identity end
def claim_identity(qid: str, user_id: str, at: float | None = None) -> dict:
    poll = _get(qid)
    ident = db.q1(
        "SELECT * FROM poll_identities WHERE poll_id=? AND user_id=?", (qid, user_id)
    )
    if ident is None:
        raise Err(403, "你不在本题开题时冻结的合格名单内：开题后新加入、当时仍在等待区，"
                       "或不属于本会议的成员都不能领取本题受理身份")
    t = _resolve(at)
    if ident["claimed_at"] is None:
        db.ex("UPDATE poll_identities SET claimed_at=? WHERE id=?", (t, ident["id"]))
        db.commit()
        ident = db.q1("SELECT * FROM poll_identities WHERE id=?", (ident["id"],))
    return {
        "pollId": qid,
        "token": ident["token"],
        "slot": ident["slot"],
        "claimedAt": ident["claimed_at"],
        "title": poll["title"],
        "kind": poll["kind"],
        "options": _options(poll),
        "boundaryNotice": BOUNDARY_NOTICE,
    }


# --------------------------------------------------------------- answer end
def _receipt(poll, ans, replayed: bool) -> dict:
    opts = {o["id"]: o["text"] for o in _options(poll)}
    choices = json.loads(ans["choices_json"])
    return {
        "receiptId": ans["id"],
        "pollId": poll["id"],
        "acceptedAt": ans["submitted_at"],
        "choices": [{"id": cid, "text": opts.get(cid, cid)} for cid in choices],
        "replayed": bool(replayed),
        "versionAfter": int(ans["version_after"]),
    }


def submit_answer(qid: str, token: str, choices_raw, at: float | None = None) -> dict:
    poll = _get(qid)
    t = _resolve(at)
    poll = _auto_close_if_due(poll, t)
    token = (token or "").strip()
    if not token:
        raise Err(400, "缺少随机受理号")
    ident = db.q1("SELECT * FROM poll_identities WHERE poll_id=? AND token=?", (qid, token))
    if ident is None:
        raise Err(403, "受理号无效或不属于本题：答案端只接受开题时发给本题合格成员的随机受理号")
    option_ids = [o["id"] for o in _options(poll)]
    choices = _validate_choices(poll["kind"], choices_raw, option_ids)
    sig = json.dumps(sorted(choices), ensure_ascii=False)

    existing = db.q1("SELECT * FROM poll_answers WHERE poll_id=? AND token=?", (qid, token))
    if existing is not None:
        if existing["choice_sig"] == sig:
            # Two windows / repeated submit with the same number: same receipt,
            # no second row, no recount — even if the window has since closed.
            return _receipt(poll, existing, replayed=True)
        raise Err(409, "首次受理后不能改选：你的选择已在首次受理时锁定；同号重放只返回原收据")

    # A brand-new slot may only be filled while the question is collecting.
    if poll["status"] != STATUS_OPEN:
        msg = {
            STATUS_CLOSED: "收题已截止（120 秒窗口结束或主持已收题），不再接受新答案",
            STATUS_WITHDRAWN: "该题已被主持人撤题，已停止新收",
            STATUS_DRAFT: "问卷尚未开题",
        }[poll["status"]]
        raise Err(409, msg)

    aid = uid("rcpt")
    try:
        db.ex(
            "INSERT INTO poll_answers (id,poll_id,token,choices_json,choice_sig,"
            "submitted_at,version_after) VALUES (?,?,?,?,?,?,0)",
            (aid, qid, token, json.dumps(choices, ensure_ascii=False), sig, t),
        )
    except sqlite3.IntegrityError:
        # Hard race safety on UNIQUE(poll_id, token): another request won the slot.
        db.rollback() if hasattr(db, "rollback") else None
        existing = db.q1("SELECT * FROM poll_answers WHERE poll_id=? AND token=?", (qid, token))
        if existing is not None and existing["choice_sig"] == sig:
            return _receipt(poll, existing, replayed=True)
        raise Err(409, "首次受理后不能改选：你的选择已在首次受理时锁定")

    _counts, _total, valid = _tally(poll)
    version_after = 0
    if valid >= int(poll["threshold"]):
        if int(poll["version"]) == 0:
            version, revision, earliest = 1, 0, t
        else:
            version = int(poll["version"]) + 1
            revision = int(poll["revision_count"]) + 1
            earliest = poll["earliest_result_at"]
        counts, selection_total, _ = _tally(poll)
        db.ex(
            "INSERT INTO poll_versions (id,poll_id,version,at,valid_count,unanswered_count,"
            "selection_total,counts_json,threshold_met,phase) VALUES (?,?,?,?,?,?,?,?,1,'CURRENT')",
            (uid("pv"), qid, version, t, valid, max(0, int(poll["roster_size"]) - valid),
             selection_total, json.dumps(counts, ensure_ascii=False)),
        )
        db.ex(
            "UPDATE polls SET version=?, revision_count=?, "
            "earliest_result_at=COALESCE(earliest_result_at,?) WHERE id=?",
            (version, revision, t if earliest is None else earliest, qid),
        )
        version_after = version
    db.ex("UPDATE poll_answers SET version_after=? WHERE id=?", (version_after, aid))
    db.commit()
    _emit(poll["meeting_id"], "poll_result",
          {"pollId": qid, "receiptId": aid, "version": version_after, "validCount": valid})
    ans = db.q1("SELECT * FROM poll_answers WHERE id=?", (aid,))
    return _receipt(poll, ans, replayed=False)


def receipt_lookup(qid: str, token: str) -> dict:
    """Query the ORIGINAL receipt by the original token only. Never issues an
    identity and never creates anything."""
    poll = _get(qid)
    token = (token or "").strip()
    if not token:
        raise Err(400, "缺少受理号")
    ident = db.q1("SELECT id FROM poll_identities WHERE poll_id=? AND token=?", (qid, token))
    ans = db.q1("SELECT * FROM poll_answers WHERE poll_id=? AND token=?", (qid, token))
    if ans is None:
        if ident is None:
            raise Err(404, "未知受理号：只能凭原受理号查询原请求/回执；本查询不会发放新身份")
        raise Err(404, "该受理号属于本题但尚未提交答案，暂无回执")
    return _receipt(poll, ans, replayed=False)
