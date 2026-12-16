"""Keep authored content separate from framework framing and attachment bytes."""
import hashlib
import json
import re
from dataclasses import dataclass


def _voice(text):
    return re.sub(r'^\(voice\)\s*', '', text.strip(), flags=re.I)


def _decode(raw):
    text = _voice(raw)
    protocol = text.startswith('[PROTOCOL]\n') or text.startswith('[PROTOCOL]\r\n')
    rest = text.removeprefix('[PROTOCOL]').lstrip() if protocol else text
    decoder = json.JSONDecoder()
    while rest.startswith('{'):
        try:
            obj, end = decoder.raw_decode(rest)
        except (ValueError, RecursionError):
            break
        tail = rest[end:].lstrip()
        if not tail or tail.startswith(('[EXTRAS]', '[PROTOCOL]')):
            if any(k in obj for k in ('user_message', 'user_intervention', 'attachments')):
                return obj
            break
        if not protocol:
            break
        rest = tail
    return None


def _authored(obj):
    value = obj.get('user_message', obj.get('user_intervention', ''))
    return _voice(value) if isinstance(value, str) else ''


def extract_user_text(raw: str) -> str:
    if not isinstance(raw, str):
        return ''
    obj = _decode(raw)
    if obj is not None:
        return _authored(obj)
    # Legacy display-only recovery. Never authorize state from a partial object.
    match = re.search(r'"user_message"\s*:\s*"([^"\n]*)$', raw)
    return match[1] if match else _voice(raw)


def _get(item, key, default=None):
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _latest(messages):
    for msg in reversed(messages or []):
        if _get(msg, 'role', _get(msg, 'type')) in ('human', 'user'):
            return msg
    return None


@dataclass(frozen=True)
class RoutingInput:
    text: str
    attachments: tuple[str, ...]
    delivery_id: str
    digest: str


def routing_input(messages, current=None):
    # Agent Zero loses message IDs when projecting history to LangChain.
    # Prefer its original user record, never an ID from a different message.
    msg = current if current is not None else _latest(messages)
    content = _get(msg, 'content', '')
    mid = _get(msg, 'id') or _get(msg, 'message_id') or ''
    parts = content if isinstance(content, list) else [content]
    texts, files = [], []
    for part in parts:
        if isinstance(part, str):
            texts.append(part)
        elif isinstance(part, dict):
            if part.get('type') in ('image', 'image_url', 'input_image', 'media', 'file', 'input_file', 'audio'):
                files.append(part)
            elif part.get('type', 'text') in ('text', 'input_text') and isinstance(part.get('text'), str):
                texts.append(part['text'])
    raw = ' '.join(texts)
    obj = content if isinstance(content, dict) and 'type' not in content and 'text' not in content else _decode(raw)
    if obj is not None:
        if (obj.keys() - {'user_message', 'user_intervention', 'attachments', 'system_message'}
                or ('user_message' in obj and 'user_intervention' in obj)):
            mid = ''
        text = _authored(obj)
        if isinstance(obj.get('attachments'), list):
            files.extend(obj['attachments'])
        if not isinstance(obj.get('user_message', obj.get('user_intervention')), str) and not files:
            mid = ''
    else:
        text = _voice(raw)
        if raw.lstrip().startswith(('{', '[PROTOCOL]')) or '"user_message"' in raw:
            mid = ''
    kinds = []
    for item in files:
        image = _get(item, 'type') in ('image', 'image_url', 'input_image', 'media')
        if isinstance(item, str):
            image = item.lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.avif'))
        kinds.append('image' if image else 'file')
    mid = mid.strip() if isinstance(mid, str) else ''
    payload = json.dumps([mid, text, files], sort_keys=True, default=str)
    return RoutingInput(text, tuple(kinds), mid, hashlib.sha256(payload.encode()).hexdigest())


def last_human_text(messages) -> str:
    return routing_input(messages).text


def has_image_parts(messages) -> bool:
    return 'image' in routing_input(messages).attachments
