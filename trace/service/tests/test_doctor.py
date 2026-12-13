"""doctor 测试：同一份 checks 渲染两遍（人类输出 / JSON），缺项 null + reason。

文本断言用固定桩（python 版本、路径、探测结果全部注入），不依赖本机装了什么；
真实环境的"逐字不变"由实施记录里的 before/after diff 证明。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tracelab import __version__, canvas, cli

STATS = {
    "path": "/tmp/params.json", "schema_version": 3,
    "count": 24, "known": 20, "known_pct": 20 / 24,
    "tolerance_applicable": 20, "applicable_known": 20, "applicable_known_pct": 1.0,
    "with_source": 24, "with_datasheet_pages": 20,
    "with_dc_bias": 10, "with_esr": 10, "with_distribution": 20,
    "capacitors": 11, "by_kind": {},
}


def _params(stats: dict | None = None, hard: list[str] | None = None):
    st = dict(STATS if stats is None else stats)
    return SimpleNamespace(stats=lambda: st,
                           audit=lambda: {"ok": not hard, "hard": hard or [],
                                          "warn": ["w"]})


def _chips(count: int = 1):
    return SimpleNamespace(records=list(range(count)))


def _ldos(count: int = 2, stable: int = 1):
    windows = [0.002] * stable + [None] * (count - stable)
    return SimpleNamespace(records=list(range(count)),
                           list=lambda: [SimpleNamespace(esr_window=w) for w in windows])


EASYEDA = {"path": "/opt/easyeda", "source": "PATH",
           "version": "easyeda-agent v1.25.2", "reason": None, "configured": False}
DAEMON = {"ok": True, "windows": 1, "connector_version": "1.25.2",
          "easyeda_version": "4.1.128", "reason": None}
NGSPICE = {"path": "/opt/ngspice", "version": "ngspice-47", "source": "PATH"}

#: E0b：doctor --json 的 model 一节（真实值由 model.summary() 探测）
MODEL = {"configured": True, "provider": "deepseek", "source": "TRACE_KEY_DEEPSEEK"}
MODEL_NONE = {"configured": False, "provider": None, "source": None}

EXPECTED = (
    "✓ python                         3.14.8\n"
    f"✓ trace                          {__version__}\n"
    "✓ topologies/rc_lpf.json         present\n"
    "✓ topologies/divider.json        present\n"
    "✓ topologies/sallen_key.json     present\n"
    "✓ topologies/ldo_stability.json  present\n"
    "✓ params/params.json             present\n"
    "✓ chips/opamps.json              present\n"
    "✓ chips/ldos.json                present\n"
    "✓ params 容差覆盖                20/24 = 83%（目标 ≥80%）\n"
    "✓ params 溯源                    来源+日期 24/24，手册页码 20/24\n"
    "⚠ params 偏压曲线                10/11 只电容有曲线\n"
    "⚠ params ESR 曲线                10/11 只电容有 ESR 曲线\n"
    "✓ params 容差分布                20/24 条声明分布（其余 MC 用均匀）\n"
    "✓ chips 芯片库                   1 条（库身份 + 引脚映射 + 库规格）\n"
    "✓ ldos LDO 芯片库                2 条（1 条有 ESR 窗口）\n"
    "✓ easyeda CLI                    /opt/easyeda\n"
    "✓ 画布连接                       daemon 就绪（可落图/对账）\n"
    "✓ ngspice                        ngspice-47  /opt/ngspice（PATH）"
)


def _checks(**over) -> list[dict]:
    kwargs = dict(
        python={"version": "3.14.8", "executable": "/usr/bin/python3"},
        params=_params(), chips=_chips(), ldos=_ldos(),
        easyeda=EASYEDA, daemon=DAEMON, ngspice=NGSPICE,
    )
    kwargs.update(over)
    return cli.doctor_checks(**kwargs)


class TestDoctorText(unittest.TestCase):
    def test_human_text_is_pinned(self):
        # v0.15 的列宽/顺序/措辞：改格式必须先改这里，并说明为什么
        self.assertEqual(cli.render_doctor_text(_checks()), EXPECTED)

    def test_text_is_the_same_builder_as_json(self):
        changed = _checks(params=_params({**STATS, "with_esr": 11, "with_esr_status": True}))
        self.assertIn("11/11 只电容有 ESR 曲线", cli.render_doctor_text(changed))
        report = cli.doctor_report(changed, model=MODEL)
        self.assertEqual(report["params"]["with_esr"], 11)

    def test_missing_easyeda_hides_the_daemon_line(self):
        text = cli.render_doctor_text(_checks(
            easyeda={"path": None, "source": None, "version": None,
                     "reason": "未找到 easyeda CLI（画布读写需要）", "configured": False},
            daemon=None))
        self.assertIn("⚠ easyeda CLI                    未安装（画布读写需要）", text)
        self.assertNotIn("画布连接", text)


class TestDoctorJson(unittest.TestCase):
    def test_schema_and_sections(self):
        report = cli.doctor_report(_checks(), model=MODEL)
        self.assertEqual(report["schema"], "trace.doctor/1")
        self.assertTrue(report["ok"])
        self.assertEqual(report["capabilities"],
                         {"compute": True, "simulate": True, "canvas": True})
        self.assertEqual(report["easyeda"]["source"], "PATH")
        self.assertEqual(report["easyeda"]["version"], "easyeda-agent v1.25.2")
        self.assertTrue(report["easyeda"]["daemon"]["ok"])
        self.assertEqual(report["easyeda"]["daemon"]["connector_version"], "1.25.2")
        self.assertEqual(report["ngspice"]["version"], "ngspice-47")
        self.assertEqual(report["params"]["count"], 24)
        self.assertEqual(report["ldos"]["with_esr_window"], 1)
        self.assertTrue(report["data"]["files"]["params/params.json"])
        # checks 只带展示用字段，数值在 sections 里（一份数据，两处引用）
        self.assertEqual(set(report["checks"][0]),
                         {"id", "label", "status", "display"})
        json.dumps(report)

    def test_missing_easyeda_is_null_with_reason(self):
        report = cli.doctor_report(_checks(
            easyeda={"path": None, "source": None, "version": None,
                     "reason": "未找到 easyeda CLI（画布读写需要）", "configured": False},
            daemon=None), model=MODEL_NONE)
        self.assertIsNone(report["easyeda"]["path"])
        self.assertIsNone(report["easyeda"]["version"])
        self.assertTrue(report["easyeda"]["reason"])
        self.assertFalse(report["easyeda"]["daemon"]["ok"])
        self.assertFalse(report["capabilities"]["canvas"])
        self.assertTrue(report["ok"])          # 缺画布只是 warn：工具仍可计算/仿真

    def test_bad_easyeda_bin_is_a_config_error_not_missing(self):
        with mock.patch.dict(os.environ, {"EASYEDA_BIN": "/nonexistent/easyeda"}):
            probe = cli._probe_easyeda()
        self.assertTrue(probe["configured"])
        self.assertIsNone(probe["path"])
        checks = _checks(easyeda=probe, daemon=None)
        self.assertEqual(checks[-2]["status"], "fail")
        report = cli.doctor_report(checks, model=MODEL_NONE)
        self.assertFalse(report["ok"])
        self.assertTrue(report["easyeda"]["configured"])
        self.assertIn("EASYEDA_BIN", report["easyeda"]["reason"])

    def test_exit_code_mirrors_ok(self):
        with mock.patch.dict(os.environ, {"EASYEDA_BIN": "/nonexistent/easyeda"}):
            checks = _checks(easyeda=cli._probe_easyeda(), daemon=None)
        with mock.patch.object(cli, "doctor_checks", lambda: checks):
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.cmd_doctor(SimpleNamespace(json=False, cmd="doctor")), 1)
            self.assertIn("✗ easyeda CLI", out.getvalue())

            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.cmd_doctor(SimpleNamespace(json=True, cmd="doctor")), 1)
            payload = json.loads(out.getvalue())
            self.assertFalse(payload["ok"])

    def test_json_flag_prints_only_json(self):
        checks = _checks()
        with mock.patch.object(cli, "doctor_checks", lambda: checks):
            out = StringIO()
            with redirect_stdout(out):
                code = cli.cmd_doctor(SimpleNamespace(json=True, cmd="doctor"))
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["schema"], "trace.doctor/1")

    def test_model_section_is_exactly_three_fields(self):
        # E0b 的契约：只多 model 一节，节内只有这三个字段
        report = cli.doctor_report(_checks(), model=MODEL)
        self.assertEqual(report["model"], MODEL)
        self.assertEqual(list(report["model"]),
                         ["configured", "provider", "source"])

    def test_model_section_cannot_carry_a_key(self):
        # 就算调用方塞了别的字段，doctor_report 也只重建三个——ADR-045 的兜底
        report = cli.doctor_report(_checks(), model={**MODEL, "key": "sk-LEAK"})
        self.assertNotIn("sk-LEAK", json.dumps(report, ensure_ascii=False))

    def test_model_configured_does_not_touch_human_text_or_exit(self):
        # E0b 的红线：人类输出逐字不变，ok/退出码也不受模型配置影响
        checks = _checks()
        with mock.patch.dict(os.environ, {"TRACE_KEY_DEEPSEEK": "sk-x"},
                             clear=True), \
                mock.patch.object(cli, "doctor_checks", lambda: checks):
            out = StringIO()
            with redirect_stdout(out):
                code = cli.cmd_doctor(SimpleNamespace(json=False, cmd="doctor"))
            self.assertEqual(code, 0)
            self.assertEqual(out.getvalue().rstrip("\n"), EXPECTED)

            out = StringIO()
            with redirect_stdout(out):
                code = cli.cmd_doctor(SimpleNamespace(json=True, cmd="doctor"))
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(payload["model"],
                         {"configured": True, "provider": "deepseek",
                          "source": "TRACE_KEY_DEEPSEEK"})

    def test_sentinel_key_never_appears_in_doctor_json(self):
        sentinel = "sk-SENTINEL-0123456789abcdef"
        checks = _checks()
        with mock.patch.dict(os.environ, {"TRACE_KEY_DEEPSEEK": sentinel},
                             clear=True), \
                mock.patch.object(cli, "doctor_checks", lambda: checks):
            out = StringIO()
            with redirect_stdout(out):
                cli.cmd_doctor(SimpleNamespace(json=True, cmd="doctor"))
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["model"]["configured"])
        self.assertEqual(payload["model"]["source"], "TRACE_KEY_DEEPSEEK")
        self.assertNotIn(sentinel, out.getvalue())


class TestResolveEasyeda(unittest.TestCase):
    def _exe(self, directory: str, name: str = "easyeda") -> Path:
        p = Path(directory) / name
        p.write_text("#!/bin/sh\n", encoding="utf-8")
        p.chmod(0o755)
        return p

    def test_env_wins_over_path(self):
        with tempfile.TemporaryDirectory() as d:
            exe = self._exe(d)
            with mock.patch.dict(os.environ, {"EASYEDA_BIN": str(exe)}), \
                    mock.patch.object(canvas.shutil, "which", lambda _: "/usr/bin/easyeda"):
                self.assertEqual(canvas.resolve_easyeda(),
                                 (str(exe), "环境变量 EASYEDA_BIN"))

    def test_bad_env_does_not_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            plain = Path(d) / "easyeda"
            plain.write_text("not executable\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"EASYEDA_BIN": str(plain)}), \
                    mock.patch.object(canvas.shutil, "which", lambda _: "/usr/bin/easyeda"):
                with self.assertRaises(canvas.CanvasMissing) as ctx:
                    canvas.resolve_easyeda()
            self.assertTrue(ctx.exception.configured)
            self.assertIn(str(plain), str(ctx.exception))

    def test_path_hit(self):
        with mock.patch.dict(os.environ, {"EASYEDA_BIN": ""}), \
                mock.patch.object(canvas.shutil, "which", lambda _: "/usr/bin/easyeda"):
            self.assertEqual(canvas.resolve_easyeda(), ("/usr/bin/easyeda", "PATH"))

    def test_home_fallback_names_its_source(self):
        with tempfile.TemporaryDirectory() as d:
            exe = self._exe(d)
            with mock.patch.dict(os.environ, {"EASYEDA_BIN": ""}), \
                    mock.patch.object(canvas.shutil, "which", lambda _: None), \
                    mock.patch.object(canvas, "_candidates",
                                      lambda: [(exe, "~/.local/bin")]):
                self.assertEqual(canvas.resolve_easyeda(), (str(exe), "~/.local/bin"))

    def test_none_found_is_an_error_not_a_path(self):
        with mock.patch.dict(os.environ, {"EASYEDA_BIN": ""}), \
                mock.patch.object(canvas.shutil, "which", lambda _: None), \
                mock.patch.object(canvas, "_candidates", lambda: []):
            with self.assertRaises(canvas.CanvasMissing) as ctx:
                canvas.resolve_easyeda()
        self.assertFalse(ctx.exception.configured)


class TestDaemonStatus(unittest.TestCase):
    def test_status_carries_versions_and_reason(self):
        health = {"status": "found",
                  "found": {"raw": {"windows": [{"windowId": "w1",
                                                 "connectorVersion": "1.25.2",
                                                 "easyedaVersion": "4.1.128"}]}}}
        with mock.patch.object(canvas, "run_easyeda",
                               lambda a, timeout=0: (0, json.dumps(health), "")):
            st = canvas.daemon_status()
        self.assertTrue(st["ok"])
        self.assertEqual(st["windows"], 1)
        self.assertEqual(st["connector_version"], "1.25.2")
        self.assertIsNone(st["reason"])

    def test_no_window_is_reported_not_crashed(self):
        health = {"status": "found", "found": {"raw": {"windows": []}}}
        with mock.patch.object(canvas, "run_easyeda",
                               lambda a, timeout=0: (0, json.dumps(health), "")):
            st = canvas.daemon_status()
        self.assertFalse(st["ok"])
        self.assertEqual(st["windows"], 0)
        self.assertTrue(st["reason"])


if __name__ == "__main__":
    unittest.main()
