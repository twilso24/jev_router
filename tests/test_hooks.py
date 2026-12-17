"""TDD: hooks.py must preserve runtime files across plugin updates.

pre_update() snapshots config.json/routing-policy.yaml and resets them to HEAD
so git.update_repo()'s stash-pop cannot conflict; install() restores them.
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_hooks(path: Path):
    spec = importlib.util.spec_from_file_location("jev_hooks_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def plugin_repo(tmp_path):
    """A git repo shaped like a deployed plugin with committed runtime files."""
    repo = tmp_path / "plugin"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "--allow-empty", "-q", "-m", "base"], cwd=repo, check=True)
    (repo / "config.json").write_text('{"enabled": true}\n')
    (repo / "routing-policy.yaml").write_text("band_orders:\n  light: [Default]\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-q", "-m", "runtime files"], cwd=repo, check=True)
    # user's live edits
    (repo / "config.json").write_text('{"enabled": true, "jev_api_key": "secret"}\n')
    (repo / "routing-policy.yaml").write_text(
        "band_orders:\n  light: [Efficient, Default]\n")
    # hooks.py under test lives beside the runtime files
    (repo / "hooks.py").write_text(
        (ROOT / "hooks.py").read_text(encoding="utf-8"), encoding="utf-8")
    return repo


def _dirty(repo: Path) -> list[str]:
    out = subprocess.run(["git", "status", "--porcelain", "--",
                          "config.json", "routing-policy.yaml"],
                         cwd=repo, capture_output=True, text=True, check=True)
    return [l for l in out.stdout.splitlines() if l.strip()]


def test_pre_update_backs_up_and_resets_runtime_files(plugin_repo):
    hooks = _load_hooks(plugin_repo / "hooks.py")
    hooks.pre_update()
    backup = plugin_repo / ".update-backup"
    assert (backup / "config.json").exists(), "pre_update must snapshot config.json"
    assert (backup / "routing-policy.yaml").exists(), "pre_update must snapshot policy"
    # snapshot holds the USER's live content, not HEAD
    assert "secret" in (backup / "config.json").read_text()
    # runtime files back at HEAD -> stash-pop cannot conflict
    assert _dirty(plugin_repo) == [], "runtime files must be clean after pre_update"


def test_install_restores_live_files_and_cleans_backup(plugin_repo):
    hooks = _load_hooks(plugin_repo / "hooks.py")
    hooks.pre_update()
    # simulate the update checking out new upstream versions
    (plugin_repo / "config.json").write_text('{"enabled": false, "upstream": 1}\n')
    hooks.install()
    live = (plugin_repo / "config.json").read_text()
    assert "secret" in live, "install must restore the user's live config"
    policy = (plugin_repo / "routing-policy.yaml").read_text()
    assert "Efficient" in policy, "install must restore the live band orders"
    assert not (plugin_repo / ".update-backup").exists(), "backup must be cleaned up"


def test_backup_survives_aborted_update(plugin_repo):
    """A second pre_update after an aborted update must not clobber the snapshot."""
    hooks = _load_hooks(plugin_repo / "hooks.py")
    hooks.pre_update()          # backup created with user content
    # update aborts -> runtime files stay reset at HEAD, install() never ran
    hooks.pre_update()          # user retries the update
    backup = plugin_repo / ".update-backup" / "config.json"
    assert "secret" in backup.read_text(), (
        "repeat pre_update must keep the first snapshot, not the reset content")


def test_install_without_backup_is_noop(plugin_repo):
    """Fresh install (no pre_update) must not fail or fabricate files."""
    subprocess.run(["git", "checkout", "HEAD", "--", "config.json"],
                   cwd=plugin_repo, check=True)
    hooks = _load_hooks(plugin_repo / "hooks.py")
    hooks.install()  # pip step runs; must not raise on missing backup
    assert (plugin_repo / "config.json").exists()


def test_single_owner_install(plugin_repo, tmp_path, monkeypatch):
    from usr.plugins.jev_router.helpers import preference_store as store
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    monkeypatch.setattr(hooks.subprocess, 'check_call', lambda *a, **k: None)
    data = tmp_path / 'private'
    monkeypatch.setattr(store, 'DATA_DIR', data, raising=False)
    hooks.install()
    assert not data.exists()
    (plugin_repo / 'config.json').write_text('{"single_owner_preferences":true}')
    hooks.install()
    assert data.is_dir() and data.stat().st_mode & 0o077 == 0
    db = store.open_installed()
    rule = store.Rule('conversation', 'c', 'exclude', 'provider:x', 200)
    db.apply('one', 0, [rule], now=1)
    hooks.pre_update()
    hooks.install()
    assert store.open_installed().snapshot({'conversation':'c'}, now=2) == (1, [rule])
    hooks.uninstall()
    assert store.open_installed().owner == db.owner
    db.path.unlink()
    with pytest.raises(FileNotFoundError):
        hooks.install()
    assert not db.path.exists()


def test_global_storage_opt_in_after_install(plugin_repo, tmp_path, monkeypatch):
    from usr.plugins.jev_router.helpers import preference_store as store
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    data = tmp_path / 'private'
    monkeypatch.setattr(store, 'DATA_DIR', data)
    settings = {'single_owner_preferences': True, 'enabled': True}
    for project, profile in [('p', ''), ('', 'developer')]:
        assert 'single_owner_preferences' not in hooks.save_plugin_config(project, profile, settings)
        assert not data.exists()
    assert hooks.save_plugin_config('', '', settings, hook_context={'caller':'api'}) == settings
    owner = store.open_installed().owner
    hooks.save_plugin_config('', '', {'single_owner_preferences': False})
    assert store.open_installed().owner == owner
    assert settings['single_owner_preferences'] is True


def test_retention_consent(plugin_repo, tmp_path, monkeypatch):
    from usr.plugins.jev_router.helpers import preference_store as store
    import sqlite3
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    db = store.provision()
    other = store.DATA_DIR / 'unrelated'
    other.write_text('safe')
    with pytest.raises(PermissionError):
        store.set_retention(db.owner, keep=False, confirmed=False)
    with pytest.raises(PermissionError):
        store.set_retention('wrong', keep=False, confirmed=True)
    store.set_retention(db.owner, keep=False, confirmed=True)
    store.set_retention(db.owner, keep=True)
    hooks.uninstall()
    assert store.open_installed().owner == db.owner
    store.set_retention(db.owner, keep=False, confirmed=True)
    hooks.pre_update()
    assert store.open_installed().owner == db.owner
    sidecar = db.path.with_name(db.path.name + '-wal')
    sidecar.write_text('unverified')
    with pytest.raises(PermissionError):
        hooks.uninstall()
    assert db.path.exists() and sidecar.read_text() == 'unverified'
    sidecar.unlink()
    writer = sqlite3.connect(db.path)
    try:
        writer.execute('BEGIN IMMEDIATE')
        with pytest.raises(sqlite3.OperationalError):
            hooks.uninstall()
        assert db.path.exists()
    finally:
        writer.close()
    hooks.uninstall()
    hooks.uninstall()
    assert not db.path.exists() and other.read_text() == 'safe'


def test_uninstall_rejects_links(plugin_repo, tmp_path, monkeypatch):
    from usr.plugins.jev_router.helpers import preference_store as store
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    db = store.provision()
    store.set_retention(db.owner, keep=False, confirmed=True)
    saved = tmp_path / 'saved'
    db.path.rename(saved)
    db.path.symlink_to(saved)
    with pytest.raises(PermissionError):
        hooks.uninstall()
    assert saved.exists() and db.path.is_symlink()


def test_reinstall_requires_fresh_consent(plugin_repo, tmp_path, monkeypatch):
    from usr.plugins.jev_router.helpers import preference_store as store
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    monkeypatch.setattr(hooks.subprocess, 'check_call', lambda *a, **k: None)
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    db = store.provision()
    rule = store.Rule('conversation', 'c', 'exclude', 'provider:x', 200)
    db.apply('one', 0, [rule], now=1)
    hooks.uninstall()
    (plugin_repo / 'config.json').write_text('{"single_owner_preferences":true}')
    hooks.install()
    hooks.save_plugin_config('', '', {'single_owner_preferences': True})
    with pytest.raises(PermissionError):
        db.snapshot({'conversation':'c'}, now=2)
    with pytest.raises(PermissionError):
        store.open_installed().apply('two', 1, [rule], now=2)
    for owner, confirmed in [('wrong', True), (db.owner, False)]:
        with pytest.raises(PermissionError):
            store.resume_retained(owner, confirmed=confirmed)
    store.resume_retained(db.owner, confirmed=True)
    assert store.open_installed().snapshot({'conversation':'c'}, now=2) == (1, [rule])


def test_interrupted_uninstall_cancels_proposal(plugin_repo, tmp_path, monkeypatch):
    from usr.plugins.jev_router.helpers import preference_store as store
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    db = store.provision()
    rule = store.Rule('global', db.owner, 'exclude', 'provider:x', None)
    token = db.propose_global('chat', 'original', 0, rule, now=1)
    hooks.uninstall()  # Framework directory deletion interrupted after hook.
    hooks.uninstall()  # Retry while plugin files still exist.
    store.resume_retained(db.owner, confirmed=True)
    with pytest.raises(ValueError):
        db.apply('original', 0, [rule], confirmation=('chat', token), now=2)
    assert db.snapshot({}, now=3) == (0, [])


def test_switch_migration_on_save(plugin_repo):
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    legacy = {'enabled': True, 'delegation_mode': 'advise', 'dynamic_switch_enabled': True}
    out = hooks.save_plugin_config('', '', legacy)
    assert out == {**legacy, 'dynamic_switch_enabled': False, 'switch_policy_version': 1}
    assert legacy['dynamic_switch_enabled'] is True  # input untouched
    migrated = dict(out, dynamic_switch_enabled=True)
    assert hooks.save_plugin_config('', '', migrated) == migrated  # explicit enable preserved
    assert hooks.save_plugin_config('', '', {'dynamic_switch_enabled': True}) == {'dynamic_switch_enabled': True}
    scoped = hooks.save_plugin_config('p', '', {'delegation_mode': 'auto', 'dynamic_switch_enabled': True})
    assert scoped['switch_policy_version'] == 1 and scoped['dynamic_switch_enabled'] is True
    assert 'single_owner_preferences' not in scoped


def test_switch_migration_on_install(plugin_repo):
    import json as _json
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    cfg = plugin_repo / 'config.json'
    cfg.write_text(_json.dumps({'enabled': True, 'delegation_mode': 'advise', 'dynamic_switch_enabled': True}))
    hooks.install()
    data = _json.loads(cfg.read_text())
    assert data['dynamic_switch_enabled'] is False and data['switch_policy_version'] == 1
    assert data['delegation_mode'] == 'advise'
    cfg.write_text(_json.dumps(data | {'dynamic_switch_enabled': True}))
    hooks.install()
    assert _json.loads(cfg.read_text())['dynamic_switch_enabled'] is True


def test_switch_migration_repeated_upgrades_preserve_edits(plugin_repo):
    import json as _json
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    cfg = plugin_repo / 'config.json'
    cfg.write_text(_json.dumps({'enabled': True, 'delegation_mode': 'advise', 'dynamic_switch_enabled': True}))
    hooks.install()  # legacy -> migrated off (v1)
    data = _json.loads(cfg.read_text())
    assert data['dynamic_switch_enabled'] is False and data['switch_policy_version'] == 1
    data['dynamic_switch_enabled'] = True  # separate explicit edit, delegation still advise
    cfg.write_bytes(_json.dumps(data).encode())
    before = cfg.read_bytes()
    for _ in range(2):
        hooks.pre_update()
        hooks.install()
        assert cfg.read_bytes() == before  # versioned: no re-migration, no rewrite
    reloaded = _load_hooks(plugin_repo / 'hooks.py')
    current = _json.loads(cfg.read_text())
    assert reloaded.save_plugin_config('', '', current) == current


def test_switch_replace_failure_preserves_original(plugin_repo, monkeypatch):
    import os
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    config = plugin_repo / 'config.json'
    original = b'{"delegation_mode":"advise","dynamic_switch_enabled":true}'
    config.write_bytes(original)

    def interrupted(src, dst):
        raise OSError('interrupted replace')

    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', interrupted)
        with pytest.raises(OSError, match='interrupted replace'):
            hooks._write_config_atomic({'switch_policy_version': 1})
    assert config.read_bytes() == original
    assert not list(plugin_repo.glob('.config-*.tmp'))
    hooks.install()
    assert hooks.json.loads(config.read_text()) == dict(
        delegation_mode='advise', dynamic_switch_enabled=False, switch_policy_version=1)


def test_total_budget_upgrade():
    hooks = _load_hooks(ROOT / 'hooks.py')
    old = {'jev_timeout_s': 1.5, 'jev_timeout': 30}
    new, changed = hooks._migrate_config(old)
    assert changed and new == {**old, 'jev_total_budget_s': 1.5}
    assert 'jev_total_budget_s' not in old
    new['jev_total_budget_s'] = 4
    assert hooks._migrate_config(new) == (new, False)
    assert hooks._migrate_config({}) == ({}, False)


def test_update_and_uninstall_retire_clients(plugin_repo, monkeypatch):
    from usr.plugins.jev_router.helpers import jev, preference_store
    events = []
    monkeypatch.setattr(jev, 'close_clients', lambda: events.append('close'))
    monkeypatch.setattr(preference_store, 'remove_if_confirmed', lambda: events.append('storage'))
    hooks = _load_hooks(plugin_repo / 'hooks.py')
    hooks.pre_update()
    hooks.uninstall()
    assert events == ['close', 'close', 'storage']


def test_conflict_without_install_restores_config_on_next_startup(plugin_repo, monkeypatch):
    """DirtyTreeConflictError skips install(); the next startup must recover."""
    hooks = _load_hooks(plugin_repo / "hooks.py")
    hooks.pre_update()
    # update aborts: repo restored, install() never ran, live files at HEAD
    assert "secret" not in (plugin_repo / "config.json").read_text()
    assert (plugin_repo / ".update-backup" / "config.json").exists()
    monkeypatch.setattr(hooks, "configure_shadow", lambda cfg: None)
    hooks.restore_shadow()
    assert "secret" in (plugin_repo / "config.json").read_text()
    assert "Efficient" in (plugin_repo / "routing-policy.yaml").read_text()
    assert not (plugin_repo / ".update-backup").exists()


def test_pip_failure_still_restores_config(plugin_repo, monkeypatch):
    hooks = _load_hooks(plugin_repo / "hooks.py")
    hooks.pre_update()
    (plugin_repo / "config.json").write_text('{"enabled": false, "upstream": 2}\n')
    (plugin_repo / "routing-policy.yaml").write_text("band_orders: {}\n")

    def failing_pip(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "pip")

    monkeypatch.setattr(hooks.subprocess, "check_call", failing_pip)
    with pytest.raises(subprocess.CalledProcessError):
        hooks.install()
    assert "secret" in (plugin_repo / "config.json").read_text()
    assert "Efficient" in (plugin_repo / "routing-policy.yaml").read_text()
    assert not (plugin_repo / ".update-backup").exists()


def test_successful_install_cleans_backup_and_tmp_files(plugin_repo, monkeypatch):
    hooks = _load_hooks(plugin_repo / "hooks.py")
    monkeypatch.setattr(hooks.subprocess, "check_call", lambda *a, **k: None)
    hooks.pre_update()
    hooks.install()
    assert "secret" in (plugin_repo / "config.json").read_text()
    assert not (plugin_repo / ".update-backup").exists()
    assert not list(plugin_repo.glob(".*.restore.tmp"))


def test_failed_restore_keeps_backup_for_retry(plugin_repo, monkeypatch):
    hooks = _load_hooks(plugin_repo / "hooks.py")
    hooks.pre_update()
    calls = {"n": 0}
    real_copy2 = hooks.shutil.copy2

    def flaky_copy2(src, dst, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:  # second snapshot restore fails
            raise OSError("disk interrupted")
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(hooks.shutil, "copy2", flaky_copy2)
    with pytest.raises(OSError, match="disk interrupted"):
        hooks.install()
    assert (plugin_repo / ".update-backup" / "config.json").exists(), \
        "backup must survive a failed restore"
    monkeypatch.setattr(hooks.shutil, "copy2", real_copy2)
    hooks.recover_pending_update()
    assert "secret" in (plugin_repo / "config.json").read_text()
    assert "Efficient" in (plugin_repo / "routing-policy.yaml").read_text()
    assert not (plugin_repo / ".update-backup").exists()
