# 模型能力：问题、约束与适配器方案

> 状态：**方案未实施**。此前直接在 `capabilities.py` 里加覆盖层的那版已回滚（`c7c29e8f`），
> 因为方向改为“适配器 + 不动 OpenWorker 的判定逻辑”。
> 现场诊断：`/Users/more/Archive/WS/oworker/92606161-3a3/image-context-diagnosis.md`。

## 1. 现象（复述）

自建网关（Magpie，`http://127.0.0.1:3425`）的模型 id 是路由组名，如
`group/deepseek-v4.1-flash`。网关 `/v1/models` 明确写了
`modalities.input = ["text","image"]`、`tool_call: true`、`context_window: 1048576`，
模型也确实能识图。但 OpenWorker 在发请求前就把 `image_url` 换成了
`[image attachment — not viewable by this model]`。

## 2. 根因（代码证据，2026-12-10 核对 fork `main`）

1. **能力判定是全局的，不经过 provider 自己。**
   `ProviderRouter.capabilities(model)` 直接调 `capabilities_for(model)`；
   `ProviderClient` 无法声明自己的能力。所以“写一个新 provider 适配器”并不能带出能力，
   除非改全局判定或往它的数据源里加东西。
2. **自定义 provider 是“无能力声明”的。**
   `providers/registry.py::_custom_provider_descriptor` 的注释写明
   “there is no catalog or capability claim here”；界面上的自定义提供商只负责
   base URL + key + 用户手填模型 id。
3. **自定义 provider 的 `/v1/models` 只被读了 id/标签/长度。**
   没有专属 reader 的 provider 走 `live_models._BARE`（`_bare_reader([])`）：
   只取 `id`、`display_name`、`context_length/context_window`，
   **完全不读 `modalities`、`tool_call`、`supported_parameters`**。
   所以 Magpie 在列表里声明“能看图”也不会进入能力判定。
4. **判定顺序只有三层**：精确 id 查 `model_catalog.json` → 名字/前缀启发式 → 保守默认
   （`vision=False`）。`group/*` 既不在目录里，也不匹配任何前缀规则，直接落到默认值。

一句话：**能力只来自“内置目录数据”和“名字猜测”，没有任何运行时声明通道。**

## 3. 因此“适配器”能做什么、不能做什么

| 做法 | 是否改逻辑 | 能否让 `group/*` 有 vision | 代价 |
|---|---|---|---|
| 写一个新的 provider 适配器（descriptor + client） | 否（新增模块 + 注册） | **不能**，能力判定绕过了 provider | 看着像修了，实际无效 |
| 本地代理 + 借用目录里已有的 id（如 `gpt-5.6-sol`） | 否 | 能，立即可用 | UI 名字对不上；依赖目录里恰好有合适行 |
| 往 `model_catalog.json` 加数据行（key 用自定义 provider 名） | 否（数据） | 能，精确匹配 | 每个网关/模型加一行；上游升级时文件可能冲突 |
| 改 `capabilities_for` 的判定顺序 | 是 | 能 | 已回滚，用户否决 |

### 推荐：目录数据 + 生成器

自定义 provider 叫 `magpie` 时，`group/deepseek-v4.1-flash` 在应用内的全名是
`magpie:group/deepseek-v4.1-flash`。`model_catalog.json` 里加一行同名数据即可：

```json
{
  "magpie": {
    "note": "Read from the local Magpie gateway's /v1/models on 2026-12-10.",
    "models": {
      "group/deepseek-v4.1-flash": {
        "label": "DeepSeek V4.1 Flash · Magpie",
        "tools": true,
        "vision": true,
        "pdf": false,
        "parallel_tool_calls": true,
        "context": 1048576,
        "note": "gateway declares modalities.input=[text,image], tool_call=true"
      }
    }
  }
}
```

- 这是**数据**，不是逻辑；`capabilities_for` 的精确匹配本来就会命中。
- 适配器的工作 = 读网关 `/v1/models`，生成这段数据（脚本，可重复跑），
  再加一个校验：目录里声明的 vision 必须与网关声明一致。
- 已安装的 0.3.1 是无法用这个办法的（目录随包发布）；它只能继续用“借 id”的代理方案。

### 仍然要一个代理吗

只有两种情况需要：

1. 要给 **0.3.1 已装应用**用（它没有运行时目录）；
2. 网关协议不是标准 OpenAI（字段/流式/工具调用需要翻译）。

Magpie 目前是标准 OpenAI Chat Completions，所以 EcomClaw 自身不需要代理，
只需要目录数据。代理一旦引入，就多一个常驻进程和一条故障链路，不建议默认开。

## 4. 待定（需要拍板）

- 自定义 provider 在界面里最终叫什么？目录数据的 key 必须与它一致（建议 `magpie`）。
- 目录行由脚本生成后**提交进仓库**（随构建走），还是构建时生成（需要改打包流程）？
  建议前者：可 diff、可回滚。
- 是否还需要覆盖“未来新模型自动出现”：可以让生成器在发现新 id 时只写
  `tools/context`，vision 留给人工确认，避免把网关的误报直接当成事实。

## 5. 验收

1. 界面上把 Magpie 加为自定义 provider，模型 id 用 `group/deepseek-v4.1-flash`；
   会话里发图，图片原样到达网关（不再出现占位符）。
2. `model_catalog.json` 校验通过，`pytest tests/test_model_catalog.py` 全绿。
3. 删除目录行后，行为回到修复前（可回滚、无隐藏状态）。
