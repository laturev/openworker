# 浏览器层：能力现状与内置方案

> 浏览器操作是 EcomClaw 的主路径（选品、上架都在网页里），不能是“能用就行”的配件。
> 本文件记录实测能力、ego 的范式，以及内置方案。

## 1. 上游现状（fork `main`）

`coworker/connectors/browser_automation.py`：

- Playwright `chromium.launch(headless=False)`，**非持久上下文**：每次会话全新浏览器，
  登录态不保留；
- 单 context、一个 `new_page`；已有 `browser_list_tabs` / `browser_switch_tab` 两个页签工具；
- 有导航地址守卫（`_guard_route`，拦内网/元数据地址）；
- **没有 CDP**、没有持久 profile、装不了扩展、没有“交给用户操作再拿回来”。

## 2. ego 的范式（实测，ego lite 0.6.4）

ego-browser 是给人和 Agent 共用的 Chromium。它的强项不是“能点按钮”，而是三件事：

1. **空间（TaskSpace）**：一个目标一个空间，里面多页签、可被用户接管再交回；
2. **语义快照**：`page.snapshot()` 返回带 ref 的无障碍树，点 `@21` 而不是猜 CSS；
3. **用户在场**：登录/验证码时 `handOff()`，用户操作完 `userPage()` 接着跑；
   还有 `adopt()` 接管用户自己开的页签。

另有：`page.cdp()` / `task.cdp()` 原始协议、下载/上传、弹窗、对话框、鼠标键盘、
截图、`page.fetch()`（带页面 cookie 的请求）。这些能力上游都没有。

## 3. 内置方案（推荐）

不依赖 ego 应用，按 ego 的范式自己做一层，放在 `coworker/ecom/browser/`，
不改 `browser_automation.py`：

```
BrowserHost                     # 一个进程，管所有会话
 └─ profile: supplier | store-pdd | …
     └─ Chromium/Edge 实例（--user-data-dir + --remote-debugging-port）
         └─ Space（一个目标）
             ├─ Page p1 / p2 …（页签，稳定 label）
             └─ 证据：URL / 快照 / 截图 / 操作回执
```

### 3.1 引擎

| 选项 | 说明 | 取舍 |
|---|---|---|
| 内置 Chromium（随包分发） | Playwright 的 Chrome for Testing，版本固定 | 体积 +200–300MB；行为最可控 |
| 系统 Edge/Chrome | 复用已安装浏览器，`open` 到系统层再 CDP attach | 零体积；依赖用户环境 |
| ego lite | 直接调 `ego-browser nodejs` | 能力最全；第三方依赖，不适合当产品底座 |

**建议**：优先内置 Chromium；没有时回退系统 Edge/Chrome；ego 作为可选桥接。
内置的另一个好处：版本固定，快照/CDP 行为不会因用户升级浏览器而漂移。

### 3.2 连接方式

- 专用 `--user-data-dir`（`profiles/<role>`），持久登录；
- `--remote-debugging-port=<port>`，Python 侧 `connect_over_cdp`；
- **不能接管默认配置目录**：Chrome/Edge 136+ 禁止对默认 profile 开调试端口；
- 启动必须离开 Agent 子进程的沙箱（实测：子进程直接起 Chromium 导航会卡，
  用 `open` 提到系统层后正常）。

### 3.3 能力清单（第一期）

| 能力 | 实现 |
|---|---|
| 多页签 | `context.pages` + 稳定 label（p1、p2），`list_tabs` / `open_tab` / `close_tab` / `switch_tab` |
| 语义快照 | `page.accessibility.snapshot()` + `containsPoint` 合并成带 ref 的树（ego 风格） |
| 定位与操作 | ref → ElementHandle / selector；click / fill / select / press / hover |
| 截图 | 每步可选，存 `runs/<run>/<step>.png` |
| 导航守卫 | 复用 `web/guard.check_url`，CDP 不绕过 |
| 用户接管 | `hand_off()`：把窗口交给用户，完成后 `take_back()` |
| 原始 CDP | `page.cdp(method, params)` 逃生口 |
| 上传/下载 | `set_input_files` / `expect_download` |

第二期：弹窗/对话框自动处理、多角色并行、失败自愈（快照 diff）、选择器学习。

### 3.4 为什么不是“再包一层 Playwright 工具”

上游的 browser_* 工具是给通用聊天用的，不是给固定流程用的：

- 没有页签归属，流程跑到一半用户点了别的页签就串；
- 没有登录态，每一步都要重新登录；
- 没有证据链，出错无法回放。

EcomClaw 需要的是“可回放的会话”，不是“一堆原子工具”。

## 4. 实测记录（本机，2026-12-10）

| 项 | 结果 |
|---|---|
| 本机浏览器 | 无 Google Chrome；Microsoft Edge 158；Playwright 缓存 Chromium 149 |
| CDP attach 已启动的 Edge | 成功（协议 1.3） |
| 打开页面、读标题 | 成功 |
| 多页签 | 成功（2 个） |
| 同一 profile 重启后登录态 | localStorage 保留 |
| Agent 子进程直接起 Chromium 后导航 | 沙箱下卡住；`open` 到系统层后正常 |
| Playwright 1.66 自带内核 | 需要 chromium-1259，本机未下完（代理慢）；应用应固定版本随包带 |

## 5. 待定

1. 内置 Chromium 随包分发（体积换稳定）还是先只用系统 Edge/Chrome？
2. 第一期是否要 ego 桥接（给已经装了 ego 的机器多一个入口）？
