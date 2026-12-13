# AiPCB

给嘉立创 EDA 专业版加一层「**指标 → 数学模型 → 元件值 → 仿真 → 落图 → 对账**」的闭环。
数值全部由求解器产出，语言模型只负责问需求、选拓扑、解释结果、调用工具。
模型与 key 由用户自选、由用户持有，本工具是基座——BYOK 落地在 v0.18 批（当前**未开工**，
方案见 [14-模型接入与BYOK方案](aiPcb设计/14-模型接入与BYOK方案.md)）。

> 参赛话题：#嘉立创EDA AI生态热身赛

## 目录

| 路径 | 内容 |
|---|---|
| `aiPcb设计/` | 设计文档：总体架构、模型与判据、拓扑库、参数表、工具链、路线图、ADR |
| `trace/` | 可运行实现（产品名 **Trace**）：求解器 + 容差/Monte Carlo + ngspice 对拍 + 落图对账 + 可审计报告 + 本地服务 + `.eext` 面板 |
| `trace/releases/` | 随仓库发布的扩展包 `trace-panel-<版本>.eext` + `SHA256SUMS` |

## 现在做到哪了（v0.16.1，2026-12-11）

- **求解**：RC 低通、电阻分压、Sallen-Key（含 `--q`、四元件/运放真实料绑定）、
  LDO 稳定性（压差/结温/ESR 窗口）；E12/E24/E96 取整、无解诊断、含源/负载阻抗的真实 fc/增益
- **数据**：24 条参数表（容差 20/20 有语义；20 条声明分布），11 只电容全部有厂商偏压曲线与 ESR(f)（11/11）
- **仿真**：解析 vs ngspice 对拍（AC/OP/瞬态 9 条判据）；16 角包络 + MC（fc/Q 双分布）
- **落图**：设计网表 → playbook → `sch apply` → 回读对账（8 条判据）；
  rc_lpf / divider / sallen_key / ldo_stability 均在真实画布跑通
- **面板**：`/panel/` 三/四栏（输入/曲线/余量榜+候选+溯源），覆盖四个拓扑
- **AI 接入**：`doctor --json`（`trace.doctor/1`）、`EASYEDA_BIN` 路径解析、`SKILL.md`、
  `install.sh` / `install.ps1`、Windows 入口 `bin\trace.cmd`
  （**未在 Windows 实测**，只做审阅级验收；真机补验按下不表，等主流程跑通再验）、
  **MCP**（`trace mcp`，stdio，15 个工具，schema 由拓扑声明生成）
- **文档收口（v0.16 第 7 步）**：README 安装节（六件事 + 两个 `.eext` 的区别）+
  新用户走查到 `layout --apply`（空页 `DOC_S7`，8 条判据全过）+ 4 条文档契约测试；
  版本 **0.16.1**，发布物 `trace-panel-0.16.1.eext` 重建
- **扩展**：最小 `.eext`（面板内嵌同源 + 版本门禁 + 只读白名单 + 确定性 zip），
  发布物进 `releases/`（当前 `trace-panel-0.16.1.eext`）
- **欠账批（v0.16.1）**：LDO 落图自动 destagger（`LDO_S6` 实测 3 → 0，8 条对账不变）、
  CIN 容值按手册 NOM 判 warn、EN 接法 `--en-mode vin|ext`、MCP、100nF 缺曲线料换成
  同规格 Samsung C1591（偏压/ESR 曲线 11/11）
- **拓扑声明化（v0.17 批 A 第 0–3 步，版本仍 0.16.1）**：拓扑 = 声明 + 模块；四份声明写全
  `inputs`/`outputs`/`parts`/`circuit`/`capabilities`，9 项能力与适配器逐项核对；CLI 与面板
  尚未由声明生成（A4/B1），38 条 CLI 快照仍逐字不变
- **测试**：667 个；`./tools/panel_smoke.js` 做无浏览器渲染回归
- **进行中（v0.18）**：批 E BYOK 模型接入——E0a 已落地（`data/models.json` + `trace model`
  list/show/check，key 只读环境变量）；E0b 已落地（`doctor --json` 的 `model` 报
  configured/provider/source，人类输出不动）；E1 已落地（`trace.case/1` 三条只读用例 +
  本地 stub 运行器 + `trace.run/1` 记录，落在 `model/runs/`、不入 `out/`）；
  余下 E2 单家真机、E3 兼容性矩阵
  （[14](aiPcb设计/14-模型接入与BYOK方案.md)、ADR-045/046）
- **未开工（v0.18.1）**：批 G 库目录——`trace catalog` + MCP `catalog` + 由目录生成的库表
  （[16](aiPcb设计/16-库目录方案.md)、ADR-050）

## 安装（从零开始，30 分钟内落到画布）

安装是六件事（四层），缺一件 `doctor` 都会指出缺的是哪层、怎么补。
完整表、两个 `.eext` 的区别与新用户走查见 [trace/README.md 的安装节](trace/README.md)。

```bash
git clone https://github.com/byyxcyy/Trace.git Trace
cd Trace/trace
./bin/trace doctor                  # ✓ 计算/仿真；⚠ 画布 = 还没装 easyeda-agent
./install.sh --dry-run              # 可选：把 skill 装进 claude / codex / dsh（零写入预览）
```

落图/对账还需要 easyeda-agent 的 CLI + daemon + **EDA Agent Connector** `.eext`
（首次导入与勾「允许外部交互」必须人工）；浮窗面板要导入
`releases/trace-panel-0.16.1.eext`。步骤以
[easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent) 的
`references/environment-setup.md` 为准，本仓库不复述。

## 快速开始

```bash
cd trace
./bin/trace doctor
./bin/trace solve  --topo rc_lpf --fc 1k --rs 100 --rl 1M
./bin/trace xcheck --topo rc_lpf --fc 1k --rs 100 --rl 1M --report phase2_demo

# LDO 稳定性（压差/结温/ESR 窗口；只判手册窗口，不反推相位裕度）
./bin/trace solve --topo ldo_stability --part C2867572 --vin 5 --iout 0.5 --ta 25 \
    --cout-part C15850

# 偏压工作点（查表乘子，需绑定电容料号；缺曲线直接报错）
./bin/trace simulate --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C19702 --bias-v 5 --mc 300 --report bias_demo

# 偏压曲线（厂商数值 → C/C0）
./bin/trace params bias C19702 --voltage 5

# 模型接入（批 E·E1：本地 stub，不联网；真机在 E2）；记录落 model/runs/stub/
./bin/trace run --case model/cases/rc_lpf_1k.json \
    --stub model/stubs/rc_lpf_1k.json

# 从画布 connectivity 生成 deck，并与模型 deck 结构核对（页必须是已落图的那页）
./bin/trace deck --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page <已落图的页>
./bin/trace xcheck --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page <已落图的页> --from-canvas

# 落图与对账（需要 EasyEDA 开着 + easyeda daemon 就绪）
./bin/trace layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page <空页> --apply --report s3_rc
./bin/trace layout --topo divider --vin 5 --vout 3.4 --rl 1M \
    --r1-part C23162 --r2-part C25804 --page <空页> --apply --report s3_div
./bin/trace reconcile --plan out/layout/s3_rc/plan.json

# iframe 面板（阶段 4）
./bin/trace panel                     # 面板地址
./bin/trace panel --bench             # 延迟实测（p50/p95）

# 打包 EasyEDA 扩展（导入一次；浮窗 + 版本门禁）
./bin/trace eext

# 起服务（前台阻塞；扩展打开面板时要有它在跑）
./bin/trace panel --serve --port 8765
```

需要 ngspice 时（无需 root）：

```bash
cd trace
tools/fetch_ngspice.sh
```

依赖：Python 3.9+（本机 3.14.8 实测）；画图需要 Pillow。求解与对拍本身只用标准库。

## 三条不能破的约定

1. **写画布只有一个入口**：`easyeda` CLI；面板与服务只发意图。
2. **参数 unknown ≠ 0**：缺容差就不参与容差分析，缺条件就标不可比。
3. **模型有有效域**：超出频率/阻抗/电压范围必须报错或降级，不能默认可信。

## 许可证

[MIT](LICENSE) © 2026 byyxcyy

代码、设计文档与参数表按同一许可发布。引用器件手册的数据在参数表 `source` 字段里
标注了出处；手册本身不随本仓库分发。
