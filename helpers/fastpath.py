"""Only standalone greetings can bypass semantic judgment."""

_GREETINGS = frozenset(('ok thanks', 'hi', 'hello', 'hey', 'hello there', 'hey there', 'hey how are you'))


def is_trivial(message: str, attachments: list | None = None) -> bool:
    if attachments or not isinstance(message, str) or len(message) > 64:
        return False
    return message.strip().casefold().rstrip('!?.') in _GREETINGS
