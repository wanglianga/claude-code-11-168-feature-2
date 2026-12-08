export type Role = "HOST" | "PARTICIPANT";
export type MemberStatus = "WAITING" | "ADMITTED" | "REMOVED";

export interface MeetingInfo {
  id: string;
  title: string;
  inviteCode: string;
  hostId: string;
  ip: string;
  ended: boolean;
  hostConnected: boolean;
  createdAt: number;
}

export interface Member {
  id: string;
  name: string;
  role: Role;
  status: MemberStatus;
  online: boolean;
  joinedAt: number;
  admitted: boolean;
}

export interface DeckSummary {
  id: string;
  title: string;
  status: "ACTIVE" | "CANDIDATE";
  pageCount: number;
  fromTransport: boolean;
  source: string;
  createdAt: number;
  activatedAt: number | null;
}

export interface PageMeta {
  page: number;
  kind: "SVG" | "IMAGE";
  mime: string;
  width: number;
  height: number;
  title: string;
  text: string;
  size: number;
  sha: string;
}

export interface DeckMeta {
  deckId: string;
  title: string;
  status: "ACTIVE" | "CANDIDATE";
  fromTransport: boolean;
  source: string;
  pageCount: number;
  width: number;
  height: number;
  byteSize: number;
  pages: PageMeta[];
}

export interface Pointer {
  deckId: string;
  page: number;
  x: number;
  y: number;
}

export interface ShareState {
  deckId: string | null;
  page: number;
  rev: number;
  pointer: Pointer | null;
  controlKind: "HOST" | "DELEGATED";
  controllerId: string | null;
  hostConnected: boolean;
  controlAlert: boolean;
  handover: { fromUserId: string; toUserId: string } | null;
}

export interface TransferState {
  mode: "FOLLOW" | "SELF";
  loadedPages: number[];
  queue: number[];
  ready: boolean;
  cancelled: boolean;
  pausedUntil: number;
  strategy: string;
}

export interface PrepParams {
  strategy: string;
  windowOffsets: number[];
  pageSize: number;
  pageCount: number;
  throughputBps: number;
  perPageSeconds: number;
  fullDeckBytes: number;
  fullDeckSeconds: number;
  nearWindowBytes: number;
  nearWindowSeconds: number;
  startPage: number;
  jumpPage: number;
  jumpAtSeconds: number;
  joinWindowPages: number[];
  jumpWindowPages: number[];
}

export interface Snapshot {
  meeting: MeetingInfo;
  members: Member[];
  decks: DeckSummary[];
  share: ShareState;
  transfers: Record<string, Record<string, TransferState>>;
  prep: PrepParams;
  serverTime: number;
  me: { id: string; name: string; role: Role; status: MemberStatus };
  inviteCode: string;
}

export interface Marker {
  id: string;
  deckId: string;
  page: number;
  note: string;
  createdAt: number;
}

// ----------------------------------------------------------- anonymous polls
export type PollKind = "SINGLE" | "MULTI";
export type PollStatus = "DRAFT" | "OPEN" | "CLOSED" | "WITHDRAWN";
export type PollPhase = "DRAFT" | "CURRENT" | "FINAL" | "WITHDRAWN";

export interface PollOption {
  id: string;
  text: string;
}

export interface PollOptionCount extends PollOption {
  count: number;
  percent?: number;        // SINGLE: share of valid answerers (sums to ~100)
  percentOfAnswerers?: number; // MULTI: share of answerers picking this option
}

export interface PollDistribution {
  kind: PollKind;
  percentBasis: string;
  options: PollOptionCount[];
  answererCount: number;
  selectionTotal: number;
  note?: string;
}

export interface PollVersion {
  version: number;
  at: number;
  phase: string;
  validCount: number;
  unansweredCount: number;
  selectionTotal: number;
  counts: Record<string, number>;
}

export interface PollRestrictedRecord {
  receivedCount: number;
  selectionTotal: number;
  options: PollOptionCount[];
  withdrawnAt: number | null;
  note: string;
}

export interface PollSummary {
  pollId: string;
  seq: number;
  meetingId: string;
  title: string;
  kind: PollKind;
  protocol: string;
  status: PollStatus;
  phase: PollPhase | string;
  options: PollOption[];
  threshold: number;
  windowSeconds: number;
  opensAt: number;
  deadlineAt: number;
  closesAt: number | null;
  withdrawnAt: number | null;
  serverTime: number;
  rosterSize: number;
  validCount: number;
  unansweredCount: number;
  claimedCount: number;
  thresholdMet: boolean;
  published: boolean;
  publishReason: string | null;
  distribution: PollDistribution | null;
  version: number;
  earliestAvailableAt: number | null;
  revisionCount: number;
  updatedAt: number;
  versions: PollVersion[];
  boundaryNotice: string;
  // viewer-specific (from GET /api/polls)
  viewerRole?: Role;
  myIdentityExists?: boolean;
  myClaimed?: boolean;
  myAnswered?: boolean;
  myReceiptId?: string | null;
  // host-management extras
  createdBy?: string;
  reopenOf?: string | null;
  canManage?: boolean;
  identityCount?: number;
  restrictedRecord?: PollRestrictedRecord;
}

export interface PollIdentity {
  pollId: string;
  token: string;
  slot: number;
  claimedAt: number;
  title: string;
  kind: PollKind;
  options: PollOption[];
  boundaryNotice: string;
}

export interface PollReceiptChoice extends PollOption {}

export interface PollReceipt {
  receiptId: string;
  pollId: string;
  acceptedAt: number;
  choices: PollReceiptChoice[];
  replayed: boolean;
  versionAfter: number;
}

export interface PollInternalTotals {
  pollId: string;
  meetingId: string;
  title: string;
  kind: PollKind;
  status: PollStatus;
  rosterSize: number;
  identityRows: number;
  answererCount: number;
  selectionTotal: number;
  optionCounts: { optionId: string; text: string; count: number }[];
  mappingExposed: boolean;
  note: string;
}
