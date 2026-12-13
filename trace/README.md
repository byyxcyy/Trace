# Trace

原理图设计求解器：**指标 → 数学模型 → 元件值 → 仿真 → 落图 → 对账**。
数值全部来自求解器，不由语言模型估算；EDA 读写走 `easyeda` CLI 单一入口。

一条原则贯穿全部实现：**"判据通过"只说明在判据的定义下没超限，不等于整机正确**。
所以每个结论都带来源、条件与未覆盖项，失败就报错，不写成"大致一致"。

## 名字

产品名 **Trace**（走线 + 可追溯）。v0.13 之前叫 `eda-design`；旧命令
`./bin/eda-design` 保留了一个 shim（打印提示后转给 `./bin/trace`，v1.0 移除）。
扩展 uuid 不变，所以升级是替换同一个菜单项。

## 安装（从零开始，约 10 分钟）

Trace 的计算面只用 Python 标准库：**仓库 + Python** 就能求解、判据、出报告；
画布读写、SPICE 对拍与浮窗面板是可选层。安装是六件事（对应四个安装面），
缺一件就少一条能力，`doctor` 会逐条指出缺的是哪层、怎么补（不是"服务挂了"）。

| # | 装什么 | 谁提供 | 缺了会怎样 | 怎么装 |
|---|---|---|---|---|
| 1 | 仓库 + Python ≥3.9 | 本项目 | 什么都不能算（3.14.8 实测） | `git clone`，见下 |
| 2 | `easyeda` CLI + daemon | easyeda-agent | 落图/对账不可用（`capabilities.canvas=false`） | 见第二步 |
| 3 | **EDA Agent Connector** `.eext` | easyeda-agent | 同上：没有画布桥 | 首次人工导入 `.eext` |
| 4 | skill（各 AI 客户端目录） | 本项目 | AI 不会用这些命令 | `./install.sh`（可选） |
| 5 | `trace-panel-<版本>.eext` | 本项目 | 没有浮窗面板；数值与落图仍可用 | 导入 `releases/` 里的包（可选） |
| 6 | ngspice | 本项目脚本 | `xcheck` 对拍不可用（`capabilities.simulate=false`） | `tools/fetch_ngspice.sh`（可选） |

**两个 `.eext` 不是一回事**（第一次装最容易在这里误判）：EDA Agent Connector 是
easyeda-agent 的**画布桥**，没有它 `layout --apply` / `reconcile` 直接不可用；
`trace-panel-<版本>.eext` 是 Trace 的**只读浮窗面板**，没有它 CLI 数值照算、落图照做。
前者按 major.minor 与 easyeda CLI 兼容，后者必须与服务**精确同版**（否则拒绝开窗）。

### 第一步：拿到仓库，算一张 RC 低通（不需要 EasyEDA）

```bash
git clone https://github.com/byyxcyy/Trace.git Trace
cd Trace/trace
./bin/trace doctor                 # ✓ 计算/仿真；⚠ 画布 = 还没装 easyeda-agent
./bin/trace solve --topo rc_lpf --fc 1k --rs 100 --rl 1M
```

`doctor` 的退出码：`0` 没有 fail（缺画布/缺曲线只是 warn）、`1` 有 fail（数据缺失、
配置错误或仓库不完整）。**缺画布不影响求解**；要落图再看 `capabilities.canvas`。

### 第二步：装画布桥（只有落图/对账才需要）

```bash
# easyeda-agent 的 CLI + daemon + Connector；安装与版本对账以它的文档为准：
# https://github.com/zhoushoujianwork/easyeda-agent
curl -fsSL https://raw.githubusercontent.com/zhoushoujianwork/easyeda-agent/main/install.sh | bash
easyeda daemon start

# EasyEDA Pro：高级 → 扩展管理器 → 导入 EDA Agent Connector .eext → 启用
#             扩展配置里勾「允许外部交互」（默认关闭）
./bin/trace doctor                 # 期望：✓ easyeda CLI、✓ 画布连接
```

Windows 用 easyeda-agent 的 `install.ps1`（同源）。`easyeda` 不在 `PATH` 也能用：
Trace 的路径解析顺序是 `EASYEDA_BIN` → `PATH` → `~/.local/bin` → `/usr/local/bin` → `~/bin`，
`doctor --json` 的 `easyeda.source` 会写明命中的是哪一级。**不要自己拼路径**。

### 第三步：落到一个空页，回读对账

在 EasyEDA 里新建一页原理图（或找一个空页），然后：

```bash
./bin/trace layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C1591 --page <空页> --report first_rc     # 只出计划
# 看懂计划（器件/网络/位号避让）再加 --apply：
./bin/trace layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
    --r-part C21190 --c-part C1591 --page <空页> --apply --report first_rc
./bin/trace reconcile --plan out/layout/first_rc/plan.json              # 独立复核
```

期望结尾 `结论: match（8 条判据，0 条未通过）`，退出码 0。差异会精确到引脚
（如 `R7.2: 画布 OUT_TYPO / 设计 OUT`）并退出 2；工具不可用退出 3，**不会**写成"大致一致"，
也**不会**自动改画布"修成看起来对"。落图后 `deck`/`xcheck --from-canvas` 可把画布上
实际是什么与模型 deck 做结构核对。

### 可选：AI skill、面板、SPICE

```bash
./install.sh --dry-run             # 预览：将链接到哪些客户端 skills 目录（零写入）
./install.sh                       # 探测 claude/codex/dsh → 链接 skill → 跑 doctor
./bin/trace serve --port 8765      # 面板服务（前台）
# 另一终端：导入 releases/trace-panel-0.16.1.eext，再打开
./bin/trace panel
tools/fetch_ngspice.sh             # 解包 ngspice 到 .tools/（不需要 root）
```

`install.sh` 只写客户端技能目录（如 `~/.claude/skills/trace/SKILL.md`），不碰仓库、
不改 `PATH`、不改客户端配置；`--uninstall` 只删它自己装的。没探测到客户端时它退出 2
并提示用 `--skill-dir` 指定——**这不影响 Trace 本体**，只是 skill 没装。

装完仍有三件人工（安装器只打印、不代做）：导入两个 `.eext`、勾「允许外部交互」、起 daemon。

## 现在的形态（v0.16.1，可跑）

```
trace/
├─ bin/trace            启动器（POSIX：纯 PYTHONPATH，无需安装）
├─ bin/trace.cmd        Windows 启动器（v0.16 第 5 步；同契约，未在 Windows 实测）
├─ SKILL.md             AI 入口（v0.16 第 3 步）：任务配方 / JSON 契约 / 安装面排障
├─ install.sh /         安装器（v0.16 第 4 步）：装 skill → 跑 doctor → 列人工步骤
│  install.ps1          （Windows 版未实测，只做审阅级验收）
├─ eext/                     EasyEDA Pro 扩展源码：清单模板 + 入口脚本（面板由构建期内联）
├─ dist/                     构建目录（被忽略）：生成的 trace-panel-<版本>.eext
├─ releases/                 随仓库发布的扩展包 + SHA256SUMS（clone 下来就能装）
├─ tools/fetch_ngspice.sh    解包 ngspice 到 .tools/（不需要 root）
├─ tools/fetch_dc_bias.py    取厂商 DC bias 曲线 → 参数表（规格核对 + 双源比对 + 坐标校验）
├─ tools/fetch_esr.py        取厂商 ESR(f) 曲线（|Z|_R 的 R 曲线）→ 参数表（同一套核对）
├─ tools/verify_params.py    参数表与 EasyEDA 库记录逐项核对
├─ tools/panel_smoke.js      面板渲染冒烟（Node + 最小 DOM 垫片，无浏览器）
├─ tools/snapshot_cli.py     批 A 基线快照：默认检查，--apply 重写（service/tests/snapshots/）
├─ model/                    批 E · E1：模型用例与运行记录（不是 provider；不含 key）
│  ├─ cases/*.json           trace.case/1：3 条只读用例（RC / 分压 / LDO，不联网）
│  ├─ stubs/*.json           trace.stub/1：本地回放响应（不联网；不进矩阵）
│  └─ runs/stub/*.json       trace.run/1：跑过的证据（提交进 git，不落 out/）
├─ data/
│  ├─ topologies/*.json      拓扑契约：端口/变量/模型/有效域/已知问题/成熟度
│  ├─ params/params.json     参数表：24 个常用料，值/条件/容差/分布/来源/日期/偏压曲线 11/11 + ESR 11/11
│  ├─ chips/opamps.json      芯片库：运放的库身份 / 角色→引脚号映射 / 库规格 / 来源
│  └─ chips/ldos.json        芯片库：LDO 的压差/θJA/ESR 窗口 + CIN 推荐值（都带页码与条件）
├─ service/tracelab/
│  ├─ units.py               1k / 4k7 / 100n / 2.2u 解析与格式化
│  ├─ series.py              E12/E24/E96 取整与候选枚举
│  ├─ params.py              参数表：校验、溯源、条件可比、容差分布、偏压曲线、审计
│  ├─ chips.py               芯片库：运放引脚映射/库规格 + LDO 压差/热阻/窗口
│  ├─ binding.py             输入绑定：料号→值、容差/分布、偏压/温度、位号、器件库身份
│  ├─ kernel/                契约层：声明 TopologySpec / 结果信封 / 注册表 / 统一 Request（v0.17 批 A）
│  ├─ ldo.py                 LDO 编排：芯片库 + 参数表（ESR/偏压）→ 判定
│  ├─ topologies/            每个拓扑一个求解器/判定器 + 统一适配器 TOPOLOGY（solve(Request)）
│  ├─ simulate.py            AC 扫频 + 容差包络 + Monte Carlo（分布取自参数表）+ PNG
│  ├─ netlist.py             模型 deck（求解结果 → SPICE）+ 画布 deck（connectivity → SPICE）
│  ├─ spice.py               ngspice 定位/批处理/ASCII rawfile 解析
│  ├─ xcheck.py              解析法 vs ngspice 对拍（AC/瞬态/工作点；可改喂画布 deck）
│  ├─ design.py              设计网表：板内器件 / 板外边界 / 网络类型
│  ├─ playbook.py            设计网表 → sch apply playbook（纯函数，可复现）
│  ├─ canvas.py              easyeda CLI 薄封装（防串页、工具失败≠通过、落图后 destagger）
│  ├─ reconcile.py           落图对账：8 条判据，画布 vs 设计网表
│  ├─ report.py              设计报告（每数字带公式/来源/对拍/对账结论）
│  ├─ server.py              本地 HTTP/WS（/panel /ws /api/*；旧 /solve /simulate /xcheck 保留）
│  ├─ ws.py                  标准库 WebSocket：握手/帧/分片/ping/close（无第三方依赖）
│  ├─ margins.py             余量榜：判据 → 归一化余量 + 每判据的警戒阈值
│  ├─ panel.py               面板状态：求解+扫频+MC+余量+候选+溯源（复用 CLI 编排）
│  ├─ mcp.py                 MCP stdio 服务：工具 schema 由拓扑声明生成，只转发 CLI --json
│  ├─ model.py               批 E·E0：provider 注册表 / 密钥解析 / doctor 摘要（key 只读 env、不回显）
│  ├─ case.py                批 E·E1：trace.case/1 用例校验 + 语义 sha256
│  ├─ runner.py              批 E·E1：stub 运行器 + trace.run/1 记录（真机传输是 E2）
│  ├─ eext.py                打包 .eext：面板内联（同源）、版本注入、只读白名单、确定性 zip
│  └─ cli.py                 solve / simulate / xcheck / layout / deck / params / reconcile / mcp / model / run / panel / eext / doctor / serve
├─ panel/                    面板前端（无构建步骤：index.html + panel.js + panel.css）
└─ service/tests/            回归测试（667 个；无 ngspice/node/EDA 时相关集成测试自动跳过）
```

## 命令

```bash
bin/trace doctor

# 反解元件值（含源/负载阻抗，不用理想化模型）
bin/trace solve --topo rc_lpf --fc 1k --rs 1k --rl 10k
bin/trace solve --topo divider --vin 5 --vout 3.3 --i-ma 1 --rl 10k

# Sallen-Key 二阶低通：Q 是独立指标（不给就报错，不默认 0.707）；
# requirements 输出 GBW/SR/Iout，可用 --opamp-* 当场核对候选运放
bin/trace solve --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M \
  --vout-pk 1 --opamp-gbw 10M --opamp-sr 20 --opamp-iout-ma 20
bin/trace simulate --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M \
  --vout-pk 1 --mc 300 --points 81 --report sk_demo
bin/trace xcheck --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M --report sk_x
# 四颗无源件 + 运放都绑真实料（四颗必须齐全）；运放规格由芯片库自动核对
bin/trace solve --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M \
  --r1-part C23008 --r2-part C23008 --c1-part C84723 --c2-part C1613 \
  --opamp-part C398358 --vout-pk 1
# SK 落图（5 器件 / 6 网络）；deck 仍只支持 rc_lpf/divider
bin/trace layout --topo sallen_key --fc 1k --q 0.707 --rs 100 --rl 1M \
  --r1-part C23008 --r2-part C23008 --c1-part C84723 --c2-part C1613 \
  --opamp-part C398358 --vout-pk 1 --page <空页> --apply --report sk_s5

# 绑定真实料号：值原样使用，容差从参数表取，报告里写明出处
bin/trace solve --topo rc_lpf --fc 1k --rs 100 --rl 1M --r-part C21190
bin/trace simulate --topo rc_lpf --fc 1k --rs 100 --rl 1M \
  --r-part C21190 --c-part C1591 --mc 300 --report bom_check

# LDO 稳定性（v0.14）：压差 / 结温 / 有效容值 / ESR 窗口（手册窗口，不反推相位裕度）
bin/trace solve --topo ldo_stability --part C2867572 --vin 5 --iout 0.5 --ta 25 \
  --cout-part C15850          # TLV76733：6.4mΩ 落在 2–500mΩ 内；Tj=91.1℃
bin/trace solve --topo ldo_stability --part C2891839 --vin 5 --iout 0.2 --ta 25 \
  --cout-part C15850          # AMS1117：该厂商手册无 ESR 章节 → 稳定性不可评估
bin/trace params esr C15850 --freq 100k      # 6.407mΩ（300 点曲线，双源一致）
python3 tools/fetch_esr.py --verify          # 重取 ESR 并比指纹，漂移即非零退出
# LDO 落图（v0.15）：4 器件 / 3 网络 / 13 引脚；本拓扑没有 deck，
# 同源核对是「值 + 引脚映射」；CIN 落图必填、CBYP 可选（都不进稳定性判据）
bin/trace layout --topo ldo_stability --part C2867572 --vin 5 --iout 0.5 --ta 25 \
  --cout-part C15850 --cin-part C15849 --cbyp-part C1525 \
  --page <空页> --apply --report ldo_s6
bin/trace reconcile --plan out/layout/ldo_s6/plan.json
bin/trace panel --topo ldo_stability  # 第四栏：ESR(f) + 窗口 + Tj/压差刻度

# LDO 的 EN 接法：vin=显式常开（默认）；ext=外部使能（EN 落成独立输入端口）
bin/trace layout --topo ldo_stability --part C2867572 --vin 5 --iout 0.5 --ta 25 \
    --cout-part C15850 --cin-part C15849 --cbyp-part C1525 --en-mode ext \
    --page <空页> --apply --report ldo_en

# 参数表：列表 / 单条溯源 / 覆盖率审计 / 偏压保持率
bin/trace params list --unknown
bin/trace params show C21190
bin/trace params audit          # 覆盖率 <80% 或来源缺失 → 退出码 1
bin/trace params bias C19702 --voltage 5     # 10µF/10V 在 5V 只剩 28.3%（2.829µF）
python3 tools/fetch_dc_bias.py --refresh          # 重取曲线（dry-run；--apply 才写）
python3 tools/fetch_dc_bias.py --verify           # 重取并比数据指纹，漂移即非零退出

# AC 扫频 + 容差带 + Monte Carlo + 图
bin/trace simulate --topo rc_lpf --fc 1k --rs 1k --rl 10k \
  --fmin 10 --fmax 1M --points 61 --mc 200 --report rc_lpf
# 分布：auto=按参数表（缺省退回均匀并标注）；可显式覆盖
bin/trace simulate ... --dist uniform|normal --temp 85

# 偏压乘子（显式工作点，ADR-017）：需绑定电容料号，缺曲线即报错
bin/trace simulate --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
  --r-part C21190 --c-part C19702 --bias-v 5 --mc 300 --report bias_demo
bin/trace params bias C19702 --voltage 5 --temp 85   # 温度≠曲线条件 → 不可评估

# 阶段 4：面板（起服务 → 打印地址 → 延迟实测）
bin/trace serve --port 8765
bin/trace panel                       # http://127.0.0.1:8765/panel/
bin/trace panel --bench               # analyze × 20 的 p50/p95（预算 300ms）
bin/trace panel --topo sallen_key     # 直接打开 SK 标签页（5 器件三栏）
curl -s localhost:8765/health
curl -s -X POST localhost:8765/solve -d '{"topo":"rc_lpf","fc":"1k","rs":"1k","rl":"10k"}'

# 打包 .eext（v0.9）：面板前端内联成同源页面；确定性的字节，版本从 __version__ 注入
bin/trace mcp --list                  # MCP 工具清单（schema 由拓扑声明生成）

# 批 E·E0：provider 配置体检（离线；key 只从环境变量读）
bin/trace model list
bin/trace model check deepseek         # 没 export 时 exit 3，只点名变量名
bin/trace doctor --json                # 含 model{configured,provider,source}；文本输出不变

# 批 E·E1：按 case 跑一次（--stub 本地回放，不联网）；记录落到 model/runs/<provider>/
bin/trace run --case model/cases/rc_lpf_1k.json \
    --stub model/stubs/rc_lpf_1k.json
bin/trace run --case model/cases/rc_lpf_1k.json \
    --provider deepseek --model deepseek-chat --dry-run   # 只看要发的请求
bin/trace mcp                         # MCP stdio 服务（供 Claude/Codex/DSH 等客户端连接）
bin/trace eext                        # dist/trace-panel-0.16.1.eext + sha256
./tools/make_release.sh               # 构建并复制到 releases/（含 SHA256SUMS）
#   装一次：EasyEDA → 高级 → 扩展管理器 → 导入 .eext → 启用 → 配置里勾「允许外部交互」
#   之后：高级 → trace → 打开设计面板（或扩展设置里勾「显示在顶部菜单」）

# 解析法 vs ngspice 对拍（阶段 2）：AC + 工作点 + 阶跃瞬态
tools/fetch_ngspice.sh        # 首次：解包 ngspice 到 .tools/（不需要 root）
bin/trace xcheck --topo rc_lpf --fc 1k --rs 100 --rl 1M --report phase2_demo
bin/trace xcheck --topo divider --vin 5 --vout 3.3 --i-ma 1 --rl 1M
# 二阶振铃演示（附加串联 ESL；不改解析模型，只把 L 同时放进两路）
bin/trace xcheck --topo rc_lpf --fc 10k --rs 10 --rl 1M \
  --r-min 10 --r-max 20 --esl 2m

# 画布 deck（阶段 3.5）：读 sch connectivity + 器件 Value，
# 生成"画布上实际是什么"的 SPICE 网表，再与模型 deck 做结构同构核对
bin/trace deck --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
  --r-part C21190 --c-part C1591 --page RC_LPF_S3
bin/trace deck ... --probe-export            # 顺带探测平台 sch netlist --type spice
bin/trace xcheck --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
  --r-part C21190 --c-part C1591 --page RC_LPF_S3 --from-canvas --no-png

# 落图与对账（阶段 3）：需要 EasyEDA 开着 + easyeda daemon 就绪
#   默认只出计划与 playbook，不写画布；--apply 才写，写完立刻回读对账
bin/trace layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M \
  --r-part C21190 --c-part C1591 --page RC_LPF_S3 --report s3_rc
bin/trace layout ... --page RC_LPF_S3 --apply --report s3_rc
bin/trace layout --topo divider --vin 5 --vout 3.4 --rl 1M \
  --r1-part C23162 --r2-part C25804 --page <空页> --apply --report s3_div
bin/trace reconcile --plan out/layout/s3_rc/plan.json   # 随时重核对
```

退出码统一为：`0` match / `2` mismatch 或 infeasible / `3` 工具不可用或运行失败。
**工具不可用不算一致**，报告里不会出现 `match`。

## AI 入口与安装（`SKILL.md` + `install.sh`，v0.16 第 3–4 步）

`SKILL.md` 是给 AI 客户端读的入口：何时用/不用、`doctor --json` 前置自检、
四个拓扑的任务配方、`--json` 与退出码契约、三条禁忌、按安装面排障。
它**不写任何绝对路径**（画布路径从 `doctor --json` 的 `easyeda.path` 取），
安装步骤只指向 easyeda-agent 的 `references/environment-setup.md`。

```bash
./install.sh --dry-run      # 先看计划：将写哪些路径、还剩哪些人工步骤（零写入）
./install.sh                # 确认后装：探测 claude / codex / dsh → 链接 SKILL.md → 跑 doctor
./install.sh --uninstall    # 回滚：只删本安装器装的
```

- **只写客户端技能目录**（如 `~/.claude/skills/trace/SKILL.md`）：不碰仓库、不写 PATH、
  不改客户端配置；`--dry-run` 是纯预览，`--yes` 才免确认（非交互环境必须显式给）。
- **幂等 + 不覆盖**：重复运行只更新自己装的那份（第二次会说"已是最新"）；
  同名用户 skill 一律跳过并按失败收尾（退出码 2），不删、不覆盖。
- 没探测到的客户端用 `--skill-dir <该客户端的 skills 目录>`；软链接不可用时 `--copy`
  （复制会写 `.trace-origin` 作为归属标记）。
- 退出码：`0` 完成（含已是最新）/ `1` 用户取消 / `2` 有目标没装成 /
  `3` 环境或用法不满足（缺 python3、版本 <3.9、仓库不完整、Trace 起不来、未知参数）。
- Windows：`powershell -ExecutionPolicy Bypass -File install.ps1 -DryRun`
  （默认复制；`-Link` 用软链接；脚本带 UTF-8 BOM，PowerShell 5.1 才不乱码）。
  装完它会自检短入口 `bin\trace.cmd`，失败只警告并给 `python -m tracelab.cli` 兜底。
  **未在 Windows 实测**，只做审阅级验收；真机补验**按下不表**（框架目前只在开发环境
  跑通，等主流程跑通后再验）。
- 装完仍有三件人工（安装器只打印、不代做）：导入两个 `.eext`（EDA Agent Connector
  画布桥 + `releases/trace-panel-<版本>.eext` 面板）、EasyEDA 里勾「允许外部交互」、
  启动 daemon。

机械验收：

```bash
PYTHONPATH=service python3 -m unittest service.tests.test_skill service.tests.test_install -v
```

## MCP（v0.16.1 第 6 步：`trace mcp`）

MCP 只做一件事：**把 CLI 的 `--json` 契约变成可发现的工具**。它不重算、不解析
人类可读文本；每个工具最终执行 `python -m tracelab.cli <cmd> --json`，与你在终端
跑的是同一条路径。

```bash
bin/trace mcp --list     # 15 个工具的 schema（由 data/topologies/*.json 的 inputs 生成）
bin/trace mcp            # stdio 服务：一行一条 JSON-RPC（MCP 2024-11-05 传输）
```

| 工具 | 等价命令 |
|---|---|
| `doctor` | `trace doctor --json` |
| `solve_<拓扑>` / `simulate_<拓扑>` / `layout_<拓扑>` | `trace solve/simulate/layout --topo <拓扑> --json` |
| `params_bias` / `params_esr` / `params_audit` | `trace params … --json` |
| `reconcile` | `trace reconcile --plan <plan.json> --json` |

三条边界：

- `layout_*` 默认 `apply=false`（只出计划）；写画布必须显式 `apply=true`，
  与 CLI 的 `--apply` 同义，不存在"AI 顺手改图"的暗门；
- 退出码 2（无解/参数错）**不是工具故障**：结果照常返回（`isError=false`，
  带 `exitCode`），只有跑不起来（3 / 无 JSON / 超时）才 `isError=true`；
- 客户端接入（Claude / Codex / DSH）：把 `bin/trace mcp` 配成 stdio MCP server 即可；
  DSH 的 MCP 连接写法以 DSH 文档为准，本仓库不复制一份。

### Windows 入口（v0.16 第 5 步）

```bat
bin\trace.cmd doctor --json
bin\trace.cmd solve --topo rc_lpf --fc 1k --rs 100 --rl 1M
bin\trace.cmd layout --topo rc_lpf --fc 1.45k --rs 100 --rl 1M ^
    --r-part C21190 --c-part C1591 --page <空页> --apply --report s3_rc
```

- 与 `bin/trace` **同契约**：把 `service\` 放进 `PYTHONPATH` → `python -m tracelab.cli`
  → 参数原样转发、退出码 0/2/3 原样返回；兜底入口是同一条命令
  （`set PYTHONPATH=service` 后 `python -m tracelab.cli ...`）。
- 解释器：`TRACE_PYTHON` → `py -3` → `python` → `python3`，每个候选**真跑**一次
  3.9 版本门禁；缺解释器/版本太旧/仓库不全都以 **退出码 3** 结束（工具不可用），
  不会静默返回 0。
- 批处理是 **CRLF + 纯 ASCII**（cmd.exe 按控制台代码页解码，写中文必乱码）；
  中文由 Python 打印；`PYTHONUTF8=1` 让重定向输出不因 `✓/✗/Ω` 报
  `UnicodeEncodeError`。
- **Windows 专属的坑已收在 `service/tracelab/exe.py`**：`easyeda` 在 Windows 上是
  `easyeda.cmd`（`Path.is_file()` 不补 PATHEXT 扩展名 → "装了却报未安装"），
  `.cmd`/`.bat` 不能直接 CreateProcess（→ "找到了却跑不起来"），所以走 `cmd /c`。
- **未在 Windows 实测**：批处理引号、`cmd /c` 包装、PS 5.1 解码都只有静态契约。
  真机补验清单在 `aiPcb设计/07-实施记录-v0.1.md` 的 v0.16 第 5 步末尾；
  **按下不表**（2026-12-11）：框架目前只在开发环境跑通，等主流程跑通后再验，
  验过才改"已验证"。

## 模型接入（批 E · E1：case + stub + record，不联网）

E1 把「选 provider → 调工具 → 落 record」先钉在**不联网**的闭环里：本地 stub 按固定
顺序返回 `tool_calls`，运行器把每一步落成真实的
`python -m tracelab.cli <cmd> --json` 子进程，再写 `trace.run/1` 记录。
**真机 HTTP 传输是 E2**——现在没有 `--stub` 会直接报"E2 才接"，不会偷偷发请求。
`doctor --json` 另报 `model{configured,provider,source}`（E0b）：只回答 key 配没配、
来自哪个变量名，不联网、不回显；人类输出一字不变。

```bash
# 三条只读用例：算 / 判 / 查（rc_lpf / divider / ldo）
bin/trace run --case model/cases/rc_lpf_1k.json \
    --stub model/stubs/rc_lpf_1k.json
bin/trace run --case model/cases/divider_5v_3v3.json \
    --stub model/stubs/divider_5v_3v3.json
bin/trace run --case model/cases/ldo_windows.json \
    --stub model/stubs/ldo_windows.json

# 发请求前的预览（脱敏、不联网、不写 record）
bin/trace run --case model/cases/rc_lpf_1k.json \
    --provider deepseek --model deepseek-chat --dry-run
```

- **case**（`trace.case/1`）：`prompt` 告诉模型做什么，`expect` 只钉确定性产物
  （目标工具的最后一次调用的退出码、返回字段、报告小节）；`case.sha256` 是
  "同一组样例"的锚，缩进/键序/显式默认值都不改变它；
- **stub**（`trace.stub/1`）：固定响应回放，不联网、不读环境变量；`stub` 不在
  `data/models.json` 里，也不是矩阵里的"一家"；
- **record**（`trace.run/1`）：`model/runs/<provider>/*.json`，提交进 git；
  不含 key、不含完整响应（只留 ≤2k excerpt + sha256），拒绝落到 `out/`；
- **判据**：没有调用任何工具 = `skip`（不可评估，exit 0），不是 `fail`；
  `layout_*` 的 `apply=true` 需要 case 显式 `allow_write=true`，否则那一步记为
  `refused`，不会静默写画布。

退出码：`0` 通过或 skip、`2` 判据不过/用例非法、`3` 环境或协议错。字段、matcher、
记录形状与"两条不能松的口子"见 [model/README.md](model/README.md)。

## 已实现的判据（不是建议，是会报错的）

| 判据 | 行为 |
|---|---|
| 负载 `Rl < 10(Rs+R)` | `warn`：直流增益与 fc 被拉偏，并给出实际增益 |
| 源阻抗 `Rs > R/10` | `warn`：源阻抗参与决定 fc |
| 标称取整后 fc 偏移 >10% | `warn` |
| 参数范围内无解 | `infeasible` + 说清卡在哪个范围（需要多大 R/C） |
| 分压负载电流 >10% 分压电流 | `warn`：R2 被旁路 |
| 参数表缺容差 | `known=false`，不参与容差分析（`--r-part`/`--c-part` 时报错，不猜） |
| 绑定真实料后 fc 偏离目标 >2% | `warn`：R/C 不是自由变量，需换料或改指标 |
| 电容缺偏压曲线 | 报告写"偏压降容未评估"，`params bias` 返回"不可评估"，不当作 1.0 |
| 有曲线但无来源/条件/日期 | 参数表**拒绝加载**（ADR-015）；曲线必须可追溯到厂商页面 |
| 偏压超出曲线电压范围 | `params bias` 返回"不可评估"，不外推到没有数据的电压 |
| `--bias-v` 缺料号 / 缺曲线 / 超范围 / 温度≠曲线条件 | 报错（ADR-017）；乘子是确定性的，不进 MC 随机项 |
| 容差分布缺声明 | MC 退回均匀，报告标"仅上限估计"（ADR-018）；有声明时按参数表分布 |
| 解析 vs SPICE 通带偏差 >5% / dB >0.5 / 相位 >2° | `mismatch`，退出码 2 |
| 解析 vs SPICE fc / 增益 / 上升时间 / 波形 >5% | `mismatch`；网表元件值先读回核对 |
| ngspice 缺失或运行失败 | 退出码 3，报告不出现 `match`（工具不可用 ≠ 一致） |
| 画布 deck：元件配对 / 数值 / 结构同构 | `mismatch`，退出码 2；节点数 >8 时明说"未比较"，不假装通过 |
| `--from-canvas` 与 `--bias-v` 同用 | 直接拒绝：工作点修正不能混进"画布事实" |
| 画布器件集合 / LCSC / Value / 引脚号与设计不符 | `mismatch`，退出码 2，逐条列出差异 |
| 引脚网络、网络成员与设计不符 | 同上；差异精确到 `R2.2: 画布 OUT_TYPO / 设计 OUT` |
| 悬空引脚 ≠ 0 | `mismatch`（独立判据，不混进 `pin_net`） |
| `sch check` 电气类计数非 0 | `mismatch`；marker-overlap 等版式项只提示，不判失败 |
| 回读文档 ≠ 目标页 / 无料号 / 工具失败 | 退出码 3 或 2，**不写成通过** |
| 余量榜：hard 判据越限 | 红色并排在榜首；experience 项标"经验"，不冒充电气判据 |
| 候选：参数表无价格/库存 | 不编价差，只给 Δfc / ΔVout；缺偏压曲线的料显式排除 |
| Sallen-Key 取整后 Q 偏差 >10% / fc >2% | `warn`：Q 只由 C1/C2 决定，E12 容值比是离散的 |
| Sallen-Key 源阻抗 `Rs > R/20` | `warn`：按 Rs≈0 设计，实际 f0/Q 用含 Rs 的闭式解重算 |
| Sallen-Key 最接近解仍 fc>15% 或 Q>50% | `infeasible` + 报出最接近的一组，不给 warn 放行 |
| requirements 缺输出幅度 | 标"未评估"（不按 1 V 猜）；候选运放缺规格 → `incomplete` |
| LDO 压差不足 / 结温超限 / 有效容值不足 | `infeasible` + 计算式与手册条件 |
| LDO 结温 > 0.8·Tj_max | `warn`（20% 降额是工程线） |
| LDO ESR 超出手册窗口 | `infeasible`（低 ESR 与高 ESR 各有一种失效机理） |
| LDO 手册没有 ESR 窗口 / ESR 曲线不覆盖判定频点 | 标"不可评估"，不当作通过（ADR-030） |
| LDO 在 10k–10M 内 ESR 越过窗口 | `warn`：手册未给测试频率，结论取决于 `--esr-freq` |
| LDO 落图缺 `--cin-part` | 报错，不落图：判据的输入 ≠ 设计的输入（ADR-031） |
| LDO 输入电容耐压 < 2×Vin | `warn`（`experience`）：CIN 只落图，容值不判 |
| LDO 无 deck 却做网表同源核对 | `assert_deck_matches` 抛错；改用 `assert_values_match`（值 + 引脚映射） |
| LDO 的 `U` 引脚集合/型号与芯片库不符 | 拒绝落图；漏 EP 在画布上只表现为悬空脚，必须加载期就拦 |
| LDO 库身份（deviceUuid）与芯片库不一致 | 拒绝落图：symbol 可能已换脚（与 SK 同一条，ADR-026） |

## LDO 稳定性怎么判（v0.14）

- **只判手册窗口**：TLV767 p.5 给 COUT 1–220µF、ESR 2–500mΩ；工具不反推相位裕度
  （手册不给 A0/极点，编一组参数算 45° 等于编数据，ADR-030）。
- **ESR 频点必须显式**：手册通常不给测试频率，`--esr-freq` 默认 100kHz 并在报告里
  标成"工程假设"；同时扫描 10k–10M 做敏感度提示。22µF 在 494kHz 只剩 2.03mΩ，
  而窗口下限是 2mΩ——频点会改变结论。
- **没有窗口就不可评估**：AMS1117（永裕泰）手册没有 ESR 章节，判"不可评估"并写明原因；
  不借用别家/别封装的"0.1–0.5Ω"。
- **落图与面板（v0.15）**：4 器件 / 3 网络 / 13 引脚，网络由芯片库的
  `pins + requiredStraps + defaultStraps` 生成；真实画布 `LDO_S6` 上 8 条判据全过
  （`pin_net 13/13`）。**没有 deck**：`xcheck`/`deck` 继续明确拒绝，
  同源核对换成 `assert_values_match`（COUT/CIN/CBYP 的数值 + U 的型号/脚数/vout）。
  面板第四栏画 ESR(f)（80 点降采样）+ 手册窗口带 + 判定频点 + Tj/压差刻度，
  `sweep/mc` 显式 `null`、SPICE 按钮禁用。
- **成熟度仍是 `analytic`**：落图/对账/面板都做了，但 `simulated`/`golden` 都要求
  SPICE 对拍，LDO 没有网表——不借这两级的名（ADR-032）。

## 与 EDA 的接线（v0.6：两条 deck 路径）

```
                ┌─ 模型 deck（netlist.py）：求解值，拿 assert_deck_matches 与设计网表对死
求解结果 ──> 设计网表(plan.json) ──> playbook.json ──> easyeda sch apply ──> sch read/check ──> 8 条判据
                └─ 画布 deck（sch connectivity + 器件 Value）：结构同构核对，可直接喂 ngspice
```

- 板外边界（Rs 源阻抗、Rl 负载、Vin 激励）进 deck 不落图，报告单列——是假设，不是漏画；
- 位号落图前**逐页**分配（避让项目其他页），避免平台自动改名（实测 `R1` → `R5`、`C1` → `C4`、`U1` → `U2`）；
- 回读校验 `context.documentUuid`，防串页（`ok:true` 但内容是上一页）；
- 写画布只有 `easyeda` 一条路，本仓库不直接调 `eda.*`，也不自己写坐标；
- 平台 `sch netlist --type spice` 在本机宿主上对 spice/kicad/protel 都返回
  `Netlist export returned no file`，因此改走画布 deck（ADR-019），不假装接上。

## 面板的宿主接线（v0.9：面板内联进 `.eext`）

`eda.sys_IFrame.openIFrame(htmlFileName, …)` 只接受**扩展包内**的 HTML 文件，
不能传 `<iframe src=…>` 字符串或远程 URL。而且目标宿主（EasyEDA Pro 4.1.128 / Electron 36）
**不绘制跨源 iframe**：同源 srcdoc/blob 正常，`http://127.0.0.1` 与 https 跨源页面都空白
（WS/fetch 仍通）。所以面板 UI 必须跟扩展页同源，不能把服务页面当 iframe 嵌。

```
eext/                       ── bin/trace eext ──>  dist/trace-panel-<版本>.eext
├─ extension.json.tmpl      清单：菜单 registerFn、uuid、版本占位符
└─ src/index.js             入口：读 /health → 版本门禁 → openIFrame("/iframe/panel.html")
                              （iframe/panel.html 由构建器把 panel/ 三件前端内联生成）
```

- **版本门禁**：扩展版本与服务 `/health` 版本必须完全一致；不一致就拒绝开窗并说明
  “服务比扩展新 → 重新 `eext` 并导入”，或“扩展比服务新 → 重启 `serve`”；
- **只读通道**：入口只用 `sys_ClientUrl`（读 /health）、`sys_IFrame`、`sys_Dialog`、
  `sys_Environment`；构建时扫描 `eda.*` 命名空间白名单，出现 `sch_*`/`pcb_*` 等写接口直接失败；
- **数据仍由服务算**：内联页用 `__TRACE_BASE__` 拼 `ws://…/ws` 与 `/api/*`；
  浏览器直接打开 `/panel/` 时仍默认同源；
- **CORS**：服务对编辑器源（`pro.lceda.cn` / `pro.easyeda.com`）回显 CORS 并响应预检，
  未知源不下发头；`/health` 只含版本元数据，保持 `*`；
- **联网权限**：宿主对导入的扩展默认**关闭**“允许外部交互”，首次使用需在
  扩展管理器 → trace 面板 → 配置里勾选；
- **可复现**：zip 固定时间戳/权限/顺序，同样源码 → 同样 sha256（`eext --json` 可核对装的哪一版）。

## 已知边界

| 边界 | 现状 |
|---|---|
| 拓扑 | `rc_lpf`、`divider`、`sallen_key`、`ldo_stability` 四套（都已落图/对账；LDO 无 deck）；SK 只做单位增益，非线性/开关（二极管、MOS）未接 |
| 画布 deck | 只支持两脚无源件（R/C/L），芯片需子电路模型 |
| 偏压曲线 | 11 只电容 11 只入库（DC bias + ESR 各 11/11）；原先缺曲线的 C14663（YAGEO）已换成同规格 Samsung C1591（v0.16.1） |
| 偏压条件 | 只有 25℃ 典型值；温度-偏压耦合未建模，温度不符直接拒绝 |
| 容差分布 | 阻容按"规格限 = 3σ"截断正态，这是**工程假设**，不是厂商分布 |
| 连接方式 | 网络标签（电气等价），不是逐条导线；视觉路由属阶段 4 |
| 版式整理 | `layout --apply` 落完自动跑 `sch destagger --apply`（换方向/桩长、逐轮复验电气、恶化回滚）；LDO 页 13 个标记实测 3 → 0（v0.16.1） |
| 面板 | 已是 `.eext`（面板内联、浮窗 + 版本门禁）；覆盖 rc_lpf / divider / sallen_key / ldo_stability；不监听画布事件；分压无 MC/容差带；LDO 无 SPICE 按钮；LDO 第四栏含 CIN 容值（手册 NOM）与 EN 接法 |
| 面板依赖 | 需要本机 `serve` 在跑；扩展需勾“允许外部交互”；端口固定 8765；升级后必须重新导入同版 `.eext`（版本门禁） |
| 版本 | `__version__ = 0.16.1`；扩展与服务必须同版才能开窗 |

## 路线

- [x] v0.1 RC 低通 + 分压：反解、取整、有效域、容差、MC、报告
- [x] v0.2 参数表 21 条真实料（v0.11 扩到 24 条）：容差/条件/来源/日期/审计；`--r-part`/`--c-part` 绑定与溯源
- [x] v0.3 阶段 2：ngspice 通路 + 解析对拍（AC/瞬态/工作点，9 条判据，含 ESL 振铃）
- [x] v0.4 阶段 3：设计网表 → playbook → `sch apply` → 回读对账（8 条判据）
- [x] v0.5 偏压曲线：8/9 只电容从厂商结构化数值入库（规格核对 + 双源比对 + 坐标校验）；
  C14663（YAGEO）无结构化源，审计显式保留缺口（v0.16.1 换料后关闭）
- [x] v0.6 补五个缺口：`--bias-v` 显式工作点、`tolerance_dist` 分布、分压落图、
  画布 deck + `--from-canvas`、C14663 核查结论入审计（仍"未评估"；v0.16.1 换料关闭）
- [x] v0.7 阶段 4：iframe 面板（余量榜 / 曲线 / 候选替换 / 溯源），去抖 180ms + 请求 id；
  服务端 calculate p50 5.0ms，浏览器内更新 43–50ms（预算 300ms）
- [x] v0.8 最小 `.eext`：`bin/trace eext`（版本注入 + 只读白名单 + 确定性 zip）；
  入口做版本门禁（宿主里程碑）
- [x] v0.9 面板内联进 `.eext`：跨源 iframe 在目标宿主不绘制，改成构建期内联同源页面；
  服务对编辑器源开 CORS；202 个测试通过
- [x] v0.10 拓扑扩充第一站：Sallen-Key（解析含 Rs + 16 角包络 + fc/Q 双分布 +
  ngspice 对拍 9 条判据）；`requirements` 通路（GBW/SR/Iout + `--opamp-*` 核对）；
  落图/面板未接，成熟度记为 `simulated`；239 个测试通过
- [x] v0.11 Sallen-Key 落图与对账：5 器件 / 6 网络 / 真实运放（TLV9061IDBVR），
  8 条判据全过（pin_net 13/13）；四元件绑定 + 芯片库 + 逐颗容差；位号避让改逐页读；
  参数表扩到 24 条（含 3 只 SK 用料）；255 个测试通过；SK 面板仍未接
- [x] v0.12 Sallen-Key 面板：第三个标签页（fc/Q/Rs/Rl/Vout_pk + 四元件 + 运放）；
  余量榜加运放 GBW/SR/Iout 余量与 fc/Q 两条容差带；候选要求 fc≤2% 且 Q≤10%；
  `/api/catalog` 同时给芯片库；`.eext` 23010 字节；270 个测试通过
- [x] v0.13 更名 Trace（扩展/CLI/服务/包名统一；uuid 不变）、
  `releases/` 随仓库发布 `.eext` + SHA256SUMS、`bin/eda-design` 兼容 shim；274 个测试通过
- [x] v0.14 LDO 稳定性第一站：压差 / 结温 / 有效容值 / ESR 窗口（只判手册窗口，ADR-030）；
  ESR(f) 曲线 10/11（厂商 `|Z|_R` 的 R 曲线，双源 + 指纹）；LDO 芯片库 2 条；315 个测试通过
- [x] v0.15 LDO 落图与面板：引脚表全归属（`ldos.json` v2 + 7 条校验 + `symbol_pins.py`）、
  设计网表（4 器件 / 3 网络 / 13 引脚）、真实画布 8 条判据全过（`pin_net 13/13`）、
  无 deck 改「值 + 引脚映射」同源、第四栏（ESR(f) + 窗口 + 工作点）、`.eext` 0.15.0；365 个测试通过
- [x] v0.16 AI 接入与文档收口（第 6 步 MCP 延后）：`doctor --json` + `EASYEDA_BIN` 解析（第 1–2 步）、
  `SKILL.md` + 6 条契约（第 3 步）、`install.sh` / `install.ps1` 安装器（第 4 步，
  27 条测试：临时 HOME 下预览零写入、只写 skill 目录、幂等、不覆盖、可回滚）、
  Windows 入口（第 5 步：`bin/trace.cmd` + `tracelab/exe.py`，31 条测试；
  **未在 Windows 实测**，只有审阅级验收）、文档收口（第 7 步：README 安装节 + 新用户走查
  到 `layout --apply` + 版本 0.16.0 + 发布物重建）；448 个测试通过
- [x] v0.16.1 欠账批：LDO 落图自动 destagger（标记 3 → 0）、CIN 容值按手册 NOM 判 warn、
  EN 接法（`--en-mode vin|ext`）、MCP stdio 服务（`trace mcp`，schema 由声明生成）、
  100nF 缺曲线料换成同规格 Samsung C1591（曲线 11/11）；561 个测试通过
- [x] v0.18 批 E（进行中，版本仍 0.16.1）：E0a provider 注册表 + `trace model list/show/check`；
  E0b `doctor --json` 的 `model{configured,provider,source}`（人类输出逐字不变）；
  E1 `trace.case/1` + 三条只读用例 + 本地 stub + `trace.run/1` 记录（`model/runs/stub/`）；
  667 个测试通过。余下 E2（单家真机）、E3（矩阵）、E4（文档收口 → 0.18.0）
- [ ] 画布事件联动（`eda.pcb_Event` / 编辑事件 → 面板重算）
- [ ] 导线级路由（当前用网络标签连接）；多页落图
- [ ] `easyeda sch netlist --type spice` 真实导出接入（宿主修复前用画布 deck 替代）
- [ ] 非线性/开关拓扑（二极管、MOS、LDO）——扩库后复用同一套对拍
- [ ] 测量回填（`measured` 级证据）：打样后示波器/网分实测进参数表

## 许可

MIT，见仓库根目录 [LICENSE](../LICENSE)。
