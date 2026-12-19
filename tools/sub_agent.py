#!/usr/bin/env python3
r"""
多模型子代理（小弟）统一调度工具 — tools/sub_agent.py

支持双模式复用：
1. 命令行调用：
   .\.venv\Scripts\python.exe tools/sub_agent.py "把下面内容总结成3点"
   .\.venv\Scripts\python.exe tools/sub_agent.py --provider deepseek --batch --input mods.txt --output mods_zh.json
   .\.venv\Scripts\python.exe tools/sub_agent.py --check
2. Python 模块导入：
   from tools.sub_agent import SubAgent, ask, batch_process, translate_ko_batch

路由与容灾策略：
- DeepSeek (deepseek-flash)：韩文→中文批量翻译、中文 NPC 别名/外号整理、中文润色；
  强制国内直连（不走本地代理），默认关闭深度思考模式以节省输出额度。
- Hydrogen (Google AI Studio 免费层)：英文处理、代码样板生成、日志/配置摘要等常规苦力活；
  仅对 Google 启用本地代理（读取 .env 的 PROXY_URL 或系统代理）；
  默认只用主 Key，仅在 429 限流/配额耗尽/认证失效时才临时切备用 Key；
  若两个 Google Key 均不可用或代理断连超时，自动无缝降级到 DeepSeek。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from dotenv import load_dotenv

try:
    import httpx2 as httpx
except ImportError:
    import httpx  # type: ignore

from google import genai
from google.genai import types as genai_types
from openai import OpenAI

# ---------------------------------------------------------------------------
# 常量与默认配置（经实测验证）
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-flash"

# 经实测探测的 Google 免费层模型优先级：
# 优先尝试最新 Hydrogen，如遇临时 503 高峰拥堵自动无缝回退到实测极速可用的 Flash Lite
GOOGLE_MODEL_FALLBACK_CHAIN: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)

# 触发自动路由到 DeepSeek 的任务类型与关键词
DEEPSEEK_TASK_TYPES = {"translate_ko", "zh_alias", "zh_polish"}
HYDROGEN_TASK_TYPES = {"en_text", "code", "summarize", "general"}

_HANGUL_RE = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]")
_DEEPSEEK_HINT_RE = re.compile(
    r"(韩文|韩语|朝鲜语|翻译|译名|中文润色|润色|别名|外号|绰号|昵称|npc\s*别名)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# 辅助工具函数（严禁打印明文密钥）
# ---------------------------------------------------------------------------


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def _mask_key(key: str) -> str:
    if not key:
        return "<未配置>"
    if len(key) <= 8:
        return "***"
    return f"{key[:4]}...{key[-4:]}"


def _detect_proxy(explicit_proxy: str = "") -> str:
    """仅用于 Google 请求：优先读取 .env 的 PROXY_URL，其次环境变量，最后系统代理。"""
    if explicit_proxy.strip():
        return explicit_proxy.strip()
    for var in ("PROXY_URL", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        val = (os.getenv(var) or "").strip()
        if val:
            return val
    proxies = urllib.request.getproxies()
    return (proxies.get("https") or proxies.get("http") or "").strip()


def _is_key_switch_error(exc: Exception) -> bool:
    """判断是否是需要从 Google 主 Key 临时切换到备用 Key 的错误（429/配额/认证失效）。"""
    status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if status in (401, 403, 429):
        return True
    msg = str(exc).lower()
    keywords = (
        "429",
        "resource_exhausted",
        "quota",
        "rate limit",
        "401",
        "403",
        "api_key_invalid",
        "api key not valid",
        "permission_denied",
        "unauthenticated",
    )
    return any(k in msg for k in keywords)


def _is_model_unavailable_error(exc: Exception) -> bool:
    """判断是否是单个 Google 模型临时拥堵(503)或下线(404)，应换同 Key 下的备选模型。"""
    status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if status in (404, 503):
        return True
    msg = str(exc).lower()
    return any(k in msg for k in ("503", "unavailable", "high demand", "overloaded", "404", "not_found"))


def _is_proxy_or_network_error(exc: Exception) -> bool:
    """判断是否是本地代理断连、超时或网络不可达，应直接降级到 DeepSeek。"""
    name = type(exc).__name__.lower()
    if any(k in name for k in ("connect", "timeout", "proxy", "network", "ssl")):
        return True
    msg = str(exc).lower()
    return any(
        k in msg
        for k in (
            "proxy",
            "timed out",
            "timeout",
            "connection refused",
            "connection reset",
            "connecterror",
            "remoteprotocolerror",
            "winerror 10061",
            "winerror 10013",
            "getaddrinfo failed",
        )
    )


def _strip_code_fences(text: str) -> str:
    """去掉模型偶尔包裹在 JSON 外面的 ```json ... ``` 围栏。"""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _extract_json(text: str) -> Any:
    """尽可能稳健地从模型输出中解析 JSON。"""
    cleaned = _strip_code_fences(text)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # 尝试截取最外层的 {...} 或 [...]
        for left, right in (("{", "}"), ("[", "]")):
            start = cleaned.find(left)
            end = cleaned.rfind(right)
            if start != -1 and end != -1 and end > start:
                return json.loads(cleaned[start : end + 1])
        raise


def detect_route(prompt: str, task: str = "auto") -> str:
    """
    自动路由决策：返回 'deepseek' 或 'hydrogen'。
    - 韩文→中文翻译、中文 NPC 别名整理、中文润色 -> deepseek
    - 英文处理、代码样板、日志/配置摘要、常规杂活 -> hydrogen
    """
    task_norm = (task or "auto").strip().lower()
    if task_norm in DEEPSEEK_TASK_TYPES:
        return "deepseek"
    if task_norm in HYDROGEN_TASK_TYPES:
        return "hydrogen"

    # auto 模式：根据文本内容自动判断
    if _HANGUL_RE.search(prompt):
        return "deepseek"
    if _DEEPSEEK_HINT_RE.search(prompt):
        return "deepseek"
    return "hydrogen"


# ---------------------------------------------------------------------------
# 核心调度类
# ---------------------------------------------------------------------------


@dataclass
class AgentResult:
    text: str
    provider: str       # "deepseek" | "hydrogen_primary" | "hydrogen_backup"
    model: str
    fallback_used: bool = False
    usage: dict[str, Any] | None = None


class SubAgent:
    """多模型子代理调度器，支持单次调用与批量打包处理。"""

    def __init__(
        self,
        env_path: str | Path | None = None,
        timeout: float = 45.0,
        max_retries: int = 2,
        verbose: bool = False,
    ) -> None:
        env_file = Path(env_path) if env_path else DEFAULT_ENV_PATH
        if env_file.exists():
            load_dotenv(env_file, override=False)

        self.gemini_primary = (os.getenv("GEMINI_API_KEY_PRIMARY") or "").strip()
        self.gemini_backup = (os.getenv("GEMINI_API_KEY_BACKUP") or "").strip()
        self.deepseek_key = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
        self.proxy_url = _detect_proxy(os.getenv("PROXY_URL") or "")
        self.timeout = timeout
        self.max_retries = max_retries
        self.verbose = verbose

        # 允许在 .env 中可选指定优先 Google 模型（默认使用实测回退链）
        custom_g_model = (os.getenv("GEMINI_MODEL") or "").strip()
        if custom_g_model:
            chain = [custom_g_model] + [m for m in GOOGLE_MODEL_FALLBACK_CHAIN if m != custom_g_model]
            self.google_models: tuple[str, ...] = tuple(chain)
        else:
            self.google_models = GOOGLE_MODEL_FALLBACK_CHAIN

        self._deepseek_client: OpenAI | None = None
        self._google_clients: dict[str, genai.Client] = {}

    def _log(self, msg: str) -> None:
        if self.verbose:
            print(f"[sub_agent] {msg}", file=sys.stderr)

    # ---- 客户端构建（网络代理严格隔离） ----

    def _get_deepseek_client(self) -> OpenAI:
        if not self.deepseek_key:
            raise RuntimeError("未配置 DEEPSEEK_API_KEY，请在 .env 中填写。")
        if self._deepseek_client is None:
            # 强制国内直连：trust_env=False 彻底忽略系统代理和 HTTP(S)_PROXY
            direct_http = httpx.Client(trust_env=False, timeout=self.timeout)
            self._deepseek_client = OpenAI(
                api_key=self.deepseek_key,
                base_url=DEEPSEEK_BASE_URL,
                http_client=direct_http,
                max_retries=0,
            )
        return self._deepseek_client

    def _get_google_client(self, slot: str) -> genai.Client:
        api_key = self.gemini_primary if slot == "primary" else self.gemini_backup
        if not api_key:
            raise RuntimeError(f"未配置 Google {slot} Key，请在 .env 中填写。")
        if slot not in self._google_clients:
            timeout_ms = int(self.timeout * 1000)
            if self.proxy_url:
                proxy_http = httpx.Client(proxy=self.proxy_url, timeout=self.timeout)
                opts = genai_types.HttpOptions(httpx_client=proxy_http, timeout=timeout_ms)
            else:
                opts = genai_types.HttpOptions(timeout=timeout_ms)
            self._google_clients[slot] = genai.Client(api_key=api_key, http_options=opts)
        return self._google_clients[slot]

    # ---- 底层线路调用 ----

    def _call_deepseek(
        self,
        prompt: str,
        system: str | None = None,
        json_mode: bool = False,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        enable_thinking: bool = False,
    ) -> AgentResult:
        client = self._get_deepseek_client()
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        kwargs: dict[str, Any] = {
            "model": DEEPSEEK_MODEL,
            "messages": messages,
            "temperature": temperature,
            # 默认强制关闭深度思考模式，防止输出思考过程浪费额度
            "extra_body": {"thinking": {"type": "enabled" if enable_thinking else "disabled"}},
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = client.chat.completions.create(**kwargs)
                content = (resp.choices[0].message.content or "").strip()
                usage_dict = None
                if resp.usage:
                    usage_dict = {
                        "prompt_tokens": resp.usage.prompt_tokens,
                        "completion_tokens": resp.usage.completion_tokens,
                        "total_tokens": resp.usage.total_tokens,
                    }
                return AgentResult(
                    text=content,
                    provider="deepseek",
                    model=resp.model or DEEPSEEK_MODEL,
                    usage=usage_dict,
                )
            except Exception as exc:
                last_exc = exc
                status = getattr(exc, "status_code", None)
                if attempt < self.max_retries and (status in (429, 500, 502, 503, 504) or _is_proxy_or_network_error(exc)):
                    wait_s = min(2 ** (attempt + 1), 12)
                    self._log(f"DeepSeek 临时错误，{wait_s}s 后重试 ({attempt + 1}/{self.max_retries})...")
                    time.sleep(wait_s)
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def _call_google_with_slot(
        self,
        slot: str,
        prompt: str,
        system: str | None = None,
        json_mode: bool = False,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AgentResult:
        client = self._get_google_client(slot)
        config_kwargs: dict[str, Any] = {"temperature": temperature}
        if system:
            config_kwargs["system_instruction"] = system
        if json_mode:
            config_kwargs["response_mime_type"] = "application/json"
        if max_tokens is not None:
            config_kwargs["max_output_tokens"] = max_tokens
        config = genai_types.GenerateContentConfig(**config_kwargs)

        last_exc: Exception | None = None
        for model_name in self.google_models:
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=config,
                )
                text = (resp.text or "").strip()
                usage_dict = None
                if getattr(resp, "usage_metadata", None):
                    um = resp.usage_metadata
                    usage_dict = {
                        "prompt_tokens": getattr(um, "prompt_token_count", None),
                        "completion_tokens": getattr(um, "candidates_token_count", None),
                        "total_tokens": getattr(um, "total_token_count", None),
                    }
                return AgentResult(
                    text=text,
                    provider=f"hydrogen_{slot}",
                    model=model_name,
                    usage=usage_dict,
                )
            except Exception as exc:
                last_exc = exc
                # 若代理/网络断连或需要切换 Key（429/401/403），立刻抛给上层决策，不浪费时间试其他模型
                if _is_proxy_or_network_error(exc) or _is_key_switch_error(exc):
                    raise
                # 若只是该模型临时 503 高峰或 404，自动在同一个 Key 下换下一个备选模型
                if _is_model_unavailable_error(exc):
                    self._log(f"Google ({slot}) 模型 {model_name} 暂不可用，切换同 Key 备选模型...")
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def _call_hydrogen(
        self,
        prompt: str,
        system: str | None = None,
        json_mode: bool = False,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        allow_deepseek_fallback: bool = True,
    ) -> AgentResult:
        """
        严格遵守主备切换与兜底规则：
        1. 永远优先只用 GEMINI_API_KEY_PRIMARY（绝不平时轮询两个号）。
        2. 仅当主 Key 报 429 限流 / 配额耗尽 / 401/403 认证失效时，才临时切 GEMINI_API_KEY_BACKUP。
        3. 若两个 Google Key 都不可用，或本地代理断连/超时，自动无缝降级到 DeepSeek。
        """
        primary_err: Exception | None = None
        if self.gemini_primary:
            try:
                return self._call_google_with_slot(
                    "primary", prompt, system, json_mode, temperature, max_tokens
                )
            except Exception as exc:
                primary_err = exc
                if _is_proxy_or_network_error(exc):
                    self._log(f"Google 代理/网络异常({type(exc).__name__})，跳过备用 Google Key，直接降级 DeepSeek。")
                elif _is_key_switch_error(exc) and self.gemini_backup:
                    self._log("Google 主 Key 触发限流/配额或认证异常，临时切换备用 Key 应急...")
                    try:
                        res = self._call_google_with_slot(
                            "backup", prompt, system, json_mode, temperature, max_tokens
                        )
                        res.fallback_used = True
                        return res
                    except Exception as backup_exc:
                        self._log(f"Google 备用 Key 也失败({type(backup_exc).__name__})。")
                        primary_err = backup_exc
                else:
                    self._log(f"Google 主 Key 调用失败({type(exc).__name__})。")
        elif self.gemini_backup:
            # 仅在未配置主 Key 时才直接用备用 Key
            try:
                return self._call_google_with_slot(
                    "backup", prompt, system, json_mode, temperature, max_tokens
                )
            except Exception as exc:
                primary_err = exc

        if allow_deepseek_fallback and self.deepseek_key:
            self._log("自动降级兜底至 DeepSeek (deepseek-flash, 直连无思考)...")
            res = self._call_deepseek(
                prompt=prompt,
                system=system,
                json_mode=json_mode,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            res.fallback_used = True
            return res

        if primary_err is not None:
            raise primary_err
        raise RuntimeError("未配置任何可用的 Google 或 DeepSeek 密钥。")

    # ---- 对外主调用方法 ----

    def run(
        self,
        prompt: str,
        *,
        provider: str = "auto",
        task: str = "auto",
        system: str | None = None,
        json_mode: bool = False,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        enable_thinking: bool = False,
    ) -> AgentResult:
        """统一调度入口。"""
        prov = (provider or "auto").strip().lower()
        if prov == "auto":
            prov = detect_route(prompt + ("\n" + system if system else ""), task=task)
            self._log(f"智能路由选择: {prov} (task={task})")

        if prov == "deepseek":
            return self._call_deepseek(
                prompt=prompt,
                system=system,
                json_mode=json_mode,
                temperature=temperature,
                max_tokens=max_tokens,
                enable_thinking=enable_thinking,
            )
        elif prov == "hydrogen":
            return self._call_hydrogen(
                prompt=prompt,
                system=system,
                json_mode=json_mode,
                temperature=temperature,
                max_tokens=max_tokens,
                allow_deepseek_fallback=True,
            )
        else:
            raise ValueError(f"不支持的 provider: {provider!r}，可选值为 auto | hydrogen | deepseek")

    # ---- 批量打包处理（防限流 + 省额度） ----

    def run_batch(
        self,
        items: Sequence[str],
        instruction: str,
        *,
        provider: str = "auto",
        task: str = "auto",
        batch_size: int = 60,
        pause_seconds: float = 0.5,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> list[str]:
        """
        将大批量条目按 batch_size（建议 50~100）打包为 JSON 一次发送，
        返回与输入 items 一一对应的结果列表。
        """
        if not items:
            return []
        batch_size = max(1, min(batch_size, 100))

        # 整批使用一致的路由决策
        sample_text = instruction + "\n" + "\n".join(items[:10])
        chosen_provider = provider if provider != "auto" else detect_route(sample_text, task=task)
        self._log(f"批量任务共 {len(items)} 条，每批 {batch_size} 条，路由={chosen_provider}")

        system_prompt = (
            "你是一个高精度批量数据处理助手。"
            "用户会给你一个 JSON 对象，键是字符串数字索引（\"0\", \"1\", ...），值是待处理条目。"
            "请你严格按照要求处理每一条，并只返回一个合法的 JSON 对象："
            "保留完全相同的键集合，每个键对应处理后的字符串结果。不要输出任何额外说明或 Markdown 标记。"
        )

        results: list[str] = [""] * len(items)
        total_batches = (len(items) + batch_size - 1) // batch_size

        for batch_idx in range(total_batches):
            start = batch_idx * batch_size
            chunk = items[start : start + batch_size]
            payload = {str(i): val for i, val in enumerate(chunk)}
            user_prompt = (
                f"【处理要求】\n{instruction}\n\n"
                f"【待处理 JSON（共 {len(chunk)} 条）】\n"
                f"{json.dumps(payload, ensure_ascii=False)}"
            )

            parsed: dict[str, Any] | None = None
            last_err: Exception | None = None
            for attempt in range(2):
                try:
                    res = self.run(
                        user_prompt,
                        provider=chosen_provider,
                        task=task,
                        system=system_prompt,
                        json_mode=True,
                        temperature=0.1,
                    )
                    data = _extract_json(res.text)
                    if not isinstance(data, dict):
                        raise ValueError("模型返回的 JSON 不是对象(dict)")
                    parsed = data
                    break
                except Exception as exc:
                    last_err = exc
                    self._log(f"第 {batch_idx + 1}/{total_batches} 批解析/调用重试 ({attempt + 1}/2): {exc}")
                    time.sleep(2.0)

            if parsed is None:
                raise RuntimeError(f"第 {batch_idx + 1} 批处理失败: {last_err}")

            for i, original in enumerate(chunk):
                val = parsed.get(str(i))
                results[start + i] = str(val).strip() if val is not None else original

            if on_progress:
                on_progress(min(start + len(chunk), len(items)), len(items))

            if batch_idx + 1 < total_batches and pause_seconds > 0:
                time.sleep(pause_seconds)

        return results

    # ---- 健康自检（不打印任何明文密钥） ----

    def health_check(self) -> dict[str, Any]:
        """分别测试 DeepSeek、Google 主 Key、Google 备用 Key 三条线路。"""
        report: dict[str, Any] = {
            "config": {
                "GEMINI_API_KEY_PRIMARY": _mask_key(self.gemini_primary),
                "GEMINI_API_KEY_BACKUP": _mask_key(self.gemini_backup),
                "DEEPSEEK_API_KEY": _mask_key(self.deepseek_key),
                "GOOGLE_PROXY": self.proxy_url or "<直连/未检测到代理>",
                "GOOGLE_MODEL_CHAIN": list(self.google_models),
                "DEEPSEEK_MODEL": DEEPSEEK_MODEL,
            },
            "routes": {},
        }

        # 1. DeepSeek 直连 + 确认无思考
        try:
            client = self._get_deepseek_client()
            resp = client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[{"role": "user", "content": "把韩文 '봄 농장' 翻成中文，只输出译文。"}],
                extra_body={"thinking": {"type": "disabled"}},
                max_tokens=30,
            )
            msg = resp.choices[0].message
            reasoning = getattr(msg, "reasoning_content", None)
            report["routes"]["deepseek"] = {
                "ok": True,
                "model": resp.model,
                "reply": (msg.content or "").strip(),
                "thinking_disabled_verified": reasoning is None,
            }
        except Exception as exc:
            report["routes"]["deepseek"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        # 2. Google 主 Key
        try:
            res = self._call_google_with_slot("primary", "Reply with exactly: PRIMARY_OK")
            report["routes"]["hydrogen_primary"] = {
                "ok": bool(res.text),
                "model": res.model,
                "reply": res.text,
            }
        except Exception as exc:
            report["routes"]["hydrogen_primary"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        # 3. Google 备用 Key
        try:
            res = self._call_google_with_slot("backup", "Reply with exactly: BACKUP_OK")
            report["routes"]["hydrogen_backup"] = {
                "ok": bool(res.text),
                "model": res.model,
                "reply": res.text,
            }
        except Exception as exc:
            report["routes"]["hydrogen_backup"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        return report


# ---------------------------------------------------------------------------
# 便捷模块级函数（供外部 Python 脚本直接 import 使用）
# ---------------------------------------------------------------------------

_DEFAULT_AGENT: SubAgent | None = None


def _get_default_agent() -> SubAgent:
    global _DEFAULT_AGENT
    if _DEFAULT_AGENT is None:
        _DEFAULT_AGENT = SubAgent()
    return _DEFAULT_AGENT


def ask(
    prompt: str,
    *,
    provider: str = "auto",
    task: str = "auto",
    system: str | None = None,
    json_mode: bool = False,
) -> str:
    """最简单次调用，直接返回文本结果。"""
    return _get_default_agent().run(
        prompt, provider=provider, task=task, system=system, json_mode=json_mode
    ).text


def batch_process(
    items: Sequence[str],
    instruction: str,
    *,
    provider: str = "auto",
    task: str = "auto",
    batch_size: int = 60,
) -> list[str]:
    """批量打包处理列表，返回一一对应的结果列表。"""
    return _get_default_agent().run_batch(
        items, instruction, provider=provider, task=task, batch_size=batch_size
    )


def translate_ko_batch(
    names: Sequence[str],
    *,
    context: str = "星露谷物语 (Stardew Valley) Mod 文件夹名或物品名",
    batch_size: int = 60,
) -> list[str]:
    """专用于韩文→中文批量翻译的快捷函数（默认直连 DeepSeek 无思考模式）。"""
    instruction = (
        f"将以下韩文（可能夹杂英文或版本号）翻译为简洁、自然的中文，语境为：{context}。"
        "保留作者名或关键版本标识（如有），不要添加额外解释。"
    )
    return _get_default_agent().run_batch(
        names,
        instruction=instruction,
        provider="deepseek",
        task="translate_ko",
        batch_size=batch_size,
    )


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------


def _load_batch_items(input_path: Path) -> list[str]:
    raw = input_path.read_text(encoding="utf-8")
    if input_path.suffix.lower() == ".json":
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x) for x in data]
        raise ValueError("JSON 批量输入文件必须是一个字符串数组 [...]")
    return [line.strip() for line in raw.splitlines() if line.strip()]


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="多模型子代理（小弟）统一调度工具 — 自动在 DeepSeek 与 Google Hydrogen 间路由与兜底"
    )
    parser.add_argument("prompt", nargs="?", default="", help="直接传入的提示词或指令")
    parser.add_argument(
        "--provider",
        choices=("auto", "hydrogen", "deepseek"),
        default="auto",
        help="指定模型线路（默认 auto 智能路由）",
    )
    parser.add_argument(
        "--task",
        choices=("auto", "translate_ko", "zh_alias", "zh_polish", "en_text", "code", "summarize", "general"),
        default="auto",
        help="任务类型提示，辅助 auto 模式精准路由",
    )
    parser.add_argument("--system", default=None, help="可选的系统提示词")
    parser.add_argument("--input", "-i", dest="input_file", default=None, help="输入文件路径（文本或 JSON）")
    parser.add_argument("--output", "-o", dest="output_file", default=None, help="输出文件路径（不填则打印到终端）")
    parser.add_argument("--json", dest="json_mode", action="store_true", help="要求返回 JSON 格式")
    parser.add_argument("--batch", action="store_true", help="开启批量打包模式（按行或 JSON 数组分批发送）")
    parser.add_argument("--batch-size", type=int, default=60, help="批量模式每批条数（建议 50~100，默认 60）")
    parser.add_argument("--instruction", default="", help="批量模式下的处理要求说明")
    parser.add_argument("--thinking", action="store_true", help="仅 DeepSeek：显式开启思考模式（默认关闭以省钱）")
    parser.add_argument("--check", action="store_true", help="执行三条线路连通性与配置自检")
    parser.add_argument("--verbose", "-v", action="store_true", help="打印路由与重试日志到 stderr")

    args = parser.parse_args(argv)
    agent = SubAgent(verbose=args.verbose)

    if args.check:
        report = agent.health_check()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        all_ok = all(v.get("ok") for v in report["routes"].values())
        return 0 if all_ok else 1

    # 批量模式
    if args.batch:
        if not args.input_file:
            parser.error("使用 --batch 时必须通过 --input 指定输入文件（每行一条或 JSON 数组）。")
        items = _load_batch_items(Path(args.input_file))
        instruction = args.instruction or args.prompt or "将以下韩文内容准确翻译为简洁中文。"

        def _prog(done: int, total: int) -> None:
            print(f"[进度] {done}/{total}", file=sys.stderr)

        results = agent.run_batch(
            items,
            instruction=instruction,
            provider=args.provider,
            task=args.task,
            batch_size=args.batch_size,
            on_progress=_prog if args.verbose else None,
        )

        # 输出格式：如果输出文件是 .json 或指定了 --json，输出 {原文: 结果} 映射；否则按行输出
        want_json = args.json_mode or (args.output_file and args.output_file.lower().endswith(".json"))
        if want_json:
            out_text = json.dumps(dict(zip(items, results)), ensure_ascii=False, indent=2)
        else:
            out_text = "\n".join(results)

        if args.output_file:
            Path(args.output_file).write_text(out_text, encoding="utf-8")
            print(f"已完成 {len(results)} 条，结果已写入: {args.output_file}", file=sys.stderr)
        else:
            print(out_text)
        return 0

    # 单次模式
    prompt_parts: list[str] = []
    if args.prompt:
        prompt_parts.append(args.prompt)
    if args.input_file:
        prompt_parts.append(Path(args.input_file).read_text(encoding="utf-8"))
    elif not args.prompt and not sys.stdin.isatty():
        prompt_parts.append(sys.stdin.read())

    full_prompt = "\n\n".join(p for p in prompt_parts if p).strip()
    if not full_prompt:
        parser.error("请提供提示词、--input 文件，或使用 --check 进行自检。")

    res = agent.run(
        full_prompt,
        provider=args.provider,
        task=args.task,
        system=args.system,
        json_mode=args.json_mode,
        enable_thinking=args.thinking,
    )
    if args.verbose:
        print(
            f"[sub_agent] 完成 | 线路={res.provider} | 模型={res.model} | 降级={res.fallback_used}",
            file=sys.stderr,
        )

    if args.output_file:
        Path(args.output_file).write_text(res.text, encoding="utf-8")
        print(f"结果已写入: {args.output_file}", file=sys.stderr)
    else:
        print(res.text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
