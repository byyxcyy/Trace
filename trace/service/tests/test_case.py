"""批 E · E1：``trace.case/1`` 用例格式。

钉住三件事：

1. schema 严格：未知字段、空 prompt、非法 matcher 都立即失败（不猜默认值）；
2. ``sha256`` 是语义指纹：缩进 / 键序 / 显式写默认值都不改变 hash，
   改 prompt 或期望值才改变——矩阵的"同一组样例"靠它；
3. 三条随仓库发布的用例都能通过校验，且都是只读。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tracelab import case

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "model" / "cases"


def _raw(name: str = "rc_lpf_1k") -> dict:
    return json.loads((CASES / f"{name}.json").read_text(encoding="utf-8"))


def _normalized(name: str = "rc_lpf_1k") -> dict:
    return case.load(CASES / f"{name}.json")


def _write(tmp: Path, data) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    path = tmp / "case.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


class ShippedCasesTest(unittest.TestCase):
    def test_three_readonly_cases_load(self):
        expected = {
            "rc_lpf_1k": "solve_rc_lpf",
            "divider_5v_3v3": "solve_divider",
            "ldo_windows": "solve_ldo_stability",
        }
        files = sorted(CASES.glob("*.json"))
        self.assertEqual([f.stem for f in files], sorted(expected))
        for file in files:
            with self.subTest(case=file.stem):
                loaded = case.load(file)
                self.assertEqual(loaded["schema"], case.SCHEMA)
                self.assertEqual(loaded["name"], file.stem)
                self.assertFalse(loaded["allow_write"])
                self.assertEqual(loaded["expect"]["tool"], expected[file.stem])
                self.assertTrue(loaded["prompt"].strip())
                self.assertGreaterEqual(loaded["max_steps"], 1)
                self.assertGreater(loaded["timeout_s"], 0)

    def test_defaults_are_filled_explicitly(self):
        loaded = _normalized()
        self.assertIn("allow_write", loaded)
        self.assertIn("max_steps", loaded)
        self.assertIn("timeout_s", loaded)
        self.assertIn("json", loaded["expect"])

    def test_hash_is_64_hex_and_stable(self):
        loaded = _normalized()
        digest = case.sha256(loaded)
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertEqual(digest, case.sha256(case.load(CASES / "rc_lpf_1k.json")))

    def test_committed_records_point_at_current_hashes(self):
        # 记录是 E1 的证据；用例改了却忘了重跑，这里会先报出来
        runs = sorted((ROOT / "model" / "runs" / "stub").glob("*.json"))
        # 允许本地再跑出额外记录；只要求三条用例各有一条可对照的证据
        self.assertGreaterEqual(len(runs), 3,
                                "E1 应有三条 stub 记录（model/runs/stub）")
        by_name = {}
        for file in runs:
            rec = json.loads(file.read_text(encoding="utf-8"))
            by_name[rec["case"]["name"]] = rec
        self.assertEqual(set(by_name), {f.stem for f in CASES.glob("*.json")})
        for file in CASES.glob("*.json"):
            with self.subTest(case=file.stem):
                loaded = case.load(file)
                rec = by_name[file.stem]
                self.assertEqual(rec["case"]["sha256"], case.sha256(loaded))


class HashStabilityTest(unittest.TestCase):
    def test_formatting_and_key_order_do_not_change_hash(self):
        raw = _raw()
        with tempfile.TemporaryDirectory() as d:
            pretty = Path(d) / "pretty.json"
            pretty.write_text(json.dumps(raw, ensure_ascii=False, indent=4,
                                         sort_keys=False), encoding="utf-8")
            shuffled = Path(d) / "shuffled.json"
            shuffled.write_text(json.dumps(dict(reversed(list(raw.items()))),
                                           ensure_ascii=False, indent=1),
                                encoding="utf-8")
            self.assertEqual(case.sha256(case.load(pretty)),
                             case.sha256(case.load(shuffled)))

    def test_explicit_defaults_do_not_change_hash(self):
        raw = _raw()
        minimal = {k: v for k, v in raw.items()
                   if k not in ("allow_write", "max_steps", "timeout_s", "note")}
        explicit = dict(raw, allow_write=False, max_steps=8, timeout_s=120,
                        note="")
        with tempfile.TemporaryDirectory() as d:
            a = _write(Path(d) / "a", minimal)
            b = _write(Path(d) / "b", explicit)
            self.assertEqual(case.sha256(case.load(a)), case.sha256(case.load(b)))

    def test_path_does_not_change_hash(self):
        raw = _raw()
        with tempfile.TemporaryDirectory() as d:
            other = _write(Path(d), raw)
            self.assertEqual(case.sha256(case.load(CASES / "rc_lpf_1k.json")),
                             case.sha256(case.load(other)))

    def test_prompt_and_expectation_changes_do_change_hash(self):
        raw = _raw()
        base = case.sha256(case.normalize(raw))
        changed_prompt = dict(raw, prompt=raw["prompt"] + "（补充）")
        changed_expect = json.loads(json.dumps(raw))
        changed_expect["expect"]["json"]["fc_actual_hz"]["tol"] = 0.05
        self.assertNotEqual(base, case.sha256(case.normalize(changed_prompt)))
        self.assertNotEqual(base, case.sha256(case.normalize(changed_expect)))

    def test_canonical_is_sorted_and_compact(self):
        text = case.canonical(case.normalize(_raw()))
        self.assertNotIn("\n", text)
        self.assertNotIn(": ", text)
        self.assertLess(text.index('"allow_write"'), text.index('"expect"'))


class ValidationTest(unittest.TestCase):
    def _assert_bad(self, data, needle: str):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(case.CaseError) as ctx:
                case.load(_write(Path(d), data))
        self.assertIn(needle, str(ctx.exception))

    def test_schema_mismatch(self):
        self._assert_bad(dict(_raw(), schema="trace.case/2"), "schema")

    def test_bad_name(self):
        for name in ("", "Rc_lpf", "1rc", "rc-lpf", None):
            with self.subTest(name=name):
                self._assert_bad(dict(_raw(), name=name), "name")

    def test_empty_prompt(self):
        self._assert_bad(dict(_raw(), prompt="  "), "prompt")

    def test_allow_write_must_be_bool(self):
        self._assert_bad(dict(_raw(), allow_write="yes"), "allow_write")

    def test_max_steps_bounds_and_type(self):
        for value, needle in ((0, "max_steps"), (33, "max_steps"),
                              (True, "max_steps"), (2.5, "max_steps")):
            with self.subTest(value=value):
                self._assert_bad(dict(_raw(), max_steps=value), needle)

    def test_timeout_bounds_and_type(self):
        for value in (0, -1, 3601, True, "120"):
            with self.subTest(value=value):
                self._assert_bad(dict(_raw(), timeout_s=value), "timeout_s")

    def test_unknown_top_level_field(self):
        self._assert_bad(dict(_raw(), promt="typo"), "未知顶层字段")

    def test_unknown_expect_field(self):
        raw = _raw()
        raw["expect"]["reprot"] = {}
        self._assert_bad(raw, "expect 未知字段")

    def test_expect_must_be_object(self):
        self._assert_bad(dict(_raw(), expect=[]), "expect")

    def test_exit_must_be_int(self):
        raw = _raw()
        raw["expect"]["exit"] = "0"
        self._assert_bad(raw, "expect.exit")

    def test_tool_must_be_nonempty_string(self):
        raw = _raw()
        raw["expect"]["tool"] = ""
        self._assert_bad(raw, "expect.tool")

    def test_json_must_be_object(self):
        raw = _raw()
        raw["expect"]["json"] = []
        self._assert_bad(raw, "expect.json")

    def test_bad_paths(self):
        for path in ("", ".fc", "fc.", "a..b"):
            with self.subTest(path=path):
                raw = _raw()
                raw["expect"]["json"] = {path: {"eq": 1}}
                self._assert_bad(raw, "路径非法")

    def test_matcher_must_be_nonempty_object(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {}
        self._assert_bad(raw, "非空 matcher")

    def test_unknown_matcher_op(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {"approx": 1}
        self._assert_bad(raw, "未知 matcher 字段")

    def test_eq_cannot_mix(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {"eq": 1, "min": 0}
        self._assert_bad(raw, "eq 不能")

    def test_one_of_cannot_mix(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {"one_of": [1], "max": 2}
        self._assert_bad(raw, "one_of 不能")

    def test_tol_requires_target(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {"tol": 0.02}
        self._assert_bad(raw, "target")

    def test_target_requires_tol(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {"target": 1}
        self._assert_bad(raw, "target")

    def test_tol_must_be_positive_number(self):
        for value in (0, -0.1, True, "0.1"):
            with self.subTest(value=value):
                raw = _raw()
                raw["expect"]["json"]["fc_actual_hz"] = {"tol": value,
                                                        "target": 1}
                self._assert_bad(raw, "tol")

    def test_min_gt_max(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {"min": 2, "max": 1}
        self._assert_bad(raw, "min > max")

    def test_one_of_must_be_nonempty(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {"one_of": []}
        self._assert_bad(raw, "one_of")

    def test_not_null_must_be_bool(self):
        raw = _raw()
        raw["expect"]["json"]["fc_actual_hz"] = {"not_null": "yes"}
        self._assert_bad(raw, "not_null")

    def test_report_shape(self):
        for report in ({}, {"sections": []}, {"sections": [1]},
                       {"sections": ["x"], "extra": 1}, []):
            with self.subTest(report=report):
                raw = _raw()
                raw["expect"]["report"] = report
                self._assert_bad(raw, "report")

    def test_not_an_object(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "case.json"
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(case.CaseError):
                case.load(path)

    def test_missing_and_bad_json(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(case.CaseError) as ctx:
                case.load(Path(d) / "nope.json")
            self.assertIn("不存在", str(ctx.exception))
            bad = Path(d) / "bad.json"
            bad.write_text("{", encoding="utf-8")
            with self.assertRaises(case.CaseError) as ctx:
                case.load(bad)
            self.assertIn("合法 JSON", str(ctx.exception))


class DisplayPathTest(unittest.TestCase):
    def test_inside_repo_is_relative(self):
        self.assertEqual(case.display_path(CASES / "rc_lpf_1k.json"),
                         "model/cases/rc_lpf_1k.json")

    def test_outside_repo_is_absolute(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "case.json"
            path.write_text(json.dumps(_raw()), encoding="utf-8")
            self.assertEqual(case.display_path(path), str(path.resolve()))


if __name__ == "__main__":
    unittest.main()
