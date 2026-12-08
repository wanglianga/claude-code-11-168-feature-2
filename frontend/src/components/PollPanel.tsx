import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { PollInternalTotals, PollReceipt, PollSummary } from "../types";
import { anonAnswerUrl, applySummary, loadToken, saveToken } from "../lib/poll";
import { PollResultView } from "./PollResultView";

const INTERNAL_KEY_STORAGE = "ms_poll_internal_key";

function errText(e: unknown): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : "操作失败";
}

/* ------------------------------------------------------- host create form */
function HostCreateForm({ onCreated }: { onCreated: () => void }) {
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState<"SINGLE" | "MULTI">("SINGLE");
  const [texts, setTexts] = useState<string[]>(["赞成", "反对"]);
  const [windowSec, setWindowSec] = useState(120);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const setOption = (i: number, v: string) =>
    setTexts((ts) => ts.map((t, idx) => (idx === i ? v : t)));
  const addOption = () => setTexts((ts) => (ts.length >= 10 ? ts : [...ts, ""]));
  const removeOption = (i: number) => setTexts((ts) => (ts.length <= 2 ? ts : ts.filter((_, idx) => idx !== i)));

  const submit = async () => {
    setError(null);
    if (!title.trim()) {
      setError("请填写问卷题干");
      return;
    }
    if (texts.some((t) => !t.trim())) {
      setError("每个选项都需要文案");
      return;
    }
    setBusy(true);
    try {
      await api.createPoll({
        title: title.trim(),
        kind,
        options: texts.map((t) => ({ text: t.trim() })),
        windowSeconds: windowSec,
        threshold: 5,
        openNow: true,
      });
      setTitle("");
      setTexts(["赞成", "反对"]);
      setKind("SINGLE");
      setWindowSec(120);
      onCreated();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="poll-create">
      <div className="poll-form-title">出题并开题（资格即刻冻结，窗口 120 秒）</div>
      <input
        className="poll-input"
        placeholder="题干，例如：是否同意本次方案？"
        value={title}
        maxLength={120}
        onChange={(e) => setTitle(e.target.value)}
      />
      <div className="poll-kind-toggle">
        <button type="button" className={kind === "SINGLE" ? "active" : ""} onClick={() => setKind("SINGLE")}>
          单选
        </button>
        <button type="button" className={kind === "MULTI" ? "active" : ""} onClick={() => setKind("MULTI")}>
          多选
        </button>
        <label className="poll-window">
          收题 <input type="number" min={10} max={3600} value={windowSec}
            onChange={(e) => setWindowSec(Number(e.target.value))} /> 秒
        </label>
      </div>
      <div className="poll-options-edit">
        {texts.map((t, i) => (
          <div className="poll-option-edit-row" key={i}>
            <span className="poll-opt-id">{String.fromCharCode(65 + i)}</span>
            <input
              className="poll-input"
              value={t}
              maxLength={60}
              placeholder={`选项 ${i + 1}`}
              onChange={(e) => setOption(i, e.target.value)}
            />
            <button type="button" className="poll-opt-remove" title="删除选项"
              disabled={texts.length <= 2} onClick={() => removeOption(i)}>×</button>
          </div>
        ))}
        <button type="button" className="ghost tiny" onClick={addOption} disabled={texts.length >= 10}>
          + 添加选项
        </button>
      </div>
      <div className="poll-boundary-box">
        开题即按当时<strong>已入场的合格成员</strong>每人发放一个本题随机受理号；窗口到 120 秒截止。
        开题后新加入者不能答；开题后被移出者仍凭原受理号可答本题，但失去资料访问。
        答案端只存随机号与选择；首次受理不可改选；同号重放只返同收据。
        满 5 份有效答才公开全会汇总并逐答修订，不足 5 份不公布选项数。
      </div>
      {error && <div className="error-box poll-error">{error}</div>}
      <button className="primary poll-submit" disabled={busy} onClick={submit}>
        {busy ? "开题中…" : "开题并开始收题"}
      </button>
    </div>
  );
}

/* ------------------------------------------------------- internal totals */
function InternalTotalsBox({ pollId }: { pollId: string }) {
  const [open, setOpen] = useState(false);
  const [key, setKey] = useState(() => {
    try { return sessionStorage.getItem(INTERNAL_KEY_STORAGE) || ""; } catch { return ""; }
  });
  const [data, setData] = useState<PollInternalTotals | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      const d = await api.pollInternalTotals(pollId, key.trim());
      setData(d as PollInternalTotals);
      try { sessionStorage.setItem(INTERNAL_KEY_STORAGE, key.trim()); } catch { /* ignore */ }
    } catch (e) {
      setData(null);
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return <button type="button" className="ghost tiny poll-internal-toggle" onClick={() => setOpen(true)}>
      内测员受控总数核对
    </button>;
  }
  return (
    <div className="poll-internal">
      <div className="poll-internal-head">受控后台 · 仅聚合总数（无身份-答案映射）</div>
      <div className="poll-internal-row">
        <input className="poll-input" type="password" placeholder="X-Internal-Key" value={key}
          onChange={(e) => setKey(e.target.value)} />
        <button type="button" className="ghost tiny" disabled={busy || !key.trim()} onClick={run}>核对</button>
      </div>
      {error && <div className="poll-error-text">{error}</div>}
      {data && (
        <div className="poll-internal-body">
          <div>答卷人数 <b>{data.answererCount}</b> · 选择总数 <b>{data.selectionTotal}</b> · 名册 {data.rosterSize}</div>
          <ul>
            {data.optionCounts.map((o) => (
              <li key={o.optionId}><span>{o.text}</span><b>{o.count}</b></li>
            ))}
          </ul>
          <div className="poll-internal-note">{data.note}</div>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------- host card */
function HostPollCard({ poll, reload }: { poll: PollSummary; reload: () => void }) {
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reopenOpen, setReopenOpen] = useState(false);
  const [rTitle, setRTitle] = useState(poll.title);
  const [rKind, setRKind] = useState<"SINGLE" | "MULTI">(poll.kind);
  const [rTexts, setRTexts] = useState<string[]>(poll.options.map((o) => o.text));
  const [rWindow, setRWindow] = useState(poll.windowSeconds);
  const [reopenBusy, setReopenBusy] = useState(false);

  const act = async (name: string, fn: () => Promise<unknown>, confirmMsg?: string) => {
    if (confirmMsg && !window.confirm(confirmMsg)) return;
    setError(null);
    setBusyAction(name);
    try {
      await fn();
      reload();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusyAction(null);
    }
  };

  const submitReopen = async () => {
    setError(null);
    if (rTexts.some((t) => !t.trim())) { setError("重开的选项文案不能为空"); return; }
    setReopenBusy(true);
    try {
      await api.reopenPoll(poll.pollId, {
        title: rTitle.trim() || poll.title,
        kind: rKind,
        options: rTexts.map((t) => ({ text: t.trim() })),
        windowSeconds: rWindow,
      });
      setReopenOpen(false);
      reload();
    } catch (e) {
      setError(errText(e));
    } finally {
      setReopenBusy(false);
    }
  };

  const basis = poll.status === "OPEN" && poll.published && poll.unansweredCount > 0;

  return (
    <div className={`poll-card host status-${poll.status.toLowerCase()}`}>
      <div className="poll-card-head">
        <div className="poll-card-title">
          <span className="poll-seq">第 {poll.seq} 题</span>
          <strong>{poll.title}</strong>
        </div>
        <span className={`poll-kind-tag ${poll.kind.toLowerCase()}`}>{poll.kind === "SINGLE" ? "单选" : "多选"}</span>
      </div>

      <PollResultView poll={poll} />

      {basis && (
        <div className="poll-basis-banner">
          主持依据：现在只能依据已收的 <b>{poll.validCount}</b> 份有效答调整接下来的讨论
          （合格名册 {poll.rosterSize} 人，尚有 <b>{poll.unansweredCount}</b> 人未答）。
          这不是全体意见已齐；新答会继续修订汇总，早期比例可能反转。
        </div>
      )}
      {poll.status === "OPEN" && !poll.published && (
        <div className="poll-basis-banner soft">
          已收 {poll.validCount} 份，未达 {poll.threshold} 份阈值：此刻没有选项分布可作为讨论依据，
          只能看到收题进度。
        </div>
      )}

      {poll.status === "WITHDRAWN" && poll.restrictedRecord && (
        <div className="poll-restricted">
          <div className="poll-restricted-title">撤回题 · 受限记录（真实答案保留，未删除）</div>
          <div>已收总数 <b>{poll.restrictedRecord.receivedCount}</b> · 选择总数 {poll.restrictedRecord.selectionTotal}</div>
          <ul>
            {poll.restrictedRecord.options.map((o) => (
              <li key={o.id}><span>{o.text}</span><b>{o.count}</b></li>
            ))}
          </ul>
          <div className="poll-internal-note">{poll.restrictedRecord.note}</div>
        </div>
      )}

      {error && <div className="error-box poll-error">{error}</div>}

      <div className="poll-host-actions">
        {poll.status === "OPEN" && (
          <>
            <button className="ghost tiny" disabled={busyAction !== null}
              onClick={() => act("close", () => api.closePoll(poll.pollId),
                "立即收题？收题后停止新收并发布最终汇总。")}>
              {busyAction === "close" ? "处理中…" : "立即收题（发布最终）"}
            </button>
            <button className="danger tiny" disabled={busyAction !== null}
              onClick={() => act("withdraw", () => api.withdrawPoll(poll.pollId),
                "撤题后停止新收，已收答案仅作为受限记录保留；之后可重开为新题号。确认撤题？")}>
              {busyAction === "withdraw" ? "处理中…" : "撤题"}
            </button>
          </>
        )}
        {poll.status === "WITHDRAWN" && (
          <button className="primary tiny" onClick={() => setReopenOpen((v) => !v)}>
            {reopenOpen ? "取消重开" : "重开（新题号·新资格·可改选项）"}
          </button>
        )}
        <InternalTotalsBox pollId={poll.pollId} />
      </div>

      {reopenOpen && (
        <div className="poll-reopen-form">
          <input className="poll-input" value={rTitle} maxLength={120} onChange={(e) => setRTitle(e.target.value)} />
          <div className="poll-kind-toggle">
            <button type="button" className={rKind === "SINGLE" ? "active" : ""} onClick={() => setRKind("SINGLE")}>单选</button>
            <button type="button" className={rKind === "MULTI" ? "active" : ""} onClick={() => setRKind("MULTI")}>多选</button>
            <label className="poll-window">窗口 <input type="number" min={10} max={3600} value={rWindow}
              onChange={(e) => setRWindow(Number(e.target.value))} /> 秒</label>
          </div>
          <div className="poll-options-edit">
            {rTexts.map((t, i) => (
              <div className="poll-option-edit-row" key={i}>
                <span className="poll-opt-id">{String.fromCharCode(65 + i)}</span>
                <input className="poll-input" value={t} maxLength={60}
                  onChange={(e) => setRTexts((ts) => ts.map((x, idx) => (idx === i ? e.target.value : x)))} />
                <button type="button" className="poll-opt-remove" disabled={rTexts.length <= 2}
                  onClick={() => setRTexts((ts) => (ts.length <= 2 ? ts : ts.filter((_, idx) => idx !== i)))}>×</button>
              </div>
            ))}
            <button type="button" className="ghost tiny" disabled={rTexts.length >= 10}
              onClick={() => setRTexts((ts) => [...ts, ""])}>+ 添加</button>
          </div>
          <div className="poll-boundary-box">重开将生成<strong>新题号与全新合格名册/随机号</strong>；旧随机号不能续投新题，旧题记录与旧选项文案原样保留。</div>
          <button className="primary tiny" disabled={reopenBusy} onClick={submitReopen}>
            {reopenBusy ? "重开中…" : "确认重开为新问卷"}
          </button>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------- member card */
function MemberPollCard({ poll, reload }: { poll: PollSummary; reload: () => void }) {
  const [token, setToken] = useState<string | null>(() => loadToken(poll.pollId));
  const [receipt, setReceipt] = useState<PollReceipt | null>(null);
  const [selection, setSelection] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [claiming, setClaiming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const restoredRef = useRef(false);

  // Restore an existing receipt from a token stored in this browser window.
  useEffect(() => {
    restoredRef.current = false;
    setReceipt(null);
    setSelection([]);
    setError(null);
    setInfo(null);
    const tk = loadToken(poll.pollId);
    setToken(tk);
    if (!tk) return;
    let cancelled = false;
    api.pollReceipt(poll.pollId, tk)
      .then((r) => { if (!cancelled) setReceipt(r as PollReceipt); })
      .catch(() => { /* no receipt yet (valid token, unanswered) or unknown */ });
    return () => { cancelled = true; };
  }, [poll.pollId]);

  const claim = async () => {
    setError(null);
    setClaiming(true);
    try {
      const d = await api.claimPollIdentity(poll.pollId);
      const id = d as { token: string };
      setToken(id.token);
      saveToken(poll.pollId, id.token);
      setInfo("已领取本题随机受理号（仅你可见，请妥善保存；它不包含你的姓名/账号）。");
    } catch (e) {
      setError(errText(e));
    } finally {
      setClaiming(false);
    }
  };

  const toggle = (id: string) => {
    setError(null);
    if (poll.kind === "SINGLE") {
      setSelection([id]);
    } else {
      setSelection((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
    }
  };

  const submit = async () => {
    if (!token) { setError("请先领取我的匿名受理号"); return; }
    if (selection.length === 0) { setError("请先选择至少一个选项"); return; }
    setError(null);
    setBusy(true);
    try {
      const r = await api.submitPollAnswer(poll.pollId, token, selection);
      setReceipt(r as PollReceipt);
      setSelection([]);
      reload();
    } catch (e) {
      const msg = errText(e);
      setError(msg);
      // Likely already accepted (e.g. another window): recover the original receipt.
      try {
        const r = await api.pollReceipt(poll.pollId, token);
        setReceipt(r as PollReceipt);
      } catch { /* keep the error */ }
      reload();
    } finally {
      setBusy(false);
    }
  };

  const open = poll.status === "OPEN";
  const answered = !!receipt || poll.myAnswered;

  return (
    <div className={`poll-card member status-${poll.status.toLowerCase()}`}>
      <div className="poll-card-head">
        <div className="poll-card-title">
          <span className="poll-seq">第 {poll.seq} 题</span>
          <strong>{poll.title}</strong>
        </div>
        <span className={`poll-kind-tag ${poll.kind.toLowerCase()}`}>{poll.kind === "SINGLE" ? "单选" : "多选"}</span>
      </div>

      <details className="poll-boundary-details" open>
        <summary>匿名与资格边界（开题前须知）</summary>
        <p>{poll.boundaryNotice}</p>
      </details>

      {!token ? (
        <div className="poll-claim">
          <p className="poll-claim-text">
            本题资格在开题时已固定。点击下方按钮，身份确认端会为你发放<strong>本题专属随机受理号</strong>；
            答案端只认这个号，不收你的账号或姓名。
          </p>
          <button className="primary poll-submit" disabled={claiming || !open} onClick={claim}>
            {claiming ? "领取中…" : open ? "领取我的匿名受理号" : "问卷已结束，无法领取"}
          </button>
          {poll.myIdentityExists === false && (
            <div className="poll-error-text">你不在本题开题时冻结的合格名单内（开题后新加入或当时在等待区），不能作答本题。</div>
          )}
        </div>
      ) : (
        <div className="poll-token-box">
          <div className="poll-token-label">我的本题受理号（随机，不含姓名）</div>
          <code className="poll-token-value" title="请复制保存；被移出会议后可用它在匿名答案页作答">{token}</code>
          <a className="poll-anon-link" href={anonAnswerUrl(poll.pollId, token)} target="_blank" rel="noreferrer">
            打开独立匿名答案页（凭号作答 / 查回执，无需会议登录）↗
          </a>
        </div>
      )}

      {info && <div className="poll-info-text">{info}</div>}
      {error && <div className="error-box poll-error">{error}</div>}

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
      ) : open && token ? (
        <div className="poll-vote">
          <div className="poll-vote-options">
            {poll.options.map((o) => {
              const checked = selection.includes(o.id);
              return (
                <label key={o.id} className={`poll-vote-option ${checked ? "checked" : ""}`}>
                  <input
                    type={poll.kind === "SINGLE" ? "radio" : "checkbox"}
                    name={`poll-${poll.pollId}`}
                    checked={checked}
                    onChange={() => toggle(o.id)}
                  />
                  <span className="poll-vote-mark">{poll.kind === "SINGLE" ? (checked ? "●" : "○") : (checked ? "☑" : "☐")}</span>
                  <span>{o.text}</span>
                </label>
              );
            })}
          </div>
          <button className="primary poll-submit" disabled={busy || selection.length === 0} onClick={submit}>
            {busy ? "提交中…" : poll.kind === "SINGLE" ? "提交我的单选答案" : `提交多选答案（已选 ${selection.length} 项）`}
          </button>
          <div className="poll-vote-hint">
            提交后立即生成收据且不可改选；同一受理号在两个窗口重放只会返回同一份收据。
          </div>
        </div>
      ) : null}

      {!receipt && answered && (
        <div className="poll-info-text">
          服务端显示你已在本题提交过答案。若本窗口没有回执，请用原受理号在
          <a href={anonAnswerUrl(poll.pollId)} target="_blank" rel="noreferrer"> 匿名答案页 </a>
          查询原回执；查询不会、也不能再领取新身份。
        </div>
      )}

      <PollResultView poll={poll} />
      {poll.published && open && (
        <div className="poll-live-caveat">
          本协议为会中实时公开：满 {poll.threshold} 份后你会看到随新答修订的当前倾向；
          后答者可能受到前人选择影响，连续变化也可能成为推断个人的线索。
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------- panel root */
export function PollPanel({ isHost, eventTick = 0 }: { isHost: boolean; eventTick?: number }) {
  const [polls, setPolls] = useState<PollSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const timerRef = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    try {
      const list = (await api.listPolls()) as PollSummary[];
      setPolls((prev) => {
        // Guard each card's version against out-of-order polling responses.
        const byId = new Map(prev.map((p) => [p.pollId, p]));
        return list.map((p) => applySummary(byId.get(p.pollId) ?? null, p));
      });
      setError(null);
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    timerRef.current = window.setInterval(refresh, 2000);
    return () => { if (timerRef.current) window.clearInterval(timerRef.current); };
  }, [refresh]);

  // Immediate refetch when the SSE bus reports a poll/meeting event.
  useEffect(() => {
    if (eventTick) refresh();
  }, [eventTick, refresh]);

  const openPoll = polls.find((p) => p.status === "OPEN");
  // Host sees newest-first from the API; member flow anchors on the open one.
  const ordered = isHost ? polls : [...polls].sort((a, b) => a.seq - b.seq);

  return (
    <section className="panel poll-panel">
      <div className="panel-title">
        <h3>匿名问卷</h3>
        <span className="count">全会总计 · 满 5 份公开</span>
      </div>

      {error && <div className="error-box poll-error">问卷状态同步失败：{error}</div>}
      {loading && polls.length === 0 && <div className="empty">正在加载问卷…</div>}

      {isHost && <HostCreateForm onCreated={refresh} />}

      {!isHost && polls.length === 0 && !loading && (
        <div className="empty">主持人尚未发布匿名问卷。开题后这里会出现题目与你的受理入口。</div>
      )}

      {!isHost && openPoll && (
        <MemberPollCard key={openPoll.pollId} poll={openPoll} reload={refresh} />
      )}
      {!isHost && ordered.filter((p) => p.pollId !== openPoll?.pollId).map((p) => (
        <MemberPollCard key={p.pollId} poll={p} reload={refresh} />
      ))}

      {isHost && ordered.map((p) => (
        <HostPollCard key={p.pollId} poll={p} reload={refresh} />
      ))}
    </section>
  );
}
