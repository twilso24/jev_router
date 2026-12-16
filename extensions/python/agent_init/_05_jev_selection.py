"""Claim Jev initialization provenance before profile settings are loaded."""
from helpers.extension import Extension
from usr.plugins.jev_router.helpers import dynamic_switch as ds


class JevSelectionOrigin(Extension):
    def execute(self, **kwargs) -> None:
        ds.claim_pending_selection(self.agent)
        additional = getattr(self.agent.config, 'additional', None)
        if isinstance(additional, dict) and self.agent.number == 0:
            budget = additional.pop('_jev_init_budget', None)
            if budget:
                mid, end = budget
                if not mid:
                    from usr.plugins.jev_router.helpers.signals import stage_anonymous
                    stage_anonymous(self.agent.context, end)
                    return
                deadlines = vars(self.agent.context).setdefault('_jev_deadlines', {})
                deadlines[mid] = min(deadlines.get(mid, end), end)
