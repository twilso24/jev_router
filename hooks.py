"""jev_router lifecycle hooks.

Installs the typesafe-sdk dependency so the plugin works standalone.
Around plugin updates, snapshots the user-editable runtime files
(config.json, routing-policy.yaml), resets them to HEAD so the updater's
auto-stash cannot conflict, and restores the live copies afterwards.
"""
import json
import os
import shutil
from threading import Lock
import subprocess
import sys
from pathlib import Path

_shadow_save_lock = Lock()
ROOT = Path(__file__).resolve().parent
BACKUP_DIR = ROOT / ".update-backup"
RUNTIME_FILES = ("config.json", "routing-policy.yaml")


def _backup_runtime_files() -> None:
    """Snapshot the live runtime files before an update.

    Never overwrites an existing snapshot: a previous update attempt may have
    aborted after pre_update() reset the files to HEAD, and that first
    snapshot still holds the user's live content. Each snapshot is written
    atomically so an interrupted copy never looks like a complete backup.
    """
    BACKUP_DIR.mkdir(exist_ok=True)
    for name in RUNTIME_FILES:
        src = ROOT / name
        dst = BACKUP_DIR / name
        if not src.is_file() or dst.exists():
            continue
        tmp = BACKUP_DIR / f'.{name}.tmp'
        try:
            shutil.copy2(src, tmp)
            tmp.replace(dst)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


def _reset_runtime_files() -> None:
    """Reset runtime files to HEAD so the update stash cannot conflict."""
    for name in RUNTIME_FILES:
        src = ROOT / name
        if src.is_file():
            try:
                subprocess.run(
                    ["git", "checkout", "HEAD", "--", name],
                    cwd=ROOT, capture_output=True, check=False,
                )
            except OSError:
                pass


def _write_config_atomic(data) -> None:
    import os
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=ROOT, prefix='.config-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(data, fh)
            fh.write('\n')
        os.replace(tmp, ROOT / 'config.json')
    except BaseException:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _migrate_config(data):
    """Migrate explicit switch and judgment settings without filling inherited values."""
    from usr.plugins.jev_router.helpers import dynamic_switch
    migrated = dynamic_switch.migrate_switch_settings(data)
    legacy = data.get('jev_timeout_s')
    if ('jev_total_budget_s' not in migrated and type(legacy) in (float, int)
            and 0.5 <= legacy <= 30):
        migrated = dict(migrated, jev_total_budget_s=legacy)
    return migrated, migrated != data


def _restore_one_runtime_file(name: str) -> bool:
    """Atomically restore one snapshot and verify it matches. False if absent."""
    snapshot = BACKUP_DIR / name
    if not snapshot.is_file():
        return False
    expected = snapshot.read_bytes()
    target = ROOT / name
    tmp = ROOT / f'.{name}.restore.tmp'
    try:
        shutil.copy2(snapshot, tmp)
        tmp.replace(target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if target.read_bytes() != expected:
        raise OSError(f'restored {name} does not match its update snapshot')
    return True


def _restore_runtime_files() -> None:
    """Restore the user's live runtime files, deleting the backup only on success.

    Each file is replaced atomically and verified. The snapshot directory is
    removed only after every snapshot present has been restored, so a failed
    or interrupted restore keeps the user's content recoverable.
    """
    if not BACKUP_DIR.is_dir():
        return
    for name in RUNTIME_FILES:
        _restore_one_runtime_file(name)
    shutil.rmtree(BACKUP_DIR)


def recover_pending_update() -> None:
    """Restore runtime files left reset by a failed or interrupted update."""
    _restore_runtime_files()


def _note_configured_key(cfg) -> None:
    """Record the 'key was configured' marker when a key is available.

    Called from lifecycle hooks so a settings save or startup with a key
    (config field or TYPESAFE_API_KEY env) makes a later removal fail closed.
    """
    try:
        if not isinstance(cfg, dict):
            return
        from usr.plugins.jev_router.helpers import key_state
        key_state.observe_key_state(cfg, os.environ)
    except Exception:
        pass


def install():
    """Restore live runtime files first, then install typesafe-sdk."""
    # Restore before pip so a failing pip cannot leave live config at HEAD.
    _restore_runtime_files()
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "typesafe-sdk==0.6.0"]
    )
    config = ROOT / 'config.json'
    data = json.loads(config.read_text(encoding='utf-8')) if config.is_file() else None
    if isinstance(data, dict):
        data, changed = _migrate_config(data)
        if changed:
            _write_config_atomic(data)
    if isinstance(data, dict):
        _note_configured_key(data)
    if isinstance(data, dict) and data.get('single_owner_preferences') is True:
        from usr.plugins.jev_router.helpers import preference_store
        preference_store.provision()


def restore_shadow():
    """Startup reads installation settings only. Fail closed on unavailable config."""
    from usr.plugins.jev_router.helpers import shadow_worker
    try:
        # A failed or interrupted update may have left runtime files reset at
        # HEAD with the user's live copies still in .update-backup.
        recover_pending_update()
        from helpers import plugins
        configure_shadow(plugins.get_plugin_config('jev_router') or {})
    except Exception:
        shadow_worker.shutdown()


def configure_shadow(cfg):
    from usr.plugins.jev_router.helpers import shadow_worker, telemetry
    shadow_worker.configure(cfg, telemetry.default_db_path())


def pre_update():
    """Snapshot live runtime files and reset them before the repo update."""
    from usr.plugins.jev_router.helpers import jev
    from usr.plugins.jev_router.helpers import shadow_worker
    shadow_worker.shutdown()
    jev.close_clients()
    _backup_runtime_files()
    _reset_runtime_files()


def uninstall():
    """Do not remove typesafe-sdk; it may be used by other plugins."""
    from usr.plugins.jev_router.helpers import preference_store
    from usr.plugins.jev_router.helpers import jev
    from usr.plugins.jev_router.helpers import shadow_worker
    try:
        from usr.plugins.jev_router.helpers import key_state
        key_state.clear_key_configured()
    except Exception:
        pass
    shadow_worker.shutdown()
    jev.close_clients()
    preference_store.remove_if_confirmed()


def save_plugin_config(project_name, agent_profile, settings, hook_context=None):
    """Provision only on installation-wide opt-in, never from scoped settings."""
    result = dict(settings)
    result, _changed = _migrate_config(result)
    # A saved non-empty key (global or scoped) marks the install as configured
    # so a later removal keeps fail-closed behavior.
    _note_configured_key(result)
    if project_name or agent_profile:
        result.pop('single_owner_preferences', None)
        for key in ('shadow_collection', 'shadow_capacity', 'shadow_fraction', 'shadow_orders'):
            result.pop(key, None)
    elif result.get('single_owner_preferences') is True:
        from usr.plugins.jev_router.helpers import preference_store
        preference_store.provision()
    if not project_name and not agent_profile:
        if hook_context is not None and 'shadow_collection' in result:
            # Agent Zero calls this hook before writing. None suppresses a second write.
            with _shadow_save_lock:
                _write_config_atomic(result)
                configure_shadow(result)
            return None
        configure_shadow(result)
    return result
