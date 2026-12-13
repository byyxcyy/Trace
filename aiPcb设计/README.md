# aiPcb 设计 —— 主入口（锚点层）

> 只用一屏回答两件事：**做到哪了**、**从哪开始**。细节全在下方文档地图里，本文件不重复。

## 一句话定位

给嘉立创 EDA 专业版加一层「**指标 → 数学模型 → 元件值 → 仿真 → 落图 → 对账**」的闭环：
数值全部由求解器产出，语言模型只负责问需求、选拓扑、解释结果、调用工具。

## 现在做到哪了（2026-12-13 · 产品 v0.16.1；v0.16 第 1–5、7 步 + 第 6 步 MCP 完成；v0.17 批 A 第 0–3 步完成；v0.18 批 E 第 0a/0b/1 步完成（注册表 + `trace model` + `doctor --json` 的 `model` + case/stub/record），E2 起未开工；Windows 真机补验按下不表）

| 能力 | 状态 | 位置 |
|---|---|---|
| 求解骨架（RC 低通、电阻分压、Sallen-Key、LDO） | ✅ 可跑，**535** 个测试通过 | [实施记录（v0.1→v0.17 A3）](07-实施记录-v0.1.md) |
| E12/E24/E96 取整 + 无解诊断 | ✅ | 同上 |
| 含源/负载阻抗的真实 fc 与增益 | ✅ | [模型与判据](02-模型与判据.md) |
| 容差包络 + Monte Carlo + 曲线 PNG | ✅ | 同上 |
| 可审计报告（结果/判据/假设/未覆盖项） | ✅ | 同上 |
| 参数表审计 / 溯源 / 偏压查询 | ✅ `params audit/list/show/bias` | [参数表与数据](04-参数表与数据.md) |
| 绑定真实料（`--r-part/--c-part`） | ✅ 值+容差+出处进报告 | [实施记录](07-实施记录-v0.1.md) |
| 本地 HTTP 服务（/health /solve /simulate /xcheck） | ✅ 已联调 | [工具链与 EDA 协同](05-工具链与EDA协同.md) |
| 参数表（带条件/容差/分布/来源） | ✅ 24 条，容差 83.3%（有语义 20/20），20 条声明分布 | [参数表与数据](04-参数表与数据.md) |
| 偏压曲线采集工具 | ✅ `tools/fetch_dc_bias.py`（规格核对 + 双源比对 + 坐标校验） | 同上 |
| 偏压曲线（11 只电容） | ✅ 11 只入库（厂商结构化数值，双源比对）；缺曲线的 C14663 已换成同规格 Samsung C1591 | [参数表与数据](04-参数表与数据.md) |
| ngspice 通路（AC / 瞬态，线性拓扑） | ✅ 解析 vs SPICE 对拍 9 条判据；含 ESL 振铃演示 | [实施记录](07-实施记录-v0.1.md) |
| ngspice 非线性/开关（二极管/MOS） | ⬜ 需先扩拓扑库 | [仿真与浮窗](06-仿真与浮窗.md) |
| 平台 `sch netlist --type spice` 导出 | ⚠️ 实测仍返回 no file；已用画布 deck 替代 | [实施记录 v0.6](07-实施记录-v0.1.md) |
| 结果 → `sch apply` 落图 + 回读对账 | ✅ 8 条判据；rc_lpf / divider / sallen_key / ldo_stability 真实画布验证 | [实施记录（v0.4/v0.6/v0.11/v0.15）](07-实施记录-v0.1.md) |
| 偏压乘子接入求解（显式工作点 + 温度校验） | ✅ `--bias-v`；缺曲线/超范围/温度不符即报错 | [模型与判据](02-模型与判据.md) |
| 容差分布（参数表声明，截断正态） | ✅ MC 不再默认均匀 | [参数表与数据](04-参数表与数据.md) |
| 画布 connectivity → SPICE deck | ✅ 结构同构核对；`xcheck --from-canvas` | [工具链与 EDA 协同](05-工具链与EDA协同.md) |
| 设计网表 / 板外边界（Rs、Rl、Vin）显式化 | ✅ deck 与设计逐项同源 | [工具链与 EDA 协同](05-工具链与EDA协同.md) |
| 位号避让 / 防串页回读 / 电气-版式分开判 | ✅ | 同上 |
| iframe 面板：余量榜/曲线/候选/溯源 | ✅ `/panel/` + WS，43–50ms 更新 | [仿真与浮窗](06-仿真与浮窗.md) |
| 候选替换（只选真实料，不编价差） | ✅ 点一下换料重算 | 同上 |
| 面板打包成 `.eext` | ✅ `bin/trace eext`：面板内嵌（同源）+ 版本门禁 + 只读白名单 + 确定性 zip | [实施记录 v0.9](07-实施记录-v0.1.md) |
| Sallen-Key 二阶低通（求解/仿真/对拍） | ✅ `--topo sallen_key --q`；E96 阻 × E12 容反解，16 角包络 + fc/Q 双分布 | [实施记录 v0.10](07-实施记录-v0.1.md) |
| Sallen-Key 落图与对账（5 器件 / 6 网络 / 真实运放） | ✅ 8 条判据全过（pin_net 13/13）；四元件绑定 + 运放芯片库 + 逐颗容差 | [实施记录 v0.11](07-实施记录-v0.1.md) |
| `requirements` 通路（运放规格要求） | ✅ GBW/SR/Iout 带条件输出；缺 `--vout-pk` 标未评估；`--opamp-part` 用芯片库规格自动核对，`--opamp-*` 可覆盖 | [模型与判据](02-模型与判据.md) |
| 芯片库（厂商相关） | ✅ 首条：TLV9061IDBVR（库身份 + 角色→引脚号映射 + 库规格 + 来源） | [模块与拓扑库](03-模块与拓扑库.md) |
| Sallen-Key 面板接入 | ✅ 三栏扩到 5 器件：四元件+运放、fc/Q 双分布、运放 GBW/SR/Iout 余量、Q 门槛候选 | [实施记录 v0.12](07-实施记录-v0.1.md) |
| 产品更名 + 发布物入库 | ✅ 产品名 **Trace**（原 eda-design）；`releases/trace-panel-<版本>.eext` + SHA256SUMS 随仓库推送（当前 0.16.0）；`bin/eda-design` shim 到 v1.0 | [实施记录 v0.13](07-实施记录-v0.1.md) |
| LDO 稳定性（压差/结温/ESR 窗口） | ✅ `--topo ldo_stability`；2 颗 LDO（1 颗有完整窗口） | [实施记录 v0.14](07-实施记录-v0.1.md) |
| ESR(f) 曲线（11/11 电容，双源+指纹） | ✅ `params esr`；`\|Z\|_R` 的 R 曲线，300 点/只 | [参数表与数据](04-参数表与数据.md) |
| LDO 引脚表全归属（v0.15 第 1–2 步） | ✅ 探针通过（TLV767 7 脚 / AMS1117 4 脚）；`ldos.json` v2 + 7 条校验 + `tools/symbol_pins.py --verify` | [实施记录 v0.15](07-实施记录-v0.1.md) |
| LDO 落图与对账（4 器件 / 3 网络 / 13 引脚） | ✅ 真实画布 `LDO_S6`：8 条判据全过（`pin_net 13/13`）；SNS 接错负例退出 2 | [实施记录 v0.15](07-实施记录-v0.1.md) |
| LDO 面板第四栏（ESR(f) + 窗口 + 工作点刻度） | ✅ 6 条余量、COUT 候选、`sweep/mc=null`、SPICE 按钮禁用；analyze p50 14.8ms | 同上 |
| 拓扑扩充（LED/ADC 分压） | ⬜ | [模块与拓扑库](03-模块与拓扑库.md) |
| `doctor --json` + `EASYEDA_BIN`（v0.16 第 1–2 步） | ✅ `trace.doctor/1` 结构化体检；人类输出逐字不变（测试钉住）；路径解析 5 级、来源进 JSON | [实施记录 v0.16](07-实施记录-v0.1.md) |
| AI 侧 skill | ✅ `trace/SKILL.md`（v0.16 第 3 步：251 行，无绝对路径，6 条契约测试；Windows 入口写 `bin\trace.cmd`） | [12-AI接入与分发方案](12-AI接入与分发方案.md) |
| AI 侧安装器（v0.16 第 4 步） | ✅ `install.sh` / `install.ps1`：探测 claude/codex/dsh → 链接 skill → 自检 `bin\trace.cmd` → 跑 doctor → 列人工步骤；27 条测试（预览零写入、只写 skill 目录、幂等、不覆盖、可回滚）；**ps1 未在 Windows 实测** | 同上 |
| Windows 入口（v0.16 第 5 步） | ✅ `bin/trace.cmd`（100 行，CRLF+纯 ASCII）+ `service/tracelab/exe.py`：PATHEXT 展开、`.cmd`/`.bat` 走 `cmd /c`、退出码 0/2/3 透传；31 条测试。**未在 Windows 实测**（审阅级；补验按下不表） | [实施记录 v0.16](07-实施记录-v0.1.md) |
| 统一 `solve()` 与去拓扑分支（v0.17 A2） | ✅ 四个类各一个 `TOPOLOGY` 适配器（`solve(Request)`）；`cli`/`server`/`margins`/`report` 无拓扑分支；38 条快照逐字不变，测试 488 → **509** | [实施记录 v0.17 A2](07-实施记录-v0.1.md) |
| 声明接口（v0.17 A3） | ✅ 四份声明写全 `inputs`/`outputs`/`parts`/`circuit`/`capabilities`；9 项能力与适配器 `can_*` 逐项核对；缺一节即加载失败；测试 509 → **535** | [实施记录 v0.17 A3](07-实施记录-v0.1.md) |
| MCP / DSH 工具（v0.16 第 6 步） | ✅ `trace mcp`（stdio）：15 个工具，solve/simulate/layout 的 schema 由拓扑声明生成；每个工具只转发 CLI `--json` | [12-AI接入与分发方案](12-AI接入与分发方案.md) |
| LDO CIN 容值判据 | ✅ 手册推荐值进芯片库（TLV767 NOM 1µF，p.5 §6.3）；低于推荐判 warn，不升 infeasible；AMS1117 手册没有 → 不可评估 | [模型与判据](02-模型与判据.md) |
| LDO EN 接法 | ✅ `--en-mode vin\|ext`：常开（默认）/ 外部使能（EN 独立端口，4 器件 4 网络 13 引脚） | [实施记录](07-实施记录-v0.1.md) |
| 落图版式自动整理 | ✅ `layout --apply` 落完自动 `sch destagger`；电气回归即清页重落。LDO_S6 实测 3 → 0 | [工具链与EDA协同](05-工具链与EDA协同.md) |

## 从哪开始（v0.16.1 欠账批已收口：拓扑扩充优先；Windows 补验按下不表；MCP 已落地）

**v0.15 把 LDO 走完了「算 → 判 → 落 → 对 → 面板」**，和 SK 在 v0.11/v0.12 走的是同一条路：

1. **算/判**（v0.14）：压差、结温、有效容值、ESR 窗口。手册给窗口就判，不给就
   "不可评估"（AMS1117 不借别家数字）。同一颗 10µF/0805：TLV767 在 5V/0.5A/25℃
   下 Tj=91.1℃、ESR 6.4mΩ 落在 2–500mΩ 内。
2. **落**（v0.15）：设计网表 4 器件 / 3 网络 / **13 引脚**；网络由芯片库的
   `pins + requiredStraps（SNS→VOUT、EP→GND）+ defaultStraps（EN→VIN）` 生成，
   不写死脚号——换第 3 颗 LDO 只改 JSON。
3. **对**：真实画布 `LDO_S6` 落成 U3/C6/C7/C8，8 条判据全过（`pin_net 13/13`）；
   把 SNS 改接 GND 后对账报「画布 GND / 设计 VOUT」并退出 2。
4. **面板**：第四栏画 ESR(f) 曲线 + 手册窗口带 + 判定频点，外加 Tj / 压差两条工作点刻度；
   `sweep`/`mc` 显式 `null`，SPICE 按钮**禁用**（LDO 没有网表，按钮存在即误导）。

**另一条线（v0.16，2026-12-11 收口）**：AI 接入与开源分发。七步里六步落地：
`doctor --json` + `EASYEDA_BIN`（第 1–2 步）、skill（第 3 步）、安装器（第 4 步）、
Windows 入口（第 5 步）、文档收口（第 7 步）；第 6 步 MCP 于 2026-12-11
的欠账批落地（`trace mcp`，schema 由声明生成）——不再等"skill + CLI 不够用"，
但它仍只是 CLI 的封装，没有第二套数值逻辑。

第 7 步按验收真的走了一遍新用户路径：临时 HOME 下 `install.sh --dry-run` 零写入、
`doctor --json` 给出 `capabilities.canvas=false` 与安装指路；随后在真实画布**新建空页**
`DOC_S7`，照 README 的 `layout`（只出计划）→ `--apply` → `reconcile`，落成 R7/C9
（2 器件 / 3 网络 / 4 引脚），8 条判据全过。走通后才把版本从 0.15.0 升到 **0.16.0**，
`.eext` 与 `releases/` 跟着重建（sha256 `684e31be…`）。448 个测试通过。

"装 skill + 装扩展就能用"现在**四个安装面都有入口**：POSIX 用 `./bin/trace`，
Windows 用 `bin\trace.cmd`，两边同契约（参数原样转发、退出码 0/2/3 透传）。
两个 `.eext` 仍不是一回事，首次导入 `.eext`、勾「允许外部交互」、起 daemon 仍是人工步骤
（安装器只打印）。完整安装表见 [trace/README.md 的安装节](../trace/README.md) 与
[12 §1](12-AI接入与分发方案.md)。

按 [12-AI接入与分发方案](12-AI接入与分发方案.md) 排：~~第 1–5 步~~ → ~~文档收口（第 7 步，
2026-12-11）~~ → ~~MCP（第 6 步）~~（2026-12-11 欠账批完成）。Windows 真机补验清单在
[07 第 5 步](07-实施记录-v0.1.md) 末尾，但**按下不表**：框架目前只在开发环境跑通，
等主流程在开发环境外跑通后再按清单验。

**下一步（按优先级；2026-12-11 欠账批后交接）**：

0. **BYOK 模型接入（批 E，v0.18.0，优先）**：产品定位里的"用户自选模型、自带 key"。
   **E0a 已完成**（2026-12-13）：`data/models.json` 7 家 + `trace model list/show/check`，
   key 只读 `TRACE_KEY_*` / `TRACE_MODEL_KEY`，哨兵串全链路 grep 不到。
   E0b 已完成（`doctor --json` 的 `model` 三个字段，38 条快照重取后只有 2 条多一节）；
   E1 已完成（case / stub / record + 三条用例，2026-12-13）；余下：E2 单家真机 → E3 矩阵；
   它插在批 B 之后、批 C 之前，C/D 顺延到 0.19.0 / 0.20.0。
1. **拓扑扩充（口径已改，2026-12-11）**：不再是"加一个页签 / 一个 `if` 分支"。
   先做 [v0.17 声明化与面板解耦](13-拓扑声明化与模型面板方案.md)，再按覆盖矩阵加类
   （LED 限流 → ADC 分压）。
2. **把主流程在开发环境外跑通**：先让"别人照着 README 能跑"这件事在非开发机上成立，
   再谈平台覆盖；这是 Windows 补验的前置条件。
3. **Windows 真机补验（按下不表，2026-12-11）**：清单在
   [07 第 5 步](07-实施记录-v0.1.md) 末尾，5 条逐条有期望结果；但框架目前只在开发环境
   跑通，先不占排期，等主流程跑通后再验。验过才把"未在 Windows 实测"改成"已验证"，
   现在不改口径。
4. **LDO 还欠三件小事**：版式标记重叠 5 处、CIN 容值不判（手册推荐值未进芯片库）、
   EN 固定常开。成熟度仍是 `analytic`：`simulated`/`golden` 都要求 SPICE 对拍，
   而 LDO 没有 AC 网表（ADR-032）。
5. ~~**第 6 步 MCP**~~（2026-12-11 已完成）：`trace mcp` 15 个工具，schema 由声明生成；
   只在"skill + CLI 不够用"时才会再加（resources/prompts、`suggest`）。
6. **版本纪律**：下一个开发批从 0.16.1 起；每次升版本都照
   [ADR-036](09-决策记录.md) 走一遍 README 走查并重建发布物，不再让文档数字落后于代码。

### v0.17 进度（2026-12-11 · 方案已审阅；批 A 第 0–3 步已完成）

- **方案**：[13-拓扑声明化与模型面板方案](13-拓扑声明化与模型面板方案.md)（草案，**A4 起待开工**）；
- **要改**：拓扑 = 声明 + 模块（声明驱动 CLI / 面板 / 报告，方程留代码）；线性类用通用 MNA
  出节点电位与器件应力；无模板 `suggest` 返回 exit 3，不硬凑；
- **分批**：A 契约层（**不升版本、不动 `panel/`**）→ B 面板与应力（0.17.0，一次重建 `.eext`）
  → **E BYOK 模型接入（0.18.0，[14](14-模型接入与BYOK方案.md)，插在 C 之前）**
  → **G 库目录（0.18.1，[16](16-库目录方案.md)）** → C `buck_ccm` + `suggest`（0.19.0） → D 实测回填（0.20.0）；
- **边界**：PCB 布局/分区/布线不做；画布视图后置（仅 `reconcile=match` 时启用）；
  12→5V/3A 仅作示例，不作验收样例；
- **现状**：A0 基线快照 + A1 契约层 + A2 统一入口 + A3 声明接口已完成——**38 条**用例
  钉住 4 拓扑的人类输出与 JSON（`tools/snapshot_cli.py` 默认只检查）；`kernel/` 给出
  `TopologySpec` / `Result` 信封 / 注册表与声明↔模块双向校验；四个类各有一个 `TOPOLOGY`
  适配器（`solve(Request) -> Outcome`），`cli`/`server`/`margins`/`report` 不再按拓扑名分支；
  A3 又给四份声明补了 `inputs`（6–12 项）/`outputs`（1–4 项）/`parts`/`circuit`/
  `capabilities`，加载期核对"接口五节齐全 + 9 项能力与适配器 `can_*` 一致 + 角色/连线自洽"。
  回归 448 → 452 → 488 → 509 → **535**，仍是 **0.16.0**；批 A 的完成标准仍是这四个拓扑的
  输出与快照逐字不变（A2 用 `git archive HEAD` 逐字节对比报告，A3 的 38 条快照全绿）。
- **A4 入口**：CLI flag 由声明生成（保留旧 flag 名）；`--r-total`/`--tol-*`/`--fmin` 等
  纯 CLI 开关要先补进声明（A3 只声明了已核对的 solve/binding/面板可见参数）。

~~路线图原定的 LDO 第一站~~（已完成）：ESR 窗口、θja 条件、结温与压差判据。
~~LDO 落图与面板~~（已完成）：设计网表、playbook、8 条对账、第四栏；`.eext` 0.15.0（v0.16 重建为 0.16.0）。
~~并行补的数据洞~~（已完成）：偏压曲线 11/11、ESR 曲线 11/11——原先缺曲线的
C14663（YAGEO，无结构化源）已换成同规格 Samsung C1591，见 [04](04-参数表与数据.md)。

> LDO 的稳定性只按**手册窗口**判，不反推相位裕度：手册不给 A0/极点，
> 编一组参数算出来的 45° 是"看起来科学"的编数据（ADR-030）。
> 同理，AMS1117 的"ESR 0.1–0.5Ω"出自别家手册，不借用。

### v0.18 批 E 进度（2026-12-13 · **方案，未开工**）

- **方案**：[14-模型接入与BYOK方案](14-模型接入与BYOK方案.md)；
- **要补**：provider 注册表（`data/models.json`，不白名单 model id）→ `trace run` 最小运行器
  （工具调用仍落 CLI `--json`）→ `trace.run/1` 记录（`model/runs/` 入库）→ `trace model matrix`
  （同一 `trace_version` + 同一组 `case.sha256` 才计数）；
- **边界**：key 只从环境变量读、永不落盘/回显（ADR-045）；模型不进判据，工具序列只记不判；
  不支持工具调用记 `skip`（仍 exit 0），不是 `fail`（ADR-046）；
- **不做**：keyring、计费估算、prompt 调优、多模态、远程部署、面板里配模型；
- **现状**：E0a 已落地（注册表 + CLI + 17 条测试）；E0b 已落地（`doctor --json` 的
  `model{configured,provider,source}`，人类输出逐字不变）；E1 已落地（`trace.case/1` +
  3 条用例 + 本地 stub + `trace.run/1`，78 条测试）；回归 561 → 578 → 656 → **667**；
  E2–E4 未开工。

## 30 分钟上手（从零到第一张图）

完整安装节（六件事、两个 `.eext` 的区别）在 [trace/README.md](../trace/README.md)。
最小路径只有三步：拿仓库 → `doctor` → 空页 `layout --apply`。下面按顺序能全部复现。

```bash
git clone https://github.com/byyxcyy/Trace.git Trace && cd Trace/trace
./install.sh --dry-run                   # 安装器预览：将写哪些 skill 目录 + 还剩哪些人工步骤
./bin/trace doctor                       # 人类可读体检（Windows：bin\trace.cmd doctor）
./bin/trace doctor --json | python3 -m json.tool   # 机读版（skill/安装器用它定位）
./bin/trace solve   --topo rc_lpf --fc 1k --rs 1k --rl 10k
./bin/trace solve   --topo divider --vin 5 --vout 3.3 --i-ma 1 --rl 1M
# Sallen-Key：四颗无源件 + 运放都绑真实料（芯片库 C398358 TLV9061IDBVR）
./bin/trace solve   --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M \
    --vout-pk 1 --r1-part C23008 --r2-part C23008 --c1-part C84723 --c2-part C1613 \
    --opamp-part C398358
./bin/trace simulate --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M \
    --vout-pk 1 --mc 300 --points 81 --report sk_demo
./bin/trace xcheck  --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M --report sk_x
# LDO 稳定性：Vin/Iout/Ta + LDO 料号 + 输出电容料号
./bin/trace solve    --topo ldo_stability --part C2867572 --vin 5 --iout 0.5 --ta 25 \
    --cout-part C15850        # TLV76733：ESR 6.4mΩ 落在 2–500mΩ 窗口内
./bin/trace solve    --topo ldo_stability --part C2891839 --vin 5 --iout 0.2 --ta 25 \
    --cout-part C15850        # AMS1117：厂商手册无 ESR 章节 → 稳定性不可评估
./bin/trace params esr C15850 --freq 100k    # 6.407mΩ（曲线 300 点，双源一致）
# LDO 落图：4 器件 / 3 网络 / 13 引脚；本拓扑没有 deck，同源核对是「值 + 引脚映射」
./bin/trace layout   --topo ldo_stability --part C2867572 --vin 5 --iout 0.5 --ta 25 \
    --cout-part C15850 --cin-part C15849 --cbyp-part C1525 \
    --page <空页> --apply --report ldo_s6
./bin/trace panel    --topo ldo_stability   # 第四栏：ESR(f) + 窗口 + 工作点刻度
./bin/trace simulate --topo rc_lpf --fc 1k --rs 100 --rl 1M --mc 300 --report demo
./bin/trace params audit
./bin/trace params bias C19702 --voltage 5      # 10µF/10V 在 5V 下只剩 28.3%
python3 tools/fetch_dc_bias.py --refresh             # 重取偏压曲线（dry-run，加 --apply 才写）
./bin/trace simulate --topo rc_lpf --fc 1k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --mc 300 --report bom_check
./bin/trace xcheck  --topo rc_lpf --fc 1k --rs 100 --rl 1M --report phase2_demo
./bin/trace xcheck  --topo divider --vin 5 --vout 3.3 --i-ma 1 --rl 1M
./bin/trace simulate --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C19702 --bias-v 5 --mc 300 --report bias_demo
./bin/trace deck    --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page <页名>     # 画布 deck vs 模型 deck
./bin/trace xcheck  --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page <页名> --from-canvas
./bin/trace serve   --port 8765
./bin/trace panel                     # 面板 URL + 宿主片段
./bin/trace panel --topo sallen_key   # 直接打开 SK 标签页
./bin/trace panel --bench             # 延迟实测（p50/p95）
./bin/trace panel --serve --port 8765 # 起服务
./bin/trace eext                      # 构建扩展包（releases/ 里是发布物）

# 阶段 3：落图与对账（需要 EasyEDA 开着 + daemon 就绪；默认只出计划不写画布）
# 新用户第一张图：空页 → 只看计划 → --apply → 独立复核（v0.16 已实测 8 条判据全过）
./bin/trace layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page <空页> --report first_rc
./bin/trace layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page <空页> --apply --report first_rc
./bin/trace reconcile --plan out/layout/first_rc/plan.json

./bin/trace layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page RC_LPF_S3 --report s3_rc
./bin/trace layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C14663 --page RC_LPF_S3 --apply --report s3_rc   # 加 --apply 才写
./bin/trace layout --topo divider --vin 5 --vout 3.4 --rl 1M \
    --r1-part C23162 --r2-part C25804 --page <空页> --apply --report s3_div
# Sallen-Key（5 器件 / 6 网络）：四颗无源件 + 运放，默认只出计划
./bin/trace layout --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M \
    --vout-pk 1 --r1-part C23008 --r2-part C23008 --c1-part C84723 --c2-part C1613 \
    --opamp-part C398358 --page <空页> --report sk_s5
./bin/trace reconcile --plan out/layout/s3_rc/plan.json   # 随时重核对
```

## 文档地图

| 文件 | 讲什么 | 什么时候读 |
|---|---|---|
| [01-总体架构](01-总体架构.md) | 五层分层、四件套部署、接口契约、单一写入口 | 动手改架构前 |
| [02-模型与判据](02-模型与判据.md) | 有效域、器件规格接口、判据清单、容差与角分析、偏好带 | 写/改求解器与判据时 |
| [03-模块与拓扑库](03-模块与拓扑库.md) | 拓扑库 vs 芯片库、三件套 schema、覆盖矩阵、组合策略 | 扩库、选型逻辑 |
| [04-参数表与数据](04-参数表与数据.md) | 参数 schema、unknown 策略、曲线存法、维护流水线 | 接手册/嘉立创数据 |
| [05-工具链与EDA协同](05-工具链与EDA协同.md) | easyeda CLI/连接器/事件 API、读写契约、面板通道 | 接 EDA、写落图 |
| [06-仿真与浮窗](06-仿真与浮窗.md) | 三条仿真路径、面板信息设计、性能与降级 | 做面板与仿真 |
| [07-实施记录-v0.1](07-实施记录-v0.1.md) | v0.2 参数表、v0.3 ngspice 对拍、v0.4 落图对账、v0.5 偏压曲线、v0.6 补缺口、v0.7 面板、v0.8/v0.9 .eext、v0.10 Sallen-Key + requirements、v0.11 SK 落图与对账、v0.12 SK 面板、v0.13 更名与发布物、v0.14 LDO 稳定性 + ESR 曲线、v0.15 LDO 探针 + 引脚表 + 设计网表 + 真实画布 + 第四栏、v0.16 doctor --json + EASYEDA_BIN + skill + 安装器 + Windows 入口 + 文档收口（0.16.0）；真实输出、判据、已知限制 | 交接/复现 |
| [08-路线图](08-路线图.md) | 阶段划分、验收标准、优先级与风险 | 排期 |
| [09-决策记录](09-决策记录.md) | 47 条关键决策的背景/决定/后果 | 想改方向时 |
| [10-背景与经验](10-背景与经验.md) | 技能/工具/数据的区别、踩过的坑、与 easyeda-agent 的分工 | 新人接手时 |
| [11-LDO落图方案](11-LDO落图方案.md) | LDO 落图与面板的实施方案：引脚归属、无 deck 同源、第四栏、验收；v0.15 已按此实施 | 开工前 / 复盘 |
| [12-AI接入与分发方案](12-AI接入与分发方案.md) | v0.16：四个安装面、两个 `.eext` 的区别、`doctor --json`、skill 不写路径、安装器、Windows 入口、MCP；第 1–7 步全部实施（MCP 在 v0.16.1） | 接 AI / 做开源分发 |
| [13-拓扑声明化与模型面板方案](13-拓扑声明化与模型面板方案.md) | v0.17 草案：拓扑=声明+模块、面板声明驱动、电路/应力视图、检索与实测接口 | 改拓扑/面板架构前 |
| [14-模型接入与BYOK方案](14-模型接入与BYOK方案.md) | v0.18 批 E（未开工）：provider 注册表、`trace run` 运行器、`trace.run/1` 记录、兼容性矩阵、key 只读 env 的边界 | 做 BYOK 前 |
| [16-库目录方案](16-库目录方案.md) | v0.18.1 批 G（未开工）：`trace catalog` + MCP `catalog` + 由目录生成的 README 表；不建插件机制（ADR-050） | 给 AI/人看库、加库条目时 |

## 三条不能破的约定

1. **写画布只有一个入口**：`easyeda` CLI；面板与服务只发意图。
2. **参数 unknown ≠ 0**：缺容差就不参与容差分析，缺条件就标不可比。
3. **模型有有效域**：超出频率/阻抗/电压范围必须报错或降级，不能默认可信。
