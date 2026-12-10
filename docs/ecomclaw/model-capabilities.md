# 模型能力解析：问题与修复方案

> 关联：`docs/model-settings.md`、`coworker/providers/capabilities.py`、
> `coworker/providers/matrix.py`、`coworker/providers/live_models.py`。
> 现场诊断记录：`/Users/more/Archive/WS/oworker/92606161-3a3/image-context-diagnosis.md`。

## 1. 现象

用户把 OpenWorker 指向自建的 OpenAI 兼容网关（Magpie，`http://127.0.0.1:3425`），
模型 id 是网关自己的路由名（如 `group/deepseek-v4.1-flash`）。网关的 `/v1/models`
明确声明 `modalities.input = ["text", "image"]`，模型本身也能识图；但 OpenWorker：

- 把用户消息里的 `image_url` 替换成 `[image attachment — not viewable by this model]`；
- 换任何 `group/*` 模型都一样；
- 只有换成能力表里存在的裸 id（如 `gpt-5.6-sol`）才恢复读图。

也就是说：**能力判断在图片发出之前就做完了，判错就没有第二次机会。**

## 2. 根因

`capabilities_for(model)` 的判定链条是：

1. `matrix.entry_for(model)`：**精确匹配** `model_catalog.json` 里人工维护的行；
2. 没命中 → `live_models.facts_for(model)`：只匹配**当前 provider 列表里的同 id**；
3. 都没命中 → 按 provider 前缀 / 模型名前缀猜，猜不到就 `vision=False`。

这条链在三种情况下必然判错：

| 情况 | 为什么判错 |
|---|---|
| 网关路由别名（`group/…`、`vendor/…`） | 表里没有这个全名；`:` 切分拿不到 provider；前缀启发式也认不出 `group/` |
| 自己输入的自定义模型 id | 不在 provider 的 `/models` 列表里 → 没有 live facts |
| 已知厂商的新多模态模型 | 启发式把 deepseek/glm/kimi/qwen/… 整族写死 `vision=False` |

而且**判错是静默的**：没有告警、没有覆盖入口，用户只能靠“图片消失了”发现。

## 3. 修复原则

1. **用户显式声明 > 供应商今天的事实 > 人工维护的目录 > 启发式猜测。**
2. **别名不要求用户改名**：能按“归一化后的模型名”找到事实/目录行，就复用。
3. **判错要可解释**：每个字段都能说出它来自哪一层（user / provider list / catalog / heuristic）。
4. **不为了猜对而冒险**：未知模型仍然保守，但用户有明确入口改，且改完立刻生效。

## 4. 落地设计

### 4.1 用户覆盖（per-model / per-namespace）

复用已有的 `model_config.json`（`~/.openworker/model_config.json`），新增 `capabilities`：

```json
{
  "group/deepseek-v4.1-flash": {
    "capabilities": { "vision": true, "pdf": false }
  },
  "group/*": {
    "capabilities": { "vision": true, "parallel_tool_calls": true }
  }
}
```

- 字段：`tools`、`vision`、`pdf`、`parallel_tool_calls`，都是布尔。
- 匹配：先精确 id，再最长前缀通配（只支持结尾 `/*`），字段级合并，精确优先。
- `context_size` 已经存在，窗口不再另开机制。

### 4.2 解析顺序（`capabilities_for`）

```
1. model_config.capabilities 精确 id
2. model_config.capabilities 前缀通配
3. live facts（精确 id → 归一化名）
4. model_catalog（精确 id → 归一化名）
5. 启发式（先用归一化名；别再被 group/ 之类前缀骗到）
6. 保守默认
```

归一化：取 `provider:` 之后的最后一段、或最后一个 `/` 之后的段，小写比较。
例如 `group/deepseek-v4.1-flash`、`deepseek:deepseek-v4-flash`、`deepseek-v4-flash`
视为同一名字候选。

### 4.3 可解释性

新增 `resolved_capabilities(model) -> (caps, sources)`，`sources` 逐字段给出
`user | provider | catalog | heuristic | default`。`GET /v1/settings/model-config?model=`
返回这组来源，设置页和排障脚本都能直接读。

### 4.4 图片降级的提示

保留占位符（不能把图片发给纯文本模型），但文案带上可执行的下一步：
“在模型设置里打开 vision，或换一个支持图片的模型”。同一条消息只提示一次。

## 5. 不在本次范围

- **发图试探 + 自动学习**：先发、被 400 再降级并记住。这个方向是对的（和上游
  overflow learner 同思路），但它要动 provider 重试路径，单独做。
- **GUI 能力开关**：本次只落文件 + API；设置页开关随后接。
- **上游 PR**：不做（2026-12-10 定）。这个修复只留在 fork 里用：
  `laturev/openworker` 的 `ecomclaw/foundation` 分支。上游改动走到
  `coworker/providers/capabilities.py` 时，按本文件 §4 的顺序手工对齐即可，不对外提 PR。

## 6. 验收

1. `group/deepseek-v4.1-flash` + `group/*: {vision: true}`：图片原样进入请求。
2. 同上，但只配 `deepseek-v4.1-flash`（不带前缀）：不影响 `group/…`（精确匹配优先，通配其次）。
3. 网关 `/v1/models` 列出该 id 且声明 image 时，不配覆盖也能读到 vision（事实层生效）。
4. 未知模型不配覆盖：仍然保守（vision=False），提示里能告诉用户怎么改。
5. `pytest tests/test_providers.py tests/test_model_config.py tests/ecom/` 全绿。
