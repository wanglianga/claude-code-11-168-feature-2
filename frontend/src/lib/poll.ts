/**
 * Pure helpers for the anonymous poll UI.
 *
 * The version guard is the client side of the "stale snapshot late return"
 * rule verified by backend/tests/test_polls.py and scripts/poll_scenario.py:
 * poll summary versions are strictly monotonic on the server; an in-flight old
 * snapshot that resolves after a newer one must never regress the displayed
 * result.
 */
import type { PollSummary } from "../types";

const TOKEN_PREFIX = "ms_poll_token_";

/** Apply an incoming summary only if its version is not older than current. */
export function shouldApplySummary(currentVersion: number, incomingVersion: number): boolean {
  return incomingVersion >= currentVersion;
}

/** Reducer-style merge used by panels that poll out of order. */
export function applySummary(prev: PollSummary | null, next: PollSummary): PollSummary {
  if (!prev || prev.pollId !== next.pollId) return next;
  if (shouldApplySummary(prev.version, next.version)) return next;
  return prev;
}

export function tokenKey(pollId: string): string {
  return TOKEN_PREFIX + pollId;
}

export function saveToken(pollId: string, token: string): void {
  try {
    localStorage.setItem(tokenKey(pollId), token);
  } catch {
    /* private mode / storage unavailable: token stays in component state */
  }
}

export function loadToken(pollId: string): string | null {
  try {
    return localStorage.getItem(tokenKey(pollId));
  } catch {
    return null;
  }
}

export function clearToken(pollId: string): void {
  try {
    localStorage.removeItem(tokenKey(pollId));
  } catch {
    /* ignore */
  }
}

/** Format an epoch-seconds timestamp as HH:MM:SS (local time). */
export function formatClock(ts: number | null | undefined): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

/** Human countdown like `剩余 01:23`; returns "" when not in a timed open phase. */
export function countdownLabel(deadlineAt: number | null | undefined, nowSec: number): string {
  if (!deadlineAt) return "";
  const remain = Math.max(0, Math.round(deadlineAt - nowSec));
  const m = Math.floor(remain / 60);
  const s = remain % 60;
  return `剩余 ${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function pctText(v: number | undefined): string {
  if (v === undefined || v === null || Number.isNaN(v)) return "—";
  return `${Math.round(v * 10) / 10}%`;
}

/** Build a shareable/standalone answer URL for the token-only answer page. */
export function anonAnswerUrl(pollId: string, token?: string | null): string {
  const q = new URLSearchParams({ poll: pollId });
  if (token) q.set("token", token);
  return `/anon?${q.toString()}`;
}
