import asyncio
import sqlite3

from helpers.api import ApiHandler, Request, Response
from helpers import plugins
from usr.plugins.jev_router.helpers import preference_store as store


class RoutingStorage(ApiHandler):
    async def handle_request(self, request: Request) -> Response:
        # The framework may reuse a path-cached dispatcher across methods.
        if request.method != 'POST':
            return Response(status=405, headers={'Allow': 'POST'})
        return await super().handle_request(request)

    async def process(self, input: dict, request: Request) -> dict:
        if not isinstance(input, dict) or set(input) - {'action', 'version', 'confirmed'}:
            return dict(ok=False, error='Invalid storage request.')
        try:
            return await asyncio.to_thread(self._apply, input)
        except (ValueError, OSError, sqlite3.Error):
            return dict(ok=False, error='Refresh storage status. If unavailable, check permissions and backups.')

    @staticmethod
    def _apply(data):
        action = data.get('action')
        version = data.get('version')
        if action != 'status':
            if (action not in ('keep', 'schedule', 'restore', 'delete', 'export') or not isinstance(version, str)
                    or not version or (action != 'keep' and data.get('confirmed') is not True)):
                return dict(ok=False, error='Review and confirm this action first.')
            if action == 'export':
                from usr.plugins.jev_router.helpers.preference_archive import export_rules
                return dict(ok=True, archive=export_rules(version))
            if action == 'delete':
                cfg = plugins.get_plugin_config('jev_router', agent=None)
                if not isinstance(cfg, dict) or cfg.get('single_owner_preferences', False) is not False:
                    return dict(ok=False, error='Turn off remembering, save settings and reopen before deleting.')
                if not store.remove_if_confirmed(immediate_version=version):
                    raise ValueError('Missing database')
                return dict(ok=True, state='absent', retained=False, records=0, size_bytes=0, delete_on_uninstall=False)
            owner = store.open_installed().owner
            if action == 'restore':
                store.resume_retained(owner, confirmed=True, version=version)
            else:
                store.set_retention(owner, keep=action == 'keep', confirmed=True, version=version)
        return dict(ok=True, **store.storage_status(versioned=True))
