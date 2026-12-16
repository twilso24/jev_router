from helpers.extension import Extension
from usr.plugins.jev_router import hooks


class RestoreJevShadow(Extension):
    def execute(self, **kwargs):
        hooks.restore_shadow()
