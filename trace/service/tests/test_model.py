"""批 E · E0：provider 注册表与密钥边界。

钉住三件事（ADR-045）：

1. 注册表非法立即失败——schema/id/protocol/base_url/key_env 五项都要查；
2. key 只从环境变量读，``TRACE_MODEL_KEY`` 能覆盖；
3. **密钥不出现在任何输出里**：list / show / check / --json 全链路用哨兵串 grep。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from tracelab import cli, model

SENTINEL = "sk-SENTINEL-0123456789abcdef"


def _write(tmp: Path, data: dict) -> Path:
    path = tmp / "models.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _min(**over) -> dict:
    providers = [{
        "id": "deepseek", "name": "DeepSeek", "protocol": "openai-chat",
        "base_url": "https://api.deepseek.com/v1", "key_env": ["TRACE_KEY_DEEPSEEK"],
    }]
    providers[0].update(over.pop("provider", {}))
    out = {"schema": model.SCHEMA, "providers": providers}
    out.update(over)
    return out


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


class RegistryTest(unittest.TestCase):
    def test_ships_seven_providers(self):
        providers = model.load_providers()
        self.assertEqual(list(providers), ["deepseek", "qwen", "glm", "moonshot",
                                          "doubao", "minimax", "openai"])
        for pid, p in providers.items():
            self.assertEqual(p["protocol"], "openai-chat")
            self.assertTrue(p["base_url"].startswith("https://"))
            self.assertTrue(p["key_env"])

    def test_schema_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            path = _write(Path(d), _min(schema="trace.providers/2"))
            with self.assertRaises(model.ModelError) as ctx:
                model.load_providers(path)
            self.assertIn("schema", str(ctx.exception))

    def test_duplicate_id(self):
        with tempfile.TemporaryDirectory() as d:
            data = _min()
            data["providers"].append(dict(data["providers"][0]))
            path = _write(Path(d), data)
            with self.assertRaises(model.ModelError) as ctx:
                model.load_providers(path)
            self.assertIn("重复", str(ctx.exception))

    def test_bad_id_protocol_and_url(self):
        cases = [({"id": "Bad-Id"}, "id 非法"),
                 ({"protocol": "anthropic"}, "protocol"),
                 ({"base_url": "ftp://x"}, "base_url"),
                 ({"key_env": []}, "key_env")]
        for over, needle in cases:
            with tempfile.TemporaryDirectory() as d:
                path = _write(Path(d), _min(provider=over))
                with self.assertRaises(model.ModelError) as ctx:
                    model.load_providers(path)
                self.assertIn(needle, str(ctx.exception))

    def test_missing_file_and_bad_json(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(model.ModelError):
                model.load_providers(Path(d) / "nope.json")
            bad = Path(d) / "bad.json"
            bad.write_text("{", encoding="utf-8")
            with self.assertRaises(model.ModelError):
                model.load_providers(bad)

    def test_unknown_provider_lists_alternatives(self):
        with self.assertRaises(model.ModelError) as ctx:
            model.get_provider("nope")
        self.assertIn("deepseek", str(ctx.exception))


class KeyResolutionTest(unittest.TestCase):
    def test_env_order_and_override(self):
        provider = model.get_provider("deepseek")
        self.assertEqual(model.resolve_key(provider, {}), (None, None))
        self.assertEqual(model.resolve_key(provider, {"TRACE_KEY_DEEPSEEK": "a"}),
                         ("a", "TRACE_KEY_DEEPSEEK"))
        self.assertEqual(model.resolve_key(provider, {"TRACE_MODEL_KEY": "b"}),
                         ("b", "TRACE_MODEL_KEY"))
        # 专用变量优先于统一覆盖
        self.assertEqual(
            model.resolve_key(provider, {"TRACE_KEY_DEEPSEEK": "a", "TRACE_MODEL_KEY": "b"}),
            ("a", "TRACE_KEY_DEEPSEEK"))

    def test_empty_value_counts_as_missing(self):
        provider = model.get_provider("deepseek")
        self.assertEqual(model.resolve_key(provider, {"TRACE_KEY_DEEPSEEK": ""}), (None, None))

    def test_check_never_contains_the_key(self):
        r = model.check("deepseek", env={"TRACE_KEY_DEEPSEEK": SENTINEL})
        self.assertTrue(r["configured"])
        self.assertEqual(r["source"], "TRACE_KEY_DEEPSEEK")
        self.assertNotIn(SENTINEL, json.dumps(r, ensure_ascii=False))

    def test_redact(self):
        self.assertEqual(model.redact(f"key={SENTINEL}", [SENTINEL]), "key=***")
        self.assertEqual(model.redact("short", ["abc"]), "short")


class SummaryTest(unittest.TestCase):
    """E0b：doctor --json 的 model 一节（只报事实，不猜、不回显）。"""

    def test_unconfigured_is_all_null(self):
        self.assertEqual(model.summary(env={}),
                         {"configured": False, "provider": None, "source": None})

    def test_first_specific_key_in_registry_order(self):
        # 两把 key 同时在时按注册表顺序取第一家（deepseek → qwen → …）
        s = model.summary(env={"TRACE_KEY_GLM": "g", "TRACE_KEY_QWEN": "q"})
        self.assertEqual(s, {"configured": True, "provider": "qwen",
                             "source": "TRACE_KEY_QWEN"})

    def test_override_has_no_provider(self):
        # TRACE_MODEL_KEY 不指定家：provider 由 trace run --provider 决定
        s = model.summary(env={"TRACE_MODEL_KEY": "k"})
        self.assertEqual(s, {"configured": True, "provider": None,
                             "source": model.KEY_OVERRIDE})

    def test_specific_key_beats_override(self):
        s = model.summary(env={"TRACE_KEY_GLM": "g", "TRACE_MODEL_KEY": "k"})
        self.assertEqual((s["provider"], s["source"]),
                         ("glm", "TRACE_KEY_GLM"))

    def test_empty_value_counts_as_missing(self):
        self.assertFalse(model.summary(env={"TRACE_KEY_DEEPSEEK": ""})["configured"])

    def test_broken_registry_is_three_nulls(self):
        with tempfile.TemporaryDirectory() as d:
            s = model.summary(env={"TRACE_KEY_DEEPSEEK": SENTINEL},
                              path=Path(d) / "nope.json")
        self.assertEqual(s, {"configured": False, "provider": None,
                             "source": None})

    def test_never_contains_the_key(self):
        s = model.summary(env={"TRACE_KEY_DEEPSEEK": SENTINEL})
        self.assertTrue(s["configured"])
        self.assertNotIn(SENTINEL, json.dumps(s, ensure_ascii=False))


class ModelCliTest(unittest.TestCase):
    def test_list_exit_zero_and_marks_missing(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, out, err = _run(["model", "list"])
        self.assertEqual(code, 0)
        self.assertIn("deepseek", out)
        self.assertIn("未配置", out)
        self.assertEqual(err, "")

    def test_check_exit_three_when_key_missing(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, out, err = _run(["model", "check", "deepseek"])
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertIn("TRACE_KEY_DEEPSEEK", err)   # 点名变量，不点名值

    def test_check_exit_zero_when_configured(self):
        with mock.patch.dict(os.environ, {"TRACE_KEY_DEEPSEEK": SENTINEL}, clear=True):
            code, out, err = _run(["model", "check", "deepseek"])
        self.assertEqual(code, 0)
        self.assertIn("已配置", out)
        self.assertNotIn(SENTINEL, out + err)

    def test_check_json_and_override(self):
        with mock.patch.dict(os.environ, {"TRACE_MODEL_KEY": SENTINEL}, clear=True):
            code, out, err = _run(["model", "check", "glm", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["source"], model.KEY_OVERRIDE)
        self.assertNotIn(SENTINEL, out + err)

    def test_unknown_provider_is_exit_two(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, out, err = _run(["model", "show", "nope"])
        self.assertEqual(code, 2)
        self.assertIn("未知 provider", err)

    def test_no_subcommand_leaks_the_key(self):
        env = {"TRACE_KEY_DEEPSEEK": SENTINEL, "TRACE_MODEL_KEY": SENTINEL}
        with mock.patch.dict(os.environ, env, clear=True):
            for argv in (["model", "list"], ["model", "show", "deepseek"],
                         ["model", "check"], ["model", "check", "deepseek", "--json"]):
                _, out, err = _run(argv)
                self.assertNotIn(SENTINEL, out + err, f"泄漏于 {argv}")

    def test_check_all_json_lists_configured(self):
        with mock.patch.dict(os.environ, {"TRACE_KEY_GLM": SENTINEL}, clear=True):
            code, out, _ = _run(["model", "check", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["configured"], ["glm"])
        self.assertEqual(len(payload["providers"]), 7)


if __name__ == "__main__":
    unittest.main()
