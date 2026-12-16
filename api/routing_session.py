"""jev_router: session aggregates for the WebUI panel."""

from helpers.api import ApiHandler, Request, Response


class RoutingSession(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        try:
            from usr.plugins.jev_router.helpers import telemetry, webui_data
            from helpers import plugins as plugins_mod
            
            # Check if session aggregates is enabled in plugin config
            agent = getattr(request, 'agent', None)
            if agent is not None:
                cfg = plugins_mod.get_plugin_config('jev_router', agent) or {}
                if not cfg.get('obs_session_enabled', True):
                    return {'ok': True, 'sessions': [], 'disabled': True}
            
            db = telemetry.default_db_path()
            limit = input.get('limit') if isinstance(input.get('limit'), int) else 200
            result = webui_data.session_aggregates(db, limit=limit)
            if result.get('unavailable'):
                return {'ok': True, 'sessions': [], 'unavailable': True}
            return {'ok': True, 'sessions': result['sessions'], 'unavailable': False}
        except Exception:
            return {'ok': False, 'error': 'internal error',
                    'sessions': []}
