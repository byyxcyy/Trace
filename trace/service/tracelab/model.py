"""模型 provider 注册表与密钥解析（批 E · E0）。

三条硬边界（ADR-045）：

1. **key 只从环境变量读**：注册表声明 ``key_env``（可多个候选）；``TRACE_MODEL_KEY`` 是
   选中 provider 的统一覆盖。本模块**不写任何文件**，也没有 ``--key`` 参数。
2. **永不回显**：这里没有"脱敏展示"——对外的任何字段都只有 ``configured`` 与变量名，
   连前后 4 位都不给；``redact()`` 供上层兜底。
3. **离线**：``check()`` 只查配置，不发网络请求。探活（GET /models）留给后续步骤，
   不允许把 doctor 变慢或让离线环境失败。

v1 只承诺 ``openai-chat`` 协议（覆盖 OpenAI / DeepSeek / Qwen / GLM / Moonshot / 豆包 /
MiniMax 的兼容端点）。其他原生协议不进本版。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .params import DATA_ROOT

DEFAULT_PATH = DATA_ROOT / "models.json"

SCHEMA = "trace.providers/1"

#: 选中 provider 的统一覆盖变量
KEY_OVERRIDE = "TRACE_MODEL_KEY"

#: v1 支持的协议；新增协议要在 runner 里实现，不是改这张表就行
PROTOCOLS = ("openai-chat",)

_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class ModelError(Exception):
    """注册表非法或 provider 不存在。走 CLI 时按参数错误处理（exit 2）。"""


def load_providers(path: Path | str | None = None) -> dict[str, dict]:
    """读注册表并校验；返回 ``{id: provider}``（保持文件顺序）。

    校验项：schema、id 唯一且形如 ``[a-z][a-z0-9_]*``、protocol 在 :data:`PROTOCOLS`、
    ``base_url`` 是 http(s)、``key_env`` 非空。任何一条不满足立即失败——猜默认值比报错贵。
    """
    file = Path(path) if path is not None else DEFAULT_PATH
    if not file.is_file():
        raise ModelError(f"provider 注册表不存在：{file}")
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ModelError(f"provider 注册表不是合法 JSON：{file}（{exc}）") from exc

    if data.get("schema") != SCHEMA:
        raise ModelError(f"provider 注册表 schema 应为 {SCHEMA!r}，实际 {data.get('schema')!r}")

    raw = data.get("providers")
    if not isinstance(raw, list) or not raw:
        raise ModelError("providers 必须是非空数组")

    out: dict[str, dict] = {}
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ModelError(f"providers[{i}] 必须是对象")
        pid = item.get("id")
        if not isinstance(pid, str) or not _ID_RE.match(pid):
            raise ModelError(f"providers[{i}].id 非法：{pid!r}（要求 [a-z][a-z0-9_]*）")
        if pid in out:
            raise ModelError(f"provider id 重复：{pid!r}")
        protocol = item.get("protocol")
        if protocol not in PROTOCOLS:
            raise ModelError(f"providers[{i}].protocol={protocol!r} 不支持"
                             f"（v1 只有 {list(PROTOCOLS)}）")
        base = item.get("base_url")
        if not isinstance(base, str) or not base.startswith(("http://", "https://")):
            raise ModelError(f"providers[{i}].base_url 必须是 http(s) URL：{base!r}")
        env = item.get("key_env")
        if not isinstance(env, list) or not env or not all(isinstance(e, str) and e for e in env):
            raise ModelError(f"providers[{i}].key_env 必须是非空字符串数组")
        out[pid] = {
            "id": pid,
            "name": item.get("name") or pid,
            "protocol": protocol,
            "base_url": base,
            "key_env": list(env),
            "note": item.get("note") or "",
        }
    return out


def get_provider(provider_id: str, path: Path | str | None = None) -> dict:
    providers = load_providers(path)
    if provider_id not in providers:
        raise ModelError(f"未知 provider {provider_id!r}；可用：{', '.join(providers)}")
    return providers[provider_id]


def resolve_key(provider: dict, env: dict | None = None) -> tuple[str | None, str | None]:
    """返回 ``(key, 变量名)``；都没配时返回 ``(None, None)``。

    ``provider.key_env`` 按声明顺序找第一个非空；再退回 ``TRACE_MODEL_KEY``。
    只返回"从哪个变量拿到的"，**不返回也没有**任何打码后的片段。
    """
    env = env if env is not None else _environ()
    for var in provider["key_env"]:
        value = env.get(var)
        if value:
            return value, var
    override = env.get(KEY_OVERRIDE)
    if override:
        return override, KEY_OVERRIDE
    return None, None


def _environ() -> dict:
    import os

    return os.environ


def summary(*, env: dict | None = None, path: Path | str | None = None) -> dict:
    """``doctor --json`` 的 ``model`` 一节：只回答"配没配、哪家、哪个变量"。

    规则（不猜用户意图）：

    - 先按注册表顺序找 **provider 专用**变量，命中就报这家与变量名；
    - 只有 ``TRACE_MODEL_KEY`` 时 ``provider`` 为 ``null``——统一覆盖不指定家，
      具体用哪家由 ``trace run --provider`` 决定，doctor 不替用户选；
    - 注册表读不了就是三个"没有"：没有可用的 provider，原因由
      ``trace model list/check`` 点名文件，doctor 不因此变红（没有模型只影响
      真机运行，不影响算/仿）。

    返回值**不含 key**，``source`` 只是变量名。
    """
    env = env if env is not None else _environ()
    try:
        providers = load_providers(path)
    except ModelError:
        return {"configured": False, "provider": None, "source": None}
    for pid, provider in providers.items():
        for var in provider["key_env"]:
            if env.get(var):
                return {"configured": True, "provider": pid, "source": var}
    if env.get(KEY_OVERRIDE):
        return {"configured": True, "provider": None, "source": KEY_OVERRIDE}
    return {"configured": False, "provider": None, "source": None}


def check(provider_id: str, *, env: dict | None = None,
          path: Path | str | None = None) -> dict:
    """离线体检：provider 是否存在、key 是否配置。**不联网**。

    返回的 dict 里没有任何 key 片段；``source`` 是变量名（如 ``TRACE_KEY_DEEPSEEK``），
    透出变量名是为了让用户知道该 export 哪一个——变量名不是秘密。
    """
    provider = get_provider(provider_id, path)
    key, source = resolve_key(provider, env)
    return {
        "schema": "trace.model.check/1",
        "id": provider["id"],
        "name": provider["name"],
        "protocol": provider["protocol"],
        "base_url": provider["base_url"],
        "key_env": provider["key_env"],
        "configured": key is not None,
        "source": source,
        "note": provider["note"],
    }


def list_checks(*, env: dict | None = None, path: Path | str | None = None) -> list[dict]:
    providers = load_providers(path)
    return [check(pid, env=env, path=path) for pid in providers]


def redact(text: str, secrets: list[str]) -> str:
    """把已知密钥从任意字符串里抹掉（兜底；正常路径不该出现密钥）。

    短于 8 字符的"密钥"不参与替换，避免把普通文本打成马赛克。
    """
    for secret in secrets:
        if secret and len(secret) >= 8:
            text = text.replace(secret, "***")
    return text
