# 模型能力：问题、根因与 capability source

> 状态：**已实现**（`ecomclaw/foundation`，2026-12-10）。
> 现场诊断：`/Users/more/Archive/WS/oworker/92606161-3a3/image-context-diagnosis.md`。

## 1. 现象

自建网关（Magpie，`http://127.0.0.1:3425`）的模型 id 是路由组名，如
`group/deepseek-v4.1-flash`。网关 `/v1/models` 明确写了
`modalities.input = ["text","image"]`、`tool_call: true`、`context_window: 1048576`，
模型也确实能识图。但 OpenWorker 在发请求前就把 `image_url` 换成了
`[image attachment — not viewable by this model]`。

## 2. 根因

1. **能力判定是全局的**：`ProviderRouter.capabilities()` 直接调
   `capabilities_for(model)`，不经过 provider。写一个新 provider 适配器并不能声明能力。
2. **自定义 provider 无能力声明**：`registry.py::_custom_provider_descriptor`
   的注释写着 “there is no catalog or capability claim here”。
3. **自定义 provider 的 `/v1/models` 只被读 id/标签/长度**：
   没有专属 reader 的 provider 走 `live_models._BARE`，`modalities`、`tool_call`
   被丢弃。
4. **`capabilities_for` 只有三层**：精确 id 查目录 → 名字启发式 → 保守默认。
   `group/*` 三层都不命中，直接 `vision=False`。

一句话：能力只能来自“内置目录数据”或“名字猜测”，没有运行时声明通道。

## 3. `model` 是什么

`capabilities_for(model)` 收到的是**会话里的完整模型 id 字符串**，不是裸模型名：

| 形式 | 例子 | 说明 |
|---|---|---|
| 裸 id | `gpt-5.6-sol` | OpenWorker 的默认路由（OpenAI） |
| 标准提供商 | `openai:gpt-5.5`、`anthropic:claude-opus-5` | `provider:model` |
| 裸 id 带冒号 | `ollama:qwen3-coder:30b` | 只切第一个冒号 |
| 裸 id 带斜杠 | `together:zai-org/GLM-5.2`、`openrouter:z-ai/glm-5.2` | 转售商的全名 |
| 云账户 | `openai-codex:gpt-5.6-sol` | 订阅套餐 |
| 复合 id | `bedrock:claude/anthropic.claude-sonnet-4-6-v1:0`、`vertex:gemini/gemini-3.1-pro-preview` | provider 自己拼出来的 |
| 自定义提供商 | `magpie:group/deepseek-v4.1-flash` | 网关路由组 |

它来自会话的 `model` 字段（用户在模型选择器里选的那个字符串），engine 在发请求前
和组装消息时都把它原样交给 `capabilities_for`；`ProviderRouter` 只用前缀选客户端，
不负责能力。

## 4. 修法：capability source 装饰器

`coworker/providers/capabilities.py` 增加一个注册点（原有判定顺序不变）：

```python
@capability_source
def gateway_declared(model: str) -> Optional[ModelCapabilities]:
    ...
```

- 来源函数先跑：`capabilities_for()` 依次询问已注册的 source，谁认出这个 id 就用谁；
  返回 `None`、抛异常、模块不存在都不影响原来的目录/启发式路径。
- 没有改动 `matrix.py`、`router.py`、`engine.py` 的任何判定逻辑。

### 4.1 主来源：Pi 的模型目录（`pi_registry.py`）

`@earendil-works/pi-ai` 自带 43 个提供商、约 1,700 个 chat 模型的目录，每个模型写明
`input: ["text","image"]`、上下文、最大输出、是否推理。适配器把它映射成
`ModelCapabilities`：

- 提供商别名：`gemini → google`、`vertex → google-vertex`、`kimi → moonshotai`、
  `qwen → qwen-token-plan`、`bedrock → amazon-bedrock`；
- id 匹配：完整 id → 去掉命名空间 → 去掉 Bedrock 的 `-v1:0`；
- **只按 provider 匹配**，自定义 provider 不会去别的目录里猜（那是网关声明的活）；
- `vision = "image" in input`；`tools` 对 chat 模型为真；`pdf` 只在声明了 pdf/file 时为真；
- 已被人工目录收录的 id 继续用目录答案（比如 Groq gpt-oss 的并行工具调用被 pin 成 false）。

数据快照在 `coworker/ecom/providers/pi_models.json`（168KB，来自 pi-ai `1.9.1`），
刷新命令：

```bash
python scripts/refresh_pi_models.py --version 1.9.1
```

运行时不需要 Node，也不联网。

### 4.2 精确来源：`coworker/ecom/providers/declared.py`

- 只问**自定义 provider**，且端点必须是 loopback（`127.0.0.1` / `localhost` / `::1`），
  或在 `ECOMCLAW_CAPABILITY_GATEWAYS=magpie,other` 里点名（远程网关）。
- 用 UI 里保存的 provider 配置（`provider:<name>` 的 `base_url` / `api_key`）请求
  `/v1/models`，2 秒超时。
- 解析 `modalities.input` / `tool_call` / `supported_parameters`：
  `image` → vision，`pdf`/`file` → pdf，`tool_call` → tools。
- 只信**有声明**的行；列表里没写能力的模型不覆盖启发式。
- 缓存 5 分钟；失败缓存 30 秒后重试；任何异常都回落到原路径。
- id 支持别名：`magpie:vendor/deepseek-v4.1-flash` 会按裸名匹配
  `deepseek-v4.1-flash`。

### 4.3 判定顺序

1. 网关声明（只对本地/点名的自定义 provider）
2. Pi 目录（覆盖面最大）
3. 人工目录 `model_catalog.json`（pin 过的逐后端差异）
4. 名字/前缀启发式
5. 保守默认

### 实测（真实 Magpie）

```
magpie:group/deepseek-v4.1-flash -> vision True  tools True  parallel True
magpie:group/nope                -> vision False tools True  (启发式回退)
```

单测：`tests/test_ecom_declared_capabilities.py`（8 条：声明、别名、静默行、纯文本、
非 loopback、缓存、网关故障、端点判定）。

## 5. 为什么不是目录数据

目录数据也能修，但每加一个网关/模型就要加一行，且 ID 变化就要改文件。
装饰器把“谁知道”交给网关自己，代码里只留一个入口；目录仍然是离线/审核兜底。

## 6. 边界

- 网关声明只在 UI 里注册了该 provider（有 `provider:<name>` 的 `base_url`）后生效；
  名字对不上就退回 Pi/目录，不会误判。
- 网关不声明 `modalities` 时什么都不变（不会瞎猜 vision）。
- Pi 目录不覆盖人工目录里已有的行；要改 pin 过的行，改目录本身。
- 设置页还看不到“能力来自哪一层”；下一版加一个只读接口回显（user / gateway / catalog / heuristic）。
- `capabilities_for` 在缓存失效时会做一次 2 秒上限的 HTTP；本地网关可忽略，
  远程网关建议只对点名的 provider 开。

## 7. 验收

1. UI 把 Magpie 加为自定义 provider，模型填 `group/deepseek-v4.1-flash`；
   发图不再被替换成占位符。
2. `pytest tests/test_ecom_declared_capabilities.py tests/test_providers.py` 全绿。
3. 拿掉 `provider:magpie` 配置后，行为回到修复前（无隐藏状态）。
