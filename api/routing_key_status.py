"""jev_router: TypeSafe key onboarding status for the settings UI.

Reports whether routing is active, inactive because no key was ever
configured (fresh install), or blocked because a configured key is now
missing. Pure read: never records the configured marker.
"""
import os

from helpers.api import ApiHandler, Request, Response

NOTICES = {
    'never_configured': (
        'Routing is inactive: no TypeSafe API key has been configured. '
        'Set jev_api_key in Jev Router settings or TYPESAFE_API_KEY in '
        'Agent Zero secrets/environment to activate routing, or disable '
        'the plugin.'),
    'missing': (
        'Routing is blocked: a TypeSafe API key was configured before but '
        'is now missing or unusable. Restore the key to resume routing, or '
        'disable routing.'),
    'active': (
        'TypeSafe API key configured. Routing runs while routing is enabled.'),
}


class RoutingKeyStatus(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        try:
            from helpers import plugins
            from usr.plugins.jev_router.helpers import key_state
            agent = getattr(request, 'agent', None)
            cfg = plugins.get_plugin_config('jev_router', agent) or {}
            state = key_state.key_state(cfg, os.environ)
            return {'ok': True, 'key_state': state,
                    'active': state == 'active',
                    'needs_key': state != 'active',
                    'notice': NOTICES.get(state, '')}
        except Exception:
            return {'ok': False, 'key_state': None, 'active': False,
                    'needs_key': True, 'notice': NOTICES['never_configured']}
