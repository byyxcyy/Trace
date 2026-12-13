"""模型用例（``trace.case/1``）：把"考什么、怎么算过"写成可冻结的文件。

批 E · E1 的第一件。用例不是 prompt 模板，而是**判据的载体**：

- ``prompt`` 只负责告诉模型要做什么；
- ``expect`` 只钉确定性产物（工具退出码、工具返回里的字段、报告小节），
  不钉模型措辞、不钉工具调用序列（ADR-046）；
- ``sha256`` 是跨厂商计数与回归的锚：**同一份语义 = 同一个 hash**。
  它按"补齐默认值后的规范化 JSON"计算，所以缩进、键序、显式/省略默认值
  都不改变 hash；改 prompt、改期望值、改 allow_write 才会变。

schema 校验宁可报错也不猜：字段名写错、matcher 写空、``tol`` 没给 target，
全部当参数错误（CLI exit 2）。理由与参数表的 ``unknown ≠ 0`` 同一条尺子——
"没写"不等于"没要求"。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

SCHEMA = "trace.case/1"

#: 仓库根（``trace/service/tracelab/case.py`` → ``trace``）
REPO_ROOT = Path(__file__).resolve().parents[2]

#: case 名要能安全地进文件名 / run_id
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")

#: 步数上限：再多就不是"最小运行器"，而是在跑 agent 循环
MAX_STEPS_LIMIT = 32

TOP_KEYS = {"schema", "name", "note", "prompt", "allow_write",
            "max_steps", "timeout_s", "expect"}
EXPECT_KEYS = {"exit", "tool", "json", "report"}

#: matcher 允许的运算符。`eq` / `one_of` 是封闭比较，不能和别的混写；
#: `tol` 必须带 `target`（"2% 以内"没有参照物就不是判据）。
MATCH_OPS = {"eq", "tol", "target", "min", "max", "one_of", "not_null"}


class CaseError(ValueError):
    """用例文件非法。走 CLI 时按参数错误处理（exit 2）。"""


def _fail(msg: str) -> None:
    raise CaseError(msg)


def normalize(data: dict) -> dict:
    """校验并补齐默认值，返回**新的**规范化 dict（不保留未知字段）。"""
    if not isinstance(data, dict):
        _fail("用例必须是 JSON 对象")

    extra = sorted(set(data) - TOP_KEYS)
    if extra:
        _fail(f"未知顶层字段 {extra}；允许 {sorted(TOP_KEYS)}")

    if data.get("schema") != SCHEMA:
        _fail(f"schema 应为 {SCHEMA!r}，实际 {data.get('schema')!r}")

    name = data.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        _fail(f"name 非法：{name!r}（要求 [a-z][a-z0-9_]*）")

    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        _fail("prompt 必须是非空字符串")

    note = data.get("note", "")
    if not isinstance(note, str):
        _fail("note 必须是字符串")

    allow_write = data.get("allow_write", False)
    if not isinstance(allow_write, bool):
        _fail("allow_write 必须是布尔值")

    max_steps = data.get("max_steps", 8)
    if isinstance(max_steps, bool) or not isinstance(max_steps, int):
        _fail("max_steps 必须是整数")
    if not 1 <= max_steps <= MAX_STEPS_LIMIT:
        _fail(f"max_steps 必须在 1..{MAX_STEPS_LIMIT} 之间，实际 {max_steps}")

    timeout_s = data.get("timeout_s", 120)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
        _fail("timeout_s 必须是数字")
    if not 0 < float(timeout_s) <= 3600:
        _fail(f"timeout_s 必须在 (0, 3600] 秒之间，实际 {timeout_s}")

    expect = data.get("expect")
    if not isinstance(expect, dict):
        _fail("expect 必须是对象")

    return {
        "schema": SCHEMA,
        "name": name,
        "note": note,
        "prompt": prompt,
        "allow_write": allow_write,
        "max_steps": max_steps,
        "timeout_s": float(timeout_s),
        "expect": _normalize_expect(expect),
    }


def _normalize_expect(expect: dict) -> dict:
    extra = sorted(set(expect) - EXPECT_KEYS)
    if extra:
        _fail(f"expect 未知字段 {extra}；允许 {sorted(EXPECT_KEYS)}")

    code = expect.get("exit", 0)
    if isinstance(code, bool) or not isinstance(code, int):
        _fail("expect.exit 必须是整数")

    tool = expect.get("tool")
    if tool is not None and (not isinstance(tool, str) or not tool):
        _fail("expect.tool 必须是非空字符串")

    checks = expect.get("json", {})
    if not isinstance(checks, dict):
        _fail("expect.json 必须是 {路径: matcher} 对象")
    normalized_json = {}
    for path, matcher in checks.items():
        if not isinstance(path, str) or not _valid_path(path):
            _fail(f"expect.json 的路径非法：{path!r}")
        normalized_json[path] = _normalize_matcher(path, matcher)

    out = {"exit": code, "json": normalized_json}
    if tool is not None:
        out["tool"] = tool

    report = expect.get("report")
    if report is not None:
        if not isinstance(report, dict) or set(report) != {"sections"}:
            _fail("expect.report 必须是 {\"sections\": [标题, ...]}")
        sections = report["sections"]
        if not isinstance(sections, list) or not sections \
                or not all(isinstance(s, str) and s for s in sections):
            _fail("expect.report.sections 必须是非空字符串数组")
        out["report"] = {"sections": list(sections)}

    return out


def _valid_path(path: str) -> bool:
    if not path or path.startswith(".") or path.endswith("."):
        return False
    return all(part for part in path.split("."))


def _normalize_matcher(path: str, matcher) -> dict:
    if not isinstance(matcher, dict) or not matcher:
        _fail(f"expect.json[{path!r}] 必须是非空 matcher 对象")
    extra = sorted(set(matcher) - MATCH_OPS)
    if extra:
        _fail(f"expect.json[{path!r}] 未知 matcher 字段 {extra}；"
              f"允许 {sorted(MATCH_OPS)}")

    ops = set(matcher)
    if "eq" in ops and ops != {"eq"}:
        _fail(f"expect.json[{path!r}]: eq 不能与其他条件混写")
    if "one_of" in ops and ops != {"one_of"}:
        _fail(f"expect.json[{path!r}]: one_of 不能与其他条件混写")

    out = dict(matcher)
    if "tol" in out:
        tol = out["tol"]
        if isinstance(tol, bool) or not isinstance(tol, (int, float)) or tol <= 0:
            _fail(f"expect.json[{path!r}].tol 必须是正数")
        if "target" not in out:
            _fail(f"expect.json[{path!r}]: tol 必须同时给 target（相对谁算差）")
    if "target" in out:
        target = out["target"]
        if isinstance(target, bool) or not isinstance(target, (int, float)):
            _fail(f"expect.json[{path!r}].target 必须是数字")
        if "tol" not in out:
            _fail(f"expect.json[{path!r}]: target 只用于 tol，请同时给 tol")
    for op in ("min", "max"):
        if op in out and (isinstance(out[op], bool)
                          or not isinstance(out[op], (int, float))):
            _fail(f"expect.json[{path!r}].{op} 必须是数字")
    if "min" in out and "max" in out and out["min"] > out["max"]:
        _fail(f"expect.json[{path!r}]: min > max")
    if "one_of" in out:
        if not isinstance(out["one_of"], list) or not out["one_of"]:
            _fail(f"expect.json[{path!r}].one_of 必须是非空数组")
    if "not_null" in out and not isinstance(out["not_null"], bool):
        _fail(f"expect.json[{path!r}].not_null 必须是布尔值")
    return out


def load(path: Path | str) -> dict:
    """读并校验一个用例文件；返回规范化后的 dict。"""
    file = Path(path)
    if not file.is_file():
        _fail(f"用例文件不存在：{file}")
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        _fail(f"用例不是合法 JSON：{file}（{exc}）")
    return normalize(data)


def canonical(case: dict) -> str:
    """规范化 JSON：排序键、紧凑分隔符、保留中文。"""
    return json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256(case: dict) -> str:
    """用例指纹（十六进制）。语义相同 → hash 相同；改一处期望值 → 变。"""
    return hashlib.sha256(canonical(case).encode("utf-8")).hexdigest()


def display_path(path: Path | str) -> str:
    """记录里用的路径：仓库内给相对路径，仓库外给绝对路径。"""
    file = Path(path).resolve()
    try:
        return str(file.relative_to(REPO_ROOT))
    except ValueError:
        return str(file)
