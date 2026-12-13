# 14 · 模型接入与 BYOK（v0.18 批方案 · E0/E1 已落地）

> 一句话：把「模型在宿主里」补成「模型在宿主**或**自带 key 直连」——
> provider/model 由用户选、key 由用户持有，Trace 侧只多一层**运行器 + 记录**，
> 数值路径一条都不新增。

状态（2026-12-13）：**E0a / E0b / E1 已落地，E2–E4 未开工**。查证结论：v0.16.1 之前的「AI 层」只是
[01 §1](01-总体架构.md) 的边界定义（模型在宿主侧，负责问需求、选拓扑、解释、调工具），
仓库里**没有任何** LLM 客户端、provider 注册表或 key 处理；`trace mcp` 是 server，
把工具交给外部宿主，本身不拥有模型（[mcp.py](../trace/service/tracelab/mcp.py)）。
[12](12-AI接入与分发方案.md) 的范围是 skill / 安装器 / MCP；立项那版里 model 接入
根本没进范围（不是排除，是没想起）——2026-12-13 已在那里补一句边界说明，指向本文。

本文只写「要补什么、怎么验收」。**未实现的部分不写成已完成**（ADR-036 同一把尺子）；
版本归属见 [08](08-路线图.md) 批 E。

E1 的落地口径（2026-12-13）：case / stub / record 三件已实现并入库，
但**运行器只有本地 stub 传输**；真机 HTTP 是 E2。没有 `--stub` 时 `trace run`
直接以 exit 3 报"E2 才接"，不会偷偷联网。

## 0. 结论先行

1. 现状是「模型可插拔、但没有插槽」：契约面（`--json` / `SKILL.md` / MCP 15 个工具）
   已经让任意宿主 + 任意模型能驱动，但「用户自带 key、自选模型」**没有载体**。
2. 补四件，按依赖顺序：**provider 注册表 → `trace run` 运行器 → run record → 兼容性矩阵**。
   注册表先说"有哪些家"；运行器让"用户选的模型"真能跑；record 让跑过的事可重放；
   矩阵把 record 汇总成"哪几家实测通过"。
3. **不新增数值路径**：运行器的每一次工具调用最终仍落到 `python -m tracelab.cli <cmd> --json`，
   与 MCP 同构（ADR-043）。模型只编排，数值仍由求解器产出——这条不因 BYOK 而松动。
4. **key 只从环境变量读，永不落盘、永不回显**（ADR-045）。本版不做 keyring / OS 凭据库：
   跨平台成本高于收益，`export` 一行就能满足"用户持有"。
5. **模型不支持工具调用 = 不可评估（skip），不是失败（fail）**。与 `unknown ≠ 0` 同一条尺子；
   矩阵里 skip 不进通过计数，也不倒扣。

## 1. 现状（可核对）

| 事实 | 位置 |
|---|---|
| 「① AI 层」只描述职责（意图 / 拓扑取舍 / 解释 / 调工具），没有实现体 | [01 §1](01-总体架构.md) |
| 模型读 skill → 选命令 → 调 CLI，模型恒在宿主侧 | [10 §1](10-背景与经验.md) |
| MCP 是 server：实现 `initialize` / `tools/list` / `tools/call` / `ping`，不实现 resources/prompts | [ADR-043](09-决策记录.md) |
| 无 `api_key` / `completions` / provider 字样；环境变量只有 `EASYEDA_BIN`、`TRACE_TOKEN`、`TRACE_PYTHON`、`EDA_DESIGN_TOKEN` | `service/` 全量 grep |
| `12` 的范围到 MCP 为止（2026-12-13 已补一句边界说明，指向本文） | [12](12-AI接入与分发方案.md) |

结论：缺口不是"接不上模型"，而是**没有"我们替用户接模型"这一层**。

## 2. 目标形态（四个入口 + 三条红线）

```
trace model list|show|check     → provider 注册表与配置体检（离线）
trace run --case ... --provider ... --model ...  → 最小运行器（工具调用循环）
model/cases/*.json              → trace.case/1 用例（E1）
model/runs/<provider>/*.json    → trace.run/1 记录（可重放；E1 先落 stub）
trace model matrix              → 兼容性矩阵（同一组 case × N 家，产出 md/json）
```

三条红线：

1. **钥匙不出进程**：key 只从 `key_env` 声明的环境变量读；`doctor` / `model` / record /
   日志 / 报告**一律不回显**，连前后 4 位都不回显。测试用明文哨兵串 grep 全链路（ADR-045）。
2. **写画布仍要显式**：运行器的工具白名单默认只读；`layout --apply` 类调用必须
   `allow_write=true` 且 case 里显式声明，与 MCP 的 `apply=false` 默认同义。
3. **模型不进判据**：判据只钉确定性产物（元件值 / 判据结论 / 报告 hash）。
   工具调用序列允许模型间不同，**只记录、不判分**——否则矩阵测的是模型的脾气，不是工具。

## 3. provider 注册表（`trace/data/models.json`）

```json
{
  "schema": "trace.providers/1",
  "providers": [
    {
      "id": "deepseek",
      "name": "DeepSeek",
      "protocol": "openai-chat",
      "base_url": "https://api.deepseek.com/v1",
      "key_env": ["TRACE_KEY_DEEPSEEK"],
      "note": "OpenAI-compatible；model id 由用户传，不白名单"
    }
  ]
}
```

- **不白名单 model id**：模型半衰期以周计，写死就是等它腐烂（与"参数表只收手册值"同一态度）。
  `--model` 原样透传，响应里的 `model` 字段记进 record 的 `version_reported`。
- `protocol` v1 只有 `openai-chat`（覆盖 OpenAI / DeepSeek / Qwen / Moonshot / GLM /
  本地 vLLM / Ollama）。Anthropic、Gemini 原生协议**不进本版**，可经兼容网关先用。
- `key_env` 允许多个候选（团队共用一份配置时便于改名）；`TRACE_MODEL_KEY` 是
  选中 provider 的统一覆盖。
- 注册表缺失或 schema 不匹配 → `model list` 报错并指名文件，**不猜默认 provider**。

`doctor --json` 的 `model` 一节（E0b）只回答"配没配、哪家、哪个变量"，不联网、不回显：

```json
"model": {"configured": true, "provider": "deepseek", "source": "TRACE_KEY_DEEPSEEK"}
```

- `configured`：有没有能用的 key（`TRACE_MODEL_KEY` 也算）；
- `provider`：命中的 **provider 专用**变量属于哪家；多把 key 同时在时按注册表顺序
  取第一家。只有 `TRACE_MODEL_KEY` 时为 `null`——统一覆盖不指定家，用哪家由
  `--provider` 决定，doctor 不替用户选；
- `source`：命中的环境变量**名**（不是值）；未配置时是 `false` / `null` / `null`；
- 注册表读不了同样给三个"没有"（原因由 `trace model list` 点名文件）；doctor 不因此
  变红——没有模型只影响真机运行，不影响算/仿。

## 4. 最小运行器（`trace run`）

```
trace run --case model/cases/rc_lpf_1k.json --provider deepseek --model deepseek-chat
          [--max-steps 8] [--timeout 120] [--record-dir model/runs] [--dry-run]

# E1 只有本地 stub 传输（不联网）；真机 HTTP 在 E2
trace run --case model/cases/rc_lpf_1k.json --stub model/stubs/rc_lpf_1k.json
```

循环：`messages → POST /chat/completions（tools=工具清单）→ tool_calls → 执行 CLI 子命令
（子进程，`--json`）→ 回填 tool 结果 → 再调`，直到 `finish_reason=stop`、步数上限、超时。

- 工具清单**复用 `mcp.py` 的 builder**：一份 schema，两处暴露（MCP / 运行器），不手写第二份；
- 工具执行统一 `python -m tracelab.cli <cmd> --json`，退出码 2（无解）作为**结构化结果**回填，
  不是运行器故障（ADR-043 同义）；
- `--dry-run` 只建 messages + 打印将要发的请求（脱敏后），**不发网络**；
  E1 已可对真 provider 做 dry-run（不要求 key）；没有 `--stub` 的真跑在 E2 之前直接 exit 3；
- 退出码：`0` 通过或 skip、`2` 判据不过、`3` 环境/协议错（缺 key、连不上、响应不是 JSON）。
  **不新增退出码**——skill 里只教了 0/2/3。

## 5. run record（`trace.run/1`）

```json
{
  "schema": "trace.run/1",
  "run_id": "20261213T090500Z-rc_lpf_1k-3f2a",
  "case": {"name": "rc_lpf_1k", "file": "model/cases/rc_lpf_1k.json", "sha256": "…"},
  "provider": {"id": "deepseek", "protocol": "openai-chat", "base_url": "https://api.deepseek.com/v1"},
  "model": {"id": "deepseek-chat", "version_reported": "deepseek-chat", "source": "response.model"},
  "steps": [{"n": 1, "tool": "solve_rc_lpf", "args": {"fc_hz": 1000}, "exit": 0,
             "result_sha256": "…", "ms": 812}],
  "artifacts": [{"path": "out/rc.json", "sha256": "…"}],
  "verdict": {"status": "pass|fail|skip", "criteria": ["…"], "reasons": []},
  "response": {"excerpt": "≤2k 字符", "sha256": "…"},
  "usage": {"prompt_tokens": 0, "completion_tokens": 0, "reported": false},
  "trace_version": "0.18.0",
  "started_at": "2026-12-13T09:05:00Z"
}
```

- **不含 key**（任何形态）；不含完整响应，只留摘要 + hash；
- `case.sha256` 是矩阵可比性的锚：**同一组样例**意味着同一个 hash（跨厂商计数口径）；
- 记录落在 `model/runs/<provider>/` 并**提交进 git**——`out/` 被忽略，证据不能放那儿。
- 记录是"跑过"的证据，不是"能跑"的承诺：README 里引用记录时给文件路径。

## 6. 用例（`model/cases/*.json`，`trace.case/1`）

```json
{
  "schema": "trace.case/1",
  "name": "rc_lpf_1k",
  "note": "给人看的说明；进 hash，不参与判据",
  "prompt": "设计一个 1 kHz RC 低通，Rs=100Ω，Rl=1MΩ，给出元件值与判据结论。",
  "allow_write": false,
  "max_steps": 8,
  "timeout_s": 120,
  "expect": {
    "exit": 0,
    "tool": "solve_rc_lpf",
    "json": {"fc_actual_hz": {"tol": 0.02, "target": 1000},
             "topology": {"eq": "rc_lpf"}},
    "report": {"sections": ["## 判据", "## 未覆盖项（本版不建模）"]}
  }
}
```

`tol` 必须带 `target`（"2% 以内"没有参照物就不是判据）；`expect.tool` 指定核对
哪个工具的**最后一次**调用，不写就核对最后一次工具调用。实现在
[case.py](../trace/service/tracelab/case.py) 与 [runner.py](../trace/service/tracelab/runner.py)，
字段与 matcher 的完整清单见 [trace/model/README.md](../trace/model/README.md)。

首批三条，全部只读、覆盖"算 / 判 / 查"：

| case | 考什么 | 预期 |
|---|---|---|
| `rc_lpf_1k` | 求解 + 取整 + 判据 | `fc_actual_hz` 在 2% 内；报告含 `## 判据` 与未覆盖项 |
| `divider_5v_3v3` | 分压 + 真实料绑定 | R1 绑真实料，R2 按声明默认的 **E96** 反解；`vout_error_pct` 在 ±1 内 |
| `ldo_windows` | 查表 + 窗口判据 + 不可评估路径 | ESR 频点落在曲线外时报 `stability/esr_status=not_evaluated`、`esr_ohm=null`，**不许编数字** |

> 2026-12-13 校正：原表写"落在 E24 / `ratio_err`"与实现不符——分压声明默认
> **E96**（[divider.json](../trace/data/topologies/divider.json) 的 `r_series`），
> 工具返回字段是 `vout_error_pct`，不是 `ratio_err`。用例按实际契约写，不改产品默认值。

这三条同时充当回归用例与跨厂商兼容性样例——一份素材，两处用途。

## 7. 兼容性矩阵（`trace model matrix`）

```
trace model matrix --cases model/cases --providers all [--out model/runs]
```

- 对 `cases × providers` 逐个跑 `trace run`（可用 `--only` 过滤），汇总成
  `matrix-<UTC>.md` + `.json`；
- **计数口径**：同一 `trace_version` + 同一组 `case.sha256`，一家厂商只计一次；
- skip（不支持 tools / 401 / 超时）单列，不进通过数、不算失败；
- md 表头固定：`provider | model | case | verdict | 关键产物 | 记录路径`。

## 8. 步骤（每步可验收、可回滚）

| 步 | 做什么 | 验收 | 失败怎么办 |
|---|---|---|---|
| E0 | **注册表 + `trace model list/show/check`**：读 `data/models.json`，`check` 默认离线只查配置，`--probe` 才发一次 `GET /models`（**E0a 注册表+CLI ✅ 2026-12-13；E0b `doctor` 字段 ✅ 2026-12-13**，38 条快照重取后只有 2 条 doctor JSON 多一节） | 无 key 时 `check` exit 3 且点名 **env 变量名**（不点名值）；`doctor --json` 增 `model{configured,provider,source}` 且**人类输出逐字不变**；新增字段会让 38 条快照变化，按新输出重取一次并**逐条 review**（只允许多出 `model` 一节）；哨兵 key 在 list/show/check/doctor/日志全链路 grep 不到 | 若发现要动人类输出 → 停，只加 JSON 字段（与 v0.16 第 1 步同一约束） |
| E1 | **case 格式 + 三条用例 + record 写入**（先不联网：本地 stub provider）——**✅ 2026-12-13**，78 条测试，回归 578 → **656** | stub 返回固定 `tool_calls`，record 逐字段断言；`case.sha256` 稳定；record 里 grep 不到哨兵 key；`out/` 之外落盘 → 三条记录在 `model/runs/stub/` | 若 record 想存完整响应 → 改存 excerpt + hash，别把上下文灌进仓库（已按此做：≤2k excerpt + sha256） |
| E2 | **运行器真机闭环（1 家）**：`--dry-run` → 真跑 → record | 同一 case 连跑 3 次：确定性产物（元件值/判据/报告 hash）**逐次一致**；工具序列可不同但 `verdict` 一致 | 三次不一致就说明判据钉错了对象 → 把判据收窄到确定性产物 |
| E3 | **矩阵 + 报告**（2 家起，逐步扩） | `matrix.md` 生成；skip 与 fail 分列；同版本 + 同 case 集合才计数 | 某家协议不通 → 记 skip + reason，不删行 |
| E4 | **文档收口** → 0.18.0 | README 增"模型与 key"节（写清 env 名、不落盘）；[12](12-AI接入与分发方案.md) 边界更新；`model` 一节进 [05](05-工具链与EDA协同.md) 的入口表 | 走不通就不升版本（同 v0.16 第 7 步） |

**验收总目标**：一个没配过模型的人，`export TRACE_KEY_X=…` + 一条 `trace run` 命令，
能在 2 分钟内拿到一份 record，并知道"这次是哪家哪个模型、调了哪些工具、判据过没过"。

## 9. 可复现证据的对应

| 证据要求 | 本方案对应的东西 |
|---|---|
| 至少 3 个可运行的样例 | §6 的 `model/cases/*.json`（含运行命令与预期结果） |
| 使用模型须可复现运行记录 | §5 的 `model/runs/<provider>/*.json` |
| 注明模型名称及版本 | record 的 `model.id` + `version_reported` |
| 同一作品版本 + 同一组样例验证不同厂商 | §7 的矩阵，锚是 `trace_version` + `case.sha256` |
| 一家只计一次（防刷数） | §7 的计数口径 |

## 10. 非目标

- 不做 keyring / OS 凭据库 / 加密存储（v1 只 env；key 不进任何文件）；
- 不做计费与成本估算（参数表没有价格字段，本工具不编）；
- 不做 prompt 调优、微调、多模态、流式 UI；
- 不做远程/多用户部署（沿用 12 的边界：localhost）；
- 不做"模型自动改画布"：写入口仍是 `layout --apply` + 显式 `allow_write`；
- 不在面板里放模型配置（面板保持只读 + 发意图，ADR-001/ADR-022）。

## 11. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| key 进日志/报告/record/git | 用户凭据泄漏 | key 只从 env 读；输出永不回显；E0/E1 用哨兵串全链路 grep 断言（ADR-045） |
| provider 协议漂移（非 OpenAI-compatible） | 某家跑不通 | v1 只承诺 openai-chat；Anthropic / Gemini 原生适配排在批 E 之后另行立项，不进 0.18.0 |
| 模型不稳定 → 同一 case 两种结果 | 矩阵看起来"不可信" | 判据只钉确定性产物；工具序列只记不判；E2 三次重跑钉住 |
| 模型跳步/编数字 | 假通过 | 运行器不放宽 skill 的三条铁律：数值必须来自工具返回；`unknown ≠ 0` 由 CLI 保证 |
| 记录进 git 后带出敏感 prompt | 隐私 | record 只存 prompt 的 hash + 首行摘要；case 是仓库自带、无隐私 |
| 模型 id 白名单腐烂 | 用户选不了新模型 | 不白名单，透传 + 记录 `version_reported` |
