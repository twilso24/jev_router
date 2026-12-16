"""jev_router: recent decisions + per-preset aggregates for the WebUI panel."""

from helpers.api import ApiHandler, Request, Response


class RoutingStats(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        try:
            from usr.plugins.jev_router.helpers import telemetry, webui_data
            db = telemetry.default_db_path()
            limit = input.get('limit') if isinstance(input.get('limit'), int) else 20
            return {'ok': True, **webui_data.stats_from_db(db, limit=limit)}
        except Exception:
            return {'ok': False, 'error': 'internal error',
                    'recent': [], 'totals': {'decisions': 0}, 'by_preset': {}}
