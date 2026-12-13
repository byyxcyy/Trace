"""最小运行器与 ``trace.run/1`` 记录（批 E · E1）。

E1 只做**不联网**的闭环：本地 stub provider 按固定顺序返回响应，运行器把
``tool_calls`` 落成真实的 CLI 子进程（``python -m tracelab.cli <cmd> --json``），
再把每一步与判据结论写成 ``trace.run/1``。真机 HTTP 传输是 E2，本模块不假装有。

四条边界：

1. **工具执行与 MCP 同构**：复用 :func:`tracelab.mcp.execute_tool`，数值仍由
   CLI/求解器产出，运行器不重算、不改写；
2. **默认只读**：``layout_*`` 只有在 case 显式 ``allow_write=true`` 且调用参数
   ``apply=true`` 时才允许；否则当一步明确的拒绝记录下来，不静默写画布；
3. **记录不含 key**：本模块不读环境变量、不接触密钥；record 只存工具参数、
   退出码、结果 hash 与最终响应的 excerpt；
4. **判据只钉确定性产物**：工具序列只记录；``verdict`` 看的是目标工具的最后一次
   调用（退出码、返回字段、报告小节），模型措辞不进判据（ADR-046）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, binding, case as case_mod, mcp, report

#: 本地 stub 不是注册表里的 provider：它没有网络、没有 key、不计入矩阵。
STUB_PROVIDER = {
    "id": "stub",
    "name": "本地 stub（不联网）",
    "protocol": "stub",
    "base_url": "local://stub",
}

#: 仓库根（``trace/service/tracelab/runner.py`` → ``trace``）
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RECORD_ROOT = REPO_ROOT / "model" / "runs"

#: 只给模型的最小行为约束；不复制 SKILL.md（skill 是宿主侧的长文档）
SYSTEM_PROMPT = (
    "你是 Trace 的设计助手。所有数值必须来自工具返回，不得估算或编造；"
    "参数缺失就是 unknown，不默认 0。只读工具可直接调用；写画布需要 case "
    "显式声明 allow_write。完成后用中文简要说明调用了哪些工具、关键数值与未覆盖项。"
)

#: record 里最终响应只留摘要，避免把长上下文灌进仓库
EXCERPT_CHARS = 2000

#: 工具执行失败（跑不起来）的退出码：与 CLI 的 3 同义
EXIT_TOOL = 3


class RunError(RuntimeError):
    """运行器/传输层错误。走 CLI 时按环境/协议错误处理（exit 3）。"""


class StubError(RunError):
    """stub 文件非法或响应提前用完。"""


# --------------------------------------------------------------------------
# stub 传输
# --------------------------------------------------------------------------

def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise StubError(msg)


def _validate_tool_call(call: dict, where: str) -> None:
    _require(isinstance(call, dict), f"{where} 必须是对象")
    _require(isinstance(call.get("id"), str) and call["id"],
             f"{where}.id 必须是非空字符串")
    _require(call.get("type", "function") == "function",
             f"{where}.type 只支持 function")
    fn = call.get("function")
    _require(isinstance(fn, dict), f"{where}.function 必须是对象")
    _require(isinstance(fn.get("name"), str) and fn["name"],
             f"{where}.function.name 必须是非空字符串")
    args = fn.get("arguments")
    _require(isinstance(args, (str, dict)),
             f"{where}.function.arguments 必须是 JSON 字符串或对象")


class StubTransport:
    """按文件顺序回放固定响应；**不联网**、不读环境变量。"""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        if not self.path.is_file():
            raise StubError(f"stub 文件不存在：{self.path}")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise StubError(f"stub 不是合法 JSON：{self.path}（{exc}）") from exc

        _require(isinstance(data, dict), "stub 顶层必须是对象")
        _require(data.get("schema") == "trace.stub/1",
                 f"stub schema 应为 'trace.stub/1'，实际 {data.get('schema')!r}")
        responses = data.get("responses")
        _require(isinstance(responses, list) and responses,
                 "stub.responses 必须是非空数组")

        for i, resp in enumerate(responses):
            where = f"responses[{i}]"
            _require(isinstance(resp, dict), f"{where} 必须是对象")
            msg = resp.get("message")
            _require(isinstance(msg, dict), f"{where}.message 必须是对象")
            _require(msg.get("role") == "assistant",
                     f"{where}.message.role 必须是 assistant")
            content = msg.get("content")
            _require(content is None or isinstance(content, str),
                     f"{where}.message.content 必须是字符串或 null")
            calls = msg.get("tool_calls")
            if calls is not None:
                _require(isinstance(calls, list) and calls,
                         f"{where}.message.tool_calls 必须是非空数组")
                for j, call in enumerate(calls):
                    _validate_tool_call(call, f"{where}.message.tool_calls[{j}]")
            _require(content is not None or calls,
                     f"{where} 既没有 content 也没有 tool_calls，无法回放")
            if resp.get("model") is not None:
                _require(isinstance(resp["model"], str),
                         f"{where}.model 必须是字符串")
            usage = resp.get("usage")
            if usage is not None:
                _require(isinstance(usage, dict), f"{where}.usage 必须是对象")

        self.data = data
        self.responses = responses
        self.model = data.get("model") or "stub-1"
        self._next = 0

    def complete(self, messages: list[dict], tools: list[dict],
                 *, timeout: float | None = None) -> dict:
        if self._next >= len(self.responses):
            raise StubError(
                f"stub 响应已用完：第 {self._next + 1} 次请求没有可回放的内容；"
                "检查 responses 是否覆盖到 finish_reason=stop")
        resp = copy.deepcopy(self.responses[self._next])
        self._next += 1
        return resp


# --------------------------------------------------------------------------
# 请求构造（dry-run 共用；不含 key）
# --------------------------------------------------------------------------

def messages_for(case: dict) -> list[dict]:
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": case["prompt"]}]


def request_preview(case: dict, provider: dict, model_id: str,
                    max_steps: int, timeout: float) -> dict:
    """``--dry-run`` 看到的请求：脱敏、无网络、无 record。"""
    tools = mcp.build_tools()
    url = None
    if provider["protocol"] != "stub":
        url = provider["base_url"].rstrip("/") + "/chat/completions"
    return {
        "provider": {k: provider[k] for k in ("id", "protocol", "base_url")},
        "url": url,
        "model": model_id,
        "messages": messages_for(case),
        "tools": [t["name"] for t in tools],
        "tool_count": len(tools),
        "max_steps": max_steps,
        "timeout_s": timeout,
        "record_dir": str(DEFAULT_RECORD_ROOT / provider["id"]),
    }


# --------------------------------------------------------------------------
# 工具执行（与 MCP 同一个入口）
# --------------------------------------------------------------------------

def _hash_json(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _run_tool(case: dict, tools_by_name: dict, name: str, args: dict,
              registry=None) -> dict:
    """执行一步工具；返回 ``{exit, data?, error?, refused?}``。"""
    started = time.perf_counter()
    if name not in tools_by_name:
        return {"exit": EXIT_TOOL, "error": f"未知工具 {name!r}",
                "ms": _ms_since(started)}
    if name.startswith("layout_") and args.get("apply") and not case["allow_write"]:
        return {"exit": EXIT_TOOL, "refused": True,
                "error": "case 未声明 allow_write=true，拒绝写画布",
                "ms": _ms_since(started)}
    try:
        payload = mcp.execute_tool(name, args, registry)
    except Exception as exc:            # 跑不起来 ≠ 设计无解：都记成一步失败
        return {"exit": EXIT_TOOL, "error": str(exc), "ms": _ms_since(started)}
    return {"exit": int(payload.get("exitCode", EXIT_TOOL)),
            "data": payload.get("data"), "ms": _ms_since(started)}


def _ms_since(started: float) -> int:
    return int(round((time.perf_counter() - started) * 1000))


# --------------------------------------------------------------------------
# 判据
# --------------------------------------------------------------------------

def _fmt(value) -> str:
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _lookup(data, path: str):
    """按点路径取值；``{result, parts}`` 形状自动下探一层 ``result``。"""
    current = data
    for part in path.split("."):
        if isinstance(current, dict):
            if part in current:
                current = current[part]
                continue
            inner = current.get("result")
            if part != "result" and isinstance(inner, dict) and part in inner:
                current = inner[part]
                continue
            raise KeyError(part)
        if isinstance(current, list):
            try:
                index = int(part)
            except ValueError as exc:
                raise KeyError(part) from exc
            if index < 0 or index >= len(current):
                raise KeyError(part)
            current = current[index]
            continue
        raise KeyError(part)
    return current


def _match(value, matcher: dict) -> tuple[bool, str]:
    """返回 ``(是否通过, 说明)``；说明同时用于 criteria 与 reasons。"""
    if "eq" in matcher:
        expected = matcher["eq"]
        # JSON 的 true 与 1 在 Python 里相等，但语义不同，这里按类型卡住
        if isinstance(expected, bool) or isinstance(value, bool):
            ok = type(value) is type(expected) and value == expected
        else:
            ok = value == expected
        return ok, f"{_fmt(value)} == {_fmt(expected)}"

    if "one_of" in matcher:
        choices = matcher["one_of"]
        return value in choices, f"{_fmt(value)} ∈ {_fmt(choices)}"

    parts: list[str] = []
    ok = True
    if "tol" in matcher:
        target = float(matcher["target"])
        tol = float(matcher["tol"])
        try:
            actual = float(value)
        except (TypeError, ValueError):
            return False, f"{_fmt(value)} 不是数字，无法按 ±{tol:.3g} 比较"
        diff = abs(actual - target)
        allowed = tol * abs(target) if target else tol
        passed = diff <= allowed
        ok = ok and passed
        parts.append(f"{_fmt(actual)} ≈ {_fmt(target)}"
                     f"（|差| {diff:.3g}，容差 {tol:.3g}"
                     f"{' 相对' if target else ' 绝对'}）")
    if "min" in matcher:
        passed = isinstance(value, (int, float)) and not isinstance(value, bool) \
            and value >= matcher["min"]
        ok = ok and passed
        parts.append(f"{_fmt(value)} ≥ {_fmt(matcher['min'])}")
    if "max" in matcher:
        passed = isinstance(value, (int, float)) and not isinstance(value, bool) \
            and value <= matcher["max"]
        ok = ok and passed
        parts.append(f"{_fmt(value)} ≤ {_fmt(matcher['max'])}")
    if "not_null" in matcher:
        passed = (value is not None) == matcher["not_null"]
        ok = ok and passed
        parts.append(f"{'非空' if matcher['not_null'] else '为空'}：{_fmt(value)}")
    return ok, "；".join(parts)


def _render_report(result: dict) -> str | None:
    """把工具返回的 result 渲染成报告 markdown（只为检查小节，不落盘）。"""
    if not isinstance(result, dict):
        return None
    try:
        topo = result.get("topology")
        extras = {"topology_meta": binding.topology_meta(topo) if topo else {}}
        return report.to_markdown(report.design_report(result, extras))
    except Exception:
        return None


def _verdict(case: dict, steps: list[dict],
             step_data: list[dict | None]) -> dict:
    """按 case.expect 核对目标工具的最后一次调用。"""
    expect = case["expect"]

    if not steps:
        return {"status": "skip",
                "criteria": [],
                "reasons": ["模型没有调用任何工具，无法按判据核对（不可评估）"]}

    wanted = expect.get("tool")
    if wanted:
        matches = [i for i, s in enumerate(steps) if s["tool"] == wanted]
        if not matches:
            called = "、".join(dict.fromkeys(s["tool"] for s in steps))
            return {"status": "fail", "criteria": [],
                    "reasons": [f"没有调用目标工具 {wanted}（实际调用：{called}）"]}
        index = matches[-1]
    else:
        index = len(steps) - 1

    target = steps[index]
    data = step_data[index]
    criteria: list[str] = []
    reasons: list[str] = []
    failed = 0

    expected_exit = expect["exit"]
    if target["exit"] == expected_exit:
        criteria.append(f"✓ exit == {expected_exit}")
    else:
        failed += 1
        msg = f"exit 期望 {expected_exit}，实际 {target['exit']}"
        if target.get("error"):
            msg += f"（{target['error']}）"
        criteria.append("✗ " + msg)
        reasons.append(msg)

    for path, matcher in expect["json"].items():
        if target["exit"] != expected_exit:
            # 工具没正常返回时逐字段报"缺路径"只会淹没首因，交给 exit 那条
            break
        try:
            value = _lookup(data, path)
        except KeyError:
            failed += 1
            msg = f"{path} 不在工具返回里"
            criteria.append("✗ " + msg)
            reasons.append(msg)
            continue
        ok, detail = _match(value, matcher)
        criteria.append(("✓ " if ok else "✗ ") + f"{path}: {detail}")
        if not ok:
            failed += 1
            reasons.append(f"{path}: {detail}")

    report_expect = expect.get("report")
    if report_expect and target["exit"] == expected_exit:
        text = _render_report(data)
        if text is None:
            failed += 1
            msg = "报告无法从工具返回渲染"
            criteria.append("✗ " + msg)
            reasons.append(msg)
        else:
            for section in report_expect["sections"]:
                ok = section in text
                criteria.append(("✓ " if ok else "✗ ") + f"报告含小节 {section!r}")
                if not ok:
                    failed += 1
                    reasons.append(f"报告缺小节 {section!r}")

    return {"status": "pass" if failed == 0 else "fail",
            "criteria": criteria,
            "reasons": reasons}


# --------------------------------------------------------------------------
# record
# --------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _run_id(case_name: str, started: datetime) -> str:
    return (started.strftime("%Y%m%dT%H%M%SZ") + "-" + case_name + "-"
            + secrets.token_hex(2))


def resolve_record_path(provider_id: str, run_id: str, *,
                        record_root: Path | str | None = None,
                        record_path: Path | str | None = None) -> Path:
    """记录路径；**拒绝落到仓库的 ``out/``**（那是被 git 忽略的产物区）。"""
    if record_path is not None and record_root is not None:
        raise case_mod.CaseError("--record 与 --record-dir 只能给一个")
    if record_path is not None:
        path = Path(record_path)
    else:
        root = Path(record_root) if record_root is not None else DEFAULT_RECORD_ROOT
        path = root / provider_id / f"{run_id}.json"
    path = path.resolve()
    out_dir = (REPO_ROOT / "out").resolve()
    try:
        path.relative_to(out_dir)
    except ValueError:
        pass
    else:
        raise case_mod.CaseError(
            f"record 不能落在 {out_dir} 下（out/ 被 git 忽略，证据必须可提交）：{path}")
    return path


def validate_limits(max_steps: int, timeout: float) -> None:
    """步数/超时上限；dry-run 与真跑用同一条校验。"""
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) \
            or not 1 <= max_steps <= case_mod.MAX_STEPS_LIMIT:
        raise RunError(f"max_steps 必须在 1..{case_mod.MAX_STEPS_LIMIT}，"
                       f"实际 {max_steps}")
    if not 0 < float(timeout) <= 3600:
        raise RunError(f"timeout 必须在 (0, 3600] 秒，实际 {timeout}")


def run_case(case: dict, *, case_file: Path | str, provider: dict, model_id: str,
             transport, registry=None, max_steps: int | None = None,
             timeout: float | None = None,
             record_root: Path | str | None = None,
             record_path: Path | str | None = None) -> tuple[dict, str]:
    """跑一次 case 并写 ``trace.run/1``；返回 ``(record, 文件路径)``。"""
    limit = case["max_steps"] if max_steps is None else max_steps
    limit_s = case["timeout_s"] if timeout is None else float(timeout)
    validate_limits(limit, limit_s)

    tools = mcp.build_tools(registry)
    tools_by_name = {t["name"]: t for t in tools}
    messages = messages_for(case)

    started = _now()
    run_id = _run_id(case["name"], started)
    steps: list[dict] = []
    step_data: list[dict | None] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "reported": False}
    version_reported = None
    final_content: str | None = None
    finished = False

    for _turn in range(1, limit + 1):
        response = transport.complete(messages, tools, timeout=limit_s)
        if not isinstance(response, dict):
            raise RunError("传输层返回的不是 JSON 对象")

        msg = response.get("message") or {}
        if not isinstance(msg, dict):
            raise RunError("响应 message 不是对象")
        calls = msg.get("tool_calls") or []
        if not isinstance(calls, list):
            raise RunError("响应 message.tool_calls 不是数组")

        if response.get("model") and version_reported is None:
            version_reported = response["model"]

        raw_usage = response.get("usage")
        if isinstance(raw_usage, dict):
            usage["reported"] = True
            for key in ("prompt_tokens", "completion_tokens"):
                value = raw_usage.get(key)
                if isinstance(value, int) and not isinstance(value, bool):
                    usage[key] += value

        assistant: dict = {"role": "assistant",
                           "content": msg.get("content")}
        if calls:
            assistant["tool_calls"] = calls
        messages.append(assistant)

        if not calls:
            final_content = msg.get("content") or ""
            finished = True
            break

        for call in calls:
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            raw_args = fn.get("arguments", {})
            try:
                args = raw_args if isinstance(raw_args, dict) else json.loads(raw_args)
            except json.JSONDecodeError:
                args = None
            if not isinstance(args, dict):
                result = {"exit": EXIT_TOOL,
                          "error": "工具参数不是 JSON 对象",
                          "ms": 0}
            else:
                result = _run_tool(case, tools_by_name, name, args, registry)

            step = {"n": len(steps) + 1, "tool": name,
                    "args": args if isinstance(args, dict) else {},
                    "exit": result["exit"],
                    "result_sha256": _hash_json(result.get("data")),
                    "ms": result["ms"]}
            if result.get("error"):
                step["error"] = str(result["error"])[:500]
            if result.get("refused"):
                step["refused"] = True
            steps.append(step)
            step_data.append(result.get("data"))

            body: dict = {"exitCode": result["exit"]}
            if "data" in result:
                body["data"] = result["data"]
            if result.get("error"):
                body["error"] = result["error"]
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id") or f"call_{len(steps)}",
                "name": name,
                "content": json.dumps(body, ensure_ascii=False),
            })

    if not finished:
        final_content = final_content or ""
        verdict = {"status": "fail", "criteria": [],
                   "reasons": [f"达到 max_steps={limit} 仍未结束，未形成判据结论"]}
    else:
        verdict = _verdict(case, steps, step_data)

    excerpt = final_content[:EXCERPT_CHARS]
    record = {
        "schema": "trace.run/1",
        "run_id": run_id,
        "case": {
            "name": case["name"],
            "file": case_mod.display_path(case_file),
            "sha256": case_mod.sha256(case),
        },
        "provider": {k: provider[k] for k in ("id", "protocol", "base_url")},
        "model": {
            "id": model_id,
            "version_reported": version_reported,
            "source": "response.model",
        },
        "steps": steps,
        "artifacts": [],
        "verdict": verdict,
        "response": {"excerpt": excerpt, "sha256": _sha_text(final_content)},
        "usage": usage,
        "trace_version": __version__,
        "started_at": _iso(started),
    }

    path = resolve_record_path(provider["id"], run_id,
                               record_root=record_root, record_path=record_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    except OSError as exc:
        raise RunError(f"record 写不进去：{path}（{exc}）") from exc
    return record, str(path)
