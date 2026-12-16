"""jev_router: policy read/write, provider rules, and band tuning."""
from pathlib import Path

from helpers.api import ApiHandler, Request, Response

POLICY_PATH = Path('/a0/usr/plugins/jev_router/routing-policy.yaml')
PRESETS_PATH = Path('/a0/usr/plugins/_model_config/presets.yaml')


class RoutingPolicy(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        from usr.plugins.jev_router.helpers import policy_store, webui_data

        try:
            if not isinstance(input, dict):
                raise policy_store.PolicyError('invalid_input')
            action = input.get('action', 'read')
            revision = input.get('revision')
            if 'revision' in input and (not isinstance(revision, str) or not revision.strip()):
                raise policy_store.PolicyError('invalid_input')
            if action == 'read':
                snapshot = policy_store.read_policy(POLICY_PATH)
                return {'ok': True, 'policy': snapshot.policy, 'revision': snapshot.revision}
            if action in ('write', 'set_auto_tune', 'set_pin', 'write_band_orders'):
                snapshot = policy_store.edit_policy(
                    POLICY_PATH, action, revision=revision, exclude=input.get('exclude'),
                    band=input.get('band'), pinned=input.get('pinned'),
                    enabled=input.get('enabled'), band_orders=input.get('band_orders'))
                return {'ok': True, 'error': None, 'revision': snapshot.revision}
            if action == 'tuning':
                from usr.plugins.jev_router.helpers import telemetry
                presets = webui_data.pool_preset_names(PRESETS_PATH)
                providers = webui_data.pool_providers(PRESETS_PATH)
                return {'ok': True,
                        'providers': providers,
                        **webui_data.tuning_report(
                            telemetry.default_db_path(), POLICY_PATH, presets,
                            pool_providers=providers)}
            if action == 'wire_sync':
                from usr.plugins.jev_router.helpers import auto_wire
                presets = webui_data.pool_preset_names(PRESETS_PATH)
                rep = auto_wire.sync_band_orders(
                    POLICY_PATH, presets,
                    POLICY_PATH.parent / 'wire-state.json',
                    revision=revision, strict=True, catalog_path=PRESETS_PATH)
                return {'ok': True,
                        'revision': rep.revision,
                        'report': {'added': rep.added,
                                   'pruned': rep.pruned,
                                   'pinned': getattr(rep, 'pinned', []),
                                   'unassigned': getattr(rep, 'unassigned', {}),
                                   'stale': getattr(rep, 'stale', []),
                                   'ts': rep.ts},
                        'unwired': auto_wire.unwired_presets(
                            POLICY_PATH, presets)}
            return {'ok': False, 'error': 'unknown action'}
        except policy_store.PolicyError as exc:
            return {'ok': False, 'error': str(exc)}
        except Exception:
            return {'ok': False, 'error': 'internal error'}
