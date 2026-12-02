"""Reasoning capability, effort selection, and request kwargs shaping."""

import re

BAND_EFFORT = {
    'light': 'low',
    'medium': 'medium',
    'heavy': 'high',
}

# Same context key the a0_reasoning_effort plugin uses; we only *read* it.
_OVERRIDE_CONTEXT_KEY = 'a0_reasoning_effort_override'


def effort_for_band(band) -> str | None:
    """Map a complexity band to a reasoning effort; unknown band -> None."""
    try:
        if not isinstance(band, str):
            return None
        return BAND_EFFORT.get(band.strip().lower())
    except Exception:
        return None


# Compatibility ladder (plugin parity): providers whose own API accepts an
# effort shape LiteLLM does not describe. Ground truth, not a guess.
_GEMINI4_ARGON_EFFORTS = ('low', 'medium', 'high')
_CANONICAL_EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
_VENICE_PROVIDERS = frozenset({'a0_venice', 'venice'})
_CATALOG_PROVIDERS = _VENICE_PROVIDERS | {'openrouter'}

_CAPABILITY_CACHE: dict = {}
_CAPABILITY_CACHE_MAX = 64

# Effort shape accepted by providers (plugin parity: 1-64 safe chars).
_EFFORT_PATTERN = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}')


def _compat_efforts(provider, model):
    """Efforts from the compatibility table, or () when not applicable."""
    p = str(provider or '').strip().lower()
    m = str(model or '').strip().lower()
    if p in _GLM53_PROVIDERS and m in _GLM53_MODEL_IDS:
        return _GLM53_EFFORTS
    if p in _VENICE_PROVIDERS and m == 'gemini-4-argon':
        return _GEMINI4_ARGON_EFFORTS
    return ()


def _litellm_provider_id(provider):
    """Best-effort LiteLLM provider id for a configured provider.

    The framework owns provider metadata; when it is unreachable the plugin
    name itself is the best available answer. Never raises.
    """
    p = str(provider or '').strip().lower()
    try:
        import importlib
        import sys

        # The plugin's regular helpers package shadows the framework's
        # namespace package when the project root is on sys.path. Only bind
        # an already-loaded provider module or a genuine namespace package;
        # never import through the plugin package by mistake.
        module = sys.modules.get('helpers.providers')
        package = sys.modules.get('helpers')
        if (module is None and package is not None
                and getattr(package, '__file__', None) is None):
            module = importlib.import_module('helpers.providers')
        if module is not None:
            cfg = module.get_provider_config('chat', p) or {}
            mapped = str(cfg.get('litellm_provider') or '').strip().lower()
            if mapped:
                return 'openai' if mapped == 'other' else mapped
    except Exception:
        pass
    return p


def capability(provider, model, *, provider_catalog=None) -> dict:
    """Resolve exact-model evidence: LiteLLM, compatibility, then provider catalog.

    The optional callback supplies decoded catalog data for a provider ID.
    This core does no I/O and does not own catalog refresh or credentials.
    Only conclusive registry results are cached; a failed probe can recover.
    """
    unknown = {'support': 'unknown', 'source': 'none', 'efforts': ()}
    if not isinstance(provider, str) or not isinstance(model, str):
        return unknown
    p, m = provider.strip().lower(), model.strip()
    if not p or not m:
        return unknown
    lp = _litellm_provider_id(p)
    key = (p, m, lp)
    cached = _CAPABILITY_CACHE.get(key)
    if cached is not None:
        return cached.copy()
    cap = _registry_capability(lp, m)
    if cap is not None:
        if len(_CAPABILITY_CACHE) >= _CAPABILITY_CACHE_MAX:
            _CAPABILITY_CACHE.pop(next(iter(_CAPABILITY_CACHE)), None)
        _CAPABILITY_CACHE[key] = cap
        return cap.copy()
    compat = _compat_efforts(p, m)
    if compat:
        return {'support': 'supported', 'source': 'compatibility', 'efforts': compat}
    if provider_catalog is not None and p in _CATALOG_PROVIDERS:
        try:
            return _catalog_capability(p, m, provider_catalog(p)) or unknown
        except Exception:
            return unknown
    return unknown


def _effort_token(value) -> str:
    return value.strip().lower() if isinstance(value, str) else ''


def _catalog_efforts(values) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    efforts = dict.fromkeys(value for item in values
                            if _EFFORT_PATTERN.fullmatch(value := _effort_token(item)))
    return tuple(value for value in _CANONICAL_EFFORTS if value in efforts) + tuple(
        value for value in efforts if value not in _CANONICAL_EFFORTS)


def _catalog_capability(provider, model, catalog) -> dict | None:
    data = catalog.get('data') if isinstance(catalog, dict) else None
    if not isinstance(data, list):
        return None
    entry = next((item for item in data
                  if isinstance(item, dict) and item.get('id') == model), None)
    if entry is None:
        return None
    if provider in _VENICE_PROVIDERS:
        spec = entry.get('model_spec')
        details = spec.get('capabilities') if isinstance(spec, dict) else None
        if not isinstance(details, dict):
            return None
        if details.get('supportsReasoningEffort') is False:
            return {'support': 'unsupported', 'source': 'provider', 'efforts': ()}
        efforts = _catalog_efforts(details.get('reasoningEffortOptions'))
    else:  # OpenRouter; the caller restricts catalog lookup to known providers.
        details = entry.get('reasoning')
        if not isinstance(details, dict) or 'supported_efforts' not in details:
            return None
        values = details['supported_efforts']
        efforts = _CANONICAL_EFFORTS if values is None else _catalog_efforts(values)
        if details.get('mandatory') is True:
            efforts = tuple(value for value in efforts if value != 'none')
    if efforts:
        return {'support': 'supported', 'source': 'provider', 'efforts': efforts}
    return None


def _efforts_from_info(info) -> tuple:
    """Canonical effort values advertised by LiteLLM model metadata."""
    if not isinstance(info, dict):
        return ()
    efforts = []
    if info.get('supports_none_reasoning_effort') is True:
        efforts.append('none')
    if info.get('supports_minimal_reasoning_effort') is True:
        efforts.append('minimal')
    if info.get('supports_low_reasoning_effort') is not False:
        efforts.append('low')
    efforts.extend(('medium', 'high'))
    if info.get('supports_xhigh_reasoning_effort') is True:
        efforts.append('xhigh')
    if info.get('supports_max_reasoning_effort') is True:
        efforts.append('max')
    return tuple(efforts)


def _registry_capability(provider, model) -> dict | None:
    try:
        import litellm
        info = litellm.get_model_info(model=model, custom_llm_provider=provider)
        support = info.get('supports_reasoning') if isinstance(info, dict) else None
        if support is False:
            return {'support': 'unsupported', 'source': 'litellm', 'efforts': ()}
        if support is True:
            params = litellm.get_supported_openai_params(
                model=model, custom_llm_provider=provider)
            if 'reasoning_effort' in (params or ()):
                return {'support': 'supported', 'source': 'litellm',
                        'efforts': _efforts_from_info(info)}
    except Exception:
        pass
    return None


def supports_reasoning(provider, model) -> bool:
    """True only when support is confirmed (bool view of `capability`)."""
    return capability(provider, model)['support'] == 'supported'


def chat_override(agent, model_key: str) -> str:
    """Read the a0_reasoning_effort chat-level override for this model key.

    model_key is 'provider/model'. Returns '' when absent, mismatched, or
    any failure. Read-only; never writes context. Never raises.
    """
    try:
        context = getattr(agent, 'context', None)
        if context is None or not model_key:
            return ''
        stored = context.get_data(_OVERRIDE_CONTEXT_KEY)
        if not isinstance(stored, dict):
            return ''
        if str(stored.get('model') or '') != str(model_key):
            return ''
        return _effort_token(stored.get('effort'))
    except Exception:
        return ''


def resolve_effort(band, supported=True, chat_override: str = '',
                   preset_effort: str = '', enabled: bool = True,
                   reset: bool = False, allowed_efforts=None, *,
                   allow_custom_override: bool = False) -> str | None:
    """Select override, explicit preset, enabled band, or provider default.

    A custom override needs confirmed support, and an advertised list is
    authoritative when available. Unknown capability never selects new effort.
    An explicit reset ignores both override and band; it is not stored here.
    """
    if supported not in (True, 'supported'):
        return None
    override = '' if reset else _effort_token(chat_override)
    preset = _effort_token(preset_effort)
    if _EFFORT_PATTERN.fullmatch(override) and (
            allowed_efforts is None or override in allowed_efforts
            or (allow_custom_override and not allowed_efforts)):
        return override
    # Do not switch to automation after rejecting an explicit intent.
    selected = preset or (effort_for_band(band) if enabled and not reset and not override else None)
    if not selected or not _EFFORT_PATTERN.fullmatch(selected):
        return None
    if allowed_efforts is not None and selected not in allowed_efforts:
        return None
    return selected


# GLM-5.3 effort ladder and providers (parity with a0_reasoning_effort).
_GLM53_EFFORTS = ('low', 'high', 'max')
_GLM53_PROVIDERS = frozenset({'zai', 'zai_coding', 'a0_venice', 'venice'})
_GLM53_MODEL_IDS = frozenset(
    {'glm-5.3', 'z-ai-glm-5-3', 'z-ai-glm-5-3-flash'})


def _without_effort(kwargs: dict, *, keep: str = '') -> dict:
    """Remove effort fields except an existing match for explicit preset intent."""
    out = dict(kwargs)
    if not keep or _effort_token(out.get('reasoning_effort')) != keep:
        out.pop('reasoning_effort', None)
    extra = out.get('extra_body')
    if (isinstance(extra, dict) and 'reasoning_effort' in extra
            and (not keep or _effort_token(extra['reasoning_effort']) != keep)):
        out['extra_body'] = {k: v for k, v in extra.items() if k != 'reasoning_effort'}
    return out


def apply_to_model_kwargs(provider, model, kwargs, effort) -> dict:
    """Shape a selected effort without mutating unrelated request options."""
    out = dict(kwargs) if isinstance(kwargs, dict) else {}
    eff = _effort_token(effort)
    if not _EFFORT_PATTERN.fullmatch(eff):
        return out
    p = provider.strip().lower() if isinstance(provider, str) else ''
    ladder = _compat_efforts(p, model)
    if ladder and eff not in ladder:
        return out
    out = _without_effort(out)
    if ladder:
        extra = out.get('extra_body')
        extra = dict(extra) if isinstance(extra, dict) else {}
        extra['reasoning_effort'] = eff
        if p in {'zai', 'zai_coding'}:
            thinking = extra.get('thinking')
            extra['thinking'] = {**(thinking if isinstance(thinking, dict) else {}),
                                 'type': 'enabled'}
        out['extra_body'] = extra
    else:
        out['reasoning_effort'] = eff
    return out


def apply_for_route(agent, result, *, preset_effort: str = '', reset: bool = False,
                    enabled: bool = True, provider_catalog=None) -> str | None:
    """Apply a validated effort to a model from a RouteResult; no hook wiring.

    The caller supplies policy/preset intent separately from mutable model
    kwargs. Shared context is read-only, and reset cannot be inferred from an
    absent override (the reference plugin stores both states as None).
    """
    try:
        entry = getattr(result, 'entry', None)
        model = getattr(result, 'model', None)
        provider = getattr(entry, 'provider', '')
        model_name = getattr(entry, 'model', '')
        model_kwargs = getattr(model, 'kwargs', None)
        if not (isinstance(provider, str) and isinstance(model_name, str)
                and isinstance(model_kwargs, dict)):
            return None
        provider, model_name = provider.strip().lower(), model_name.strip()
        if not provider or not model_name:
            return None
        catalog_arg = {} if provider_catalog is None else {'provider_catalog': provider_catalog}
        cap = capability(provider, model_name, **catalog_arg)
        if cap['support'] == 'unknown':
            # Keep the existing configured value in its original location.
            # Never inject an override or re-shape a preset without evidence.
            preset = _effort_token(preset_effort)
            model.kwargs = _without_effort(
                model_kwargs, keep=preset if _EFFORT_PATTERN.fullmatch(preset) else '')
            return None
        ladder = _compat_efforts(provider, model_name)
        allowed = cap['efforts']
        if ladder:
            allowed = tuple(value for value in allowed if value in ladder)
        effort = resolve_effort(
            getattr(result, 'band', ''), supported=cap['support'],
            chat_override=chat_override(agent, f'{provider}/{model_name}') if not reset else '',
            preset_effort=preset_effort, reset=reset, enabled=enabled,
            allowed_efforts=allowed, allow_custom_override=not ladder)
        if effort is None:
            model.kwargs = _without_effort(model_kwargs)
            return None
        model.kwargs = apply_to_model_kwargs(provider, model_name, model_kwargs, effort)
        return effort
    except Exception:
        return None
