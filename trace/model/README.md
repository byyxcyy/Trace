# `model/` · 模型用例与运行记录（批 E）

这个目录只做一件事：把「选 provider → 调工具 → 落 record」写成**可冻结、可回放**的证据。
它不拥有模型、不存 key、不重算数值——工具调用仍落到
`python -m tracelab.cli <cmd> --json`，与 MCP 同一个入口。

## 现在到哪了（E0b + E1，2026-12-13）

- **已做**：`trace.case/1` 用例格式 + 三条只读用例 + 本地 stub 回放 + `trace.run/1` 记录；
  `doctor --json` 的 `model{configured,provider,source}`（E0b，人类输出不动）；
- **未做**：真机 HTTP 传输（E2）、`trace model matrix`（E3）。所以现在**没有 `--stub`
  就不会发网络请求**，会直接报"E2 才接"；
- 版本仍是 **0.16.1**（批 E 到 E4 才升 0.18.0）。

```
model/
├─ cases/*.json        trace.case/1：考什么、怎么算过
├─ stubs/*.json        trace.stub/1：固定的模型响应（不联网；不是 provider）
└─ runs/stub/*.json    trace.run/1：跑过的证据（提交进 git，不在 out/）
```

## 跑一次

```bash
cd trace
./bin/trace run --case model/cases/rc_lpf_1k.json \
                --stub model/stubs/rc_lpf_1k.json
```

默认把记录写进 `model/runs/<provider>/`（证据入库）；只想试跑、不想新增文件时加
`--record-dir /tmp/trace-runs`。

三条用例：

```bash
./bin/trace run --case model/cases/rc_lpf_1k.json \
    --stub model/stubs/rc_lpf_1k.json
./bin/trace run --case model/cases/divider_5v_3v3.json \
    --stub model/stubs/divider_5v_3v3.json
./bin/trace run --case model/cases/ldo_windows.json \
    --stub model/stubs/ldo_windows.json
```

输出（人类面）：

```
case     rc_lpf_1k  sha256 3cacdd967772…
provider stub  model stub-1
step 1  solve_rc_lpf  exit 0  127ms
  ✓ exit == 0
  ✓ fc_actual_hz: 999.231 ≈ 1000（|差| 0.769，容差 0.02 相对）
  ...
判据 ✅ 通过
record /…/model/runs/stub/20261213T042642Z-rc_lpf_1k-2fc3.json
```

退出码只有三个（与 skill 同一口径）：

| 码 | 含义 |
|---|---|
| `0` | `verdict=pass` 或 `skip`（skip 不进通过数，也不倒扣） |
| `2` | 判据不过（`fail`）或用例/参数非法 |
| `3` | 环境/协议错：缺 `--provider` / `--model`、stub 文件非法、响应提前用完 |

## case（`trace.case/1`）

```json
{
  "schema": "trace.case/1",
  "name": "rc_lpf_1k",
  "note": "给人看的说明；进 hash，但不参与判据",
  "prompt": "设计一个 1 kHz RC 低通……",
  "allow_write": false,
  "max_steps": 8,
  "timeout_s": 120,
  "expect": {
    "exit": 0,
    "tool": "solve_rc_lpf",
    "json": {
      "topology": {"eq": "rc_lpf"},
      "fc_actual_hz": {"tol": 0.02, "target": 1000},
      "vout_error_pct": {"min": -1, "max": 1},
      "esr_ohm": {"eq": null}
    },
    "report": {"sections": ["## 判据", "## 未覆盖项（本版不建模）"]}
  }
}
```

- `expect.tool`：判据核对**该工具的最后一次调用**；不写就核对最后一次工具调用。
  工具调用序列本身只记录、不判分（ADR-046）；
- `expect.json` 的路径支持 `parts.0.lcsc`；返回形状是 `{result, parts}` 时自动下探
  `result` 一层；
- matcher：`eq` / `one_of` / `tol`（必须带 `target`）/ `min` / `max` / `not_null`；
- `expect.report.sections`：把目标工具返回重新渲染成报告 markdown，检查小节标题；
  不落盘（报告含生成时间，不适合当 hash 锚）；
- **`sha256` 按补齐默认值后的规范化 JSON 计算**：缩进、键序、显式/省略默认值都不改变
  hash；改 prompt 或期望值才改变。矩阵的"同一组样例"靠它；
- 未知字段、空 prompt、空 matcher、`tol` 没给 `target` 一律报错（exit 2），不猜。

## stub（`trace.stub/1`）

```json
{
  "schema": "trace.stub/1",
  "model": "stub-1",
  "responses": [
    {"model": "stub-1", "finish_reason": "tool_calls",
     "usage": {"prompt_tokens": 180, "completion_tokens": 24},
     "message": {"role": "assistant", "content": null,
       "tool_calls": [{"id": "call_rc_1", "type": "function",
         "function": {"name": "solve_rc_lpf",
                      "arguments": "{\"fc\": 1000, \"rs\": 100, \"rl\": 1000000}"}}]}},
    {"model": "stub-1", "finish_reason": "stop",
     "message": {"role": "assistant", "content": "见工具返回。"}}
  ]
}
```

按顺序回放，**不联网、不读环境变量**。`--stub` 时 provider 固定为 `stub`，
它**不在 `data/models.json` 里**，也不是矩阵里的"一家"。

## record（`trace.run/1`）

```json
{
  "schema": "trace.run/1",
  "run_id": "20261213T042642Z-rc_lpf_1k-2fc3",
  "case": {"name": "...", "file": "model/cases/...", "sha256": "..."},
  "provider": {"id": "stub", "protocol": "stub", "base_url": "local://stub"},
  "model": {"id": "stub-1", "version_reported": "stub-1",
            "source": "response.model"},
  "steps": [{"n": 1, "tool": "solve_rc_lpf", "args": {"fc": 1000},
             "exit": 0, "result_sha256": "...", "ms": 127}],
  "artifacts": [],
  "verdict": {"status": "pass", "criteria": ["..."], "reasons": []},
  "response": {"excerpt": "≤2k 字符", "sha256": "..."},
  "usage": {"prompt_tokens": 440, "completion_tokens": 44, "reported": true},
  "trace_version": "0.16.1",
  "started_at": "2026-12-13T04:26:42Z"
}
```

- **不含 key**，也不含完整响应：只留 ≤2000 字符的 excerpt + 全文 sha256；
- **不落 `out/`**：`out/` 被 git 忽略，证据必须可提交；`--record-dir out/...`
  会被拒绝（exit 2）；
- 记录是"跑过"的证据，不是"能跑"的承诺；改用例后必须重跑，否则
  `service/tests/test_case.py` 里的 hash 对照会先报错。

## 两条不能松的口子

1. **写画布仍要显式**：`layout_*` 工具默认只出计划；`apply=true` 且 case 写了
   `allow_write=true` 才允许，否则这一步记为 `refused`，不会静默改画布；
2. **模型不进判据**：判据只钉退出码、工具返回字段、报告小节；模型措辞、工具序列
   只记录。没有调用任何工具 → `skip`（不可评估），不是 `fail`。
