"""MCP（Model Context Protocol）stdio 服务：把 CLI 的 ``--json`` 契约交给 AI。

为什么现在做（v0.17 欠账批，2026-12-11）：

- v0.16 第 6 步把 MCP 延后，理由是"skill + CLI 不够用之前不做"；
  这一批把数据洞与判据补齐后，AI 侧需要的是**可发现的工具**——
  skill 解决"怎么想"，MCP 解决"有哪些工具、参数是什么"；
- 契约只有一条：**与 CLI 同构**。每个工具最终都执行
  ``python -m tracelab.cli <cmd> --json``，本模块不重新计算任何数值，
  也不解析人类可读文本（ADR-033/ADR-041）；
- **工具 schema 由拓扑声明生成**（``kernel.registry`` 的 ``inputs``），
  不手写第二份参数表；声明改了，工具清单跟着变。

三条硬规则：

1. 不新增写入口：``layout_*`` 默认 ``apply=false``（只出计划），
   写画布必须显式传 ``apply=true``——与 CLI 的 ``--apply`` 语义一致；
2. 退出码 2（无解/参数错）不当作工具故障：它带着结构化结果返回，
   ``isError=false``；只有跑不起来（退出码 3、无 JSON、超时）才 ``isError=true``；
3. 协议层面只实现 MCP 的最小必要集合：``initialize`` / ``tools/list`` /
   ``tools/call`` / ``ping``；未知方法回 JSON-RPC 错误，不静默吞掉。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__

#: MCP 的协议版本（与 2024-11-05 的 stdio 传输兼容：一行一条 JSON-RPC 消息）
PROTOCOL_VERSION = "2024-11-05"

#: ``service/tracelab/mcp.py`` → ``service``（子进程的 PYTHONPATH）
SERVICE_DIR = Path(__file__).resolve().parents[1]

SERVER_INFO = {"name": "trace", "version": __version__}

#: 子进程超时：solve/simulate 秒级，layout 要等画布
TIMEOUTS = {"solve": 120, "simulate": 180, "layout": 240, "reconcile": 120,
            "params": 30, "doctor": 60}


class ToolError(RuntimeError):
    """工具跑不起来（与"设计无解"区分：后者是带 JSON 的正常结果）。"""


# --------------------------------------------------------------------------
# schema：从声明生成
# --------------------------------------------------------------------------

def _input_schema(inp) -> dict:
    """一个声明的 input → JSON Schema 片段。"""
    kind = inp.type
    prop: dict[str, Any] = {}
    if kind == "float":
        prop["type"] = "number"
    elif kind == "int":
        prop["type"] = "integer"
    elif kind == "bool":
        prop["type"] = "boolean"
    elif kind == "enum":
        prop["type"] = "string"
        prop["enum"] = list(inp.choices)
    else:                      # part / chip / text
        prop["type"] = "string"
    if kind in ("float", "int") and inp.range is not None:
        prop["minimum"], prop["maximum"] = inp.range

    desc = inp.label
    if inp.unit:
        desc += f"（{inp.unit}）"
    if kind == "part":
        desc += "：参数表里的 LCSC 料号（C 开头）"
    elif kind == "chip":
        desc += f"：芯片库 {inp.table} 里的 LCSC 料号"
    if kind == "enum":
        desc += f"；可选 {', '.join(inp.choices)}"
    if inp.note:
        desc += "；" + inp.note
    prop["description"] = desc

    # ``rl`` 的默认值是 "inf"（字符串），不是数字：不能塞进 number 的 default
    if inp.has_default and inp.default is not None and inp.default != "inf":
        prop["default"] = inp.default
    return prop


def _params_schema(spec, groups: tuple[str, ...]) -> tuple[dict, list[str]]:
    props: dict[str, Any] = {}
    required: list[str] = []
    for inp in spec.inputs:
        if inp.group not in groups:
            continue
        props[inp.name] = _input_schema(inp)
        if inp.required:
            required.append(inp.name)
    return props, required


def _tool(name: str, description: str, props: dict, required: list[str]) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
    }


def build_tools(registry=None) -> list[dict]:
    """全部工具：拓扑工具由声明生成，其余是固定契约（也都有 --json 对应）。"""
    from .kernel import load_registry

    reg = registry or load_registry()
    tools: list[dict] = [{
        "name": "doctor",
        "description": "环境与数据体检（trace.doctor/1）：python / 版本 / 数据 / "
                       "easyeda 路径与 daemon / ngspice / 容差覆盖率。缺项给 null + reason。",
        "inputSchema": {"type": "object", "properties": {}, "required": [],
                        "additionalProperties": False},
    }]

    for entry in reg.all():
        spec = entry.spec
        title = spec.title
        caps = spec.capabilities or {}

        if caps.get("solve"):
            props, required = _params_schema(spec, ("solve", "binding"))
            tools.append(_tool(
                f"solve_{spec.key}",
                f"求解「{title}」：给定指标反解元件值并逐条判据（等价 "
                f"`trace solve --topo {spec.key} --json`）。退出码 2 = 无解，"
                "结果里仍带原因。",
                props, required))

        if caps.get("simulate"):
            props, required = _params_schema(spec, ("solve", "binding", "simulate"))
            tools.append(_tool(
                f"simulate_{spec.key}",
                f"仿真「{title}」：AC 扫频 + 容差包络 + Monte Carlo（等价 "
                f"`trace simulate --topo {spec.key} --json`）。",
                props, required))

        if caps.get("layout"):
            props, required = _params_schema(spec, ("solve", "binding"))
            props["page"] = {"type": "string",
                             "description": "目标原理图页（页名或 uuid）；只写这一页"}
            props["apply"] = {"type": "boolean", "default": False,
                              "description": "true 才写画布；默认只生成设计网表与 playbook"}
            props["report"] = {"type": "string",
                               "description": "可选：报告前缀名（写到 out/layout/<名>/）"}
            required = required + ["page"]
            tools.append(_tool(
                f"layout_{spec.key}",
                f"落图「{title}」：设计网表 → playbook（默认只出计划；"
                f"apply=true 才写画布，等价 `trace layout --topo {spec.key}`）。",
                props, required))

    tools += [
        _tool("params_bias", "查电容在某个直流偏压下的容值保持率 C/C0"
                             "（曲线缺失/超范围返回 factor=null + status）。",
              {"lcsc": {"type": "string", "description": "电容的 LCSC 料号"},
               "voltage": {"type": "number", "description": "直流偏压（V）"},
               "temp": {"type": "number",
                        "description": "工作温度（℃）；与曲线条件不符即判不可评估"}},
              ["lcsc", "voltage"]),
        _tool("params_esr", "查电容在某频率下的 ESR（Ω）；曲线不覆盖该频段返回 "
                            "esr_ohm=null + status。",
              {"lcsc": {"type": "string", "description": "电容的 LCSC 料号"},
               "freq": {"type": "string", "default": "100k",
                        "description": "频率，如 100k / 1M"},
               "temp": {"type": "number", "description": "工作温度（℃）"}},
              ["lcsc"]),
        _tool("params_audit", "参数表审计：覆盖率、硬性门禁、显式缺口。",
              {"threshold": {"type": "number", "default": 0.8,
                             "minimum": 0, "maximum": 1,
                             "description": "已知容差覆盖率硬阈值"}},
              []),
        _tool("reconcile", "落图对账：画布回读 vs 设计网表（等价 "
                           "`trace reconcile --plan <plan.json> --json`）。",
              {"plan": {"type": "string",
                        "description": "layout 生成并写入磁盘的 plan.json 路径"},
               "page": {"type": "string",
                        "description": "可选：覆盖计划里的页面"}},
              ["plan"]),
    ]
    return tools


# --------------------------------------------------------------------------
# 调用：CLI 子进程（唯一数值来源）
# --------------------------------------------------------------------------

def _flag(name: str) -> str:
    return "--" + name.replace("_", "-")


def _argv_for_tool(name: str, args: dict) -> tuple[str, list[str]]:
    """工具名 + 参数 → (CLI 子命令, argv)。"""
    if name == "doctor":
        return "doctor", ["--json"]
    if name == "params_bias":
        argv = ["bias", str(args["lcsc"]), "--voltage", str(args["voltage"]),
                "--json"]
        if args.get("temp") is not None:
            argv += ["--temp", str(args["temp"])]
        return "params", argv
    if name == "params_esr":
        argv = ["esr", str(args["lcsc"]), "--freq", str(args.get("freq") or "100k"),
                "--json"]
        if args.get("temp") is not None:
            argv += ["--temp", str(args["temp"])]
        return "params", argv
    if name == "params_audit":
        argv = ["audit", "--json"]
        if args.get("threshold") is not None:
            argv += ["--threshold", str(args["threshold"])]
        return "params", argv
    if name == "reconcile":
        argv = ["--plan", str(args["plan"]), "--json"]
        if args.get("page"):
            argv += ["--page", str(args["page"])]
        return "reconcile", argv

    cmd, _, key = name.partition("_")
    if cmd not in ("solve", "simulate", "layout") or not key:
        raise ToolError(f"未知工具 {name!r}")
    argv = ["--topo", key]
    for k, v in args.items():
        if k in ("page", "apply", "report"):
            continue
        if v is None:
            continue
        if isinstance(v, bool):
            if v:
                argv += [_flag(k)]
            continue
        argv += [_flag(k), str(v)]
    if cmd == "layout":
        argv += ["--page", str(args["page"])]
        if args.get("apply"):
            argv.append("--apply")
        if args.get("report"):
            argv += ["--report", str(args["report"])]
    argv.append("--json")
    return cmd, argv


def _run_cli(cmd: str, argv: list[str]) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = (str(SERVICE_DIR) + os.pathsep + env["PYTHONPATH"]
                         if env.get("PYTHONPATH") else str(SERVICE_DIR))
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "tracelab.cli", cmd, *argv],
            capture_output=True, text=True, encoding="utf-8",
            timeout=TIMEOUTS.get(cmd, 120), env=env)
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{cmd} 超时（>{TIMEOUTS.get(cmd, 120)}s）") from exc

    out = (proc.stdout or "").strip()
    data: Any = None
    if out:
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            data = None
    if data is None:
        detail = (proc.stderr or out or "").strip() or "无输出"
        raise ToolError(f"{cmd} 失败（退出码 {proc.returncode}）：{detail}")
    # 0 = 成功；1 = doctor 体检不过；2 = 无解/参数错——都带结构化结果，
    # 属于"工具正常回答"，不是传输故障。
    if proc.returncode not in (0, 1, 2):
        raise ToolError(f"{cmd} 运行失败（退出码 {proc.returncode}）："
                        f"{(proc.stderr or '').strip()[:500]}")
    # solve/simulate 的 CLI JSON 在"绑了料/没绑料"时形状不同（{result,parts}
    # vs 裸 result）。工具面向 AI，形状必须稳定：统一成 {result, parts}，
    # 数值仍原样来自 CLI（不重算、不改写）。
    if cmd in ("solve", "simulate") and isinstance(data, dict) \
            and "result" not in data:
        data = {"result": data, "parts": []}
    return {"exitCode": proc.returncode, "data": data}


def execute_tool(name: str, args: dict | None = None,
                 registry=None) -> dict:
    """执行一个工具，返回 ``{exitCode, data}``（失败抛 :class:`ToolError`）。

    这是 MCP ``tools/call`` 与批 E 运行器共用的唯一执行入口：两边都只做
    "参数校验 + 起 CLI 子进程"，不各自重算数值。
    """
    args = dict(args or {})
    tools = {t["name"]: t for t in build_tools(registry)}
    if name not in tools:
        raise ToolError(f"未知工具 {name!r}；可用: {', '.join(sorted(tools))}")
    allowed = set(tools[name]["inputSchema"]["properties"])
    extra = sorted(set(args) - allowed)
    if extra:
        raise ToolError(f"{name} 不认识的参数 {extra}；可用: {sorted(allowed)}")
    cmd, argv = _argv_for_tool(name, args)
    return _run_cli(cmd, argv)


def call_tool(name: str, args: dict | None = None,
              registry=None) -> dict:
    """执行一个工具：返回 MCP 的 content 块（失败抛 :class:`ToolError`）。"""
    payload = execute_tool(name, args, registry)
    return {
        "content": [{"type": "text",
                     "text": json.dumps(payload, ensure_ascii=False)}],
        "isError": False,
    }


# --------------------------------------------------------------------------
# 协议循环
# --------------------------------------------------------------------------

def _reply(out, msg_id, result=None, error=None) -> None:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        body["error"] = error
    else:
        body["result"] = result
    out.write(json.dumps(body, ensure_ascii=False) + "\n")
    out.flush()


def serve(stdin, stdout, registry=None) -> int:
    """stdio 主循环：一行一条 JSON-RPC；通知（无 id）不回包。"""
    tools = build_tools(registry)
    by_name = {t["name"]: t for t in tools}
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            _reply(stdout, None, error={"code": -32700,
                                        "message": f"JSON 解析失败: {exc}"})
            continue
        if not isinstance(msg, dict):
            _reply(stdout, None, error={"code": -32600, "message": "必须是 JSON 对象"})
            continue

        msg_id = msg.get("id")
        method = msg.get("method")
        if method is None:
            # 客户端发来的响应（本服务不发起请求）：忽略
            continue
        if msg_id is None and str(method).startswith("notifications/"):
            continue

        if method == "initialize":
            _reply(stdout, msg_id, result={
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            })
        elif method == "ping":
            _reply(stdout, msg_id, result={})
        elif method == "tools/list":
            _reply(stdout, msg_id, result={"tools": tools})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            if name not in by_name:
                _reply(stdout, msg_id, error={
                    "code": -32602,
                    "message": f"未知工具 {name!r}",
                })
                continue
            try:
                _reply(stdout, msg_id, result=call_tool(
                    name, params.get("arguments") or {}, registry))
            except (ToolError, KeyError, TypeError, ValueError) as exc:
                _reply(stdout, msg_id, result={
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                })
        elif method == "shutdown":
            _reply(stdout, msg_id, result={})
            return 0
        else:
            _reply(stdout, msg_id, error={
                "code": -32601, "message": f"Method not found: {method}",
            })
    return 0
