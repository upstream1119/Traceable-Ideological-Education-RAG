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
    response_format = "json"
    system_prompt = ""

    def __init__(self):
        self.model = os.getenv("DACHUANG_OLLAMA_MODEL", OLLAMA_MODELS[0])
        self.name = "ollama:" + self.model

    def generate(self, prompt: str) -> LLMGenerationResult:
        if self.model not in OLLAMA_MODELS:
            return LLMGenerationResult("", "ollama", "invalid_model")
        messages = [{"role": "user", "content": prompt}]
        if self.system_prompt:
            messages.insert(0, {"role": "system", "content": self.system_prompt})
        payload = dict(model=self.model, messages=messages, stream=False, format=self.response_format,
                       options=dict(num_ctx=8192, temperature=0, num_predict=900), keep_alive="2m")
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
