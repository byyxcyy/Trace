"""批 E · E1：stub 运行器与 ``trace.run/1`` 记录。

测的是**闭环与边界**，不是数值：

1. stub 的固定 ``tool_calls`` 必须走真实 CLI 子进程，record 逐字段可断言；
2. 判据只看目标工具的最后一次调用：值不对 → fail，没调工具 → skip，
   调了别的工具 → fail，写画布没声明 → 当一步拒绝记录下来；
3. record 不含 key、不含完整响应、不落 ``out/``；
4. 真机传输不在 E1：没有 ``--stub`` 就明确报"E2 才接"，不偷偷联网。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from tracelab import case, cli, mcp, model, runner

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "model" / "cases"
STUBS = ROOT / "model" / "stubs"
SENTINEL = "sk-SENTINEL-0123456789abcdef"


# --------------------------------------------------------------------------
# 构造 stub / 跑 case
# --------------------------------------------------------------------------

def _call(name: str, args: dict, call_id: str = "call_1") -> dict:
    return {"id": call_id, "type": "function",
            "function": {"name": name,
                         "arguments": json.dumps(args, ensure_ascii=False)}}


def _final(content: str = "已完成，数值见工具返回。", model: str | None = "stub-1",
           usage: dict | None = None) -> dict:
    resp = {"finish_reason": "stop",
            "message": {"role": "assistant", "content": content}}
    if model is not None:
        resp["model"] = model
    if usage is not None:
        resp["usage"] = usage
    return resp


def _turn(calls: list[dict], model: str | None = "stub-1",
          usage: dict | None = None) -> dict:
    resp = {"finish_reason": "tool_calls",
            "message": {"role": "assistant", "content": None,
                        "tool_calls": calls}}
    if model is not None:
        resp["model"] = model
    if usage is not None:
        resp["usage"] = usage
    return resp


def _stub(responses: list[dict], model: str = "stub-1") -> dict:
    return {"schema": "trace.stub/1", "model": model, "responses": responses}


def _write_stub(tmp: Path, data: dict) -> Path:
    path = tmp / "stub.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _write_case(tmp: Path, data: dict) -> Path:
    path = tmp / "case.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _raw_case(name: str = "rc_lpf_1k") -> dict:
    return json.loads((CASES / f"{name}.json").read_text(encoding="utf-8"))


def _direct(case_file: Path, stub_file: Path, tmp: Path, *,
            max_steps: int | None = None) -> tuple[dict, str]:
    spec = case.load(case_file)
    transport = runner.StubTransport(stub_file)
    return runner.run_case(
        spec, case_file=case_file, provider=runner.STUB_PROVIDER,
        model_id="stub-1", transport=transport, record_root=tmp,
        max_steps=max_steps)


def _run_shipped(name: str, tmp: Path) -> tuple[dict, str]:
    return _direct(CASES / f"{name}.json", STUBS / f"{name}.json", tmp)


def _cli(argv: list[str], env: dict | None = None) -> tuple[int, str, str]:
    out, err = StringIO(), StringIO()
    with mock.patch.dict(os.environ, env or {}, clear=False):
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


def _records(tmp: Path) -> list[Path]:
    return sorted(Path(tmp).rglob("*.json"))


def _only_record(tmp: Path) -> tuple[dict, Path]:
    files = _records(tmp)
    assert len(files) == 1, files
    return json.loads(files[0].read_text(encoding="utf-8")), files[0]


# --------------------------------------------------------------------------
# record 形状
# --------------------------------------------------------------------------

class RecordShapeTest(unittest.TestCase):
    def test_rc_record_is_field_by_field_assertable(self):
        with tempfile.TemporaryDirectory() as d:
            record, path = _run_shipped("rc_lpf_1k", Path(d))
            on_disk = json.loads(Path(path).read_text(encoding="utf-8"))

        self.assertEqual(record["schema"], "trace.run/1")
        self.assertRegex(record["run_id"],
                         r"^\d{8}T\d{6}Z-rc_lpf_1k-[0-9a-f]{4}$")
        self.assertEqual(record["case"], {
            "name": "rc_lpf_1k",
            "file": "model/cases/rc_lpf_1k.json",
            "sha256": case.sha256(case.load(CASES / "rc_lpf_1k.json")),
        })
        self.assertEqual(record["provider"], {
            "id": "stub", "protocol": "stub", "base_url": "local://stub"})
        self.assertEqual(record["model"], {
            "id": "stub-1", "version_reported": "stub-1",
            "source": "response.model"})

        self.assertEqual(len(record["steps"]), 1)
        step = record["steps"][0]
        self.assertEqual(set(step), {"n", "tool", "args", "exit",
                                     "result_sha256", "ms"})
        self.assertEqual(step["n"], 1)
        self.assertEqual(step["tool"], "solve_rc_lpf")
        self.assertEqual(step["args"], {"fc": 1000, "rs": 100, "rl": 1000000})
        self.assertEqual(step["exit"], 0)
        self.assertRegex(step["result_sha256"], r"^[0-9a-f]{64}$")
        self.assertGreaterEqual(step["ms"], 0)

        self.assertEqual(record["artifacts"], [])
        self.assertEqual(record["verdict"]["status"], "pass")
        self.assertEqual(record["verdict"]["reasons"], [])
        self.assertTrue(record["verdict"]["criteria"])
        self.assertIn("✓ exit == 0", record["verdict"]["criteria"])

        self.assertLessEqual(len(record["response"]["excerpt"]), 2000)
        self.assertRegex(record["response"]["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(record["usage"],
                         {"prompt_tokens": 440, "completion_tokens": 44,
                          "reported": True})
        self.assertEqual(record["trace_version"], cli.__version__)
        self.assertRegex(record["started_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

        self.assertEqual(on_disk, record)

    def test_record_lands_under_model_runs_not_out(self):
        with tempfile.TemporaryDirectory() as d:
            _, path = _run_shipped("rc_lpf_1k", Path(d))
            self.assertEqual(Path(path).parent.name, "stub")
            self.assertNotIn("out/", Path(path).as_posix())

        default = runner.resolve_record_path("stub", "x")
        self.assertEqual(default,
                         ROOT / "model" / "runs" / "stub" / "x.json")

    def test_divider_record_binds_real_part(self):
        with tempfile.TemporaryDirectory() as d:
            record, _ = _run_shipped("divider_5v_3v3", Path(d))
        self.assertEqual(record["verdict"]["status"], "pass")
        args = record["steps"][0]["args"]
        self.assertEqual(args["r1_part"], "C23162")
        self.assertEqual(record["steps"][0]["tool"], "solve_divider")

    def test_ldo_record_keeps_not_evaluated_null(self):
        with tempfile.TemporaryDirectory() as d:
            record, _ = _run_shipped("ldo_windows", Path(d))
        criteria = "\n".join(record["verdict"]["criteria"])
        self.assertEqual(record["verdict"]["status"], "pass")
        self.assertIn("stability: not_evaluated == not_evaluated", criteria)
        self.assertIn("esr_ohm: null == null", criteria)

    def test_response_excerpt_is_capped_and_hashed_in_full(self):
        long_text = "x" * 3000
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([_final(long_text)]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
        self.assertEqual(len(record["response"]["excerpt"]), 2000)
        self.assertEqual(record["response"]["sha256"],
                         hashlib.sha256(long_text.encode()).hexdigest())

    def test_usage_sums_turns_and_reports_absence(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("solve_rc_lpf", {"fc": 1000, "rs": 100,
                                               "rl": 1000000})],
                      usage={"prompt_tokens": 10, "completion_tokens": 2}),
                _final(usage={"prompt_tokens": 20, "completion_tokens": 3}),
            ]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
        self.assertEqual(record["usage"],
                         {"prompt_tokens": 30, "completion_tokens": 5,
                          "reported": True})

        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("solve_rc_lpf", {"fc": 1000, "rs": 100,
                                               "rl": 1000000})]),
                _final(),
            ]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
        self.assertEqual(record["usage"],
                         {"prompt_tokens": 0, "completion_tokens": 0,
                          "reported": False})

    def test_version_reported_is_null_when_response_omits_model(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("solve_rc_lpf", {"fc": 1000, "rs": 100,
                                               "rl": 1000000})], model=None),
                _final(model=None),
            ]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
        self.assertEqual(record["model"]["version_reported"], None)
        self.assertEqual(record["model"]["id"], "stub-1")

    def test_step_result_hash_comes_from_the_real_tool_result(self):
        with tempfile.TemporaryDirectory() as d:
            record, _ = _run_shipped("rc_lpf_1k", Path(d))
        step = record["steps"][0]
        payload = mcp.execute_tool(step["tool"], step["args"])
        self.assertEqual(step["result_sha256"],
                         runner._hash_json(payload["data"]))

    def test_two_runs_have_same_evidence_but_different_run_ids(self):
        with tempfile.TemporaryDirectory() as d:
            a, _ = _run_shipped("rc_lpf_1k", Path(d))
        with tempfile.TemporaryDirectory() as d:
            b, _ = _run_shipped("rc_lpf_1k", Path(d))
        self.assertNotEqual(a["run_id"], b["run_id"])
        self.assertEqual(a["steps"][0]["result_sha256"],
                         b["steps"][0]["result_sha256"])
        self.assertEqual(a["response"]["sha256"], b["response"]["sha256"])
        self.assertEqual(a["case"]["sha256"], b["case"]["sha256"])


# --------------------------------------------------------------------------
# 判据
# --------------------------------------------------------------------------

class VerdictTest(unittest.TestCase):
    def test_no_tool_call_is_skip_not_fail(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([_final("我没有调工具，直接回答。")]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
            code, out, err = _cli(["run", "--case", str(CASES / "rc_lpf_1k.json"),
                                   "--stub", str(stub), "--record-dir", d])
        self.assertEqual(record["verdict"]["status"], "skip")
        self.assertEqual(record["steps"], [])
        self.assertEqual(code, 0)
        self.assertIn("不可评估", out)
        self.assertIn("没有调用任何工具", err)

    def test_wrong_target_tool_is_fail(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("params_esr", {"lcsc": "C19702"})]),
                _final(),
            ]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
        self.assertEqual(record["verdict"]["status"], "fail")
        self.assertIn("没有调用目标工具 solve_rc_lpf",
                      "\n".join(record["verdict"]["reasons"]))

    def test_wrong_value_is_fail(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("solve_rc_lpf", {"fc": 2000, "rs": 100,
                                               "rl": 1000000})]),
                _final(),
            ]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
        self.assertEqual(record["verdict"]["status"], "fail")
        reasons = "\n".join(record["verdict"]["reasons"])
        self.assertIn("fc_actual_hz", reasons)
        self.assertIn("fc_target_hz", reasons)

    def test_ldo_windows_fail_when_esr_is_evaluable(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("solve_ldo_stability",
                             {"part": "C2867572", "vin": 5, "iout": 0.5,
                              "ta": 25, "cout_part": "C15850",
                              "esr_freq": 100000})]),
                _final(),
            ]))
            record, _ = _direct(CASES / "ldo_windows.json", stub, tmp)
        self.assertEqual(record["verdict"]["status"], "fail")
        self.assertIn("esr_status", "\n".join(record["verdict"]["reasons"]))

    def test_max_steps_without_stop_is_fail(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("solve_rc_lpf", {"fc": 1000, "rs": 100,
                                               "rl": 1000000},
                             "call_1")]),
                _turn([_call("solve_rc_lpf", {"fc": 1000, "rs": 100,
                                               "rl": 1000000},
                             "call_2")]),
            ]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp,
                                max_steps=1)
        self.assertEqual(record["verdict"]["status"], "fail")
        self.assertIn("max_steps=1", "\n".join(record["verdict"]["reasons"]))
        self.assertEqual(len(record["steps"]), 1)

    def test_layout_apply_without_allow_write_is_refused(self):
        raw = _raw_case()
        raw["name"] = "layout_probe"
        raw["expect"] = {"exit": 0, "tool": "layout_rc_lpf"}
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            case_file = _write_case(tmp, raw)
            stub = _write_stub(tmp, _stub([
                _turn([_call("layout_rc_lpf",
                             {"fc": 1000, "rs": 100, "rl": 1000000,
                              "page": "P1", "apply": True})]),
                _final(),
            ]))
            record, _ = _direct(case_file, stub, tmp)
        step = record["steps"][0]
        self.assertTrue(step.get("refused"))
        self.assertEqual(step["exit"], 3)
        self.assertIn("allow_write", step["error"])
        self.assertEqual(record["verdict"]["status"], "fail")

    def test_unknown_tool_and_bad_arguments_are_recorded(self):
        cases = [
            ("nope_tool", {"x": 1}, "未知工具"),
            ("solve_rc_lpf", {"fc": 1000, "bogus": 1}, "不认识的参数"),
        ]
        for tool, args, needle in cases:
            with self.subTest(tool=tool):
                with tempfile.TemporaryDirectory() as d:
                    tmp = Path(d)
                    stub = _write_stub(tmp, _stub([
                        _turn([_call(tool, args)]), _final()]))
                    record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
                step = record["steps"][0]
                self.assertEqual(step["exit"], 3)
                self.assertIn(needle, step["error"])
                self.assertEqual(record["verdict"]["status"], "fail")

    def test_non_json_arguments_are_a_step_error(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            call = {"id": "c1", "type": "function",
                    "function": {"name": "solve_rc_lpf",
                                 "arguments": "{not json"}}
            stub = _write_stub(tmp, _stub([_turn([call]), _final()]))
            record, _ = _direct(CASES / "rc_lpf_1k.json", stub, tmp)
        step = record["steps"][0]
        self.assertEqual(step["exit"], 3)
        self.assertEqual(step["args"], {})
        self.assertIn("JSON 对象", step["error"])

    def test_min_max_and_one_of_matchers(self):
        self.assertEqual(runner._match(5, {"min": 1, "max": 10}), (True, "5 ≥ 1；5 ≤ 10"))
        self.assertEqual(runner._match(11, {"min": 1, "max": 10})[0], False)
        self.assertEqual(runner._match("a", {"one_of": ["a", "b"]})[0], True)
        self.assertEqual(runner._match(True, {"eq": 1})[0], False)


# --------------------------------------------------------------------------
# 密钥边界
# --------------------------------------------------------------------------

class SecurityTest(unittest.TestCase):
    def test_record_and_outputs_never_contain_sentinel_key(self):
        env = {"TRACE_KEY_DEEPSEEK": SENTINEL, "TRACE_MODEL_KEY": SENTINEL,
               "TRACE_KEY_STUB": SENTINEL}
        with tempfile.TemporaryDirectory() as d:
            code, out, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--stub", str(STUBS / "rc_lpf_1k.json"),
                 "--record-dir", d, "--json"], env=env)
            files = _records(Path(d))
            self.assertEqual(len(files), 1)
            record_text = files[0].read_text(encoding="utf-8")
        self.assertEqual(code, 0)
        self.assertNotIn(SENTINEL, out + err + record_text)
        self.assertNotIn("api_key", record_text)

    def test_dry_run_never_contains_the_key(self):
        env = {"TRACE_KEY_DEEPSEEK": SENTINEL, "TRACE_MODEL_KEY": SENTINEL}
        with tempfile.TemporaryDirectory() as d:
            code, out, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--provider", "deepseek", "--model", "deepseek-chat",
                 "--dry-run", "--json", "--record-dir", d], env=env)
            self.assertEqual(_records(Path(d)), [])
        self.assertEqual(code, 0)
        self.assertNotIn(SENTINEL, out + err)
        self.assertIn("https://api.deepseek.com/v1/chat/completions", out)

    def test_stub_is_not_in_the_provider_registry(self):
        providers = model.load_providers()
        self.assertEqual(len(providers), 7)
        self.assertNotIn("stub", providers)
        with mock.patch.dict(os.environ, {}, clear=True):
            code, out, _ = _cli(["model", "list"])
        self.assertEqual(code, 0)
        self.assertNotIn("stub", out)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

class RunCliTest(unittest.TestCase):
    def test_json_output_matches_the_record_file(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--stub", str(STUBS / "rc_lpf_1k.json"),
                 "--record-dir", d, "--json"])
            record, path = _only_record(Path(d))
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(json.loads(out), record)
        self.assertEqual(record["verdict"]["status"], "pass")

    def test_human_output_names_case_steps_and_record(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--stub", str(STUBS / "rc_lpf_1k.json"),
                 "--record-dir", d])
        self.assertEqual(code, 0)
        self.assertIn("case     rc_lpf_1k", out)
        self.assertIn("step 1  solve_rc_lpf  exit 0", out)
        self.assertIn("判据 ✅ 通过", out)
        self.assertIn("record ", out)
        self.assertEqual(err, "")

    def test_fail_exits_two_and_still_writes_record(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("solve_rc_lpf", {"fc": 2000, "rs": 100,
                                               "rl": 1000000})]),
                _final()]))
            code, out, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--stub", str(stub), "--record-dir", str(tmp / "runs")])
            record, _ = _only_record(tmp / "runs")
        self.assertEqual(code, 2)
        self.assertIn("判据 ❌ 不通过", out)
        self.assertIn("fc_actual_hz", err)
        self.assertEqual(record["verdict"]["status"], "fail")

    def test_skip_exits_zero(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([_final("纯文本回答")]))
            code, out, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--stub", str(stub), "--record-dir", str(tmp / "runs")])
        self.assertEqual(code, 0)
        self.assertIn("判据 — 不可评估", out)
        self.assertIn("没有调用任何工具", err)

    def test_dry_run_prints_request_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            code, out, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--provider", "deepseek", "--model", "deepseek-chat",
                 "--dry-run", "--record-dir", str(tmp)])
            self.assertEqual(_records(tmp), [])
        self.assertEqual(code, 0)
        request = json.loads(out)
        self.assertEqual(request["model"], "deepseek-chat")
        self.assertEqual(request["messages"][1]["content"],
                         case.load(CASES / "rc_lpf_1k.json")["prompt"])
        self.assertEqual(request["tool_count"], 15)
        self.assertIn("solve_rc_lpf", request["tools"])
        self.assertEqual(request["max_steps"], 8)
        self.assertEqual(request["timeout_s"], 120.0)
        self.assertIn("dry-run", err)

    def test_dry_run_does_not_need_a_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, _, _ = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--provider", "deepseek", "--model", "deepseek-chat",
                 "--dry-run"])
        self.assertEqual(code, 0)

    def test_missing_provider_and_model_are_exit_three(self):
        for argv in (
            ["run", "--case", str(CASES / "rc_lpf_1k.json")],
            ["run", "--case", str(CASES / "rc_lpf_1k.json"),
             "--provider", "deepseek"],
        ):
            with self.subTest(argv=argv):
                code, _, err = _cli(argv)
                self.assertEqual(code, 3)
                needle = "--model" if "--provider" in argv else "--provider"
                self.assertIn(needle, err)

    def test_stub_with_real_provider_is_refused(self):
        code, _, err = _cli(
            ["run", "--case", str(CASES / "rc_lpf_1k.json"),
             "--stub", str(STUBS / "rc_lpf_1k.json"),
             "--provider", "deepseek", "--model", "deepseek-chat"])
        self.assertEqual(code, 3)
        self.assertIn("本地回放", err)

    def test_explicit_record_path(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "nested" / "record.json"
            code, _, _ = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--stub", str(STUBS / "rc_lpf_1k.json"),
                 "--record", str(target)])
            self.assertEqual(code, 0)
            self.assertTrue(target.is_file())
            self.assertEqual(json.loads(target.read_text())["schema"],
                             "trace.run/1")

    def test_record_and_record_dir_together_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            code, _, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--stub", str(STUBS / "rc_lpf_1k.json"),
                 "--record-dir", d, "--record", str(Path(d) / "x.json")])
        self.assertEqual(code, 2)
        self.assertIn("只能给一个", err)

    def test_out_directory_is_refused(self):
        out = ROOT / "out" / "e1-refused"
        code, _, err = _cli(
            ["run", "--case", str(CASES / "rc_lpf_1k.json"),
             "--stub", str(STUBS / "rc_lpf_1k.json"),
             "--record-dir", str(out)])
        self.assertEqual(code, 2)
        self.assertIn("out/", err)
        self.assertFalse(list(out.rglob("*.json")))

    def test_bad_limits_are_exit_three(self):
        for argv in (["--max-steps", "0"], ["--max-steps", "33"],
                     ["--timeout", "0"]):
            with self.subTest(argv=argv):
                code, _, err = _cli(
                    ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                     "--stub", str(STUBS / "rc_lpf_1k.json")] + argv)
                self.assertEqual(code, 3)
                self.assertTrue("max_steps" in err or "timeout" in err)

    def test_unknown_provider_is_exit_two(self):
        code, _, err = _cli(
            ["run", "--case", str(CASES / "rc_lpf_1k.json"),
             "--provider", "nope", "--model", "x"])
        self.assertEqual(code, 2)
        self.assertIn("未知 provider", err)

    def test_bad_case_is_exit_two(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bad.json"
            path.write_text('{"schema": "trace.case/2"}', encoding="utf-8")
            code, _, err = _cli(["run", "--case", str(path),
                                 "--stub", str(STUBS / "rc_lpf_1k.json")])
        self.assertEqual(code, 2)
        self.assertIn("用例错误", err)

    def test_exhausted_stub_is_exit_three(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            stub = _write_stub(tmp, _stub([
                _turn([_call("solve_rc_lpf", {"fc": 1000, "rs": 100,
                                               "rl": 1000000})])]))
            code, _, err = _cli(
                ["run", "--case", str(CASES / "rc_lpf_1k.json"),
                 "--stub", str(stub), "--record-dir", str(tmp / "runs")])
        self.assertEqual(code, 3)
        self.assertIn("响应已用完", err)


# --------------------------------------------------------------------------
# stub 文件本身
# --------------------------------------------------------------------------

class StubValidationTest(unittest.TestCase):
    def _assert_bad(self, data, needle: str):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(runner.StubError) as ctx:
                runner.StubTransport(_write_stub(Path(d), data))
        self.assertIn(needle, str(ctx.exception))

    def test_missing_and_bad_json(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(runner.StubError):
                runner.StubTransport(Path(d) / "nope.json")
            bad = Path(d) / "bad.json"
            bad.write_text("{", encoding="utf-8")
            with self.assertRaises(runner.StubError) as ctx:
                runner.StubTransport(bad)
            self.assertIn("合法 JSON", str(ctx.exception))

    def test_schema_and_empty_responses(self):
        self._assert_bad({"schema": "trace.stub/2", "responses": []}, "schema")
        self._assert_bad({"schema": "trace.stub/1", "responses": []}, "responses")

    def test_message_shape(self):
        self._assert_bad(_stub([{}]), "message")
        self._assert_bad(_stub([{"message": {"role": "user",
                                             "content": "x"}}]), "role")
        self._assert_bad(_stub([{"message": {"role": "assistant"}}]),
                         "content")
        self._assert_bad(_stub([{"message": {"role": "assistant",
                                             "content": None,
                                             "tool_calls": []}}]),
                         "tool_calls")

    def test_tool_call_shape(self):
        bad_calls = [
            ({"type": "function", "function": {"name": "x",
                                               "arguments": "{}"}}, ".id"),
            ({"id": "c", "type": "other",
              "function": {"name": "x", "arguments": "{}"}}, ".type"),
            ({"id": "c", "type": "function"}, ".function"),
            ({"id": "c", "type": "function",
              "function": {"arguments": "{}"}}, "name"),
            ({"id": "c", "type": "function",
              "function": {"name": "x", "arguments": 1}}, "arguments"),
        ]
        for call, needle in bad_calls:
            with self.subTest(needle=needle):
                self._assert_bad(_stub([{"message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [call]}}]), needle)


# --------------------------------------------------------------------------
# 随仓库提交的 E1 证据
# --------------------------------------------------------------------------

class CommittedRecordsTest(unittest.TestCase):
    def test_three_stub_records_are_committable_evidence(self):
        runs = sorted((ROOT / "model" / "runs" / "stub").glob("*.json"))
        self.assertGreaterEqual(len(runs), 3)
        names = set()
        for file in runs:
            with self.subTest(record=file.name):
                rec = json.loads(file.read_text(encoding="utf-8"))
                self.assertEqual(rec["schema"], "trace.run/1")
                self.assertEqual(rec["provider"]["id"], "stub")
                self.assertEqual(rec["verdict"]["status"], "pass")
                self.assertEqual(rec["trace_version"], cli.__version__)
                self.assertEqual(rec["case"]["sha256"],
                                 case.sha256(case.load(ROOT / rec["case"]["file"])))
                names.add(rec["case"]["name"])
        self.assertEqual(names, {"rc_lpf_1k", "divider_5v_3v3", "ldo_windows"})


if __name__ == "__main__":
    unittest.main()
