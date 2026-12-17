from helpers.extension import Extension
from usr.plugins.jev_router.helpers import hot_reload


class RegisterJevHelperHotReload(Extension):
    def execute(self, **kwargs):
        hot_reload.register_watchdog()
