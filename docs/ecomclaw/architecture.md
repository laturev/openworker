# EcomClaw 架构（v0.1 · 规划稿）

> 底座：OpenWorker（`andrewyng/openworker`，MIT）。
> 本仓库 `laturev/openworker` 是它的 fork，EcomClaw 只在这层之上加电商能力。

## 1. 定位

EcomClaw 是一个**电商工作台**：在同一个桌面应用里打开供应商网站，用 AI 选品、调研、入库，
再把仓库商品上架到自营店铺（第一版：拼多多）。

不做的事：

- 不重写 OpenWorker 的 agent loop、provider、权限、会话、审批。
- 不内嵌 Chromium，不做自己的浏览器内核。
- 不先做看板、不做多店、不做团队协作。

一句话边界：**底座负责“能干活”，EcomClaw 负责“懂这条链”**。

## 2. 分层

```
┌────────────────────────────────────────────────────────────┐
│ L2 工作台 UI（React/TS，surfaces/gui）                      │
│    任务列表 · 商品详情 · 浏览器页签 · 审批卡                 │
├────────────────────────────────────────────────────────────┤
│ L1 EcomClaw 域层（新增 coworker/ecom/）                     │
│    数据模型 · SQLite · 服务 · 工具注册 · HTTP API           │
├────────────────────────────────────────────────────────────┤
│ L0 OpenWorker 底座（尽量少改）                              │
│    engine · providers · tools · sessions · approvals        │
│    connectors/browser_automation.py（Playwright）            │
└────────────────────────────────────────────────────────────┘
         │
         ▼
  外部系统：1688（供应商）、拼多多商家后台（店铺）
  通过 Playwright + 站点适配器访问，不依赖官方 API 的可用性
```

### 代码落点

| 层 | 目录 | 允许的改动 |
|---|---|---|
| L0 | `coworker/`（除 `ecom/`）、`harness/`、`surfaces/gui` 既有文件 | 只加 hook：入口注册、持久化 profile、模型能力修复 |
| L1 | `coworker/ecom/`（新增） | 全部业务逻辑 |
| L1 | `tests/ecom/`（新增） | 域层测试 |
| L2 | `surfaces/gui/src/ecom/`（新增）+ 一处路由注册 | 新页面 |
| L3 | `coworker/ecom/adapters/` | 站点选择器、抓取、表单填写 |

**唯一硬规则**：业务代码不写进上游核心文件。上游更新时，冲突面应该只有几个注册点。

## 3. 核心数据模型

以**仓库**为中心，店铺只是仓库的投影（这是第一版最重要的一个决定）。

```
Supplier（供应商站点/账号）
  └─ Capture（一次抓取：URL、时间、DOM/截图证据）
       └─ Product（仓库商品，唯一主键，跨店复用）
            ├─ ResearchReport（调研：评分、卖点、风险、竞品价）
            ├─ ListingDraft（上架草稿：标题/图/价/属性/类目）
            └─ StoreProjection（投影：店铺、外部商品 id、状态）

Run（一次任务执行）
  └─ Step（页面/输入/输出/截图/时间，可回放）
```

字段约定：

- `Product.source_url`、`source_capture_id`：能追溯回哪次抓取。
- `ListingDraft.status`：`draft → ready → submitted → live → rejected`，**提交动作只能由人触发**。
- `StoreProjection.actual_*`：店铺后台真实状态，与工作台推断冲突时以它为准，并写一条
  `Divergence` 记录（推断错了什么、真实值是什么）。
- 所有金额用整数分，不用浮点。
- 存储：单个 SQLite（`~/.openworker/ecomclaw.db` 或工作区 `.ecomclaw/`），证据文件放
  `.ecomclaw/runs/<run_id>/`。先不引入 Postgres/队列。

## 4. 第一条纵向切片（MVP）

```
1688 商品页（已登录）
  → 抓取（标题/主图/SKU/价格/起订量/供应商）
  → 入库（去重：source_url + 供应商 id）
  → 调研（竞品价、评论痛点、合规风险；产出评分 + 理由）
  → 生成拼多多上架草稿（标题、主图、SKU、类目、价格建议）
  → 在拼多多后台把表单填好，停在“提交”之前
```

验收（缺一不算完成）：

1. 整条链一次跑通，中途不手工复制粘贴。
2. 每一步可回放：页面 URL、输入、输出、截图。
3. 除最后提交外 0 手工；提交必须人工确认。
4. 出错停在明确的一步，不静默跳过、不猜。
5. 同一个 1688 链接抓两次，不会在仓库里出现两条商品。

不做：批量导入、自动定价提交、客服、订单同步、第二个店铺。

## 5. 浏览器层

现状（上游）：`connectors/browser_automation.py` 用 Playwright `chromium.launch()` 起
**非持久 Chromium**；多页签工具已有（`browser_list_tabs` / `browser_switch_tab`），
但没有持久 profile，也没有 CDP。

EcomClaw 改成 **CDP 优先**（2026-12-10 实测可行）：

```
每个角色一个专用浏览器实例
  supplier  → --user-data-dir=profiles/supplier --remote-debugging-port=9222
  store-pdd → --user-data-dir=profiles/store-pdd --remote-debugging-port=9223
        ↓  connect_over_cdp(url)
  页签表（context.pages / new_page）→ 每个页签绑定一个 Run 的步骤
```

要点：

1. **必须用专用 `--user-data-dir`**。Chrome/Edge 136+ 不允许对默认配置目录开调试端口，
   所以“直接接管用户日常浏览器”走不通；每个角色第一次登录一次，之后持久保留。
2. **CDP 只做连接方式，不绕过地址守卫**。`browser_automation.py` 的导航守卫
   （`_guard_route`）要继续生效；不能因为换了通道就放开内网地址。
3. **页签可回放**：每步记录 URL、标题、截图、操作摘要；切换页签也是证据。
4. **降级路径**：没有可用 Chromium 时，退回 `launch_persistent_context`（Playwright
   自带内核），功能少但不阻塞。

实测记录（本机，2026-12-10）：

| 项 | 结果 |
|---|---|
| 本机浏览器 | 无 Google Chrome；Microsoft Edge 158（Chromium）；Playwright 缓存 Chromium 149 |
| `connect_over_cdp` 连接已启动的 Edge | 成功（协议 1.3） |
| 经 CDP 打开页面、读标题 | 成功 |
| 多页签（`new_page`） | 成功（2 个页签） |
| 同一 `user-data-dir` 重启后登录态 | localStorage 保留 |
| 由 Agent 子进程直接启动 Chromium 后导航 | 本机沙箱下会卡住；用 `open` 启动到系统层后正常 |

不做：内嵌 Chromium、加载 Chrome 插件、供应商账号和店铺账号同 profile（必须隔离）。

## 6. Agent 边界

Agent 做判断和草稿，人做承诺：

| 动作 | 谁做 | 说明 |
|---|---|---|
| 抓取、入库、调研打分 | Agent | 可重复、可回放 |
| 生成上架草稿 | Agent | 价格只给建议区间 |
| 填店铺表单 | Agent | 停在提交前 |
| 提交上架、最终定价、退款 | 人 | 工具层直接不给提交权限 |
| 店铺真实数据回写 | 同步任务 | 与推断冲突时记 `Divergence` |

工具（第一批，挂在 `coworker/ecom/tools.py`）：

- `ecom_capture(url)`：抓取并入库，返回 `product_id` + 证据路径。
- `ecom_research(product_id)`：调研并落 `ResearchReport`。
- `ecom_draft_listing(product_id, store)`：生成草稿。
- `ecom_fill_store_form(draft_id)`：填表，停在提交前，返回截图。
- `ecom_compare_actual(draft_id)`：拉店铺真实状态，写 `Divergence`。

工具全部走现有 tool registry 和审批机制，不绕过权限。

## 7. 对上游的改动清单

按“能不能不提 PR”排序：

1. **模型能力来源**（见 `model-capabilities.md`）——在 `capabilities.py` 加一个 capability source
   注册点（约 20 行），适配器在 `coworker/ecom/providers/` 里注册；目录/启发性判定未改。
   只保留在 fork，不提上游 PR（2026-12-10 定）。
2. **浏览器层（CDP，见 `browser.md`）**——放在 `coworker/ecom/browser/` 新模块里自己连 CDP，
   不改 `connectors/browser_automation.py`；上游那套继续作为降级路径。
3. **工作台入口**（标题、首屏、EcomClaw 页签）——纯前端，fork 内做。
4. **构建/发布渠道**——fork 内做，不动上游 CI。

原则：能用配置/数据/新目录解决的，不改上游；必须改的，一个改动一个 PR。

## 8. 里程碑

| 阶段 | 交付 | 判定 |
|---|---|---|
| M0 | fork + 能力修复 + 空壳工作台能起 | 本机 `make dev` 起得来，能力单测过 |
| M1 | 1688 → 仓库 → 草稿 → 拼多多表单（停提交前） | 真实商品跑通 3 次，0 静默失败 |
| M2 | 真实上架 1 个商品 + 真实驳回原因回写 | 有 1 条 `Divergence` |
| M3 | 第二个供应商站或第二个店 | 只加 adapter，不改域层 |

## 9. 风险

- **登录与风控**：1688/拼多多都可能触发验证码、限流、封号。第一版只用本人账号、低频、
  人工在环；不做多账号轮换。
- **选择器脆弱**：站点改版即失效。所有选择器集中在 `adapters/<site>/selectors.*`，改版只改一处。
- **合规**：抓取公开页面、图片版权、商品资质（3C/食品/化妆品）必须进调研评分，不能只看利润。
- **数据一致性**：店铺后台是唯一事实源；冲突必须记录，不能悄悄以工作台为准。

## 10. 非目标（本阶段明确不做）

微服务、消息队列、K8s、独立账号体系、移动端、插件市场、自动客服、自动定价提交。
