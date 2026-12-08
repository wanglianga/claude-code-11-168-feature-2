import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { PollReceipt, PollSummary } from "../types";
import { PollResultView } from "./PollResultView";

function errText(e: unknown): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : "操作失败";
}

/**
 * Standalone ANSWER END (/anon). It authenticates solely with the per-question
 * random acceptance token in the URL/form — it never reads or sends the meeting
 * account session as a credential. This is the page a member uses after being
 * removed from the meeting (their meeting cookie is revoked) while their original
 * question qualification and issued token remain valid.
 */
export function AnonAnswer() {
  const params = new URLSearchParams(window.location.search);
  const [qid, setQid] = useState(params.get("poll") || "");
  const [token, setToken] = useState(params.get("token") || "");
  const [poll, setPoll] = useState<PollSummary | null>(null);
  const [receipt, setReceipt] = useState<PollReceipt | null>(null);
  const [selection, setSelection] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const pollRef = useRef<PollSummary | null>(null);
  pollRef.current = poll;

  const loadPoll = useCallback(async (id: string) => {
    setLoading(true);
    setError(null);
    try {
      const p = (await api.pollPublicSummary(id.trim())) as PollSummary;
      setPoll(p);
      return p;
    } catch (e) {
      setPoll(null);
      setError(errText(e));
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  const queryReceipt = useCallback(async (id: string, tk: string) => {
    if (!tk.trim()) return;
    try {
      const r = (await api.pollReceipt(id.trim(), tk.trim())) as PollReceipt;
      setReceipt(r);
    } catch (e) {
      setReceipt(null);
      // 404 "not answered yet" is normal; only surface hard errors later on submit.
      if (e instanceof ApiError && e.status !== 404) setError(errText(e));
    }
  }, []);

  // Deep link: ?poll=...&token=... -> load question and restore receipt.
  useEffect(() => {
    if (qid) {
      loadPoll(qid).then((p) => {
        if (p && token) queryReceipt(qid, token);
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openQuestion = async () => {
    if (!qid.trim()) { setError("请输入问卷题号（链接中已自带，或向主持人获取）"); return; }
    setReceipt(null);
    setSelection([]);
    setNotice(null);
    const p = await loadPoll(qid);
    if (p && token.trim()) await queryReceipt(qid, token);
  };

  const toggle = (id: string) => {
    const kind = poll?.kind ?? "SINGLE";
    if (kind === "SINGLE") setSelection([id]);
    else setSelection((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  };

  const submit = async () => {
    if (!qid.trim() || !token.trim()) { setError("需要题号与随机受理号"); return; }
    if (selection.length === 0) { setError("请先选择至少一个选项"); return; }
    setBusy(true);
    setError(null);
    try {
      const r = (await api.submitPollAnswer(qid.trim(), token.trim(), selection)) as PollReceipt;
      setReceipt(r);
      setSelection([]);
      setNotice(r.replayed ? "同号重放：返回的是同一份收据，未重复计人。" : "答案已受理，请保存收据号。");
      const p = await loadPoll(qid);
      if (p) setPoll(p);
    } catch (e) {
      const msg = errText(e);
      setError(msg);
      try {
        const r = await api.pollReceipt(qid.trim(), token.trim());
        setReceipt(r as PollReceipt);
      } catch { /* no prior receipt */ }
      loadPoll(qid);
    } finally {
      setBusy(false);
    }
  };

  const canVote = !!poll && poll.status === "OPEN" && !receipt;

  return (
    <div className="anon-page">
      <div className="anon-card">
        <div className="anon-brand">
          <span className="brand-mark">随会 · 匿名答案端</span>
          <a className="anon-home" href="/">返回入口</a>
        </div>
        <p className="anon-intro">
          这是与会议账号<strong>分离</strong>的答案端：只凭本题随机受理号识别你的受理身份，
          不收取姓名/账号，答案存储只含随机号与选择。受理号在开题时发给合格成员；
          即使你已被移出会议、会议登录失效，只要持有原受理号仍可在此提交本题。
        </p>

        <div className="anon-form-grid">
          <label>
            问卷题号
            <input className="poll-input" value={qid} placeholder="p-xxxxxxxxxxxx"
              onChange={(e) => setQid(e.target.value)} />
          </label>
          <label>
            我的随机受理号
            <input className="poll-input" value={token} placeholder="pa_xxxxxxxx…"
              onChange={(e) => setToken(e.target.value)} />
          </label>
        </div>
        <button className="ghost anon-load-btn" onClick={openQuestion} disabled={loading}>
          {loading ? "加载中…" : "加载题目 / 查询我的回执"}
        </button>

        {error && <div className="error-box poll-error">{error}</div>}
        {notice && <div className="poll-info-text">{notice}</div>}

        {poll && (
          <>
            <div className="anon-question-head">
              <span className={`poll-kind-tag ${poll.kind.toLowerCase()}`}>
                {poll.kind === "SINGLE" ? "单选" : "多选"}
              </span>
              <h2>{poll.title}</h2>
              <span className="poll-seq">第 {poll.seq} 题 · {poll.protocol}</span>
            </div>

            <details className="poll-boundary-details" open>
              <summary>匿名与资格边界</summary>
              <p>{poll.boundaryNotice}</p>
            </details>

            {receipt ? (
              <div className="poll-receipt">
                <div className="poll-receipt-head">
                  <span className="poll-receipt-ok">✓ 受理回执</span>
                  {receipt.replayed && <span className="poll-replay-tag">同号重放 · 同份收据 · 未重复计人</span>}
                </div>
                <div className="poll-receipt-id">回执号 <code>{receipt.receiptId}</code></div>
                <div className="poll-receipt-choices">
                  你的选择（首次受理后不可改选）：
                  {receipt.choices.map((c) => <span className="poll-receipt-choice" key={c.id}>{c.text}</span>)}
                </div>
                <div className="poll-receipt-time">受理时间 {new Date(receipt.acceptedAt * 1000).toLocaleTimeString()}</div>
              </div>
            ) : canVote ? (
              <div className="poll-vote">
                <div className="poll-vote-options">
                  {poll.options.map((o) => {
                    const checked = selection.includes(o.id);
                    return (
                      <label key={o.id} className={`poll-vote-option ${checked ? "checked" : ""}`}>
                        <input type={poll.kind === "SINGLE" ? "radio" : "checkbox"}
                          name="anon-poll" checked={checked} onChange={() => toggle(o.id)} />
                        <span className="poll-vote-mark">{poll.kind === "SINGLE" ? (checked ? "●" : "○") : (checked ? "☑" : "☐")}</span>
                        <span>{o.text}</span>
                      </label>
                    );
                  })}
                </div>
                <button className="primary poll-submit" disabled={busy || selection.length === 0} onClick={submit}>
                  {busy ? "提交中…" : poll.kind === "SINGLE" ? "凭受理号提交答案" : `提交多选答案（已选 ${selection.length} 项）`}
                </button>
                <div className="poll-vote-hint">
                  首次受理后不能改选；两个窗口用同一受理号重放只会得到同一份收据，不重复计人。
                  回执未知时只能凭原受理号查询，本页不会发放新身份。
                </div>
              </div>
            ) : (
              <div className="poll-gate">
                {poll.status !== "OPEN"
                  ? `本题当前状态为「${poll.status}」，已停止新收。若你此前已提交，点“加载题目 / 查询我的回执”可凭受理号查看原收据。`
                  : "请先填写随机受理号以作答。"}
              </div>
            )}

            <PollResultView poll={poll} />
          </>
        )}

        <div className="anon-footer-note">
          本页不提供、也无法把受理号关联到你的姓名；普通主持人与业务接口只能看到全会聚合。
          本匿名不抵抗平台两端系统管理员串通，聚合统计也不保证绝无逻辑推断风险。
        </div>
      </div>
    </div>
  );
}
