'''TypeSafe key presence state for jev_router.

Fresh installs clone an empty ``jev_api_key``. Blocking every chat turn in
that state makes the plugin unusable before onboarding, so routing stays
inactive until a key has been observed. Once a key has been configured
(config field, TYPESAFE_API_KEY env, or a settings save), a private marker
file outside the plugin checkout records that fact; a later missing or
unusable key keeps fail-closed behavior.
'''
import os
from pathlib import Path

MARKER_NAME = 'key_configured'
KEY_ACTIVE = 'active'
KEY_MISSING = 'missing'
KEY_NEVER = 'never_configured'


def _state_dir():
    override = os.environ.get('JEV_ROUTER_STATE_DIR')
    if override:
        return Path(override)
    # Plugin helpers must not import the framework `helpers` namespace
    # package. Keep the marker outside the plugin checkout so updates and
    # reinstalls never touch it; this is Agent Zero's standard usr path.
    return Path('/a0/usr/jev_router')


def marker_path():
    try:
        return _state_dir() / MARKER_NAME
    except Exception:
        return None


def marker_present() -> bool | None:
    '''True (present), False (absent), or None when unreadable.'''
    try:
        path = marker_path()
        if path is None:
            return None
        return path.is_file()
    except Exception:
        return None


def key_was_configured() -> bool:
    '''True once a non-empty TypeSafe key has been observed.'''
    return marker_present() is True


def remember_key_configured() -> bool:
    '''Persist the private marker; never raises.'''
    try:
        path = marker_path()
        if path is None:
            return False
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_file():
            return True
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return True
    except FileExistsError:
        return True
    except Exception:
        return False


def clear_key_configured() -> bool:
    '''Remove the marker on uninstall; never raises.'''
    try:
        path = marker_path()
        if path is not None:
            path.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def key_state(cfg, environ=None) -> str:
    '''Return ``active``, ``missing``, or ``never_configured``.

    Pure read: never writes the marker, so status checks and unit tests
    cannot change configured state. ``active`` means a non-empty key is
    resolved now. ``missing`` means a key was configured previously (the
    marker exists) but is now absent. ``never_configured`` means a fresh
    install with no marker. Never raises.
    '''
    try:
        from . import jev as jev_mod
        env = os.environ if environ is None else environ
        key = jev_mod.resolve_api_key(cfg or {}, env)
    except Exception:
        key = ''
    if key:
        return 'active'
    if key_was_configured():
        return 'missing'
    return 'never_configured'


def observe_key_state(cfg, environ=None) -> str:
    '''key_state() for live hooks: records the marker when a key is seen.

    A key observed now (config, environment, or a settings save) makes the
    installation permanently fail closed if that key later disappears.
    Never raises.
    '''
    try:
        state = key_state(cfg, environ)
        if state == KEY_ACTIVE:
            remember_key_configured()
        return state
    except Exception:
        return KEY_MISSING
