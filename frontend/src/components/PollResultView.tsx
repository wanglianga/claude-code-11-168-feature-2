import { useEffect, useState } from "react";
import type { PollSummary } from "../types";
import { formatClock, pctText, countdownLabel } from "../lib/poll";

function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now() / 1000), intervalMs);
    return () => window.clearInterval(t);
  }, [intervalMs]);
  return now;
}

const STATUS_LABEL: Record<string, string> = {
  DRAFT: "草稿",
  OPEN: "收题中",
  CLOSED: "已截止·最终",
  WITHDRAWN: "已撤题",
  CURRENT: "当前",
  FINAL: "最终",
};

/**
 * Renders the legitimate whole-meeting aggregate with the exact figures the
 * task requires on the page: current valid count, not-yet-answered count,
 * current/final flag and update time. Option distributions are rendered only
 * when the server marked the summary published (>= threshold and live/final).
 */
export function PollResultView({ poll, showHistory = true }: { poll: PollSummary; showHistory?: boolean }) {
  const now = useNow();
  const isOpen = poll.status === "OPEN";
  const flag = poll.phase === "FINAL" ? "最终" : poll.phase === "WITHDRAWN" ? "已撤题" : poll.phase === "DRAFT" ? "草稿" : "当前";
  const flagClass = poll.phase === "FINAL" ? "final" : poll.phase === "WITHDRAWN" ? "withdrawn" : isOpen ? "live" : "idle";
  const dist = poll.distribution;

  return (
    <div className="poll-result">
      <div className="poll-meta-row">
        <span className={`poll-flag ${flagClass}`}>
          {isOpen && <span className="poll-live-dot" />}
          {flag}
        </span>
        <span className="poll-status-text">{STATUS_LABEL[poll.status] || poll.status}</span>
        {isOpen && <span className="poll-countdown">{countdownLabel(poll.deadlineAt, now)}</span>}
      </div>

      <div className="poll-stats">
        <div><span>合格名册</span><strong>{poll.rosterSize}</strong></div>
        <div><span>有效答</span><strong className="ok">{poll.validCount}</strong></div>
        <div><span>尚未答</span><strong className="warn">{poll.unansweredCount}</strong></div>
      </div>

      {dist ? (
        <div className="poll-bars">
          {dist.options.map((o) => {
            const pct = poll.kind === "MULTI" ? o.percentOfAnswerers ?? 0 : o.percent ?? 0;
            return (
              <div className="poll-bar-row" key={o.id}>
                <div className="poll-bar-label">
                  <span className="poll-opt-text">{o.text}</span>
                  <span className="poll-opt-num">
                    <b>{o.count}</b> 份 · {pctText(pct)}
                    {poll.kind === "MULTI" && <em className="poll-pct-basis">占答卷人</em>}
                  </span>
                </div>
                <div className="poll-bar-track">
                  <div
                    className={`poll-bar-fill ${poll.kind === "MULTI" ? "multi" : ""}`}
                    style={{ width: `${Math.max(2, Math.min(100, pct))}%` }}
                  />
                </div>
              </div>
            );
          })}
          <div className="poll-bars-foot">
            {poll.kind === "MULTI" ? (
              <>
                多选：选择总数 <b>{dist.selectionTotal}</b> / 答卷人数 <b>{dist.answererCount}</b>
                ；各项比例按答卷人数计算，合计可超过 100%，不凑 100%。
              </>
            ) : (
              <>单选：百分比按 {dist.answererCount} 份有效答计算；未答 {poll.unansweredCount} 人不计入任何选项。</>
            )}
          </div>
        </div>
      ) : (
        <div className={`poll-gate ${poll.status === "CLOSED" ? "closed" : ""}`}>
          {poll.status === "WITHDRAWN" ? (
            <>该题已被主持人撤题并停止新收；已收答案作为<strong>受限记录</strong>保留，不对参会者发布选项分布。</>
          ) : poll.status === "DRAFT" ? (
            <>问卷仍是草稿，开题后才冻结资格并开始 120 秒收题。</>
          ) : poll.publishReason === "below_threshold" ? (
            poll.status === "CLOSED" ? (
              <>截止时有效答仅 <b>{poll.validCount}</b> 份，不足最低发布阈值 <b>{poll.threshold}</b> 份：
                显示人数不足，<strong>不发布选项分布</strong>。真实答案仍保留。</>
            ) : (
              <>已收 <b>{poll.validCount}</b> 份有效答，未达 <b>{poll.threshold}</b> 份最低阈值：
                选项数暂不公开（主持视图同样受限）。达到阈值后会中公开并随新答修订。</>
            )
          ) : (
            <>选项分布暂未发布。</>
          )}
        </div>
      )}

      <div className="poll-version-meta">
        <span>结果最早可用 {formatClock(poll.earliestAvailableAt)}</span>
        <span>已修订 {poll.revisionCount} 次 · 共 {poll.version} 版</span>
        <span>更新 {formatClock(poll.updatedAt)}</span>
      </div>

      {showHistory && poll.versions.length > 1 && (
        <details className="poll-history">
          <summary>版本记录（{poll.versions.length} 版）</summary>
          <ul>
            {poll.versions.map((v) => (
              <li key={v.version}>
                <span>v{v.version} · {formatClock(v.at)}</span>
                <span>
                  {poll.options.map((o) => `${o.text} ${v.counts[o.id] ?? 0}`).join(" / ")}
                  （n={v.validCount}）
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
