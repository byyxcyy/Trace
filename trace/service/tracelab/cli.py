"""trace 命令行：求解 / 仿真 / 体检 / 起服务。

设计约束：CLI 只做 I/O 与编排，所有数值来自 service 里的求解器；
缺参数就报错，不猜默认值。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from . import (__version__, binding, canvas, case, design, kernel, model,
               netlist, playbook, reconcile, report, runner, simulate, spice,
               units, xcheck)
from .chips import ChipError, ChipTable, LdoTable
from .params import DATA_ROOT, ParamError, ParamTable
from .topologies import REGISTRY
from .units import UnitError, parse


# 输入绑定层（v0.17 A2 移出到 binding.py）：这里保留旧私有名，
# 既有调用点（面板/测试）原样可用；新代码直接用 binding.xxx。
_tol = binding.tol
_rl = binding.rl
_topology_meta = binding.topology_meta
_bind_part = binding.bind_part
_resolve_tol = binding.resolve_tol
_resolve_dist = binding.resolve_dist
_fmt_pct = binding.fmt_pct


def _dump(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _fmt_vdo(v: float | None) -> str:
    return "不可评估" if v is None else f"{v:.4g}V"


def _stability_label(status: str) -> str:
    return {"pass": "✅ 落在手册 ESR 窗口内",
            "fail": "❌ 超出手册 ESR 窗口",
            "not_evaluated": "— 不可评估（缺窗口或缺 ESR 数据）"}.get(status, status)


def _disp_width(text: str) -> int:
    """终端列宽：CJK 全角算 2 列。"""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _doctor_check(cid: str, label: str, status: str, display: str, **raw) -> dict:
    """一条体检结果。人类输出读 ``display``，JSON 读 ``raw``——同一处生成，不双写。"""
    return {"id": cid, "label": label, "status": status, "display": display, "raw": raw}


def _probe_easyeda() -> dict:
    try:
        path, source = canvas.resolve_easyeda()
    except canvas.CanvasMissing as exc:
        return {"path": None, "source": None, "version": None,
                "reason": str(exc), "configured": bool(exc.configured)}
    return {"path": path, "source": source,
            "version": canvas.cli_version(path), "reason": None,
            "configured": False}


def _probe_daemon() -> dict:
    try:
        return canvas.daemon_status()
    except canvas.CanvasMissing as exc:
        return {"ok": False, "windows": 0, "connector_version": None,
                "easyeda_version": None, "reason": str(exc)}


def _probe_ngspice() -> dict | None:
    hit = spice.find_ngspice()
    if not hit:
        return None
    binary, source = hit
    return {"path": str(binary), "version": spice.version_of(binary), "source": source}


def doctor_checks(*, python=None, params=None, chips=None, ldos=None,
                  easyeda=None, daemon=None, ngspice=None) -> list[dict]:
    """体检项，顺序即输出顺序。

    关键字参数只为测试注入（假参数表 / 假探测结果）；默认走真实探测。
    每条都是 ``{id, label, status, display, raw}``：
    ``display`` 是**唯一**的人类可读串，``raw`` 是给 JSON 与门禁用的数值。
    """
    checks: list[dict] = []
    py = python if python is not None else {
        "version": sys.version.split()[0], "executable": sys.executable}
    checks.append(_doctor_check("python", "python", "ok", py["version"],
                                version=py["version"],
                                executable=py["executable"]))
    checks.append(_doctor_check("trace", "trace", "ok", __version__, version=__version__))
    for rel in ("topologies/rc_lpf.json", "topologies/divider.json",
                "topologies/sallen_key.json", "topologies/ldo_stability.json",
                "params/params.json", "chips/opamps.json", "chips/ldos.json"):
        p = DATA_ROOT / rel
        checks.append(_doctor_check(f"file:{rel}", rel,
                                    "ok" if p.exists() else "fail",
                                    "present" if p.exists() else "MISSING",
                                    path=str(p), present=p.exists()))
    try:
        table = params if params is not None else ParamTable()
        st = table.stats()
        checks.append(_doctor_check(
            "params-coverage", "params 容差覆盖",
            "ok" if st["known_pct"] >= 0.80 else "fail",
            f"{st['known']}/{st['count']} = {100*st['known_pct']:.0f}%（目标 ≥80%）",
            stats=st))
        au = table.audit()
        checks.append(_doctor_check(
            "params-traceability", "params 溯源",
            "ok" if not au["hard"] else "fail",
            f"来源+日期 {st['with_source']}/{st['count']}，"
            f"手册页码 {st['with_datasheet_pages']}/{st['count']}",
            hard=au["hard"], warn_count=len(au.get("warn") or [])))
        checks.append(_doctor_check(
            "params-dc-bias", "params 偏压曲线",
            "ok" if st["with_dc_bias"] >= st["capacitors"] else "warn",
            f"{st['with_dc_bias']}/{st['capacitors']} 只电容有曲线",
            with_dc_bias=st["with_dc_bias"], capacitors=st["capacitors"]))
        checks.append(_doctor_check(
            "params-esr", "params ESR 曲线",
            "ok" if st["with_esr"] >= st["capacitors"] else "warn",
            f"{st['with_esr']}/{st['capacitors']} 只电容有 ESR 曲线",
            with_esr=st["with_esr"], capacitors=st["capacitors"]))
        checks.append(_doctor_check(
            "params-distribution", "params 容差分布",
            "ok" if st["with_distribution"] >= st["tolerance_applicable"] else "warn",
            f"{st['with_distribution']}/{st['count']} 条声明分布"
            "（其余 MC 用均匀）",
            with_distribution=st["with_distribution"], count=st["count"]))
    except ParamError as exc:
        first = str(exc).splitlines()[0]
        checks.append(_doctor_check("params", "params", "fail", first, error=first))
    try:
        chip_table = chips if chips is not None else ChipTable()
        checks.append(_doctor_check(
            "chips", "chips 芯片库",
            "ok" if chip_table.records else "warn",
            f"{len(chip_table.records)} 条（库身份 + 引脚映射 + 库规格）",
            count=len(chip_table.records)))
    except ChipError as exc:
        first = str(exc).splitlines()[0]
        checks.append(_doctor_check("chips", "chips 芯片库", "fail", first, error=first))
    try:
        ldo_table = ldos if ldos is not None else LdoTable()
        stable = sum(1 for c in ldo_table.list() if c.esr_window)
        checks.append(_doctor_check(
            "ldos", "ldos LDO 芯片库",
            "ok" if ldo_table.records else "warn",
            f"{len(ldo_table.records)} 条（{stable} 条有 ESR 窗口）",
            count=len(ldo_table.records), with_esr_window=stable))
    except ChipError as exc:
        first = str(exc).splitlines()[0]
        checks.append(_doctor_check("ldos", "ldos LDO 芯片库", "fail", first, error=first))

    ee = easyeda if easyeda is not None else _probe_easyeda()
    configured = bool(ee.get("configured"))
    checks.append(_doctor_check(
        "easyeda", "easyeda CLI",
        "fail" if configured else ("ok" if ee.get("path") else "warn"),
        ("EASYEDA_BIN 指向的路径不可执行（修正或 unset；详 --json 的 reason）"
         if configured else ee.get("path") or "未安装（画布读写需要）"),
        path=ee.get("path"), source=ee.get("source"),
        version=ee.get("version"), reason=ee.get("reason"),
        configured=configured))
    if ee.get("path"):
        dm = daemon if daemon is not None else _probe_daemon()
        connected = bool(dm.get("ok"))
        checks.append(_doctor_check(
            "daemon", "画布连接",
            "ok" if connected else "warn",
            "daemon 就绪（可落图/对账）" if connected
            else "daemon 未连接（落图需要；只做计算/仿真可忽略）",
            ok=connected, windows=dm.get("windows", 0),
            connector_version=dm.get("connector_version"),
            easyeda_version=dm.get("easyeda_version"),
            reason=dm.get("reason")))

    ng = ngspice if ngspice is not None else _probe_ngspice()
    if ng:
        checks.append(_doctor_check(
            "ngspice", "ngspice", "ok",
            f"{ng['version']}  {ng['path']}（{ng['source']}）", **ng))
    else:
        checks.append(_doctor_check(
            "ngspice", "ngspice", "warn",
            "未找到（阶段 2 对拍需要；可运行 tools/fetch_ngspice.sh）",
            path=None, version=None, source=None, reason="未找到 ngspice"))
    return checks


def render_doctor_text(checks: list[dict]) -> str:
    """人类可读输出：逐字沿用 v0.15 的格式（列宽按 CJK 全角 2 列算）。"""
    fmt_width = max(_disp_width(c["label"]) for c in checks)
    lines = []
    for c in checks:
        mark = {"ok": "✓", "warn": "⚠", "fail": "✗"}[c["status"]]
        pad = " " * (fmt_width - _disp_width(c["label"]))
        lines.append(f"{mark} {c['label']}{pad}  {c['display']}")
    return "\n".join(lines)


def doctor_report(checks: list[dict], *, model: dict) -> dict:
    """把同一份 checks 渲染成 JSON。``ok`` 与退出码同义：没有 ``fail`` 才是 0。

    ``model`` 是 :func:`tracelab.model.summary` 的摘要（E0b）：只透出
    ``configured`` / ``provider`` / ``source`` 三个字段。这里显式重建，防止
    调用方塞进来的额外字段（尤其是任何形式的 key）混进 JSON——ADR-045。
    """
    by = {c["id"]: c for c in checks}

    def raw(cid: str) -> dict:
        return by.get(cid, {}).get("raw") or {}

    def failed(*prefixes: str) -> bool:
        return any(c["status"] == "fail" and c["id"].startswith(prefixes) for c in checks)

    files = {c["label"]: bool(c["raw"].get("present"))
             for c in checks if c["id"].startswith("file:")}
    cov = raw("params-coverage")
    if "stats" in cov:
        st = cov["stats"]
        params = {
            "ok": not failed("params"),
            "path": st["path"], "schema_version": st["schema_version"],
            "count": st["count"], "known": st["known"], "known_pct": st["known_pct"],
            "tolerance_applicable": st["tolerance_applicable"],
            "applicable_known": st["applicable_known"],
            "applicable_known_pct": st["applicable_known_pct"],
            "with_source": st["with_source"],
            "with_datasheet_pages": st["with_datasheet_pages"],
            "with_dc_bias": st["with_dc_bias"], "with_esr": st["with_esr"],
            "with_distribution": st["with_distribution"],
            "capacitors": st["capacitors"], "by_kind": st["by_kind"],
            "audit": {"ok": not failed("params-traceability"),
                      "hard": raw("params-traceability").get("hard") or [],
                      "warn_count": raw("params-traceability").get("warn_count", 0)},
        }
    else:
        params = {"ok": False, "error": raw("params").get("error")}

    chips_raw, ldos_raw = raw("chips"), raw("ldos")
    chips = ({"opamps": chips_raw.get("count")} if "count" in chips_raw
             else {"opamps": None, "error": chips_raw.get("error")})
    ldos = ({"count": ldos_raw.get("count"),
             "with_esr_window": ldos_raw.get("with_esr_window")}
            if "count" in ldos_raw
            else {"count": None, "with_esr_window": None,
                  "error": ldos_raw.get("error")})

    ee_raw, dm_raw = raw("easyeda"), raw("daemon")
    daemon_sec = None
    if "daemon" in by:
        daemon_sec = {"ok": bool(dm_raw.get("ok")),
                      "windows": dm_raw.get("windows", 0),
                      "connector_version": dm_raw.get("connector_version"),
                      "easyeda_version": dm_raw.get("easyeda_version"),
                      "reason": dm_raw.get("reason")}
    elif not ee_raw.get("path"):
        daemon_sec = {"ok": False, "windows": 0, "connector_version": None,
                      "easyeda_version": None,
                      "reason": "没有 easyeda CLI，画布连接无从谈起"}
    easyeda_sec = {"path": ee_raw.get("path"), "source": ee_raw.get("source"),
                   "version": ee_raw.get("version"),
                   "configured": bool(ee_raw.get("configured")),
                   "daemon": daemon_sec,
                   "reason": ee_raw.get("reason")}

    ng_raw = raw("ngspice")
    ngspice_sec = {"path": ng_raw.get("path"), "version": ng_raw.get("version"),
                   "source": ng_raw.get("source"),
                   "reason": None if ng_raw.get("path") else "未找到 ngspice"}

    return {
        "schema": "trace.doctor/1",
        "ok": not any(c["status"] == "fail" for c in checks),
        "version": __version__,
        "python": {"version": raw("python").get("version"),
                   "executable": raw("python").get("executable")},
        "model": {"configured": bool(model.get("configured")),
                  "provider": model.get("provider"),
                  "source": model.get("source")},
        "capabilities": {
            "compute": not failed("file:", "params", "chips", "ldos"),
            "simulate": bool(ng_raw.get("path")),
            "canvas": bool(ee_raw.get("path") and (dm_raw or {}).get("ok")),
        },
        "data": {"root": str(DATA_ROOT), "files": files},
        "params": params,
        "chips": chips,
        "ldos": ldos,
        "easyeda": easyeda_sec,
        "ngspice": ngspice_sec,
        "checks": [{k: c[k] for k in ("id", "label", "status", "display")}
                   for c in checks],
    }


def cmd_model(args: argparse.Namespace) -> int:
    """模型 provider 的离线体检：只查配置，不联网、不回显密钥（ADR-045）。"""
    if args.model_cmd == "list":
        rows = model.list_checks()
        width = max(len(r["id"]) for r in rows)
        for r in rows:
            mark = "✓" if r["configured"] else "·"
            print(f"{mark} {r['id']:<{width}}  {r['name']}  {r['base_url']}")
        missing = [r for r in rows if not r["configured"]]
        if missing:
            print()
            print("未配置（key 只从环境变量读，不写文件）：")
            for r in missing:
                print(f"  {r['id']}: export {r['key_env'][0]}=…")
        return 0

    if args.model_cmd == "show":
        r = model.check(args.provider)
        print(f"id        {r['id']}")
        print(f"name      {r['name']}")
        print(f"protocol  {r['protocol']}")
        print(f"base_url  {r['base_url']}")
        print(f"key_env   {', '.join(r['key_env'])}（或 {model.KEY_OVERRIDE}）")
        print(f"configured {'yes' if r['configured'] else 'no'}"
              + (f"（{r['source']}）" if r["source"] else ""))
        if r["note"]:
            print(f"note      {r['note']}")
        return 0

    if args.provider:
        r = model.check(args.provider)
        if args.json:
            _dump(r)
        elif r["configured"]:
            print(f"✓ {r['id']}  已配置（来源 {r['source']}）  {r['base_url']}")
        else:
            print(f"✗ {r['id']}  未配置：export {r['key_env'][0]}=…（或 {model.KEY_OVERRIDE}）",
                  file=sys.stderr)
        return 0 if r["configured"] else 3

    rows = model.list_checks()
    if args.json:
        _dump({"schema": "trace.model.check/1", "providers": rows,
               "configured": [r["id"] for r in rows if r["configured"]]})
        return 0
    for r in rows:
        mark = "✓" if r["configured"] else "✗"
        print(f"{mark} {r['id']}  {r['name']}  {r['base_url']}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """按 case 跑一次模型（E1 只有本地 stub；真机传输是 E2）。"""
    case_file = Path(args.case)
    spec = case.load(case_file)

    if args.stub:
        if args.provider and args.provider != runner.STUB_PROVIDER["id"]:
            raise runner.RunError(
                f"--stub 是本地回放，不能配 --provider {args.provider}；"
                "要真机跑请在 E2 去掉 --stub")
        provider = runner.STUB_PROVIDER
        transport = runner.StubTransport(args.stub)
        model_id = args.model or transport.model
    else:
        if not args.provider:
            raise runner.RunError(
                "真机运行需要 --provider <id> --model <model>；"
                "E1 本地验证用 --stub <文件>（不联网）")
        provider = model.get_provider(args.provider)
        if not args.model:
            raise runner.RunError("真机运行需要 --model（不白名单，原样透传）")
        model_id = args.model
        transport = None

    max_steps = spec["max_steps"] if args.max_steps is None else args.max_steps
    timeout = spec["timeout_s"] if args.timeout is None else args.timeout
    runner.validate_limits(max_steps, timeout)

    if args.dry_run:
        _dump(runner.request_preview(spec, provider, model_id, max_steps, timeout))
        print("dry-run：不发网络、不写 record", file=sys.stderr)
        return 0

    if transport is None:
        raise runner.RunError(
            "真机传输在 E2 才接（本步不联网）；现在请用 --stub <文件>，"
            "或 --dry-run 先看要发的请求")

    record, path = runner.run_case(
        spec, case_file=case_file, provider=provider, model_id=model_id,
        transport=transport, max_steps=max_steps, timeout=timeout,
        record_root=args.record_dir, record_path=args.record)

    if args.json:
        _dump(record)
        return 0 if record["verdict"]["status"] in ("pass", "skip") else 2

    status = record["verdict"]["status"]
    label = {"pass": "✅ 通过", "fail": "❌ 不通过",
             "skip": "— 不可评估"}[status]
    print(f"case     {record['case']['name']}  "
          f"sha256 {record['case']['sha256'][:12]}…")
    print(f"provider {record['provider']['id']}  model {record['model']['id']}")
    for step in record["steps"]:
        print(f"step {step['n']}  {step['tool']}  "
              f"exit {step['exit']}  {step['ms']}ms")
    for line in record["verdict"]["criteria"]:
        print(f"  {line}")
    print(f"判据 {label}")
    for reason in record["verdict"]["reasons"]:
        if status != "pass":
            print(f"  - {reason}", file=sys.stderr)
    print(f"record {path}")
    return 0 if status in ("pass", "skip") else 2


def cmd_doctor(args: argparse.Namespace) -> int:
    checks = doctor_checks()
    report = doctor_report(checks, model=model.summary())
    if getattr(args, "json", False):
        _dump(report)
    else:
        print(render_doctor_text(checks))
    return 0 if report["ok"] else 1


_tempco_ppm = binding.tempco_ppm
_resolve_bias = binding.resolve_bias
_apply_operating_point = binding.apply_operating_point
_opamp_from_args = binding.opamp_from_args


def _driver(topo: str):
    """按 key 取统一适配器；声明/模块的漂移在注册表构造时已失败。"""
    return kernel.default_registry().get(topo).driver


def _request(args: argparse.Namespace) -> kernel.Request:
    """CLI 的 Namespace → 统一请求（A2 的入口；A4 再由声明生成同名输入）。"""
    return kernel.Request.from_namespace(args)


def _solve_from_args(args: argparse.Namespace) -> tuple[dict, list[dict]]:
    """统一求解入口：CLI 只做 I/O，拓扑知识在模块的 ``TOPOLOGY`` 里。"""
    return _driver(args.topo).solve(_request(args)).as_tuple()


def cmd_solve(args: argparse.Namespace) -> int:
    result, parts = _solve_from_args(args)
    driver = _driver(result["topology"])
    if args.json:
        _dump({"result": result, "parts": parts} if parts else result)
        return 0 if result.get("feasibility") != "infeasible" else 2

    if result.get("feasibility") == "infeasible":
        print(driver.infeasible_heading())
        for e in result.get("errors", []):
            print("  " + e)
        return 2

    print(f"拓扑: {result['topology']}")
    for p in parts:
        if p.get("kind") in ("opamp", "ldo"):
            print(f"  绑定 {p['role']} = {p['lcsc']} {p['mpn']}"
                  f"（{p.get('package') or '—'}，芯片）")
        else:
            print(f"  绑定 {p['role']} = {p['lcsc']} {p['mpn']}"
                  f"（{p.get('value') or '—'}，"
                  f"{p.get('tolerance') or '容差未知'}）")
    driver.render_solve(result, parts)

    for w in result.get("warnings", []):
        print(f"  ⚠ {w}")
    if args.report:
        extras = {"topology_meta": _topology_meta(args.topo)}
        if parts:
            extras["params"] = parts
        r = report.design_report(result, extras)
        jp, mp = report.write(r, args.out or "out", args.report)
        print(f"  报告: {jp}  {mp}")
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    result, parts = _solve_from_args(args)
    if result.get("feasibility") == "infeasible":
        print("✗ 无解，无法仿真")
        for e in result.get("errors", []):
            print("  " + e)
        return 2
    driver = _driver(result["topology"])
    sim = driver.simulate(_request(args), result, parts)
    if sim is None:
        print("simulate 目前支持 rc_lpf / sallen_key（分压是 DC 问题，用 xcheck；"
              "LDO 是工作点判定，用 solve）")
        return 2

    sweep, mc = sim.sweep, sim.mc
    outdir = Path(args.out or "out")
    outdir.mkdir(parents=True, exist_ok=True)
    stem = args.report or args.topo
    csv_path = outdir / f"{stem}_ac.csv"
    with csv_path.open("w", encoding="utf-8") as fh:
        fh.write("f_hz,mag_db,band_min_db,band_max_db,phase_deg\n")
        for i, f in enumerate(sweep.f):
            fh.write(f"{f:.6g},{sweep.mag_db[i]:.4f},{sweep.band_min_db[i]:.4f},"
                     f"{sweep.band_max_db[i]:.4f},{sweep.phase_deg[i]:.4f}\n")

    png = None
    if not args.no_png:
        png = simulate.plot_png(
            sweep, str(outdir / f"{stem}_ac.png"), title=sim.title, mc=mc)

    payload = {
        "solve": result,
        "sweep": sweep.to_dict(),
        "monte_carlo": mc,
        "params": parts,
        "tolerances": sim.tolerances,
        "operating_point": result.get("operating_point"),
        "artifacts": {"csv": str(csv_path), "png": png},
    }
    if args.report:
        extras = {"sweep_points": len(sweep.f), "monte_carlo": mc,
                  "topology_meta": _topology_meta(args.topo),
                  "params": parts,
                  "operating_point": result.get("operating_point"),
                  "tolerances": sim.tolerances}
        r = report.design_report(result, extras)
        jp, mp = report.write(r, str(outdir), args.report)
        payload["artifacts"].update({"report_json": jp, "report_md": mp})

    if args.json:
        _dump(payload)
        return 0

    print(sim.header)
    for p in parts:
        print(f"  绑定 {p['role']} = {p['lcsc']} {p['mpn']}"
              f"（{p['value']}，{p['tolerance'] or '容差未知'}）")
    for name, src in sim.tolerances.items():
        print(f"  容差 {name} {src['display']} ← {src['source']}")
    bias = (result.get("operating_point") or {}).get("bias") or {}
    if bias:
        print(f"  偏压 {bias['voltage_v']:g}V: "
              f"C {result.get('C_nominal_human', '?')} → "
              f"{result.get('C_eff_human', '?')}（保持率 {bias['factor']:.3f}，"
              f"{bias['curve_conditions'] or '条件未知'}）")
    print(f"fc = {sweep.fc_nominal:.6g} Hz（{'按有效 C' if bias else '名义'}）")
    print(f"Monte Carlo n={mc['n']}: fc p5={mc['fc_p05_hz']:.4g}  "
          f"p50={mc['fc_p50_hz']:.4g}  p95={mc['fc_p95_hz']:.4g} Hz"
          f"（离散度 {mc['spread_pct']:.1f}%）")
    if "q_p05" in mc:
        print(f"  Q: p5={mc['q_p05']:.4g}  p50={mc['q_p50']:.4g}  "
              f"p95={mc['q_p95']:.4g}（离散度 {mc['q_spread_pct']:.1f}%）")
    print(f"  分布: {mc['note']}")
    print(f"CSV: {csv_path}")
    if png:
        print(f"PNG: {png}")
    driver.render_simulate_tail(result)
    return 0


def _xcheck_csv(payload: dict, workdir: Path) -> dict:
    """曲线落 CSV（报告只放判据与摘要，原始点放这里）。"""
    art: dict[str, str] = {}
    ac = payload.get("ac")
    if ac:
        p = workdir / "ac.csv"
        with p.open("w", encoding="utf-8") as fh:
            fh.write("f_hz,analytic_db,spice_db,diff_db\n")
            for i, f in enumerate(ac["f_hz"]):
                fh.write(f"{f:.6g},{ac['analytic_db'][i]:.6f},"
                         f"{ac['spice_db'][i]:.6f},"
                         f"{ac['analytic_db'][i] - ac['spice_db'][i]:+.6g}\n")
        art["ac_csv"] = str(p)
    tran = payload.get("tran")
    if tran:
        p = workdir / "tran.csv"
        with p.open("w", encoding="utf-8") as fh:
            fh.write("t_s,analytic_v,spice_v\n")
            for i, t in enumerate(tran["t_s"]):
                fh.write(f"{t:.9g},{tran['analytic_v'][i]:.6g},{tran['spice_v'][i]:.6g}\n")
        art["tran_csv"] = str(p)
    return art


def _xcheck_report_payload(payload: dict) -> dict:
    """去掉与报告重复的大数组（曲线已在 CSV 里）。"""
    out = {k: v for k, v in payload.items() if k not in ("ac", "tran")}
    if payload.get("ac"):
        out["ac"] = {k: v for k, v in payload["ac"].items()
                     if k not in ("f_hz", "analytic_db", "spice_db")}
    if payload.get("tran"):
        out["tran"] = {k: v for k, v in payload["tran"].items()
                       if k not in ("t_s", "analytic_v", "spice_v")}
    return out


def _print_xcheck(payload: dict) -> None:
    e = payload["engine"]
    print(f"引擎: {e['version']}  {e['path']}（{e['source']}）")
    print(f"网表: {payload['deck']['path']}")
    if payload.get("deck", {}).get("origin") == "canvas":
        cd = payload.get("canvas_deck") or {}
        page = cd.get("page") or {}
        print(f"  来源: 画布 connectivity（页面 {page.get('label', '?')}）"
              f"，与模型 deck 结构同构 ✓")
    print(f"  元件值读回核对: {'一致' if not payload['deck']['assertions'] else payload['deck']['assertions']}")
    if payload.get("ac"):
        ac = payload["ac"]
        print(f"AC 对拍: {ac['n_points']} 点，{ac['fmin_hz']:.4g}–{ac['fmax_hz']:.4g} Hz，"
              f"通带点 {ac['passband_points']}")
        print(f"  |H| 最大相对偏差 {ac['mag_rel_max_pct']:.4g}% @ {ac['mag_rel_at_hz']:.4g} Hz")
        print(f"  全扫频最大 dB 偏差 {ac['mag_db_err_max']:.4g} dB @ {ac['mag_db_err_at_hz']:.4g} Hz")
        print(f"  相位最大偏差 {ac['phase_err_max_deg']:.4g}° @ {ac['phase_err_at_hz']:.4g} Hz")
        if ac["fc_analytic_hz"] and ac["fc_spice_hz"]:
            print(f"  fc: 解析 {ac['fc_analytic_hz']:.6g} Hz / SPICE {ac['fc_spice_hz']:.6g} Hz"
                  f"（Δ {ac['fc_delta_pct']:+.4g}%）")
        else:
            print("  fc: 扫频范围内没有 −3 dB 穿越点（无法比较）")
    if payload.get("op") and "dc_gain_analytic" in payload["op"]:
        op = payload["op"]
        print(f"  直流增益: 解析 {op['dc_gain_analytic']:.6f} / SPICE {op['dc_gain_spice']:.6f}"
              f"（Δ {op['dc_delta_pct']:+.4g}%）")
    if payload.get("tran"):
        tr = payload["tran"]
        print(f"瞬态对拍: 阶跃 0→1 V，{tr['n_points']} 点，tstop={tr['tstop_s']:.4g} s")
        if tr["rise_analytic_s"] and tr["rise_spice_s"]:
            print(f"  上升时间 10–90%: 解析 {tr['rise_analytic_s']*1e6:.4g} µs /"
                  f" SPICE {tr['rise_spice_s']*1e6:.4g} µs（Δ {tr['rise_delta_pct']:+.4g}%）")
        print(f"  过冲: 解析 {tr['overshoot_analytic_pct']:.4g}% / SPICE {tr['overshoot_spice_pct']:.4g}%"
              + (f"（振铃 {tr['ringing_hz']:.4g} Hz，ζ={tr['zeta']:.3g}）" if tr.get("ringing_hz") else ""))
        print(f"  波形最大偏差 {tr['wave_err_max_pct']:.4g}% of 终值 {tr['final_v']:.4g} V")
        if tr["inrush_analytic_a"] is not None:
            print(f"  峰值浪涌电流: 解析 {tr['inrush_analytic_a']*1e3:.4g} mA /"
                  f" SPICE {tr['inrush_spice_a']*1e3:.4g} mA（Δ {tr['inrush_delta_pct']:+.4g}%）")
    if payload.get("op") and "vout_analytic" in payload["op"]:
        op = payload["op"]
        print(f"工作点: SPICE Vout={op['v_out']:.6g} V，解析 {op['vout_analytic']:.6g} V"
              f"（Δ {op['vout_delta_pct']:+.6g}%）")
        print(f"        源电流 {op['i_source_a']*1e3:.4g} mA（含负载；解析分压支路"
              f" {op['i_source_analytic_a']*1e3:.4g} mA）")
    bad = [c for c in payload["criteria"] if not c["pass"]]
    if bad:
        print("判据:")
        for c in payload["criteria"]:
            mark = "✓" if c["pass"] else "✗"
            val = "—" if c["value"] is None else f"{c['value']:.4g}"
            print(f"  {mark} {c['name']:14} {val}  （限 {c['limit']}）"
                  + (f"  {c['note']}" if c.get("note") else ""))
    print(f"结论: {payload['verdict']}（{len(payload['criteria'])} 条判据，"
          f"{len(bad)} 条未通过）")


def cmd_xcheck(args: argparse.Namespace) -> int:
    result, parts = _solve_from_args(args)
    if result.get("feasibility") == "infeasible":
        print("✗ 无解，无法对拍")
        for e in result.get("errors", []):
            print("  " + e)
        return 2

    driver = _driver(result["topology"])
    outdir = Path(args.out or "out")
    stem = args.report or f"xcheck_{args.topo}"
    workdir = outdir / "spice" / stem
    rl = math.inf if result.get("rl_ohm") is None else result["rl_ohm"]
    # 阈值单位是“百分比”：--tol-pct 5 表示 5%
    tol = args.tol_pct
    canvas_info = None
    try:
        if not driver.can_xcheck:
            # 没有 AC/瞬态网表：让适配器给出一句可读的拒绝（例如 LDO）
            driver.xcheck(_request(args), result, parts, workdir)
        if getattr(args, "from_canvas", False):
            if not driver.can_canvas_deck:
                print(f"✗ --from-canvas 暂不支持 {args.topo}："
                      "画布 deck 只映射 rc_lpf/divider", file=sys.stderr)
                return 2
            if not args.page:
                print("✗ --from-canvas 需要 --page（要读哪一页的画布）", file=sys.stderr)
                return 2
            if parse(args.esl) > 0:
                print("✗ --from-canvas 的网表来自画布，里面没有 ESL；"
                      "振铃演示请用模型网表", file=sys.stderr)
                return 2
            canvas_info = _build_canvas_deck(args, result, parts)
            if canvas_info["verdict"] != "match":
                print("✗ 画布 deck 与模型 deck 不等价，拒绝用它做对拍：")
                for row in canvas_info["criteria"]:
                    if not row["pass"]:
                        print(f"  ✗ {row['name']}: {row['value']} "
                              + (row.get("note") or ""))
                return 2
            deck = canvas_info.pop("_deck")
            payload = xcheck.run_canvas(
                deck, topology=args.topo,
                R=result.get("R"), C=result.get("C"),
                rs=result.get("rs_ohm"), rl=rl,
                vin=result.get("vin"), vout_analytic=result.get("vout_actual"),
                r1=result.get("R1"), r2=result.get("R2"),
                do_tran=not args.no_tran, esl=0.0,
                tol_pct=tol, workdir=workdir)
            _strip_deck_texts(canvas_info)
            payload["canvas_deck"] = canvas_info
        else:
            payload = driver.xcheck(_request(args), result, parts, workdir)
    except kernel.UnsupportedFeature as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except spice.SpiceMissing as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 3
    except spice.SpiceError as exc:
        print(f"✗ SPICE 对拍失败: {exc}", file=sys.stderr)
        return 3
    except netlist.ConnectivityError as exc:
        print(f"✗ 画布网表不可用: {exc}", file=sys.stderr)
        return 2

    art = _xcheck_csv(payload, workdir)
    if payload.get("ac") and not args.no_png:
        ac = payload["ac"]
        art["png"] = simulate.plot_compare_png(
            ac["f_hz"], ac["analytic_db"], ac["spice_db"],
            str(workdir / "compare.png"),
            title=driver.xcheck_plot_title(result),
            fc_a=ac["fc_analytic_hz"], fc_s=ac["fc_spice_hz"])
    payload["artifacts"] = art
    if args.report:
        extras = {"spice": _xcheck_report_payload(payload),
                  "topology_meta": _topology_meta(args.topo)}
        if parts:
            extras["params"] = parts
        r = report.design_report(result, extras)
        jp, mp = report.write(r, str(outdir), args.report)
        payload["artifacts"].update({"report_json": jp, "report_md": mp})

    if args.json:
        _dump(payload)
        return 0 if payload["verdict"] == "match" else 2

    for w in result.get("warnings", []):
        print(f"  ⚠ {w}")
    _print_xcheck(payload)
    for name, path in art.items():
        print(f"  {name}: {path}")
    return 0 if payload["verdict"] == "match" else 2


# ---------------------------------------------------------------------------
# 阶段 3：落图与对账
# ---------------------------------------------------------------------------

_REF_PREFIX = binding.REF_PREFIX
_alloc_refs = binding.alloc_refs
_part_meta = binding.part_meta


def _build_design(topo: str, result: dict, parts: list[dict]) -> design.Design:
    """落图的设计网表由类的适配器生成（绑定检查/库身份/位号分配都在类里）。"""
    return _driver(topo).design(result, parts)


def _assert_page_empty(page_uuid: str, label: str) -> None:
    """落图只写空页：不在已有电路上叠画，也让「同一份 playbook 跑两遍」不可能。

    这一步放在生成产物之前——否则一次失败的落图会覆盖掉上一次成功的计划。
    """
    read = canvas.read_page(page_uuid)["result"]
    parts = [c for c in (read.get("components") or [])
             if c.get("componentType") == "part"]
    if parts:
        names = "、".join(sorted(c.get("designator") or "?" for c in parts)[:8])
        raise design.DesignError(
            f"目标页 {label} 已有 {len(parts)} 个器件（{names}…）：落图只写空页。"
            "换一页（--page），或先清空该页再落——不在别人的图上叠画")


def _deck_cross_check(topo: str, result: dict) -> tuple[netlist.Deck, list[str]]:
    """同一组数值生成 deck，并核对「要落的」与「仿的」逐项同源。"""
    deck = _driver(topo).deck(result)
    if deck is None:
        raise design.DesignError(f"没有 {topo} 的 deck 生成器")
    return deck, deck.check()


def _match_refs(wanted: list[tuple[str, str, float]],
                values: dict[str, dict], rel: float = 1e-6):
    """把设计角色配到画布位号：按 (类型, 数值) 唯一匹配，配不上就报错。"""
    mapping: dict[str, str] = {}
    problems: list[str] = []
    used: set[str] = set()
    for role, kind, val in wanted:
        hit = None
        for ref, meta in sorted(values.items()):
            if ref in used:
                continue
            k = meta.get("kind")
            if not k:
                k = {"R": "resistor", "C": "capacitor"}.get(ref[:1].upper())
            if k != kind:
                continue
            try:
                v = netlist.parse_component_value(meta.get("value"))
            except netlist.ConnectivityError:
                continue
            if abs(v - val) <= rel * max(abs(val), 1e-30):
                hit = ref
                break
        if hit is None:
            problems.append(
                f"设计里的 {role}={units.fmt(val, 'F' if kind == 'capacitor' else 'Ω')} "
                f"在画布上找不到同类型同数值的器件")
        else:
            used.add(hit)
            mapping[role] = hit
    return mapping, problems


def _build_canvas_deck(args: argparse.Namespace, result: dict,
                       parts: list[dict]) -> dict:
    """读画布 connectivity + 器件 Value，生成 deck 并与模型 deck 结构核对。"""
    if result.get("C_nominal") is not None:
        raise ParamError(
            "画布 deck 的元件值是标称值，偏压是工作点修正，两者不能混在一起："
            "请去掉 --from-canvas（用模型 deck 对拍），或去掉 --bias-v（只核对画布结构）")
    page_uuid = canvas.resolve_page(args.page)
    conn = canvas.connectivity(page_uuid)
    values = canvas.components_with_values(page_uuid)
    table = ParamTable()
    for ref, meta in values.items():
        rec = table.get(meta.get("lcsc") or "")
        if rec:
            meta["kind"] = rec.kind
    driver = _driver(result["topology"])
    wanted = driver.part_values(result)
    mapping, ref_problems = _match_refs(wanted, values)
    boundary, boundary_notes = netlist.boundary_elements(args.topo, result)

    canvas_plan = driver.canvas_analyses(result)
    cdeck = netlist.from_connectivity(
        conn, values, topology=args.topo, boundary=boundary,
        analyses=canvas_plan["analyses"], tstop=canvas_plan["tstop"],
        tstep=canvas_plan["tstep"])
    mdeck, mproblems = _deck_cross_check(args.topo, result)
    structure = (netlist.isomorphic(mdeck.text, cdeck.text, name_map=mapping)
                 if not ref_problems else list(ref_problems))

    expected: dict[str, float] = {}
    for role, _kind, val in wanted:
        if role in mapping:
            expected[mapping[role]] = val
    for b in boundary:
        if b.get("value") is not None:
            expected[b["name"]] = float(b["value"])
    value_problems = []
    for name, want in expected.items():
        got = cdeck.values.get(name)
        if got is None:
            value_problems.append(f"画布 deck 缺少 {name}")
        elif abs(got - want) > 1e-9 * max(abs(want), 1e-30):
            value_problems.append(f"{name} 数值：画布 {got!r} / 模型 {want!r}")
    readback = cdeck.check()

    rows = [
        {"name": "ref_match", "value": f"{len(mapping)}/{len(wanted)}",
         "limit": "全部配对", "pass": not ref_problems,
         "note": "；".join(ref_problems)},
        {"name": "canvas_values", "value": f"{len(expected) - len(value_problems)}/{len(expected)}",
         "limit": "全部一致", "pass": not value_problems,
         "note": "；".join(value_problems)},
        {"name": "canvas_structure", "value": "同构" if not structure else "不同",
         "limit": "节点可改名后等价", "pass": not structure,
         "note": "；".join(structure)},
        {"name": "deck_readback", "value": f"{len(readback)} 处",
         "limit": "0 处", "pass": not readback,
         "note": "；".join(readback)},
    ]
    return {
        "page": {"uuid": page_uuid, "label": args.page},
        "mapping": mapping,
        "canvas": {"parts": {r: {"lcsc": v.get("lcsc"), "value": v.get("value")}
                             for r, v in sorted(values.items())},
                   "nets": sorted(n["name"] for n in conn.get("nets") or [])},
        "criteria": rows,
        "model_deck": {"path": None, "text": mdeck.text, "values": mdeck.values,
                       "assertions": mproblems},
        "canvas_deck": {"path": None, "text": cdeck.text, "values": cdeck.values,
                        "origin": "canvas", "notes": boundary_notes},
        "verdict": "match" if all(r["pass"] for r in rows) else "mismatch",
        "_deck": cdeck,
    }


def _strip_deck_texts(info: dict) -> None:
    """报告/JSON 里不重复放大段网表文本（文件里已经有了）。"""
    for key in ("model_deck", "canvas_deck"):
        block = info.get(key)
        if isinstance(block, dict):
            block.pop("text", None)


def _print_canvas_deck(info: dict) -> None:
    page = info["page"]
    print(f"页面: {page['label']}（{page['uuid']}）")
    print(f"画布器件: " + "、".join(
        f"{r}={v.get('value')}({v.get('lcsc')})" for r, v in info["canvas"]["parts"].items()))
    print(f"画布网络: " + "、".join(info["canvas"]["nets"]))
    print(f"角色→位号: " + "、".join(f"{k}→{v}" for k, v in info["mapping"].items()))
    for r in info["criteria"]:
        mark = "✓" if r["pass"] else "✗"
        print(f"  {mark} {r['name']:16} {r['value']}  （要求 {r['limit']}）"
              + (f"  {r['note']}" if r.get("note") else ""))
    print(f"结论: {info['verdict']}（画布 deck 与模型 deck 结构"
          + ("等价" if info["verdict"] == "match" else "不等价") + "）")


def cmd_deck(args: argparse.Namespace) -> int:
    result, parts = _solve_from_args(args)
    if result.get("feasibility") == "infeasible":
        print("✗ 无解，无法生成 deck")
        for e in result.get("errors", []):
            print("  " + e)
        return 2
    if not _driver(result["topology"]).can_canvas_deck:
        print(f"✗ deck 暂不支持 {args.topo}：画布 deck 只映射 rc_lpf/divider；"
              "模型 deck 请用 xcheck", file=sys.stderr)
        return 2
    if not args.page:
        print("✗ deck 需要 --page：读的是画布，不是本地模型", file=sys.stderr)
        return 2
    info = _build_canvas_deck(args, result, parts)
    info.pop("_deck", None)
    outdir = Path(args.out or "out") / "deck" / (args.report or f"{args.topo}_canvas")
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "model.cir").write_text(info["model_deck"]["text"], encoding="utf-8")
    (outdir / "canvas.cir").write_text(info["canvas_deck"]["text"], encoding="utf-8")
    info["model_deck"]["path"] = str(outdir / "model.cir")
    info["canvas_deck"]["path"] = str(outdir / "canvas.cir")
    _strip_deck_texts(info)
    if args.probe_export:
        ok, detail = canvas.spice_netlist_export()
        info["platform_export"] = {"available": ok, "detail": detail}
    (outdir / "deck.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    info["artifacts"] = {"dir": str(outdir),
                         "model": str(outdir / "model.cir"),
                         "canvas": str(outdir / "canvas.cir")}
    if args.report:
        extras = {"canvas_deck": info, "topology_meta": _topology_meta(args.topo),
                  "params": parts}
        r = report.design_report(result, extras)
        jp, mp = report.write(r, str(outdir), args.report)
        info["artifacts"].update({"report_json": jp, "report_md": mp})
    if args.json:
        _dump(info)
    else:
        _print_canvas_deck(info)
        if "platform_export" in info:
            pe = info["platform_export"]
            print(f"平台导出 sch netlist --type spice: "
                  + ("可用" if pe["available"] else f"不可用（{pe['detail']}）"))
        print(f"deck: {info['artifacts']['model']}  {info['artifacts']['canvas']}")
    return 0 if info["verdict"] == "match" else 2


def _do_reconcile(d: design.Design, page_uuid: str) -> dict:
    read = canvas.read_page(page_uuid)["result"]
    values = canvas.components_with_values(page_uuid)
    chk = canvas.check(page_uuid)
    return reconcile.compare(d, read, values, chk)


def _print_plan(d: design.Design, page_uuid: str, pb: dict, deck_problems: list[str],
                design_problems: list[str], plan_path: str, pb_path: str,
                deck_note: str | None = None) -> None:
    print(f"拓扑: {d.topology}  页面: {page_uuid}")
    print(f"设计网表: {len(d.parts)} 器件 / {len(d.nets)} 网络 / "
          f"{len(d.externals)} 个板外边界")
    for p in d.parts:
        print(f"  {p.ref:4} {p.role:4} {p.display:8} {p.lcsc}  "
              f"{p.mpn}  lib={p.lib_uuid} dev={p.device_uuid}")
    for n in d.nets:
        print(f"  网络 {n.name:4} {design.NET_KIND_LABEL[n.kind]:6} {' '.join(n.pins)}")
    if d.externals:
        print("  板外（进 deck，不落图）: "
              + "、".join(f"{e.role}={e.display}" for e in d.externals))
    ok = not deck_problems and not design_problems
    label = deck_note or "deck 交叉核对"
    verdict = ("一致（要落的与算的是同一组数、同一套引脚）" if deck_note
               else "一致（要落的与仿的是同一组数）")
    print(f"{label}: {verdict if ok else '✗ 不一致'}")
    for line in deck_problems + design_problems:
        print(f"  ✗ {line}")
    s = playbook.summary(pb)
    print(f"playbook: {pb_path}（{s['steps']} 步：guard {s['guard']} / "
          f"place {s['place']} / connect {s['connect']} / save {s['save']} / "
          f"verify {s['verify']}）")
    print(f"plan: {plan_path}")
    for note in d.notes:
        print(f"  ⚠ {note}")


def _print_reconcile(payload: dict, page_uuid: str) -> None:
    c = payload["canvas"]
    print(f"回读: 页面 {page_uuid}，{len(c['parts'])} 器件 / {len(c['nets'])} 网络")
    print("画布上实际是:")
    for ref, v in c["parts"].items():
        print(f"  {ref:4} {str(v.get('lcsc')):11} "
              f"{v.get('value') or v.get('mpn') or '—'}")
    for name, pins in c["nets"].items():
        print(f"  网络 {name:6} {' '.join(pins)}")
    bad = [x for x in payload["criteria"] if not x["pass"]]
    for x in payload["criteria"]:
        mark = "✓" if x["pass"] else "✗"
        print(f"  {mark} {x['name']:12} {x['value']}  （要求 {x['limit']}）")
    if payload["diff"]:
        print("差异:")
        for line in payload["diff"]:
            print(f"  - {line}")
    if payload.get("advisories"):
        print("版式（不影响电气对账）: " + "，".join(payload["advisories"]))
    print(f"结论: {payload['verdict']}（{len(payload['criteria'])} 条判据，"
          f"{len(bad)} 条未通过）")


def _origin(text: str) -> tuple[float, float]:
    try:
        x, y = (float(v) for v in str(text).split(","))
    except Exception as exc:
        raise ParamError(f"--origin 应形如 200,300，收到 {text!r}") from exc
    return (x, y)


def _plan_result_summary(plan: dict) -> dict:
    """reconcile 的独立报告没有"求解结果"一节，用计划里的设计摘要代替。"""
    d = plan.get("design") or {}
    return {
        "topology": d.get("topology"),
        "source": "design netlist（落图计划）",
        "parts": [f"{p['ref']}={p['display']}({p['lcsc']})" for p in d.get("parts") or []],
        "externals": [f"{e['role']}={e.get('display') or e['value']}"
                      for e in d.get("externals") or []],
    }


def _params_from_plan(plan: dict) -> list[dict]:
    """reconcile 的独立报告：从计划里的设计网表重建"参数出处"（不重新求解）。

    计划里只有 LCSC/位号；容差/来源/曲线仍从参数表与芯片库取，
    所以报告里的每个数字还是同一份出处，不是抄计划里的显示值。
    """
    table = ParamTable()
    out: list[dict] = []
    for p in (plan.get("design") or {}).get("parts") or []:
        role, ref, lcsc = p.get("role"), p.get("ref"), p.get("lcsc")
        if p.get("kind") == "opamp":
            try:
                prov = ChipTable().require(lcsc).provenance()
            except ChipError:
                prov = {"role": role, "lcsc": lcsc, "mpn": p.get("mpn"),
                        "value": p.get("display"),
                        "source": "芯片库缺该条目（计划里的历史料？）"}
        elif p.get("kind") == "ldo":
            # LDO 的 U 同样不在参数表里：来源是芯片库条目（压差/热阻/窗口 + 引脚表）
            try:
                prov = LdoTable().require(lcsc).provenance(role or "U")
            except ChipError:
                prov = {"role": role, "lcsc": lcsc, "mpn": p.get("mpn"),
                        "value": p.get("display"),
                        "source": "LDO 芯片库缺该条目（计划里的历史料？）"}
        else:
            rec = table.get(lcsc) if lcsc else None
            prov = (rec.provenance(role) if rec else
                    {"role": role, "lcsc": lcsc, "mpn": p.get("mpn"),
                     "value": p.get("display"), "source": "参数表缺该记录"})
        out.append({**prov, "ref": ref or role})
    return out


def cmd_layout(args: argparse.Namespace) -> int:
    result, parts = _solve_from_args(args)
    if result.get("feasibility") == "infeasible":
        print("✗ 无解，无法落图")
        for e in result.get("errors", []):
            print("  " + e)
        return 2
    driver = _driver(result["topology"])
    # 落图门禁先做（不碰画布）：缺料号/缺角色时应在读页之前失败。
    driver.design_roles(result, parts)
    page_uuid = canvas.resolve_page(args.page)
    _assert_page_empty(page_uuid, args.page)
    d = _build_design(args.topo, result, parts)
    # 报告里的"位号"用画布位号（R5/C4/U2），不是模型角色（R1/C1/U）；
    # 运放不在参数表里，单独把芯片库条目补进来，否则报告会漏掉 U 的出处。
    ref_by_role = {p.role: p.ref for p in d.parts}
    parts = [dict(p, ref=ref_by_role.get(p["role"], p.get("role")))
             for p in parts]
    if result.get("opamp_part"):
        parts.append({**result["opamp_part"], "ref": ref_by_role.get("U")})
    deck = driver.deck(result)
    if deck is None:
        # 无 deck：LDO 的判定是直流工作点 + 手册窗口，没有可扫的传递函数。
        # 同源核对换成「值 + 引脚映射」，证明不了的部分（没有 AC 网表）写进报告，
        # 而不是把这一节删掉让它看起来都过了（ADR-031）。
        deck_problems = []
        deck_note = "同源核对（值 + 引脚映射；本拓扑无 deck）"
        design_problems = d.assert_values_match(result, chip=result.get("part"))
    else:
        deck_problems = deck.check()
        deck_note = None
        design_problems = d.assert_deck_matches(deck.values, deck.meta)

    outdir = Path(args.out or "out") / "layout" / (args.report or args.topo)
    outdir.mkdir(parents=True, exist_ok=True)
    pb_path = str(outdir / "playbook.json")
    plan_path = str(outdir / "plan.json")
    # deck 与落图一起留档：报告可查"仿的是哪份网表"（LDO 没有网表，不写空文件）
    deck_block = None
    if deck is not None:
        deck_path = outdir / "deck.cir"
        deck_path.write_text(deck.text, encoding="utf-8")
        deck_block = {
            "path": str(deck_path),
            "values": deck.values,
            "assertions": deck_problems,
            "design_assertions": design_problems,
        }
    else:
        deck_block = {
            "path": None, "values": {},
            "assertions": deck_problems,
            "design_assertions": design_problems,
            "method": "values+pins（LDO 无 AC/瞬态网表，不做 deck 对拍）",
        }
    pb = playbook.build(d, page_uuid,
                        origin=_origin(args.origin), dx=args.dx)
    playbook.write(pb, pb_path)
    plan = {
        "schemaVersion": 1,
        "page": {"uuid": page_uuid, "label": args.page},
        "result": result,
        "design": d.to_dict(),
        "playbook": pb_path,
        "deck": deck_block,
    }
    Path(plan_path).write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")

    if not args.json:
        _print_plan(d, page_uuid, pb, deck_problems, design_problems, plan_path,
                    pb_path, deck_note)
        if result.get("C_nominal") is not None:
            print(f"  偏压后 C = {result['C_eff_human']}（标称 {result['C_nominal_human']}；"
                  "deck 用有效值，画布仍放标称料）")

    if deck_problems or design_problems:
        # 要落的和仿的不是同一组数：不写画布（ADR-012）
        print("✗ 交叉核对未通过，拒绝落图：先修模型/deck，不要落一张算不准的图")
        return 2

    if not args.apply:
        if args.json:
            _dump({"plan": plan, "playbook": pb, "applied": False})
        else:
            print("未写画布：加 --apply 才落图（先看计划，同意后再写）")
        return 0

    # 写画布不自己实现：只调 easyeda CLI（ADR-001）；写后必须回读（规则 2）
    applied = canvas.apply_playbook(pb_path, page=page_uuid, yes=True)
    # 落图后先收版式：marker-overlap 是纯视觉项，destagger 会逐轮复验电气、
    # 恶化即回滚；它不动器件，所以放在回读对账之前（v0.17 欠账批）。
    try:
        layout_fix = canvas.destagger(page_uuid)
    except canvas.CanvasUnavailable as exc:
        layout_fix = {"error": str(exc)}
    # destagger 之后必须复核电气：它在旧几何上出现过"回滚没恢复干净"。
    # 坏了的恢复方式是确定的：清掉这张刚落的页，按同一份 playbook 重落
    # （designator 固定在 playbook 里，不会换名），电气优先于版式。
    chk = canvas.check(page_uuid)
    bad = {k: int((chk.get("summary") or {}).get(k) or 0)
           for k in reconcile.GEOMETRY_BLOCKING}
    bad = {k: v for k, v in bad.items() if v}
    if bad:
        canvas.clear_page(page_uuid)
        canvas.apply_playbook(pb_path, page=page_uuid, yes=True)
        again = canvas.check(page_uuid)
        layout_fix.update({
            "recovered": True, "recoveredFrom": bad,
            "error": layout_fix.get("error") or "destagger 后电气项恶化",
            "overlapsAfter": int((again.get("summary") or {}).get("markerOverlaps") or 0),
        })
    payload = _do_reconcile(d, page_uuid)
    payload["page"] = {"uuid": page_uuid, "label": args.page}
    payload["playbook"] = {"path": pb_path, "summary": playbook.summary(pb),
                           "engine": applied}
    payload["layout_fix"] = layout_fix
    payload["applied"] = True

    if args.report:
        extras = {"layout": payload, "topology_meta": _topology_meta(args.topo),
                  "params": parts}
        r = report.design_report(result, extras)
        jp, mp = report.write(r, str(outdir), args.report)
        payload.setdefault("artifacts", {}).update({"report_json": jp, "report_md": mp})

    if args.json:
        _dump(payload)
    else:
        _print_reconcile(payload, page_uuid)
        fix = payload.get("layout_fix") or {}
        if fix.get("error"):
            print(f"  版式整理: 跳过（{fix['error']}）")
        else:
            moved = len(((fix.get("plan") or {}).get("moves")) or [])
            print(f"  版式整理: destagger 搬迁 {moved} 个（{fix.get('rounds', 0)} 轮），"
                  f"marker-overlap {fix.get('overlapsBefore', '?')} → "
                  f"{fix.get('overlapsAfter', '?')}"
                  + ("（电气未变）" if not fix.get("rolledBack")
                     and not fix.get("recovered") else
                     "；⚠ 电气项恶化，已清页重落（版式保持首轮）"))
        if args.report:
            print(f"  报告: {payload['artifacts']['report_json']}  "
                  f"{payload['artifacts']['report_md']}")
    return 0 if payload["verdict"] == "match" else 2


def cmd_reconcile(args: argparse.Namespace) -> int:
    path = Path(args.plan)
    if not path.exists():
        print(f"✗ 找不到落图计划: {path}（先跑 layout 生成）", file=sys.stderr)
        return 2
    plan = json.loads(path.read_text(encoding="utf-8"))
    d = design.Design.from_dict(plan["design"])
    page_uuid = canvas.resolve_page(args.page or (plan.get("page") or {}).get("uuid") or "")
    payload = _do_reconcile(d, page_uuid)
    label = args.page or (plan.get("page") or {}).get("label") or page_uuid
    payload["page"] = {"uuid": page_uuid, "label": label}
    payload["playbook"] = {"path": plan.get("playbook"), "summary": None}
    payload["applied"] = False

    if args.report:
        outdir = Path(args.out or "out") / "layout" / args.report
        outdir.mkdir(parents=True, exist_ok=True)
        extras = {"layout": payload, "params": _params_from_plan(plan)}
        base = plan.get("result") or _plan_result_summary(plan)
        r = report.design_report(base, extras)
        jp, mp = report.write(r, str(outdir), args.report)
        payload["artifacts"] = {"report_json": jp, "report_md": mp}

    if args.json:
        _dump(payload)
    else:
        _print_reconcile(payload, page_uuid)
    return 0 if payload["verdict"] == "match" else 2


def _cond_text(rec) -> str:
    c = rec.conditions or {}
    keys = ("package", "dielectric", "voltage_rating", "color", "vr", "if",
            "impedance", "frequency")
    return " ".join(f"{k}={c[k]}" for k in keys if k in c)


def cmd_params(args: argparse.Namespace) -> int:
    table = ParamTable()
    if args.params_cmd == "list":
        recs = list(table.records.values())
        if args.kind:
            recs = [r for r in recs if r.kind == args.kind]
        if args.unknown:
            recs = [r for r in recs if not r.known]
        if args.json:
            _dump([r.to_dict() for r in recs])
            return 0
        print(f"{'LCSC':9} {'型号':24} {'值':12} {'容差':8} {'类型':10} 条件")
        for r in recs:
            print(f"{r.lcsc:9} {r.mpn:24} {str(r.value):12} "
                  f"{str(r.tolerance or 'unknown'):8} {r.kind:10} {_cond_text(r)}")
        print(f"\n共 {len(recs)} 条")
        return 0

    if args.params_cmd == "show":
        rec = table.require(args.lcsc)
        _dump({**rec.to_dict(), "path": str(table.path)})
        return 0

    if args.params_cmd == "audit":
        au = table.audit(args.threshold)
        if args.json:
            _dump(au)
            return 0 if au["ok"] else 1
        st = au["coverage"]
        print(f"参数表: {st['path']}")
        print(f"  条数 {st['count']}；已知容差 {st['known']} "
              f"({100*st['known_pct']:.1f}%)，硬阈值 {100*au['known_threshold']:.0f}%")
        print(f"  有容差语义 {st['tolerance_applicable']} 条，已知 "
              f"{st['applicable_known']} ({100*st['applicable_known_pct']:.1f}%)")
        print(f"  来源+日期 {st['with_source']}/{st['count']}；"
              f"手册页码 {st['with_datasheet_pages']}/{st['count']}；"
              f"显式分布 {st['with_distribution']}/{st['count']}")
        for kind, k in sorted(st["by_kind"].items()):
            print(f"  - {kind:10} {k['known']}/{k['count']}")
        print()
        if au["hard"]:
            print("✗ 必须修：")
            for x in au["hard"]:
                print("  - " + x)
        if au["warn"]:
            print("⚠ 已知缺口（显式列出，不静默通过）：")
            for x in au["warn"]:
                print("  - " + x)
        if au["ok"] and not au["warn"]:
            print("✅ 全部通过")
        elif au["ok"]:
            print("✅ 硬性门禁通过（有已知缺口，均已列出）")
        return 0 if au["ok"] else 1

    if args.params_cmd == "bias":
        rec = table.require(args.lcsc)
        ass = rec.dc_bias_assessment(args.voltage, args.temp)
        ratio = ass["factor"]
        status = ass["status"]
        if getattr(args, "json", False):
            meta = rec.dc_bias_meta or {}
            nominal = rec.numeric_value() if rec.value else None
            _dump({
                "lcsc": rec.lcsc, "mpn": rec.mpn,
                "voltage_v": args.voltage, "temperature_c": args.temp,
                "factor": ratio, "status": status,
                "assessment": ass,
                "nominal_f": nominal,
                "effective_f": (nominal * ratio
                                if nominal is not None and ratio is not None else None),
                "curve": {"points": len(rec.dc_bias or []),
                          "range_v": list(rec.dc_bias_range or []),
                          "conditions": rec.dc_bias_conditions(),
                          "source_url": meta.get("source_url"),
                          "cross_checked_url": meta.get("cross_checked_url"),
                          "curve_sha256": meta.get("curve_sha256"),
                          "fetched_at": meta.get("fetched_at")},
            })
            return 0
        if ratio is None:
            print(f"{rec.lcsc} {rec.mpn} @ {args.voltage:g}V: 不可评估（{status}）")
            rng = rec.dc_bias_range
            if rng:
                print(f"  曲线范围 0–{rng[1]:g}V（{rec.dc_bias_conditions()}）")
            print("  不把未知当 1.0；报告会标注“偏压降容未评估”")
            return 0
        nominal = rec.numeric_value() if rec.value else None
        eff = f"，有效容值 {units.fmt(nominal * ratio, 'F')} / 标称 {rec.value}" if nominal else ""
        print(f"{rec.lcsc} {rec.mpn} @ {args.voltage:g}V: "
              f"C/C0 = {ratio:.3f}{eff}")
        rng = rec.dc_bias_range or (0.0, 0.0)
        meta = rec.dc_bias_meta or {}
        print(f"  曲线: {len(rec.dc_bias)} 点，0–{rng[1]:g}V，"
              f"@ {rec.dc_bias_conditions()}（{meta.get('axis', 'delta_c_percent')} → C/C0）")
        if meta.get("source_url"):
            sha = (meta.get("curve_sha256") or "")[:12]
            print(f"  来源: {meta['source_url']}")
            print(f"        曲线指纹 {sha}…，取于 {meta.get('fetched_at')}，"
                  f"{meta.get('part_number_note', '')}".rstrip("，"))
        if meta.get("cross_checked_url"):
            print(f"  同源核对: {meta['cross_checked_url']}（逐点一致）")
        if args.temp is not None:
            print(f"  温度 {args.temp:g}℃：与曲线条件一致，可直接使用")
        return 0

    if args.params_cmd == "esr":
        rec = table.require(args.lcsc)
        freq = parse(args.freq)
        val, status = rec.esr_at(freq)
        if getattr(args, "json", False):
            meta = rec.esr_meta or {}
            cond = meta.get("conditions") or {}
            note = None
            if args.temp is not None and cond.get("temperature_c") is not None \
                    and abs(float(args.temp) - float(cond["temperature_c"])) > 1.0:
                note = (f"温度 {args.temp:g}℃ 与曲线条件 "
                        f"{float(cond['temperature_c']):g}℃ 不同：温度依赖未建模")
            _dump({
                "lcsc": rec.lcsc, "mpn": rec.mpn,
                "freq_hz": freq, "esr_ohm": val, "status": status,
                "temperature_note": note,
                "curve": {"points": len(rec.esr or []),
                          "range_hz": list(rec.esr_range or []),
                          "conditions": rec.esr_conditions(),
                          "source_url": meta.get("source_url"),
                          "cross_checked_url": meta.get("cross_checked_url"),
                          "curve_sha256": meta.get("curve_sha256"),
                          "fetched_at": meta.get("fetched_at")},
            })
            return 0
        if val is None:
            print(f"{rec.lcsc} {rec.mpn} @ {freq:g}Hz: 不可评估（{status}）")
            rng = rec.esr_range
            if rng:
                print(f"  曲线范围 {rng[0]:.3g}–{rng[1]:.3g}Hz（{rec.esr_conditions()}）")
            print("  不把未知当 0；报告会标注「ESR 未评估」")
            return 0
        print(f"{rec.lcsc} {rec.mpn} @ {freq:g}Hz: ESR = {val*1e3:.4g}mΩ")
        meta = rec.esr_meta or {}
        rng = rec.esr_range or (0.0, 0.0)
        print(f"  曲线: {len(rec.esr)} 点，{rng[0]:.3g}–{rng[1]:.3g}Hz，"
              f"@ {rec.esr_conditions()}（|Z|_R 的 R 曲线）")
        if meta.get("source_url"):
            sha = (meta.get("curve_sha256") or "")[:12]
            print(f"  来源: {meta['source_url']}")
            print(f"        曲线指纹 {sha}…，取于 {meta.get('fetched_at')}")
        if meta.get("cross_checked_url"):
            print(f"  同源核对: {meta['cross_checked_url']}（逐点一致）")
        cond = (meta.get("conditions") or {})
        if args.temp is not None and cond.get("temperature_c") is not None:
            if abs(args.temp - float(cond["temperature_c"])) > 1.0:
                print(f"  ⚠ 温度 {args.temp:g}℃ 与曲线条件 {float(cond['temperature_c']):g}℃ 不同："
                      "ESR 的温度依赖未建模，不能外推")
        return 0

    raise ParamError(f"未知 params 子命令: {args.params_cmd}")


def cmd_panel(args: argparse.Namespace) -> int:
    """打印面板地址与宿主接线方式；--serve 起服务，--bench 实测延迟。"""
    import os

    from . import panel as panel_mod

    token = os.environ.get("TRACE_TOKEN") or os.environ.get("EDA_DESIGN_TOKEN")
    base = f"http://{args.host}:{args.port}"
    query = []
    if args.topo != "rc_lpf":
        query.append(f"topo={args.topo}")
    if token:
        query.append(f"token={token}")
    url = f"{base}/panel/" + (("?" + "&".join(query)) if query else "")
    # 宿主 API 的 openIFrame(htmlFileName, …) 只接受**扩展包内**的 html 文件，
    # 不能直接把 <iframe src=…> 或远程 URL 传进去；真正的宿主接线是 `.eext`。
    snippet = (
        "// 宿主里请用扩展打开（openIFrame 只接受扩展包内的 html 文件）\n"
        "// 1) 打包并导入一次： ./bin/trace eext\n"
        "// 2) 起服务：            ./bin/trace serve --port 8765\n"
        "// 3) 菜单：              高级 → trace → 打开设计面板")

    if args.bench:
        bench = panel_mod.bench({"topo": args.topo}, n=20)
        if args.json:
            _dump({"ok": True, **bench})
        else:
            print(f"analyze × {bench['n']}：p50 {bench['p50_ms']}ms  p95 {bench['p95_ms']}ms  "
                  f"max {bench['max_ms']}ms（预算 {bench['budget_ms']}ms）")
        if not args.serve:
            return 0

    if args.serve:
        from .server import serve
        serve(args.host, args.port)
        return 0

    if args.json:
        _dump({"ok": True, "url": url, "snippet": snippet,
               "token_required": bool(token)})
        return 0
    print(f"面板地址: {url}")
    print(f"鉴权: {'Bearer token（已设置 TRACE_TOKEN）' if token else '未设置 token（仅本机，无鉴权）'}")
    print("\n宿主接线（v0.8：.eext，不用手打片段）:")
    print(snippet)
    print("\n先起服务: ./bin/trace serve --port %d" % args.port)
    return 0


def cmd_eext(args: argparse.Namespace) -> int:
    """把 eext/ 打成 .eext（确定性的字节；版本从包内 __version__ 注入）。"""
    from . import eext as eext_mod

    try:
        result = eext_mod.build(args.out)
    except eext_mod.EextError as exc:
        print(f"✗ 扩展包构建失败: {exc}", file=sys.stderr)
        return 2

    if args.json:
        _dump({"ok": True, **result})
        return 0

    print(f"扩展包: {result['path']}（{result['bytes']} 字节，v{result['version']}）")
    print(f"sha256: {result['sha256']}")
    print("\n安装（一次）:")
    print("  1. EasyEDA Pro → 高级 → 扩展管理器 → 导入 .eext")
    print("  2. 启用「trace 面板」→ 配置 → 勾选「允许外部交互」")
    print("  3. 起服务: ./bin/trace serve --port 8765")
    print("  4. 菜单: 高级 → trace → 打开设计面板（可在扩展设置里勾「显示在顶部菜单」）")
    print("\n版本门禁: 扩展与服务版本不一致、服务没起时都不会开窗，"
          "并说明该更新哪一边。")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    """MCP stdio 服务（v0.17 欠账批第 6 步）：只转发 CLI 的 --json。"""
    from . import mcp
    if args.list:
        _dump({"schema": "trace.mcp/1", "tools": mcp.build_tools()})
        return 0
    return mcp.serve(sys.stdin, sys.stdout)


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve
    serve(args.host, args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="trace",
                                description="原理图设计求解器 + 仿真（数值可审计）")
    p.add_argument("--version", action="version", version=f"trace {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pd = sub.add_parser("doctor", help="环境与数据体检")
    pd.add_argument("--json", action="store_true",
                    help="机读输出（同一份 checks 渲染两遍；缺项给 null + reason）")
    pd.set_defaults(func=cmd_doctor)

    pm = sub.add_parser("model", help="模型 provider：列表 / 查看 / 离线体检（不联网）")
    pms = pm.add_subparsers(dest="model_cmd", required=True)
    pms.add_parser("list", help="列出注册表里的 provider 与配置状态")
    psh = pms.add_parser("show", help="看一个 provider 的配置（不含密钥）")
    psh.add_argument("provider")
    pch = pms.add_parser("check", help="离线体检：provider 是否存在、key 是否配置")
    pch.add_argument("provider", nargs="?", default=None)
    pch.add_argument("--json", action="store_true")
    pm.set_defaults(func=cmd_model)

    prun = sub.add_parser("run",
                          help="按 case 跑一次模型（E1：--stub 本地回放，不联网）")
    prun.add_argument("--case", required=True, help="用例文件（schema trace.case/1）")
    prun.add_argument("--provider", default=None,
                      help="provider id（真机用；--stub 时只能是 stub）")
    prun.add_argument("--model", default=None,
                      help="model id：原样透传、不白名单（--stub 时默认 stub-1）")
    prun.add_argument("--stub", default=None,
                      help="本地 stub 响应文件（schema trace.stub/1）；给了就不联网")
    prun.add_argument("--max-steps", type=int, default=None,
                      help="覆盖 case 的 max_steps（1..32）")
    prun.add_argument("--timeout", type=float, default=None,
                      help="覆盖 case 的 timeout_s（秒）")
    prun.add_argument("--record-dir", default=None,
                      help="记录根目录（默认 trace/model/runs；其下按 provider 分目录）")
    prun.add_argument("--record", default=None,
                      help="显式记录文件路径（与 --record-dir 只能给一个）")
    prun.add_argument("--dry-run", action="store_true",
                      help="只建 messages + 打印请求（脱敏、不发网络、不写 record）")
    prun.add_argument("--json", action="store_true", help="输出 trace.run/1 记录")
    prun.set_defaults(func=cmd_run)

    for name, help_text in (("solve", "给定指标反解元件值"),
                            ("simulate", "AC 扫频 + 容差包络 + Monte Carlo"),
                            ("xcheck", "解析法 vs ngspice 对拍（阶段 2）"),
                            ("layout", "落图：设计网表 → playbook（--apply 才写画布）"),
                            ("deck", "从画布 connectivity 生成 deck，并与模型 deck 结构核对")):
        s = sub.add_parser(name, help=help_text)
        s.add_argument("--topo", required=True, choices=sorted(REGISTRY))
        s.add_argument("--json", action="store_true")
        s.add_argument("--out", default="out")
        s.add_argument("--report", default=None, help="写报告的前缀名")
        s.add_argument("--c-series", default="E12", choices=["E6", "E12", "E24", "E48", "E96"])
        s.add_argument("--r-series", default="E96", choices=["E6", "E12", "E24", "E48", "E96"])
        s.add_argument("--r-part", default=None,
                       help="绑定真实电阻料号（LCSC C 编号），值/容差都取自参数表")
        s.add_argument("--c-part", default=None,
                       help="绑定真实电容料号（LCSC C 编号），值/容差都取自参数表")
        s.add_argument("--r1-part", default=None,
                       help="分压 R1 / Sallen-Key R1 的 LCSC 料号")
        s.add_argument("--r2-part", default=None,
                       help="分压 R2 / Sallen-Key R2 的 LCSC 料号")
        s.add_argument("--c1-part", default=None,
                       help="Sallen-Key C1 的 LCSC 料号（四颗必须一起给）")
        s.add_argument("--c2-part", default=None,
                       help="Sallen-Key C2 的 LCSC 料号（四颗必须一起给）")
        s.add_argument("--opamp-part", default=None,
                       help="Sallen-Key 运放的 LCSC 料号（芯片库：库身份+引脚映射+规格）")
        s.add_argument("--bias-v", type=float, default=None,
                       help="电容直流偏压工作点（V）；需 --c-part，缺曲线即报错")
        s.add_argument("--temp", type=float, default=None,
                       help="环境温度 ℃；电阻温漂进 MC 额外不确定度，不改名义值")
        # rc_lpf
        s.add_argument("--fc", help="目标截止频率，如 1k")
        s.add_argument("--rs", default="0", help="源阻抗，如 1k")
        s.add_argument("--rl", default="inf", help="负载阻抗，如 10k / inf")
        s.add_argument("--c-min", default="100p")
        s.add_argument("--c-max", default="10u")
        s.add_argument("--r-min", default="10")
        s.add_argument("--r-max", default="1M")
        # divider
        s.add_argument("--vin")
        s.add_argument("--vout")
        s.add_argument("--r-total")
        s.add_argument("--i-ma")
        # sallen_key
        s.add_argument("--q", default=None,
                       help="Sallen-Key 的品质因数（如 0.707）；不猜默认值")
        # ldo_stability
        s.add_argument("--part", default=None,
                       help="LDO 的 LCSC 料号（芯片库 ldos.json：压差/热阻/ESR 窗口）")
        s.add_argument("--cout-part", default=None,
                       help="输出电容的 LCSC 料号（参数表：容值 + ESR 曲线 + 偏压降容）")
        s.add_argument("--cin-part", default=None,
                       help="输入电容的 LCSC 料号：只落图 + 耐压降额余量（layout 时必填）")
        s.add_argument("--cbyp-part", default=None,
                       help="旁路电容（100nF）的 LCSC 料号：只落图，不进模型")
        s.add_argument("--iout", default=None, help="负载电流（A），如 0.5 / 500m")
        s.add_argument("--ta", default=None, help="环境温度（℃）")
        s.add_argument("--esr-freq", default=None,
                       help="判定稳定性时取 ESR 的频率（默认 100k，工程假设）")
        s.add_argument("--en-mode", default=None, choices=["vin", "ext"],
                       help="LDO 的 EN 接法：vin=显式常开（默认）；ext=外部使能（落 EN 端口）")
        s.add_argument("--vout-pk", default=None,
                       help="输出峰值电压（V）：用于 SR / Iout 要求；不给就标未评估")
        s.add_argument("--opamp-gbw", default=None,
                       help="候选运放 GBW（如 10M）：与 requirements 逐条核对")
        s.add_argument("--opamp-sr", type=float, default=None,
                       help="候选运放压摆率，单位 V/µs（不是 V/s）")
        s.add_argument("--opamp-iout-ma", type=float, default=None,
                       help="候选运放输出电流能力，单位 mA")
        if name == "simulate":
            s.add_argument("--fmin", default="10")
            s.add_argument("--fmax", default="1M")
            s.add_argument("--points", type=int, default=61)
            s.add_argument("--mc", type=int, default=200)
            s.add_argument("--tol-r", default=None,
                           help="覆盖电阻容差（默认从参数表取；未绑定器件时 1%%）")
            s.add_argument("--tol-c", default=None,
                           help="覆盖电容容差（默认从参数表取；未绑定器件时 10%%）")
            s.add_argument("--dist", default="auto", choices=["auto", "uniform", "normal"],
                           help="MC 分布：auto=按参数表（缺省 uniform）")
            s.add_argument("--no-png", action="store_true")
        if name == "xcheck":
            s.add_argument("--fmin", default="10")
            s.add_argument("--fmax", default="1M")
            s.add_argument("--ppd", type=int, default=10,
                           help="AC 每十倍频点数（ngspice ac dec）")
            s.add_argument("--tol-pct", type=float, default=None,
                           help="对拍阈值（百分比，默认 5）")
            s.add_argument("--esl", default="0",
                           help="串联 ESL（如 10u），用于观察振铃/过冲；0 表示理想一阶")
            s.add_argument("--no-tran", action="store_true", help="跳过瞬态对拍")
            s.add_argument("--no-png", action="store_true")
            s.add_argument("--from-canvas", action="store_true",
                           help="SPICE 侧改用画布 connectivity 生成的 deck（需 --page）")
            s.add_argument("--page", default=None, help="--from-canvas 时的原理图页")
        if name == "deck":
            s.add_argument("--page", required=True,
                           help="要读的原理图页（uuid 或页名）")
            s.add_argument("--probe-export", action="store_true",
                           help="顺带探测平台 sch netlist --type spice 是否可用")
        if name == "layout":
            s.add_argument("--page", required=True,
                           help="目标原理图页（uuid 或页名）；落图只写这一页")
            s.add_argument("--apply", action="store_true",
                           help="真的写画布（默认只生成计划与 playbook）")
            s.add_argument("--origin", default="200,300",
                           help="落图网格原点，形如 200,300")
            s.add_argument("--dx", type=float, default=120.0,
                           help="器件间距（图纸单位）")
        funcs = {"solve": cmd_solve, "simulate": cmd_simulate,
                 "xcheck": cmd_xcheck, "layout": cmd_layout, "deck": cmd_deck}
        s.set_defaults(func=funcs[name])

    pr = sub.add_parser("params", help="参数表：列表/详情/审计/偏压")
    psub = pr.add_subparsers(dest="params_cmd", required=True)
    pl = psub.add_parser("list", help="列出料号")
    pl.add_argument("--kind", default=None)
    pl.add_argument("--unknown", action="store_true", help="只看容差未知的")
    pl.add_argument("--json", action="store_true")
    ps = psub.add_parser("show", help="单条详情 + 溯源")
    ps.add_argument("lcsc")
    pa = psub.add_parser("audit", help="覆盖率与缺口审计")
    pa.add_argument("--json", action="store_true")
    pa.add_argument("--threshold", type=float, default=0.80)
    pb = psub.add_parser("bias", help="按偏压查电容保持率")
    pb.add_argument("lcsc")
    pb.add_argument("--voltage", type=float, required=True)
    pe = psub.add_parser("esr", help="按频率查电容 ESR（LDO 稳定性用）")
    pe.add_argument("lcsc")
    pe.add_argument("--freq", default="100k", help="频率，如 100k / 1M（默认 100k）")
    pe.add_argument("--temp", type=float, default=None,
                    help="工作温度 ℃：与曲线条件不同即标注未建模")
    pe.add_argument("--json", action="store_true",
                    help="机读输出（MCP / skill 走这条，不解析人类文本）")
    pb.add_argument("--temp", type=float, default=None,
                    help="工作温度 ℃；与曲线条件不同则判不可评估（TCC×偏压未建模）")
    pb.add_argument("--json", action="store_true",
                    help="机读输出（MCP / skill 走这条，不解析人类文本）")
    pr.set_defaults(func=cmd_params)

    pn = sub.add_parser("panel", help="iframe 面板：地址、宿主接线、延迟实测（阶段 4）")
    pn.add_argument("--host", default="127.0.0.1")
    pn.add_argument("--port", type=int, default=8765)
    pn.add_argument("--serve", action="store_true", help="顺带起服务（前台阻塞）")
    pn.add_argument("--bench", action="store_true", help="跑一次 solve+simulate 延迟实测")
    pn.add_argument("--topo", default="rc_lpf",
                    choices=["rc_lpf", "divider", "sallen_key", "ldo_stability"],
                    help="面板覆盖 rc_lpf / divider / sallen_key / ldo_stability"
                         "（默认 rc_lpf）")
    pn.add_argument("--json", action="store_true")
    pn.set_defaults(func=cmd_panel)

    ee = sub.add_parser("eext", help="打包 EasyEDA Pro 扩展（.eext）：浮窗 + 版本门禁")
    ee.add_argument("--out", default=None, help="输出目录（默认 trace/dist）")
    ee.add_argument("--json", action="store_true")
    ee.set_defaults(func=cmd_eext)

    rc = sub.add_parser("reconcile", help="落图对账：画布回读 vs 设计网表（阶段 3）")
    rc.add_argument("--plan", required=True, help="layout 生成的 plan.json")
    rc.add_argument("--page", default=None, help="覆盖计划里的页面（uuid 或页名）")
    rc.add_argument("--json", action="store_true")
    rc.add_argument("--out", default="out")
    rc.add_argument("--report", default=None)
    rc.set_defaults(func=cmd_reconcile)

    pm = sub.add_parser("mcp", help="MCP stdio 服务：工具 schema 由拓扑声明生成")
    pm.add_argument("--list", action="store_true",
                    help="只打印工具清单（JSON），不起服务")
    pm.set_defaults(func=cmd_mcp)

    sv = sub.add_parser("serve", help="本地 HTTP 服务")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.set_defaults(func=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd in ("serve", "mcp"):
        return args.func(args)
    if args.cmd == "doctor":
        return args.func(args)
    try:
        return args.func(args)
    except model.ModelError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except case.CaseError as exc:
        print(f"✗ 用例错误: {exc}", file=sys.stderr)
        return 2
    except runner.RunError as exc:
        print(f"✗ 运行失败: {exc}", file=sys.stderr)
        return 3
    except ParamError as exc:
        print(f"✗ 参数表错误: {exc}", file=sys.stderr)
        return 2
    except ChipError as exc:
        print(f"✗ 芯片库错误: {exc}", file=sys.stderr)
        return 2
    except UnitError as exc:
        print(f"✗ 参数错误: {exc}", file=sys.stderr)
        return 2
    except KeyError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except design.DesignError as exc:
        print(f"✗ 落图设计不成立: {exc}", file=sys.stderr)
        return 2
    except netlist.ConnectivityError as exc:
        print(f"✗ 画布网表不可用: {exc}", file=sys.stderr)
        return 2
    except canvas.CanvasMissing as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 3
    except canvas.CanvasUnavailable as exc:
        print(f"✗ 画布操作失败: {exc}", file=sys.stderr)
        return 3
    except canvas.StaleRead as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
