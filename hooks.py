"""jev_router lifecycle hooks.

Installs the typesafe-sdk dependency so the plugin works standalone.
Around plugin updates, snapshots the user-editable runtime files
(config.json, routing-policy.yaml), resets them to HEAD so the updater's
auto-stash cannot conflict, and restores the live copies afterwards.
"""
import json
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
    snapshot still holds the user's live content.
    """
    BACKUP_DIR.mkdir(exist_ok=True)
    for name in RUNTIME_FILES:
        src = ROOT / name
        dst = BACKUP_DIR / name
        if src.is_file() and not dst.exists():
            shutil.copy2(src, dst)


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


def _restore_runtime_files() -> None:
    """Restore the user's live runtime files after the update, then clean up."""
    for name in RUNTIME_FILES:
        snapshot = BACKUP_DIR / name
        if snapshot.is_file():
            shutil.copy2(snapshot, ROOT / name)
    if BACKUP_DIR.exists():
        shutil.rmtree(BACKUP_DIR, ignore_errors=True)


def install():
    """Install typesafe-sdk and restore live runtime files after an update."""
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "typesafe-sdk==0.6.0"]
    )
    _restore_runtime_files()
    config = ROOT / 'config.json'
    data = json.loads(config.read_text(encoding='utf-8')) if config.is_file() else None
    if isinstance(data, dict):
        data, changed = _migrate_config(data)
        if changed:
            _write_config_atomic(data)
    if isinstance(data, dict) and data.get('single_owner_preferences') is True:
        from usr.plugins.jev_router.helpers import preference_store
        preference_store.provision()


def restore_shadow():
    """Startup reads installation settings only. Fail closed on unavailable config."""
    from usr.plugins.jev_router.helpers import shadow_worker
    try:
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
    shadow_worker.shutdown()
    jev.close_clients()
    preference_store.remove_if_confirmed()


def save_plugin_config(project_name, agent_profile, settings, hook_context=None):
    """Provision only on installation-wide opt-in, never from scoped settings."""
    result = dict(settings)
    result, _changed = _migrate_config(result)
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
