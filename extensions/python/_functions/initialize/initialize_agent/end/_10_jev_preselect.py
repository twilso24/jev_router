"""Attach initialization-time Jev profile provenance to the returned config."""
from helpers.extension import Extension
from usr.plugins.jev_router.helpers import dynamic_switch as ds


class JevPreselectProvenance(Extension):
    def execute(self, data: dict = None, **kwargs) -> None:
        if not isinstance(data, dict):
            return
        pending = data.pop(ds.PENDING_SELECTION_KEY, None)
        budget = data.pop('_jev_init_budget', None)
        if data.get('exception') is not None:
            return
        result = data.get('result')
        if pending and getattr(result, 'profile', None) != pending.get('profile'):
            pending = None
        if result is None or not (pending or budget):
            return
        additional = getattr(result, 'additional', None)
        if not isinstance(additional, dict):
            additional = {}
            result.additional = additional
        if budget:
            additional['_jev_init_budget'] = budget
        if pending:
            additional[ds.CONFIG_SELECTION_KEY] = pending
