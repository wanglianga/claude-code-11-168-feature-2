# 随会 · 远程跟会演示协作

主持人创建会议、邀请成员、导入本地资料页；参会者先进入等待区，获准入场后可以**跟随**主持人或**自由浏览**；主持人可以把演示控制权**明确交出**，但必须由新主持人**接受**后才生效。整套系统不接真实会议服务，也不做音视频编解码。

本次迭代在既有跟会协作之上新增**限会匿名问卷**：单选/多选齐备、开题时按合格名单发放每人一个随机受理身份、答案端只存随机号与选择、本人收据、满 5 份才公开的会中修订汇总、撤题保留受限记录与重开新题号，并提供无需会议登录的独立匿名答案页 `/anon`。详见 [第 4 节](#4-限会匿名问卷本次新增核心)。

- 前端：React 18 + TypeScript + Vite（房间、资料、传输状态、匿名问卷、独立匿名答案页）
- 后端：FastAPI（成员、共享状态、控制交接、SSE 实时同步、匿名问卷状态机）
- 存储：SQLite（会议信息、成员角色、资料页 BLOB、控制交接、每人已取页；问卷的身份端/答案端/版本表分离）

---

## 1. 一键启动

### 方式 A：Docker Compose（推荐）

```bash
docker compose up --build
# 打开 http://localhost:8080
```

`backend` 服务使用 SQLite（数据卷 `meeting-data`），`frontend` 由 nginx 托管并反代 `/api`（SSE 关闭缓冲）。

### 方式 B：本地单进程（无需 Docker）

```bash
bash scripts/start.sh
# 构建前端静态文件后由 FastAPI 统一在 http://127.0.0.1:8000 提供
```

首次运行会自动创建 `backend/.venv` 并安装依赖、安装 npm 依赖。

### 开发模式（前后端分开热更新）

```bash
bash scripts/dev.sh
# 后端 http://127.0.0.1:8000  前端 http://127.0.0.1:5173（/api 已代理）
```

后端 API 文档（OpenAPI 3.1 / Swagger UI）：<http://127.0.0.1:8000/api/docs>（或 Compose 下 <http://localhost:8080/api/docs>）。

---

## 2. 验证方式

### 测试账号

无需预置账号：在入口页

- **发起会议**：自动成为主持人，页面顶部显示 6 位邀请码；
- **加入会议**：输入邀请码与姓名，进入等待区（默认资料对等待成员不可见）；
- 主持人在左侧成员列表点 **批准入场** 后，参会者才能取资料；
- **匿名问卷没有账号密码**：开题后成员在「匿名问卷」面板点 **领取我的匿名受理号**，得到本题随机号（`pa_…`）；也可用该号打开独立答案页 `/anon?poll=<题号>&token=<受理号>`。受控后台总数接口用请求头 `X-Internal-Key`（本地/Compose 默认 `ccdev-poll-internal-dev`，可用环境变量 `POLL_INTERNAL_KEY` 覆盖）。

同一浏览器可用两个窗口/无痕页分别模拟主持人和参会者。

### 一键跑测试

```bash
# 后端规则测试（33 条：原有 18 条 + 匿名问卷 15 条）
make test

# 匿名问卷统一事件样例 + 两端分离 + 匿名接口检查（41 项，确定性回放，无需起服务/浏览器）
make poll-scenario
# 等价于：cd backend && .venv/bin/python scripts/poll_scenario.py

# 前端类型检查与生产构建
cd frontend && npm run build

# 真实浏览器端到端（需先启动后端并安装 Playwright + Chromium）
make backend   # 或 scripts/start.sh
make e2e       # 既有跟会/控制/资料 E2E
cd backend && .venv/bin/python ../e2e/run_poll.py   # 匿名问卷浏览器 E2E
```

> E2E 依赖 Playwright + Chromium。若容器内缺少浏览器系统库，可用
> `python -m playwright install chromium` 安装浏览器，并按你的环境补装运行库；
> 也可用 `CHROME_EXECUTABLE=/path/to/chrome CHROME_LD_LIBRARY_PATH=/lib/dir`
> 指向已可运行的 Chromium。

### 匿名问卷验证矩阵（与题目要求逐条对应）

| 要求场景 | 自动化覆盖 |
| --- | --- |
| 统一事件样例：20 合格人/10 作答，前 5 份在 +30s（3 赞 2 反=60%），后 5 份在 +42/54/66/78/90s（1 赞 4 反）；会中协议六版、五次修订；120s 最终 4 赞 6 反=40%，未答 10 人不计反对/弃权 | `tests/test_polls.py::test_unified_sample_live_timeline_six_versions_and_final`、`poll_scenario.py Part A` |
| 双窗同号重放只返同份收据、不重复计人；首次受理后不能改选 | `test_dual_window_same_token_replays_same_receipt`、`test_first_*`（含 409 改选）、scenario Part A/E |
| 资格外成员：开题后新加入/等待区成员不能领身份；外会议 token 不能答本题 | `test_late_joiner_and_waiting_member_cannot_claim`、`test_foreign_meeting_token_cannot_answer` |
| 少于 5 答不公布选项数（含主持普通视图）；截止仍不足显示人数不足；内测员受控后台可核总数 | `test_fewer_than_five_answers_hides_distribution_then_publishes`、`test_multi_choice_...`、scenario Part B |
| 多选两人各选两项：选择总数 4、答卷人数 2；占比按答卷人数、不凑 100% | `test_multi_choice_two_picks_each_private_tally_hidden` |
| 公开阶段旧快照迟回不覆盖新版（版本守卫） | `test_stale_snapshot_late_return_cannot_regress_version`（前端 `lib/poll.ts` 同规则）、scenario Part A |
| 选项改文 / 撤题保留受限记录 / 重开新题号新资格、旧随机号不能续投 | `test_draft_option_edit_then_open_freezes_text`、`test_withdraw_reopen_new_qid_qualification_and_tokens`、scenario Part C |
| 被移出者会话失效（401）但凭原随机号仍可提交；未知回执只查原请求、不发新身份 | `test_removed_member_can_still_answer_with_issued_token`、`test_unknown_receipt_only_queries_and_never_issues_identity`、scenario Part E |
| 匿名边界：答案表无账号列；主持/业务/公开响应不含 token 或 user↔答案映射；受控接口仅总数 | `test_no_business_response_maps_identity_to_answer`、scenario Part D/E |
| 页面展示当时有效人数、尚未答人数、当前/最终标志、更新时间、最早可用与修订次数；主持第 30 秒只能据已收 5 人调整 | `PollResultView.tsx`、`PollPanel.tsx` 主持依据横幅；浏览器 E2E `e2e/run_poll.py` 断言这些文案 |

### 手动验证清单（既有跟会功能）

1. 主持人发起会议 → 导入模拟资料 → 共享第 2 页；参会者加入等待区（**看不到任何资料页**）。
2. 主持人批准入场 → 参会者进入房间并跟随第 2 页（近页窗口 1/2/3 已就绪）。
3. 主持人把指针移到页面左下角 → 参会者只看到第 2 页上的指针；主持人跳到第 30 页 → **旧指针不会出现在第 30 页**。
4. 参会者点右侧页格自由浏览（如第 20 页）→ 主持人画面仍是第 30 页；点 **回到跟随** 后回到第 30 页。
5. 主持人对参会者点 **交给 TA 控制** → 在对方接受前主持人仍可控制；对方接受后主持人切页返回 403，且控制唯一。
6. 上传新资料（安全 SVG/ZIP）→ 成为**候选**，参会者无法下载；主持人点 **切换共享** 后新套生效，共享页回到第 1 页；自由浏览者自动回到跟随，旧套标记仍指向旧套页号。
7. 主持人 **移出** 参会者 → 该客户端旧会话的请求立即失效（401）。
8. 主持人 **结束会议** → 所有会话失效，旧请求不再获得新资料或共享状态。
9. 传输状态页可切换 **暂停资料端 2s**：暂停期间共享消息仍到达、已取页仍可看、未取页等待；**取消下载**不会离开会议。
10. **匿名问卷（会中公开协议）**：主持人在左侧「匿名问卷」面板填写题干、选单选/多选、维护选项后点 **开题并开始收题**（默认 120 秒、阈值 5）。成员点 **领取我的匿名受理号** → 选择 → 提交，得到回执；同一受理号在第二窗口重放只返回同一回执。凑满 5 份后，主持与成员面板出现逐条修订的比例条（第 5 份时即 3 赞 2 反=60%，横幅提示主持只能依据已收人数调整、不能宣称全体已齐）。主持可 **立即收题**（出最终标志）或 **撤题**（保留受限记录）后 **重开**（新题号/新名册/新随机号，旧号失效，可改选项文案）。
11. **两端分离**：成员被主持 **移出** 后会议页面显示移出提示（含 `/anon` 入口）；在无痕窗口打开 `http://<host>/anon?poll=<题号>&token=<受理号>`，无需登录即可查回执/作答。用 `X-Internal-Key: ccdev-poll-internal-dev` 调 `/api/polls/<id>/internal/totals` 可核多选总数（如两人各选两项→答卷 2、选择总数 4），但响应不含任何身份映射。

---

## 3. 需求实现要点

### 资料准备机制（唯一实现：近页窗口）

本产品只实现 **NEAR_PAGE_WINDOW**：需要呈现第 P 页时，串行取 `P-1 / P / P+1`（夹紧到套内），**整窗到齐才呈现**；远跳时补取新的近页窗口。已取页保持可看；未取页显示“等待资料”，绝不把旧页当当前页。

**为什么选它**（与另一路线在同一网络、同一 40KB/s 串行吞吐下对比，绝不偏袒）：

| 指标 | 先取齐整套 | 近页窗口（已实现） |
|---|---|---|
| 开始共享第2页即取 | 第 1–40 页 | 第 1/2/3 页 |
| 加入等待 | 10 秒 | 0.75 秒 |
| 5 秒时已取页 | 20 页（尚未呈现） | 3 页（已在看第 2 页） |
| 第 5 秒跳第 30 页，未就绪 | 5 秒 | 750 毫秒 |
| 第 30 页呈现时刻 | t = 10 s | t = 5.75 s |
| 第 6 秒再远跳第 12 页 | 整套已在，立即呈现 | 需补取 11/12/13（750 ms） |
| 最终呈现页 | 第 30、12 页 | 第 30、12 页 |

近页路线**早进会、少取无关页**，代价是每次远跳多 0.75 秒；整套路线相反。两条路线最终都能正确呈现，不存在“少做一次任意浏览”或给某一路更快网络。

> 这一对比表也实时展示在应用的「传输状态」页，数据来自后端 `GET /api/transport/plan`（`backend/app/sim.py` 为唯一定时模型，测试覆盖 10 s / 0.75 s / 0.25 s 等数值）。

### 指针坐标只在同套同页画出

共享指针以 `(deckId, page, x∈[0,1], y∈[0,1])` 一起入库；换页即清除指针。前端 `pointerApplies()` 只有在 `pointer.deckId === 当前画面套号 && pointer.page === 当前页号` 且处于跟随模式、该页已加载时才绘制。因此“第 2 页左下角的指针”不可能画到第 30 页；越界坐标（x/y ∉ [0,1]）被后端直接 400 拒绝。

### 个人翻页不改变他人 / 回到跟随

参会者的“当前页/模式（FOLLOW/SELF）”存于服务端 `transfers` 表（按 会议+成员+资料套），**与会议共享页（`meetings.shared_page`）完全分离**。自由浏览只更新自己的记录；白名单限制普通参会者不能调用 `/api/share`。点“回到跟随”仅重置自己的模式，等重连/切换后再按共享页对齐，不向主持人回推任何页号。

### 控制交接（同刻仅一个有效控制人）

- `control_kind`（`HOST` / `DELEGATED`）+ `control_user_id` 决定唯一有效控制人；
- 交接为**两段式**：当前控制人 `POST /api/control/request` → 目标 `POST /api/control/respond {accept}`；
- 接受前旧控制人仍有效；接受后 `controllerId` 原子切换，旧人切页返回 403；
- 目标若是等待区/已移出则拒绝交接；重复请求被 409 拒绝；旧控制人可撤销，目标可拒绝；
- 委托控制人可 `POST /api/control/return` 交回主持，仍需主持人接受。

### 掉线恢复

- 主持人 SSE 断开后进入短暂宽限期（`host_paused_until`），`tick()` 到期才标记 `host_connected=false` 并置 `control_alert`；**共享页保留上次页码**，控制仍归主持人（显示“控制待交接”）。
- 系统**从不**把控制自动授予任一重连客户端；任何客户端重连都先 `GET /api/me`（SSE 亦先推 `snapshot`），以服务端快照为准重新对齐。
- 参会者个人已取页记录持久化，重连后可继续查看已取页；未取页仍需补取。

### 上传安全与套切换

- 仅接受安全 SVG（解析 XML，拒绝 `<script>`/`on*`/`javascript:`/外部 `href`/实体声明/`foreignObject`）、真实 magic 校验过的 PNG/JPEG/WebP，以及成套 ZIP；HTML 与脚本不会被接受或执行。前端以 `blob:` URL 作为图片展示，从不作为可执行文档加载。
- 上传后恒为 **CANDIDATE**，参会者无法下载候选页；主持人显式 `POST /api/decks/activate` 才切换；套切换**不按页序映射**，共享页回到第 1 页并清空指针；个人自由浏览者自动回到跟随，旧套标记仍绑定旧套+旧页号。

### 权限与会话

- 会话为服务端 SQLite 会话行（httponly cookie）。等待区成员无资料访问权（`/api/decks/*` 返回 403）。
- 移出 / 结束会议会**吊销会话**：旧客户端后续请求一律 401，无法获得新资料或共享状态。
- 已下载到本机的材料只能保留“已披露副本”说明——远程移会无法删除客户端副本（UI 明确写出）。

---

## 4. 限会匿名问卷（本次新增核心）

针对题目给出的反例（前五份偏赞成、后五份偏反对，主持不能拿早期 60% 说成全会最终支持；对外承诺匿名就不能让主持点开某人选择），本迭代交付一套**完整可运行**的限会匿名问卷，题目、匿名受理、单选/多选、本人收据、撤题重开、最终计票与结果发布全部闭环。

### 4.1 公开协议选择：会中实时修订（LIVE）

题目给了两种协议，本项目**只实现并交付其中一种**：**会中公开当前全会汇总（LIVE）**。

- 开题后收题窗口固定 **120 秒**，合格资格在开题瞬间冻结；
- 任一时刻有效答 **不足 5 份**：所有普通视图（含主持面板）都**不公布选项计数**，只显示已收/未答人数；
- 达到 5 份后立即发布**当前**全会汇总，并在每一份新有效答后追加一个**不可变版本**（`poll_versions`），页面显示「当前」标志、有效人数、尚未答人数、更新时间、结果最早可用时间与修订次数；
- 到 120 秒截止（或主持「立即收题」）后，最新版本标记为**最终**（FINAL）；截止时仍不足 5 份则显示「人数不足」，不发布选项分布，但真实答案保留；
- 未答者**不计为反对或弃权**：单选百分比一律以有效答人数为分母；多选各选项比例以「答卷人数」为分母，**不把各项占比凑成 100%**（两人各选两项时选择总数=4、答卷人数=2，两项可各 100%、合计 200%）。

**统一事件样例的真实回放结果**（`make poll-scenario` 输出，时钟注入到题设秒点）：

| 时刻(开题后) | 事件 | 版本 | 有效答 | 赞成/反对 | 公开口径 |
| --- | --- | --- | --- | --- | --- |
| +30s | 前 5 份到达（3 赞 2 反，同刻逐份受理，第 5 份触发阈值） | v1 | 5 | 3 / 2 | **60% / 40%（当前）**，最早可用 +30s，修订 0 次 |
| +42s | 第 6 份（反对） | v2 | 6 | 3 / 3 | 50% / 50% |
| +54s | 第 7 份（反对） | v3 | 7 | 3 / 4 | 42.9% / 57.1% |
| +66s | 第 8 份（反对） | v4 | 8 | 3 / 5 | 37.5% / 62.5% |
| +78s | 第 9 份（反对） | v5 | 9 | 3 / 6 | 33.3% / 66.7% |
| +90s | 第 10 份（赞成） | v6 | 10 | **4 / 6** | **40% / 60%**，修订共 5 次 |
| +120s | 截止收题 | （v6 置 FINAL） | 10 | 4 / 6 | 最终 40% / 60%；名册 20、未答 10 |

因此主持在第 30 秒**只能**依据已收的 5 人（3 赞 2 反）调整讨论，UI 横幅明确写出「这不是全体意见已齐」；最终全会是 4 赞 6 反。该协议的代价（后答者看到前人倾向、连续变化可能给推断个人留线索）在成员面板与 `/anon` 页都有明确提示。

> 前端对每个汇总带 `version` 单调守卫（`frontend/src/lib/poll.ts` 的 `applySummary`）：轮询/延迟返回的旧快照版本号更低时直接丢弃，对应题设「公开阶段旧快照迟回」。后端版本行严格单调，测试与场景分别模拟了 v1 迟回被 v6 覆盖守卫拒绝。

### 4.2 两端分离的匿名架构

关键是把「身份确认端」和「答案端」拆成两条互不共享账号语义的通道：

| 端 | 接口/入口 | 认证 | 存储 | 能看到什么 |
| --- | --- | --- | --- | --- |
| 身份确认端 | `POST /api/polls/{id}/identity`（会议 cookie 会话） | 既有登录会话 | `poll_identities`：每题每合格成员一行，含 `user_id ↔ 随机 token`、槽位、`claimed_at`（是否领取/参加），**绝不存选项** | 成员只拿到**自己的**本题随机号；主持/业务接口不返回该映射 |
| 答案端 | `POST /api/polls/{id}/answer`、`/receipt` | **仅随机 token**（不校验会议 cookie） | `poll_answers`：只有 `token + choices_json + 回执号 + 时间`，**表结构没有 user_id/name/account 列** | 返回本人收据；聚合只出总数 |
| 公开汇总 | `GET /api/polls/{id}/public-summary`（qid 即能力） | 无 | 读答案聚合 + 版本 | 阈值门控的全会分布与人数/标志/时间 |
| 主持管理 | `GET /api/polls`、`/host`、`close/withdraw/reopen` | 主持 cookie | 同库 | 阈值门控汇总、版本史、撤题受限记录；**无 token/个人映射** |
| 受控后台 | `GET /api/polls/{id}/internal/totals` | 请求头 `X-Internal-Key` | 仅聚合 | 答卷人数、选择总数、各选项计数；`mappingExposed=false` |

随机受理号为 `pa_` + 32 位十六进制（`secrets.token_hex(16)`），每题每人一个；`UNIQUE(poll_id, token)` 与 `UNIQUE(poll_id, user_id)` 兜底。两个窗口用**同一受理号**重复提交相同选择时，服务端返回**同一份收据**（`replayed:true`）且不新增答案行、不重复计人；首次受理后任何**不同**选择返回 409，原始选择锁定。回执查询只按原 token 查原请求，未知 token 返回 404 且**不会创建身份、不会发新号**。

**资格边界（开题前在创建表单与成员面板清楚说明）**：

- 合格名册 = 开题瞬间该会议下 `role=PARTICIPANT 且 status=ADMITTED` 的成员（主持人是出题/管理者，不计入被测名册）；开题后新加入、当时仍在等待区者不在名册，领身份返回 403；
- 开题后被主持人**移出**的成员：其会议 cookie 会话按既有规则立即失效（资料等其他访问 401/403），但 `poll_identities` 行保留、本题原资格仍在——只要他在移出前领取并保存了随机号，就能在**无登录的 `/anon` 页**凭号提交/查回执（答案端不依赖会议会话）。测试 `test_removed_member_can_still_answer_with_issued_token` 与 scenario Part E 真实证明了这一点；
- 会议结束会自动关闭所有进行中的问卷并定稿，但不删除任何真实答案。

**匿名的诚实边界**：不要求抵抗「平台两端系统管理员串通」的密码学匿名——数据库里身份表与答案表可经 token 这一概念连接；本项目保证的是**应用/API 边界**：普通主持与任何业务接口都拿不到 token↔个人映射或答案明细，受控后台也只有总数；并且不承诺聚合统计绝不可能被逻辑推断出个人（小样本阈值只是限制发布，不是对抗推断的保证）。

### 4.3 撤题、重开与选项改文

- 主持 `POST /api/polls/{id}/withdraw`：状态置 `WITHDRAWN`，答案端对**新槽位**返回 409、停止新收；已收答案与聚合作为该题的**受限记录**保留在主持视图（`restrictedRecord`，含已收总数与各选项计数），不对参会者发布；真实答案绝不删除。
- 主持 `POST /api/polls/{id}/reopen`（可携带改后的题干/选项/窗口）：生成**全新题号**（`polls.seq` 递增）、**全新 id**、按当前在场合格成员**重新冻结名册**、发放**全新随机号**，并以 `reopen_of` 指回旧题；旧随机号在新题路径下查不到身份，返回 403，不能续投；旧题记录与旧选项文案/计数原样保留（选项改文不会污染旧账）。
- 开题前可用 `POST /api/polls`（`openNow:false`）建草稿、`PATCH /api/polls/{id}` 改题/选项，再 `POST /api/polls/{id}/open` 开题；开题后 PATCH 返回 409（题目与选项冻结），改文的正规路径就是撤题→重开。

### 4.4 HTTP 接口一览（OpenAPI 见 `/api/docs`）

`GET /api/polls`（cookie，按角色返回主持管理视图或成员视图）、`POST /api/polls`、`PATCH /api/polls/{id}`、`POST /api/polls/{id}/open`、`GET /api/polls/{id}/host`、`POST /api/polls/{id}/close`、`POST /api/polls/{id}/withdraw`、`POST /api/polls/{id}/reopen`、`POST /api/polls/{id}/identity`（身份端）、`GET /api/polls/{id}/public-summary`、`POST /api/polls/{id}/answer`（答案端，仅 token）、`POST|GET /api/polls/{id}/receipt`、`GET /api/polls/{id}/internal/totals`（`X-Internal-Key`）。问卷变更同时经既有 SSE 总线发布 `poll_changed/poll_result/poll_closed/poll_withdrawn`，前端另有 2 秒轮询与事件触发刷新双保险。

### 4.5 前端页面

- 房间左侧栏新增 **匿名问卷面板**（`frontend/src/components/PollPanel.tsx` + `PollResultView.tsx`）：主持侧为出题表单（单选/多选切换、动态选项、窗口秒数、边界说明）、逐题卡片（比例条、人数/标志/更新时间/版本史、第 30 秒依据横幅、收题/撤题/重开改文、内测总数核对）；成员侧为边界说明、领取受理号、单选 radio/多选 checkbox 作答、收据、实时汇总与从众提示。
- 独立答案端 **`/anon`**（`frontend/src/components/AnonAnswer.tsx`，由 `main.tsx` 按路径挂载，不依赖会议 App 与会话）：支持 `?poll=<题号>&token=<受理号>` 深链自动加载题目并恢复收据，也可手填题号/受理号；nginx 与 FastAPI 的 SPA 回退均保证 `/anon` 深链返回同一 `index.html`。
- 被移出会议的提示页提供「凭受理号前往匿名答案页」入口。

## 5. 模拟传输参数

- 40 页 × 10 KB = 400 KB；每人**串行** 40 KB/s ⇒ 每页 0.25 s，整套 10 s（页字节由后端 `backend/app/simulator.py` 生成为**恰好 10240 字节**的合法 SVG，测试校验）。
- 共享从第 2 页开始；主持人第 5 秒跳第 30 页。近页需补 29/30/31（30 KB、0.75 s），因有 2 s 资料端暂停则 7.75 s 才可用；取消下载不触发离会。

---

## 6. 目录结构

```
backend/
  app/main.py          FastAPI 入口（同时托管构建后前端，挂载 polls 路由）
  app/state.py         会议状态机：成员/共享/交接/个人视图/快照；结束会议联动关闭问卷
  app/polls.py         匿名问卷领域规则：冻结名册、随机受理身份、token 答案、
                       幂等收据、阈值发布、六版修订、撤题/重开、受控总数
  app/poll_scenario.py 统一事件样例 + 匿名边界的确定性回放（41 项检查）
  app/db.py            SQLite schema（含 polls/poll_identities/poll_answers/poll_versions）
  app/storage.py       资料导入（安全过滤、候选态）
  app/security.py      SVG/图片校验
  app/simulator.py     40×10KB 模拟资料生成
  app/sim.py           唯一定时模型 + 两路对比
  app/routers/api.py   HTTP/SSE API（/api/docs 提供 Swagger UI）
  app/routers/polls.py 匿名问卷 HTTP API（cookie 身份端 + token 答案端 + 受控总数）
  scripts/seed_demo.py     播种演示会议
  scripts/poll_scenario.py 问卷验证脚本入口（make poll-scenario）
  tests/               33 条后端规则测试（含 test_polls.py 15 条）
frontend/src/
  App.tsx              房间主流程（左栏挂载 PollPanel；移出页提供 /anon 入口）
  main.tsx             /anon 路径挂载独立 AnonAnswer
  types.ts / lib/api.ts / lib/poll.ts   类型、API、版本守卫与受理号本地存储
  components/PollPanel.tsx      主持出题/汇总/撤题重开 + 成员领号/作答/收据
  components/PollResultView.tsx 全会汇总条与人数/标志/时间/版本元数据
  components/AnonAnswer.tsx     独立 token-only 匿名答案页
  components/          入口、等待区、舞台、成员、资料、浏览、传输状态
e2e/
  run_e2e.py / run_pause.py  既有真实浏览器 E2E
  run_poll.py                匿名问卷真实浏览器 E2E（主持/成员/ /anon）
docs/screenshots/      README 截图
```

## 7. 实际验证结论（本环境已执行）

- `backend/.venv/bin/python -m pytest backend/tests -q` → **33 passed**（原有 18 条全部保持通过；新增 `tests/test_polls.py` 15 条覆盖统一样例六版、多选私有计票、资格外成员、双窗重放、改选锁定、阈值门控、旧快照守卫、改文/撤题/重开、移出后凭号作答、未知回执、匿名 API 边界）。
- `backend/.venv/bin/python backend/scripts/poll_scenario.py` → **41/41 项检查通过，`ALL POLL SCENARIO CHECKS PASSED`，退出码 0**：确定性回放题设 20/10 时间线，逐版断言 v1@+30s=3赞2反 60%、v2…v6 计数与时刻、最终 +120s=4赞6反 40%、未答 10 人；会议结束前未答受理号查回执返回 404 且不产生答案；多选 2 人×2 项=选择总数 4/答卷 2 且低于阈值不公开；撤题受限记录、重开新题号/新名册/新号、旧号 403；答案表无账号列、各响应无 token 泄漏；并用 FastAPI TestClient 跑通真实 HTTP 两端分离（cookie 领号、无 cookie 凭号作答、重放同收据、移出后仍可提交、受控 key 总数）。
- 真实 uvicorn（`MEETING_DB=... .venv/bin/uvicorn app.main:app --port 8000`）+ 已构建前端：`GET /api/health` 200；`GET /` 与深链 `GET /anon` 均 200 并返回同一 SPA `index.html`（引用新构建产物 `assets/index-BQTH0Eib.js`）；`GET /api/openapi.json` 含 **12 个 `/api/polls` 路径**；对运行中的服务执行 26 项真实 HTTP 流程检查 → **26 passed, 0 failed**（含 5 份触发 v1=60/40、双窗重放、受控 key 401/200、主持响应无 token、移出成员 cookie 401 后凭 token 提交成功、JS 资产 200）。
- `cd frontend && npm run build`（`tsc -b && vite build`）→ **成功**：44 模块转换，产出 `dist/index.html`、`assets/index-*.css`（30.28 kB）、`assets/index-*.js`（202.08 kB），TypeScript 严格模式无报错。
- 既有回归：`test_rules.py` 18 条与 `test_transport_status.py` 在全量 `pytest tests` 中一并通过，跟会/资料/控制交接/SSE 行为未被破坏。
- 说明（如实记录未执行项）：本容器内 **Playwright Chromium 无法启动**——已安装 playwright 1.49.1 与 Chromium 131（完整二进制存在），并从 Debian 镜像本地提取 162 个依赖包到 `/tmp/chromelibs` 以 `LD_LIBRARY_PATH` 补齐 10 个缺失系统库（`chrome --version` 正常、`ldd` 无缺失），但无头启动仍在早期以 SIGTRAP 核心转储退出（crashpad 初始化异常，疑似本容器内核/seccomp 环境与该 Chromium 构建不兼容）；因此 `e2e/run_poll.py` 与既有 `e2e/run_e2e.py` 的**真实浏览器用例未在本环境实际运行**。`e2e/run_poll.py` 已交付并支持 `CHROME_EXECUTABLE`/`CHROME_LD_LIBRARY_PATH` 指向可用浏览器，在具备 Chromium 系统库的环境可直接 `python ../e2e/run_poll.py` 执行。未在本环境执行 Docker 构建（容器内无 docker 命令）；Dockerfile/Compose 已随新接口与 `POLL_INTERNAL_KEY` 更新，为交付配置。

## 8. 截图

![入口](docs/screenshots/01-lobby.png)
![主持人视图](docs/screenshots/04-host-follow.png)
![参会者跟随](docs/screenshots/05-participant-follow.png)
![自由浏览](docs/screenshots/06-independent-browse.png)
![控制交接待接受](docs/screenshots/07-handover-pending.png)
