"""v0.17 批 A 的基线快照：把 4 个拓扑的 CLI 输出钉成可 diff 的文件。

为什么要有这一层
================

批 A 要统一 ``solve()``、把 CLI 参数改由声明生成、消掉调度里的 ``if topo ==``，
验收标准是「4 个拓扑的人类输出与 JSON 快照**逐字不变**」（13 §10 批 A）。
现有单测大多断言数值或片段，挡不住「少一行 / 顺序变了 / 措辞改了」；
快照把整段输出变成可以逐行 review 的基线，重构前先钉住，重构后只允许 diff 为空。

怎么用
======

::

    python3 tools/snapshot_cli.py            # 检查（默认，零写入）
    python3 tools/snapshot_cli.py --list     # 列出用例
    python3 tools/snapshot_cli.py --apply    # 重写基线

重写规则（比工具本身重要）
==========================

1. **只有有意改输出格式时才 ``--apply``**，并在实施记录里写清为什么；
   修 bug 导致输出变化时，先确认变化是期望的，再把 diff 贴进记录。
2. 数值判据仍由各自的单测负责（``test_spice`` / ``test_ldo`` / ``test_solver`` …），
   快照只保证「同一份输入 → 同一段文本」，不替代判据测试。
3. ngspice 版本写在基线里：引擎版本不同就**跳过**（不是失败、也不是通过），
   换版本后用 ``--apply`` 重生成并在提交信息里写明版本。
4. 归一化只处理「环境差异」，不处理「业务输出」：仓库根、临时输出目录、
   ``generatedAt``、Trace 版本号、ngspice 可执行文件路径。数值一律不归一化。
"""

from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tracelab import __version__, canvas, cli, spice
from tracelab.params import DATA_ROOT

HERE = Path(__file__).resolve().parent
SNAP_DIR = HERE / "snapshots"
INDEX_PATH = SNAP_DIR / "index.json"
INDEX_SCHEMA = "trace.snapshots/1"

REPO_ROOT = HERE.parents[1]          # service/tests -> trace


# ---------------------------------------------------------------- 用例定义

def _case(name: str, argv: list[str], *, requires: str | None = None,
          artifacts: tuple[str, ...] = (), layout: bool = False,
          out: bool = True) -> dict:
    return {"name": name, "kind": "cli", "argv": list(argv),
            "requires": requires, "artifacts": list(artifacts),
            "layout": layout, "out": out}


_SOLVE = {
    "rc_lpf": ["--topo", "rc_lpf", "--fc", "1k", "--rs", "100", "--rl", "1M"],
    "divider": ["--topo", "divider", "--vin", "5", "--vout", "3.3",
                "--i-ma", "1", "--rl", "1M"],
    "sallen_key": ["--topo", "sallen_key", "--fc", "1k", "--q", "0.707",
                   "--rs", "100", "--rl", "1M", "--vout-pk", "1"],
    "ldo_stability": ["--topo", "ldo_stability", "--part", "C2867572",
                      "--vin", "5", "--iout", "0.5", "--ta", "25",
                      "--cout-part", "C15850"],
}

_SOLVE_BOUND = {
    "rc_lpf": ["--topo", "rc_lpf", "--fc", "1.45k", "--rs", "100", "--rl", "1M",
               "--r-part", "C21190", "--c-part", "C1591"],
    "divider": ["--topo", "divider", "--vin", "5", "--vout", "3.4", "--rl", "1M",
                "--r1-part", "C23162", "--r2-part", "C25804"],
    "sallen_key": ["--topo", "sallen_key", "--fc", "1k", "--q", "0.707",
                   "--rs", "100", "--rl", "1M", "--vout-pk", "1",
                   "--r1-part", "C23008", "--r2-part", "C23008",
                   "--c1-part", "C84723", "--c2-part", "C1613",
                   "--opamp-part", "C398358"],
    "ldo_stability": ["--topo", "ldo_stability", "--part", "C2867572",
                      "--vin", "5", "--iout", "0.5", "--ta", "25",
                      "--cout-part", "C15850", "--cin-part", "C15849",
                      "--cbyp-part", "C1525"],
}

_SIMULATE = {
    "rc_lpf": ["--topo", "rc_lpf", "--fc", "1k", "--rs", "100", "--rl", "1M"],
    "sallen_key": ["--topo", "sallen_key", "--fc", "1k", "--q", "0.707",
                   "--rs", "100", "--rl", "1M", "--vout-pk", "1"],
}

_XCHECK = {
    "rc_lpf": ["--topo", "rc_lpf", "--fc", "1k", "--rs", "100", "--rl", "1M",
               "--ppd", "2", "--no-png"],
    "divider": ["--topo", "divider", "--vin", "5", "--vout", "3.3",
                "--i-ma", "1", "--rl", "1M", "--no-png"],
    "sallen_key": ["--topo", "sallen_key", "--fc", "1k", "--q", "0.707",
                   "--rs", "100", "--rl", "1M", "--vout-pk", "1",
                   "--ppd", "2", "--no-png"],
}

_LAYOUT = {
    "rc_lpf": ["--topo", "rc_lpf", "--fc", "1.45k", "--rs", "100", "--rl", "1M",
               "--r-part", "C21190", "--c-part", "C1591",
               "--page", "SNAP_PAGE", "--report", "snap_rc"],
    "divider": ["--topo", "divider", "--vin", "5", "--vout", "3.4", "--rl", "1M",
                "--r1-part", "C23162", "--r2-part", "C25804",
                "--page", "SNAP_PAGE", "--report", "snap_div"],
    "sallen_key": ["--topo", "sallen_key", "--fc", "1k", "--q", "0.707",
                   "--rs", "100", "--rl", "1M", "--vout-pk", "1",
                   "--r1-part", "C23008", "--r2-part", "C23008",
                   "--c1-part", "C84723", "--c2-part", "C1613",
                   "--opamp-part", "C398358",
                   "--page", "SNAP_PAGE", "--report", "snap_sk"],
    "ldo_stability": ["--topo", "ldo_stability", "--part", "C2867572",
                      "--vin", "5", "--iout", "0.5", "--ta", "25",
                      "--cout-part", "C15850", "--cin-part", "C15849",
                      "--cbyp-part", "C1525",
                      "--page", "SNAP_PAGE", "--report", "snap_ldo"],
}


def _cases() -> list[dict]:
    out: list[dict] = []
    for topo, args in _SOLVE.items():
        out.append(_case(f"solve.{topo}.text", ["solve", *args]))
        out.append(_case(f"solve.{topo}.json", ["solve", *args, "--json"]))
    for topo, args in _SOLVE_BOUND.items():
        out.append(_case(f"solve_bound.{topo}.text", ["solve", *args]))
        out.append(_case(f"solve_bound.{topo}.json", ["solve", *args, "--json"]))
    for topo, args in _SIMULATE.items():
        base = ["simulate", *args, "--points", "11", "--mc", "50", "--no-png"]
        out.append(_case(f"simulate.{topo}.text", base))
        out.append(_case(f"simulate.{topo}.json", [*base, "--json"]))
    # 拒绝也是契约：不支持的拓扑要说清原因、退出码 2（不是一个静默的空结果）
    out.append(_case("simulate.divider.refused",
                     ["simulate", *_SOLVE["divider"].copy()]))
    out.append(_case("simulate.ldo_stability.refused",
                     ["simulate", *_SOLVE["ldo_stability"].copy()]))
    for topo, args in _XCHECK.items():
        out.append(_case(f"xcheck.{topo}.text", ["xcheck", *args],
                         requires="ngspice"))
    out.append(_case("xcheck.ldo_stability.refused",
                     ["xcheck", *_SOLVE["ldo_stability"].copy()]))
    for topo, args in _LAYOUT.items():
        out.append(_case(f"layout.{topo}.text", ["layout", *args], layout=True))
    # 报告（margins/report 的产物）：批次 A 会动 margins.py，钉住整份报告
    out.append(_case("report.rc_lpf.text",
                     ["simulate", *_SIMULATE["rc_lpf"].copy(), "--points", "11",
                      "--mc", "50", "--no-png", "--report", "snap_rc"],
                     artifacts=("snap_rc.json", "snap_rc.md")))
    out.append(_case("params.audit.text", ["params", "audit"], out=False))
    out.append(_case("params.bias.text",
                     ["params", "bias", "C19702", "--voltage", "5"], out=False))
    out.append(_case("params.esr.text",
                     ["params", "esr", "C15850", "--freq", "100k"], out=False))
    out.append({"name": "doctor.full.text", "kind": "doctor", "variant": "full"})
    out.append({"name": "doctor.full.json", "kind": "doctor", "variant": "full"})
    out.append({"name": "doctor.no_canvas.text", "kind": "doctor",
                "variant": "no_canvas"})
    out.append({"name": "doctor.no_canvas.json", "kind": "doctor",
                "variant": "no_canvas"})
    return out


CASES = _cases()
CASES_BY_NAME = {c["name"]: c for c in CASES}


# ------------------------------------------------------------ doctor 固定桩

_STATS = {
    "path": "<PARAMS>/params.json", "schema_version": 3,
    "count": 24, "known": 20, "known_pct": 20 / 24,
    "tolerance_applicable": 20, "applicable_known": 20,
    "applicable_known_pct": 1.0,
    "with_source": 24, "with_datasheet_pages": 20,
    "with_dc_bias": 10, "with_esr": 10, "with_distribution": 20,
    "capacitors": 11, "by_kind": {},
}

_EASYEDA = {"path": "/opt/easyeda", "source": "PATH",
            "version": "easyeda-agent v1.25.2", "reason": None,
            "configured": False}
_DAEMON = {"ok": True, "windows": 1, "connector_version": "1.25.2",
           "easyeda_version": "4.1.128", "reason": None}
_NGSPICE = {"path": "/opt/ngspice", "version": "ngspice-47", "source": "PATH"}

#: E0b：model 一节用固定桩，快照不随开发机的环境变量漂移
_MODEL = {"configured": True, "provider": "deepseek",
          "source": "TRACE_KEY_DEEPSEEK"}
_MODEL_NONE = {"configured": False, "provider": None, "source": None}


def _doctor_checks(variant: str) -> list[dict]:
    params = SimpleNamespace(
        stats=lambda: dict(_STATS),
        audit=lambda: {"ok": True, "hard": [], "warn": ["w"]})
    chips = SimpleNamespace(records=list(range(1)))
    ldos = SimpleNamespace(records=list(range(2)),
                           list=lambda: [SimpleNamespace(esr_window=0.002),
                                         SimpleNamespace(esr_window=None)])
    if variant == "full":
        easyeda, daemon = _EASYEDA, _DAEMON
    elif variant == "no_canvas":
        easyeda = {"path": None, "source": None, "version": None,
                   "reason": "未找到 easyeda CLI（画布读写需要）",
                   "configured": False}
        daemon = None
    else:  # pragma: no cover - 用例表写错时给可读错误
        raise ValueError(f"未知 doctor 变体: {variant}")
    return cli.doctor_checks(python={"version": "3.14.8",
                                     "executable": "/usr/bin/python3"},
                             params=params, chips=chips, ldos=ldos,
                             easyeda=easyeda, daemon=daemon,
                             ngspice=_NGSPICE)


def _run_doctor(variant: str, as_json: bool) -> tuple[int, str, str]:
    checks = _doctor_checks(variant)
    model = _MODEL if variant == "full" else _MODEL_NONE
    if as_json:
        report = cli.doctor_report(checks, model=model)
        payload = json.dumps(report, ensure_ascii=False, indent=2)
        return (0 if report["ok"] else 1), payload + "\n", ""
    return (0 if all(c["status"] != "fail" for c in checks) else 1), \
        cli.render_doctor_text(checks) + "\n", ""


# ------------------------------------------------------------ 画布固定桩

def _chip_identity() -> dict[str, dict]:
    ids: dict[str, dict] = {}
    for name in ("opamps.json", "ldos.json"):
        data = json.loads((DATA_ROOT / "chips" / name).read_text(encoding="utf-8"))
        for rec in data["chips"]:
            ids[rec["lcsc"]] = {"libraryUuid": rec["libraryUuid"],
                                "uuid": rec["deviceUuid"]}
    return ids


def _fake_devices(lcscs: list[str]) -> dict[str, dict]:
    ids = _chip_identity()
    return {lcsc: ids.get(lcsc, {"libraryUuid": "<LIB>", "uuid": "<DEV>"})
            for lcsc in lcscs}


def _layout_patches() -> list[tuple]:
    """落图只出计划的固定桩：不碰真画布（单测不依赖当前桌面开着哪个窗口）。"""
    return [
        (canvas, "resolve_page", lambda page: "PAGE-SNAPSHOT"),
        (canvas, "read_page",
         lambda page, attempts=2: {"result": {"components": []}}),
        (canvas, "used_designators", lambda: set()),
        (canvas, "resolve_devices", _fake_devices),
    ]


# ------------------------------------------------------------ 归一化

def normalize(text: str, outdir: Path) -> str:
    """只抹掉环境差异（路径 / 时间 / 版本），业务数值一个都不动。"""
    text = text.replace(str(outdir), "<OUT>")
    text = text.replace(str(REPO_ROOT), "<REPO>")
    text = re.sub(r'"generatedAt": "[^"]*"',
                  '"generatedAt": "<GENERATED_AT>"', text)
    text = re.sub(r"(生成时间: )\S+", r"\1<GENERATED_AT>", text)
    text = re.sub(r"(引擎: ngspice-\S+\s+)[^\s（]+", r"\1<NGSPICE>", text)
    text = text.replace(f'trace {__version__}', "trace <VERSION>")
    text = text.replace(f'"version": "{__version__}"',
                        '"version": "<VERSION>"')
    return text


# ------------------------------------------------------------ 采集

def _run_cli(case: dict, outdir: Path) -> tuple[int, str, str]:
    argv = list(case["argv"])
    if case.get("out", True):
        argv += ["--out", str(outdir)]
    stack = ExitStack()
    try:
        if case.get("layout"):
            for target, attr, value in _layout_patches():
                stack.enter_context(mock.patch.object(target, attr, value))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()
    finally:
        stack.close()


def capture(case: dict) -> dict:
    """跑一个用例，返回 ``{exit, stdout, stderr, artifacts, env}``（已归一化）。"""
    outdir = Path(tempfile.mkdtemp(prefix="trace-snap-")).resolve()
    try:
        if case["kind"] == "doctor":
            as_json = case["name"].endswith(".json")
            code, out, err = _run_doctor(case["variant"], as_json)
        else:
            code, out, err = _run_cli(case, outdir)
        artifacts: dict[str, str] = {}
        for name in case.get("artifacts") or ():
            hits = list(outdir.rglob(name))
            if len(hits) != 1:
                raise AssertionError(
                    f"{case['name']}: 期望产出 {name} 一份，实际 {len(hits)} 份")
            artifacts[name] = normalize(hits[0].read_text(encoding="utf-8"),
                                        outdir)
        return {"exit": code,
                "stdout": normalize(out, outdir),
                "stderr": normalize(err, outdir),
                "artifacts": artifacts,
                "env": case_env(case)}
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


def case_env(case: dict) -> dict:
    env = {"trace": __version__}
    if case.get("requires") == "ngspice":
        found = spice.find_ngspice()
        env["ngspice"] = spice.version_of(found[0]) if found else None
    return env


# ------------------------------------------------------------ 序列化

_MARK = re.compile(r"^### (exit: \d+|stdout|stderr)$", re.MULTILINE)


def render(entry: dict, text: str) -> str:
    if _MARK.search(text):
        raise AssertionError("输出里出现快照标记（### ...），换一个分隔符")
    stream = entry["stream"]
    head = [f"# snapshot: {entry['name']}",
            "# argv: " + " ".join(entry["argv"]),
            f"# exit: {entry['exit']}",
            f"# stream: {stream}"]
    for key, value in sorted((entry.get("env") or {}).items()):
        head.append(f"# env: {key}={value}")
    return "\n".join(head) + f"\n### {stream}\n" + text


def parse(text: str) -> dict:
    lines = text.split("\n")
    meta: dict[str, str] = {}
    i = 0
    while i < len(lines) and lines[i].startswith("# "):
        key, _, value = lines[i][2:].partition(": ")
        meta[key] = value
        i += 1
    if i >= len(lines) or not lines[i].startswith("### "):
        raise ValueError("快照缺少 ### 标记")
    stream = lines[i][4:].strip()
    body = "\n".join(lines[i + 1:])
    return {"name": meta.get("snapshot"), "argv": (meta.get("argv") or "").split(),
            "exit": int(meta.get("exit", "0")), "stream": stream,
            "env": {k[4:]: v for k, v in meta.items() if k.startswith("env: ")},
            "body": body}


def write_index(entries: list[dict], path: Path = INDEX_PATH) -> None:
    payload = {"schema": INDEX_SCHEMA, "generated_by": f"trace {__version__}",
               "cases": {e["name"]: e for e in sorted(entries, key=lambda x: x["name"])}}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def read_index(path: Path = INDEX_PATH) -> dict:
    if not path.exists():
        return {"schema": INDEX_SCHEMA, "cases": {}}
    return json.loads(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------ 比对

def compare(name: str, case: dict, entry: dict | None) -> list[str]:
    """返回问题列表；空列表表示一致。ngspice 版本不同 → 由调用方跳过。"""
    problems: list[str] = []
    path = snapshot_path(name)
    if entry is None or not path.exists():
        return [f"{name}: 基线缺失（先 python3 tools/snapshot_cli.py --apply）"]
    want = parse(path.read_text(encoding="utf-8"))
    got = capture(case)
    if got["exit"] != want["exit"]:
        problems.append(f"{name}: 退出码 {got['exit']} ≠ 基线 {want['exit']}")
    stream = want["stream"]
    other = "stderr" if stream == "stdout" else "stdout"
    if got[stream] != want["body"]:
        problems.append(f"{name}: {stream} 与基线不一致")
        problems.extend(_first_diff(want["body"], got[stream]))
    if got[other]:
        problems.append(f"{name}: {other} 本应为空，实际有 {len(got[other])} 字节")
    for aname in case.get("artifacts") or ():
        apath = SNAP_DIR / f"{name}.{aname.rsplit('.', 1)[-1]}"
        want = apath.read_text(encoding="utf-8") if apath.exists() else None
        if want is None:
            problems.append(f"{name}: 产物基线缺失 {apath.name}")
        elif got["artifacts"].get(aname) != want:
            problems.append(f"{name}: 产物 {aname} 与基线不一致")
            problems.extend(_first_diff(want, got["artifacts"].get(aname) or ""))
    return problems


def _first_diff(want: str, got: str) -> list[str]:
    wl, gl = want.split("\n"), got.split("\n")
    for i, (a, b) in enumerate(zip(wl, gl)):
        if a != b:
            return [f"  第 {i + 1} 行:", f"    - {a}", f"    + {b}"]
    if len(wl) != len(gl):
        return [f"  行数 {len(gl)} ≠ 基线 {len(wl)}"]
    return []


def snapshot_path(name: str) -> Path:
    return SNAP_DIR / f"{name}.out"
