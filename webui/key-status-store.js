import { createStore } from '/js/AlpineStore.js';
import { callJsonApi } from '/js/api.js';

const FALLBACK_NOTICE = 'Routing status unavailable. Set jev_api_key in Jev Router settings or TYPESAFE_API_KEY in Agent Zero secrets/environment to activate routing, or disable the plugin.';

export const store = createStore('jevKeyStatus', {
  view: null,
  busy: false,
  async run() {
    if (this.busy) return;
    this.busy = true;
    try {
      const result = await callJsonApi('plugins/jev_router/routing_key_status', {});
      this.view = result?.ok ? result : {
        ok: false, key_state: null, active: false, needs_key: true,
        notice: FALLBACK_NOTICE,
      };
    } catch (error) {
      this.view = {
        ok: false, key_state: null, active: false, needs_key: true,
        notice: FALLBACK_NOTICE,
      };
    } finally {
      this.busy = false;
    }
  }
});
