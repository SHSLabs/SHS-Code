from __future__ import annotations

"""
SHS Code — Custom Provider Registry
===================================
(spec §16, §17) Users can add unlimited custom AI providers (OpenAI-style
or other supported protocols) at runtime. Persisted at
~/.shscode/providers.json — survives restarts.

A provider entry:
  name        unique id (e.g. "my-nim")
  api_type    openai-compat (default) | openai | anthropic | google | ollama | gguf | hf
  base_url    endpoint (required for openai-compat)
  api_key     secret (masked in display)
  model       default model id
  models      optional list of known model ids (for /models)
  rpm         optional rolling-window rate limit (0/None = unlimited unless NIM)
  timeout_s   per-request timeout
  max_retries retry count
  headers     extra HTTP headers
  max_tokens / temperature
  enabled     bool

Integration: `provider_overlay()` merges a registry entry into the live
LLMConfig so LLM.switch() can rebuild the backend with it (spec §4: switch
must never destroy context — switching only rebuilds the backend; message
history lives in agent memory and is untouched).
"""

import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from copy import deepcopy
import logging
from urllib.parse import urlsplit
from uuid import uuid4

from app import env

logger = logging.getLogger('shscode')

_HOME = env.home_dir()
PROVIDERS_PATH = _HOME / "providers.json"

API_TYPES = {"openai-compat", "openai", "anthropic", "google", "ollama",
             "gguf", "hf", "huggingface", "mistral", "bedrock"}


def _credential_store(directory: Path):
    from app.secrets.store import FileSecretsStore
    from app.security.cipher import Cipher
    from cryptography.fernet import Fernet

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = os.getenv('SHSCODE_FERNET_KEY')
    if not key:
        # The default development cipher is ephemeral, but profiles survive restarts.
        path = directory / '.key'
        if not path.exists():
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(Fernet.generate_key())
        key = path.read_text(encoding='ascii').strip()
    return FileSecretsStore(str(directory), cipher=Cipher(key=key))


def _validate_endpoint(url: str) -> None:
    if not url:
        return
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or
            parsed.username is not None or parsed.query or parsed.fragment):
        raise ValueError('Use an HTTP(S) base URL without credentials, query or fragment.')
    if parsed.port == 0:
        raise ValueError('Invalid endpoint port.')

# Known model catalogs (for /models display when a custom provider doesn't
# enumerate models). Only used for hints — never restricts what user can set.
KNOWN_MODELS: Dict[str, List[str]] = {
    "openai": ["gpt-4o", "gpt-4o-mini", "gpt-4-turbo", "o3-mini", "o1"],
    "anthropic": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest",
                  "claude-3-5-haiku-latest"],
    "google": ["gemini-2.5-pro", "gemini-2.0-flash", "gemini-1.5-pro"],
    "mistral": ["mistral-large-latest", "codestral-latest", "mistral-small-latest"],
    "nvidia": ["meta/llama-3.1-405b-instruct", "meta/llama-3.1-70b-instruct",
               "deepseek-ai/deepseek-r1", "qwen/qwen2.5-coder-32b-instruct"],
    "ollama": ["llama3.2:3b", "qwen2.5-coder:7b", "deepseek-r1:8b"],
}


class ProviderRegistry:
    """Persistent, thread-safe registry of user-defined providers."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else PROVIDERS_PATH
        self._lock = threading.RLock()
        self._data: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self._data = raw
                except Exception as e:
                    logger.error(f"[Providers] load failed: {e}")

    @property
    def _store(self):
        return _credential_store(self.path.with_suffix('.secrets'))

    def _replace(self, name: str, entry: Optional[dict]) -> None:
        with self._lock:
            data = dict(self._data)
            old_ref = data.pop(name, {}).get('credential_reference')
            new_ref = None
            if entry is not None:
                data[name] = entry = deepcopy(entry)
                secrets = {k: entry.pop(k) for k in ('api_key', 'extra_api_keys', 'headers') if k in entry}
                if secrets:
                    entry.pop('credential_reference', None)
                    if any(secrets.values()):
                        new_ref = 'provider_' + uuid4().hex
                        self._store.set(new_ref, json.dumps(secrets))
                        entry['credential_reference'] = new_ref
                else:
                    new_ref = entry.get('credential_reference')
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile('w', dir=self.path.parent, delete=False,
                                                 encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=1)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(f.name, self.path)
            except Exception:
                if new_ref and new_ref != old_ref:
                    self._store.delete(new_ref)
                raise
            self._data = data
            if old_ref and old_ref != new_ref:
                self._store.delete(old_ref)

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def add(self, name: str, api_type: str = "openai-compat", base_url: str = "",
            api_key: str = "", model: str = "", models: Optional[List[str]] = None,
            rpm: Optional[int] = None, timeout_s: int = 1800,
            max_retries: int = 6, headers: Optional[Dict[str, str]] = None,
            max_tokens: int = 4096, temperature: float = 0.0,
            enabled: bool = True, *, extra_api_keys: Optional[List[str]] = None,
            thinking_support: Optional[bool] = None, context_limit: Optional[int] = None,
            display_name: str = '') -> Dict[str, Any]:
        name = name.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
            raise ValueError(f"invalid provider name: {name!r}")
        api_type = (api_type or "openai-compat").strip().lower()
        if api_type in ("hf",):
            api_type = "huggingface"
        if api_type not in API_TYPES:
            raise ValueError(f"api_type must be one of {sorted(API_TYPES)}")
        base_url = base_url.strip()
        _validate_endpoint(base_url)
        if api_type == 'openai-compat' and not base_url:
            raise ValueError('openai-compat provider requires base_url')
        if api_type in ('google', 'gguf', 'bedrock', 'mistral') and base_url:
            raise ValueError(f'{api_type} does not support a custom endpoint; use - in the CLI.')
        if thinking_support and api_type not in ('openai', 'openai-compat'):
            raise ValueError('Thinking level requires an OpenAI reasoning-effort adapter.')
        if extra_api_keys and api_type not in ('openai', 'openai-compat', 'anthropic'):
            raise ValueError('This adapter does not support key rotation.')
        if max_tokens <= 0 or (context_limit is not None and context_limit <= 0):
            raise ValueError('Token limits must be positive.')
        model = model.strip()
        entry = {
            'display_name': display_name or name,
            'extra_api_keys': extra_api_keys or [],
            'thinking_support': thinking_support,
            'context_limit': context_limit,
            "name": name,
            "api_type": api_type,
            "base_url": base_url.strip(),
            "api_key": api_key,
            "model": model,
            "models": list(dict.fromkeys(m.strip() for m in [model, *(models or [])] if m.strip())),
            "rpm": int(rpm) if rpm else 0,
            "timeout_s": int(timeout_s),
            "max_retries": int(max_retries),
            "headers": headers or {},
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            "enabled": enabled,
            "added_at": self._data.get(name, {}).get("added_at") or time.time(),
        }
        self._replace(name, entry)
        logger.info(f"[Providers] registered provider: {name} ({api_type})")
        return entry

    def edit(self, name: str, **changes: Any) -> Dict[str, Any]:
        """Update editable profile fields while preserving omitted credentials."""
        current = self.get(name)
        if not current:
            raise ValueError(f"No provider named {name}.")
        allowed = {
            'api_type', 'base_url', 'api_key', 'model', 'models', 'rpm',
            'timeout_s', 'max_retries', 'headers', 'max_tokens', 'temperature',
            'enabled', 'extra_api_keys', 'thinking_support', 'context_limit',
            'display_name',
        }
        values = {key: value for key, value in changes.items() if key in allowed}
        values.setdefault('api_key', current.get('api_key', ''))
        values.setdefault('extra_api_keys', current.get('extra_api_keys', []))
        values.setdefault('headers', current.get('headers', {}))
        values.setdefault('models', current.get('models', []))
        values.setdefault('display_name', current.get('display_name', name))
        values.setdefault('api_type', current['api_type'])
        values.setdefault('base_url', current.get('base_url', ''))
        values.setdefault('model', current.get('model', ''))
        values.setdefault('rpm', current.get('rpm', 0))
        values.setdefault('timeout_s', current.get('timeout_s', 1800))
        values.setdefault('max_retries', current.get('max_retries', 6))
        values.setdefault('max_tokens', current.get('max_tokens', 4096))
        values.setdefault('temperature', current.get('temperature', 0.0))
        values.setdefault('enabled', current.get('enabled', True))
        values.setdefault('thinking_support', current.get('thinking_support'))
        values.setdefault('context_limit', current.get('context_limit'))
        return self.add(name, **values)

    def remove(self, name: str) -> bool:
        name = name.strip().lower()
        with self._lock:
            if name not in self._data:
                return False
            self._replace(name, None)
            return True

    def get(self, name: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            entry = deepcopy(self._data.get(name.strip().lower()))
            if entry is None:
                return None
            if ref := entry.get('credential_reference'):
                try:
                    entry.update(json.loads(self._store.get(ref).get_secret_value()))
                except Exception as exc:
                    raise ValueError('Cannot unlock provider credentials. Check the secrets store and Fernet key.') from exc
            entry.setdefault('api_key', '')
            entry.setdefault('extra_api_keys', [])
            entry.setdefault('headers', {})
            return entry

    def list(self, masked: bool = True) -> List[Dict[str, Any]]:
        with self._lock:
            if not masked:
                return [self.get(name) for name in self._data]
            out = []
            for entry in self._data.values():
                item = deepcopy(entry)
                item.pop('headers', None)
                item.pop('extra_api_keys', None)
                item['api_key'] = '********' if item.get('credential_reference') or item.get('api_key') else '-'
                item.update(profile_id=item['name'], provider_kind=item['api_type'],
                            model_id=item.get('model'), output_limit=item.get('max_tokens'),
                            streaming_support=item['api_type'] in ('openai', 'openai-compat'),
                            tool_call_support=True if item['api_type'] in ('openai', 'openai-compat', 'anthropic') else None)
                out.append(item)
            return out

    def update(self, name: str, *, api_key=None, add_key=None, models=None, thinking_support=None) -> None:
        with self._lock:
            entry = self.get(name)
            if not entry:
                raise ValueError(f'No provider named {name}.')
            if api_key is not None:
                entry['api_key'] = api_key
            if add_key:
                if entry['api_type'] not in ('openai', 'openai-compat', 'anthropic'):
                    raise ValueError('This adapter does not support key rotation.')
                if not entry['api_key']:
                    entry['api_key'] = add_key
                elif add_key not in [entry['api_key'], *entry['extra_api_keys']]:
                    entry['extra_api_keys'].append(add_key)
            if models:
                entry['models'] = list(dict.fromkeys([*entry.get('models', []), *models]))
            if thinking_support is not None:
                if thinking_support and entry['api_type'] not in ('openai', 'openai-compat'):
                    raise ValueError('Thinking level unsupported by this adapter.')
                entry['thinking_support'] = thinking_support
            self._replace(entry['name'], entry)

    def set_enabled(self, name: str, enabled: bool) -> bool:
        with self._lock:
            e = self._data.get(name.strip().lower())
            if e:
                self._replace(e['name'], {**e, 'enabled': enabled})
                return True
            return False

    def models_for(self, name: str) -> List[str]:
        e = self.get(name)
        if not e:
            return []
        models = list(e.get("models") or [])
        if models:
            return models
        # NIM-style: model ids from catalog by heuristic
        for key, catalog in KNOWN_MODELS.items():
            if key in name or (e.get("base_url") and key in e["base_url"].lower()):
                return catalog
        return []

    async def test_connection(self, name: str, model: Optional[str] = None, *, timeout=15) -> dict:
        import asyncio
        from app.config import Config
        from app.llm.llm import LLM

        candidate = Config.get()._data.model_copy(deep=True)
        if not self.provider_overlay(name, candidate):
            raise ValueError('Unknown or disabled provider profile.')
        llm = candidate.llm
        llm.model = model or llm.model
        from app.llm.responses import reasoning_model, split_endpoint
        needs_room = reasoning_model(llm.model) or split_endpoint(llm.base_url or '')[1] == 'responses'
        llm.max_tokens = min(256 if needs_room else 16, llm.max_tokens)
        result = dict(operation='connection', profile_id=llm.profile_id, model=llm.model)
        client = None
        try:
            async with asyncio.timeout(timeout):
                client = LLM(cfg=candidate)
                # No agent, fallback, retry loop or run-health accounting for probes.
                response = await client._backend.chat([{'role': 'user', 'content': 'Reply OK.'}])
                if not isinstance(response['choices'][0]['message'], dict):
                    raise ValueError('Invalid completion')
            return dict(result, status='ok')
        except TimeoutError:
            return dict(result, status='timeout')
        except Exception as exc:
            return dict(result, status='failed', error=type(exc).__name__)
        finally:
            if client:
                await client.cleanup_backend()

    async def discover_models(self, name: str, *, timeout=15) -> dict:
        import aiohttp
        entry = self.get(name)
        if not entry or not entry.get('enabled'):
            raise ValueError('Unknown or disabled provider profile.')
        result = dict(operation='discovery', profile_id=entry['name'])
        kind = entry['api_type']
        if kind not in ('openai', 'openai-compat', 'ollama'):
            return dict(result, status='unsupported')
        ollama = kind == 'ollama'
        base = entry.get('base_url') or ('http://localhost:11434' if ollama else 'https://api.openai.com/v1')
        if not ollama:
            from app.llm.responses import split_endpoint
            base = split_endpoint(base)[0]
        url = base.rstrip('/') + ('/api/tags' if ollama else '/models')
        headers = dict(entry.get('headers') or {})
        if entry.get('api_key'):
            headers['Authorization'] = 'Bearer ' + entry['api_key']
        try:
            async with aiohttp.ClientSession(trust_env=True, timeout=aiohttp.ClientTimeout(total=timeout)) as session:
                async with session.get(url, headers=headers, allow_redirects=False) as response:
                    if response.status != 200:
                        return dict(result, status='failed', error=f'HTTP {response.status}')
                    body = await response.json()
            ids = [item['name' if ollama else 'id'] for item in body['models' if ollama else 'data']]
            if not all(isinstance(m, str) and m and m.isprintable() for m in ids):
                raise ValueError('Invalid model list')
            return dict(result, status='ok', models=ids)
        except TimeoutError:
            return dict(result, status='timeout')
        except Exception as exc:
            return dict(result, status='failed', error=type(exc).__name__)

    # ------------------------------------------------------------------
    # Overlay onto live config (used by LLM.switch / CLI /provider)
    # ------------------------------------------------------------------

    def provider_overlay(self, name: str, cfg: Any) -> bool:
        """Merge registry entry into a live LLMConfig object (in place).
        Returns True when applied."""
        e = self.get(name)
        if not e or not e.get("enabled"):
            return False
        llm = cfg.llm
        api_type = e["api_type"]

        if api_type not in API_TYPES:
            raise ValueError('Unknown provider protocol.')
        llm.profile_id = e['name']
        llm.api_mode = 'auto'
        llm.provider = 'universal' if api_type == 'openai-compat' else api_type
        llm.base_url = e.get('base_url') or None
        if api_type in ('google', 'gguf'):
            llm.base_url = None
        elif api_type == 'ollama' and not llm.base_url:
            llm.base_url = 'http://localhost:11434'
        llm.thinking_level = 'default'
        llm.thinking_support = e.get('thinking_support')
        llm.context_limit = e.get('context_limit')
        llm.api_key = e.get('api_key') or None
        llm.extra_api_keys = e.get('extra_api_keys') or []
        if e.get("model"):
            llm.model = e["model"]
        llm.max_tokens = e.get("max_tokens", llm.max_tokens)
        llm.temperature = e.get("temperature", llm.temperature)
        llm.timeout = e.get("timeout_s", llm.timeout)
        llm.max_retries = e.get("max_retries", llm.max_retries)
        llm.extra_headers = dict(e.get('headers') or {})
        # Per-provider custom rate limit (spec §6/§7): entry rpm > 0 overrides
        # the global [llm.rate_limit].rpm for this provider; entry rpm 0
        # restores the global baseline. Provider DEFAULTS (e.g. NIM 40) are
        # resolved later by the limiter when no custom limit applies.
        if getattr(llm, "rate_limit", None) is not None:
            overlay_rpm_apply(llm.rate_limit, e.get("rpm"))
        return True


_registry: Optional[ProviderRegistry] = None

# Baseline global [llm.rate_limit].rpm captured before any per-provider
# overlay mutated it, so switching away from a provider restores the user's
# global setting instead of leaking the previous provider's custom limit.
_overlay_state: Dict[str, Any] = {"base_rpm": None}


def overlay_rpm_apply(rl_cfg: Any, entry_rpm: Any) -> int:
    """Apply a per-provider custom RPM onto the live rate-limit config.

    Precedence (user spec §6/§7):
      entry rpm > 0            -> custom limit for this provider (wins)
      entry rpm 0/absent       -> restore the global baseline
    Returns the effective rpm now set on the config object.
    """
    if _overlay_state["base_rpm"] is None:
        _overlay_state["base_rpm"] = int(getattr(rl_cfg, "rpm", 0) or 0)
    if int(entry_rpm or 0) > 0:
        rl_cfg.rpm = int(entry_rpm)
    else:
        rl_cfg.rpm = int(_overlay_state["base_rpm"] or 0)
    return int(rl_cfg.rpm)


def get_providers() -> ProviderRegistry:
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry
