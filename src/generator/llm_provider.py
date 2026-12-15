import http.client
import json
import os
from dataclasses import dataclass
from pathlib import Path

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI


ZHIPU_BASE_URL = "https://open.bigmodel.cn/api/paas/v4/"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
QWEN_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_ZHIPU_MODEL = "glm-4.5-air"
DEFAULT_DEEPSEEK_MODEL = "deepseek-v4-flash"
DEFAULT_QWEN_MODEL = "qwen-plus"
REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_ENV_PATH = REPO_ROOT / ".env.local"


def _read_local_env_value(name: str) -> str:
    if not LOCAL_ENV_PATH.exists():
        return ""

    for line in LOCAL_ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.lstrip("\ufeff")
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    return ""


@dataclass
class LLMGenerationResult:
    text: str
    provider_name: str
    status: str


class StubLLMProvider:
    name = "stub"

    def generate(self, prompt: str) -> LLMGenerationResult:
        return LLMGenerationResult(
            text="",
            provider_name=self.name,
            status="stub_no_external_call",
        )


class OpenAICompatibleLLMProvider:
    name = ""
    api_key_env = ""
    model_env = ""
    default_model = ""
    base_url = ""
    extra_body = None
    max_retries = 2
    max_tokens = 800
    timeout_seconds = 30
    system_prompt = ""

    def generate(self, prompt: str) -> LLMGenerationResult:
        api_key = (
            os.getenv(self.api_key_env, "").strip()
            or _read_local_env_value(self.api_key_env)
        )
        if not api_key:
            return LLMGenerationResult(
                text="",
                provider_name=self.name,
                status="missing_api_key",
            )

        model = (
            os.getenv(self.model_env, "").strip()
            or _read_local_env_value(self.model_env)
            or self.default_model
        )
        try:
            client = OpenAI(
                api_key=api_key,
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                max_retries=self.max_retries,
            )
            request = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
                "max_tokens": self.max_tokens,
            }
            if self.system_prompt:
                request["messages"].insert(0, {"role": "system", "content": self.system_prompt})
            if self.extra_body:
                request["extra_body"] = self.extra_body
            response = client.chat.completions.create(**request)
            usage = getattr(response, "usage", None)
            self.usage = {"model": model, "input_tokens": getattr(usage, "prompt_tokens", None),
                          "output_tokens": getattr(usage, "completion_tokens", None)}
            if getattr(response.choices[0], "finish_reason", None) == "length":
                return LLMGenerationResult(
                    text="",
                    provider_name=self.name,
                    status="truncated_response",
                )
            text = response.choices[0].message.content or ""
            text = text.strip()
            if not text:
                return LLMGenerationResult(
                    text="",
                    provider_name=self.name,
                    status="empty_response",
                )
            return LLMGenerationResult(
                text=text,
                provider_name=self.name,
                status="success",
            )
        except Exception as exc:
            # 不把异常正文返回给接口，避免意外泄露请求或认证信息。
            status = "provider_error"
            if isinstance(exc, APITimeoutError):
                status = "provider_timeout"
            elif isinstance(exc, APIConnectionError):
                status = "provider_connection_error"
            elif isinstance(exc, APIStatusError):
                status = {401: "provider_auth_error", 403: "provider_access_denied",
                          429: "provider_rate_limit", 400: "provider_invalid_request",
                          404: "provider_model_unavailable"}.get(exc.status_code, "provider_http_error")
            return LLMGenerationResult(
                text="",
                provider_name=self.name,
                status=status,
            )


class ZhipuLLMProvider(OpenAICompatibleLLMProvider):
    name = "zhipu"
    api_key_env = "ZAI_API_KEY"
    model_env = "DACHUANG_LLM_MODEL"
    default_model = DEFAULT_ZHIPU_MODEL
    base_url = ZHIPU_BASE_URL
    extra_body = {"thinking": {"type": "disabled"}}


class DeepSeekLLMProvider(OpenAICompatibleLLMProvider):
    name = "deepseek"
    api_key_env = "DEEPSEEK_API_KEY"
    model_env = "DACHUANG_DEEPSEEK_MODEL"
    default_model = DEFAULT_DEEPSEEK_MODEL
    base_url = DEEPSEEK_BASE_URL


class QwenLLMProvider(OpenAICompatibleLLMProvider):
    name = "qwen"
    max_retries = 0
    max_tokens = 1200
    extra_body = {"enable_thinking": False}
    api_key_env = "DASHSCOPE_API_KEY"
    model_env = "DACHUANG_QWEN_MODEL"
    default_model = DEFAULT_QWEN_MODEL
    base_url = QWEN_BASE_URL


OLLAMA_MODELS = ("qwen3:4b-instruct-2507-q4_K_M", "qwen3.5:4b")


def _object_schema(**fields):
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


def answer_schema(selection, quote_ids):
    quote = {"type": "string"}
    if quote_ids:
        quote["enum"] = list(quote_ids)
    if selection:
        return _object_schema(quote_ids={"type": "array", "items": quote, "maxItems": 4})
    support = _object_schema(quote_id=quote)
    paragraph = _object_schema(text={"type": "string"}, supports={"type": "array", "items": support})
    return _object_schema(paragraphs={"type": "array", "items": paragraph, "maxItems": 4})


def review_schema(graded, count):
    flag = {"type": "boolean"}
    fields = {"paragraph": {"type": "integer"}, "supported": flag}
    if graded:
        for key in ("subject_consistent", "sequence_consistent", "causality_supported",
                    "language_appropriate", "depth_appropriate", "coherent"):
            fields[key] = flag
    check = _object_schema(**fields, reason={"type": "string"})
    return _object_schema(answers_question=flag, checks={"type": "array", "items": check,
                                                        "minItems": count, "maxItems": count})


class OllamaProvider:
    """仅使用本机独立 Ollama，不读取云端密钥或代理。"""

    timeout_seconds = 18
    local_only = True
    response_format = "json"
    system_prompt = ""

    def __init__(self):
        self.model = os.getenv("DACHUANG_OLLAMA_MODEL", OLLAMA_MODELS[0])
        self.name = "ollama:" + self.model

    def generate(self, prompt: str) -> LLMGenerationResult:
        if self.model not in OLLAMA_MODELS:
            return LLMGenerationResult("", "ollama", "invalid_model")
        # Conservative UTF-8 byte ceiling for byte-level BPE. Reserve chat framing and output.
        if len((self.system_prompt + prompt).encode("utf8")) > 8192 - 900 - 128:
            return LLMGenerationResult("", self.name, "context_budget_exceeded")
        messages = [{"role": "user", "content": prompt}]
        if self.system_prompt:
            messages.insert(0, {"role": "system", "content": self.system_prompt})
        payload = dict(model=self.model, messages=messages, stream=False, format=self.response_format,
                       options=dict(num_ctx=8192, temperature=0, num_predict=900), keep_alive="10m")
        if self.model == "qwen3.5:4b":
            payload["think"] = False
        conn = http.client.HTTPConnection("127.0.0.1", 11435, timeout=self.timeout_seconds)
        try:
            conn.request("POST", "/api/chat", json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                return LLMGenerationResult("", self.name, f"http_{response.status}")
            data = json.loads(response.read())
            self.usage = {"model": self.model, "input_tokens": data.get("prompt_eval_count"),
                          "output_tokens": data.get("eval_count")}
            if data.get("done_reason") == "length":
                return LLMGenerationResult("", self.name, "truncated_response")
            content = data["message"]["content"]
            if data.get("done") is not True or not isinstance(content, str) or not content.strip():
                return LLMGenerationResult("", self.name, "empty_response")
            return LLMGenerationResult(content.strip(), self.name, "success")
        except TimeoutError:
            status = "timeout"
        except (OSError, http.client.HTTPException):
            status = "connection_error"
        except (ValueError, KeyError, TypeError, AttributeError):
            status = "invalid_response"
        finally:
            conn.close()
        return LLMGenerationResult("", self.name, status)


def get_llm_provider(provider_name: str):
    provider_name = (provider_name or "").strip().lower()
    if provider_name == "ollama":
        return OllamaProvider()
    if provider_name in {"zhipu", "glm", "glm-4.5-air"}:
        return ZhipuLLMProvider()
    if provider_name in {"deepseek", "deepseek-chat", "deepseek-v4-flash"}:
        return DeepSeekLLMProvider()
    if provider_name in {"qwen", "dashscope", "bailian", "qwen-plus"}:
        return QwenLLMProvider()
    return StubLLMProvider()

def invoke_model(provider, prompt, *, selection=False, hits=None, graded=False, count=None):
    """Apply provider-specific structured output rules at the model boundary."""
    from time import perf_counter
    from src.utils.runtime_audit import record_audit_event
    if isinstance(provider, OllamaProvider):
        if count is None:
            from src.reviewer.semantic_checker import _sentence_catalog
            provider.response_format = answer_schema(selection, _sentence_catalog(hits))
            if selection:
                provider.system_prompt += (
                    "先读query再从sentences复制编号。每个所问要点只选最直接的一句，"
                    "不为凑满四句添加背景。时序题每个事件各选一句，按发生时间排列。"
                )
            else:
                provider.system_prompt += (
                    "按问题逐项回答，每段只陈述一个要点，紧贴原句，supports中填写该要点的原句编号。"
                    "没有依据时返回空paragraphs。"
                )
        else:
            provider.response_format = review_schema(graded, count)
            provider.system_prompt += (
                "先通读全部段落判断是否答全问题，再单独判断每段是否有依据。"
                "段号从1开始。supported只判断本段陈述与对应原文是否一致，"
                "无需每段单独回答整个问题。原文照录也要检查是否断章取义。"
            )
    start = perf_counter()
    if hasattr(provider, "usage"):
        provider.usage = None
    result = provider.generate(prompt)
    record_audit_event("model_call", phase="generation" if count is None else "review",
                       duration_ms=round((perf_counter()-start)*1000, 2), status=result.status,
                       prompt_bytes=len(prompt.encode("utf8")), provider=result.provider_name, usage=getattr(provider, "usage", None))
    return result
