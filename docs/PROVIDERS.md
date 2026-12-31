# Provider Templates

This directory contains configuration templates for various AI providers supported by **SHS Code**.

## How to Use Provider Templates

### Option 1 — Direct copy to `config.toml`

Copy a template directly to the project root:

```bash
cp providers/ollama.toml config.toml
```

### Option 2 — Use profiles

Move the template to your profiles directory and switch via an environment variable:

```bash
mkdir -p ~/.shscode/profiles/ollama
cp providers/ollama.toml ~/.shscode/profiles/ollama/config.toml
SHSCODE_PROFILE=ollama shscode "Your task"
```

---

## Provider Templates

### Ollama (Free / Local)

Runs models locally via [Ollama](https://ollama.com). Ensure `ollama serve` is running on port 11434.

```toml
[llm]
provider = "ollama"
base_url = "http://localhost:11434/v1"
api_key = "none"
model = "llama3.2:3b"
max_tokens = 4096
temperature = 0.0
```

- **Provider value:** `"ollama"` — uses the native `OllamaRouter` (offline router).
- **Model:** Any model you have pulled locally (e.g. `llama3.2:3b`, `mistral`, `qwen2.5`).
- **API key:** Not required; set to `"none"`.

---

### Ollama Cloud (API)

Paid cloud API from [ollama.com](https://ollama.com). Uses an OpenAI-compatible endpoint.

```toml
[llm]
provider = "ollama"
base_url = "https://ollama.com/v1"
api_key = "YOUR-OLLAMA-API-KEY"
model = "gpt-oss:120b"
max_tokens = 4096
temperature = 0.0
```

- **Provider value:** `"ollama"` — treated as the native Ollama router (uses `OllamaRouter`).
- **API key:** Obtain from your [ollama.com](https://ollama.com) account.
- **Model:** Cloud-hosted models like `gpt-oss:120b`.

---

### OpenRouter (Paid / API)

Access 200+ models (Claude, GPT-4, Gemini, etc.) through a single API key at [openrouter.ai](https://openrouter.ai).

```toml
[llm]
provider = "universal"
base_url = "https://openrouter.ai/api/v1"
api_key = "sk-or-v1-YOUR-OPENROUTER-KEY"
model = "anthropic/claude-3.5-sonnet"
max_tokens = 8192
temperature = 0.0

[llm.extra_headers]
"HTTP-Referer" = "https://github.com/shslab-org/SHS-Code"
"X-Title" = "SHS Code"
```

- **Provider value:** `"universal"` — uses `UniversalClient` (OpenAI-compatible HTTP request).
- **Extra headers:** `HTTP-Referer` and `X-Title` are required by OpenRouter for ranking.
- **Model:** Use OpenRouter model slugs (e.g. `anthropic/claude-3.5-sonnet`, `openai/gpt-4o`).

---

### 7LLM (Paid / API)

Standard OpenAI-compatible API from [7llm.com](https://7llm.com).

```toml
[llm]
provider = "universal"
base_url = "https://api.7llm.com/v1"
api_key = "YOUR-7LLM-API-KEY"
model = "gpt-4o"
max_tokens = 4096
temperature = 0.0
```

- **Provider value:** `"universal"` — routed through `UniversalClient`.
- **API key:** Obtain from your 7LLM account.

---

### Pollinations (Free / API)

Free OpenAI-compatible text generation API at [pollinations.ai](https://pollinations.ai). No API key required.

```toml
[llm]
provider = "universal"
base_url = "https://text.pollinations.ai/openai"
api_key = "none"
model = "openai"
max_tokens = 4096
temperature = 0.0
```

- **Provider value:** `"universal"` — routed through `UniversalClient`.
- **API key:** Not required; set to `"none"`.
- **Model:** Can be `openai`, `mistral`, `llama`, etc. depending on Pollinations endpoints.

---

### opencode (Native Provider / Free)

OpenAI-compatible endpoint powered by [opencode.ai](https://opencode.ai). Uses a public API key — no sign-up needed.

```toml
[llm]
provider = "openai"
base_url = "https://opencode.ai/zen/v1"
api_key = "public"
model = "deepseek-v4-flash-free"
max_tokens = 4096
temperature = 0.0
```

- **Provider value:** `"openai"` — uses the `OpenAIClient` HTTP adapter.
- **API key:** `"public"` — no personal key required.
- **Model:** `deepseek-v4-flash-free` (server-configured; other models may be available).

---

## Reproduce the provider matrix

From the source checkout, `python -m scripts.provider_matrix` uses a temporary registry and a loopback HTTP fixture. It never selects a live profile. The same `LLM` instance switches profiles between requests. The probe checks the endpoint, synthetic bearer token, model, effort, output limit, configured context limit, two streamed text pieces, final answer and cumulative fixture usage. The context setting is not a measurement of model capacity.

Linux host results (2026-12-31):

| Adapter | API | Fixture model | Effort | Output / context | Result |
|---|---|---|---|---:|---|
| OpenAI-compatible | Chat | local-chat | default | 128 / 4096 | PASS |
| OpenAI | Responses | gpt-5 | high | 256 / 8192 | PASS |
| OpenAI | Chat | local-reasoner | low | 384 / 12288 | PASS |
| OpenAI-compatible | Responses | gpt-6.3-astra | medium | 512 / 16384 | PASS |

**Optional live check (may incur charges).** Set `SHSCODE_MATRIX_BASE_URL` to a trusted HTTPS API root (HTTP only on loopback), including the version prefix if required, and `SHSCODE_MATRIX_MODEL` to the service's model ID. Supply `SHSCODE_MATRIX_API_KEY` through the environment only if required. Without this variable the probe sends `Bearer none`, not a saved or ambient vendor credential. Never put credentials in URLs or command arguments.

Run `python -m scripts.provider_matrix --live responses` **or** `python -m scripts.provider_matrix --live chat` for the selected protocol. Each invocation asks `UniversalClient` for a fixed two-letter answer with a 256-token output limit, no project context or tools. A non-streaming fallback, wrong answer or API error exits nonzero. Output omits endpoint, model, key, response body and exception message.

On this host the configured local proxy advertised only `claude-sonnet-4-5`. Live Responses and Chat checks both passed with one text delta each and the expected `OK` answer. The Chat probe exited 0 and printed `{"live": {"mode": "chat", "deltas": 1}}`. This verifies two protocols through one proxy, **not** upstream model identity, direct vendor access or other vendors. Ordinary automated tests use loopback fixtures even for the opt-in code path.

## How the LLM Router Selects Providers

The `LLM._build_backend()` method in `app/llm/llm.py` routes requests based on the `[llm] provider` field:

| `provider` value | Class used | Notes |
|---|---|---|
| `"mock"` | `MockLLM` | No-op for testing. |
| `"gguf"` | `GGUFRouter` | Local GGUF model file. |
| `"ollama"` | `OllamaRouter` | Local or cloud Ollama instance. |
| `"huggingface"`, `"hf"` | `HuggingFaceRouter` | Hugging Face inference. |
| `"universal"`, `"openrouter"`, `"lmstudio"`, `"openai-compat"`, `"groq"`, `"together"`, `"perplexity"` | `UniversalClient` | **Universal endpoint** — sends OpenAI-compatible HTTP requests to `base_url`. |
| `"openai"` | `OpenAIClient` | **HTTP** — extends `UniversalClient` with OpenAI defaults. |
| `"anthropic"` | `AnthropicClient` | **Official SDK** — uses the `anthropic` Python package. |
| `"google"`, `"gemini"` | `GoogleClient` | **Official SDK** — uses the `google-generativeai` package. |
| `"mistral"` | `MistralClient` | **Official SDK** — uses the `mistralai` package. |
| `"bedrock"` | `BedrockClient` | AWS Bedrock via `boto3`. |
| *(any other with `base_url` set)* | `UniversalClient` | Fallback universal endpoint. |

### Official SDK vs Universal Endpoint

- **Official SDK** providers (`anthropic`, `google`/`gemini`, `mistral`, `bedrock`) use the provider's native Python package. Streaming support varies by adapter.
- **OpenAI** and **universal** use the shared HTTP implementation for Chat Completions and Responses, including streaming.
- **Universal endpoint** (`provider = "universal"`) sends raw HTTP requests to any OpenAI-compatible `base_url`. This works with any provider that exposes an OpenAI-compatible REST API (OpenRouter, 7LLM, Pollinations, LM Studio, Groq, Together, Perplexity, etc.).
- If a `base_url` is set but the provider is empty or unrecognized and has no dedicated SDK handler, the router also falls back to `UniversalClient`.
