"""jev_router: recent decisions + per-preset aggregates for the WebUI panel."""

import os

from helpers.api import ApiHandler, Request, Response


def _key_state(request):
    """Pure-read key state for the panel notice; None when unavailable."""
    try:
        from helpers import plugins
        from usr.plugins.jev_router.helpers import key_state as key_state_mod
        agent = getattr(request, 'agent', None)
        cfg = plugins.get_plugin_config('jev_router', agent) or {}
        return key_state_mod.key_state(cfg, os.environ)
    except Exception:
        return None


class RoutingStats(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        try:
            from usr.plugins.jev_router.helpers import telemetry, webui_data
            db = telemetry.default_db_path()
            limit = input.get('limit') if isinstance(input.get('limit'), int) else 20
            return {'ok': True, 'key_state': _key_state(request),
                    **webui_data.stats_from_db(db, limit=limit)}
        except Exception:
            return {'ok': False, 'error': 'internal error',
                    'recent': [], 'totals': {'decisions': 0}, 'by_preset': {}}
