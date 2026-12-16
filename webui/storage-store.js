import { createStore } from '/js/AlpineStore.js';
import { callJsonApi } from '/js/api.js';
import { toastFrontendError, toastFrontendSuccess } from '/components/notifications/notification-store.js';

const prompts = {
  export: 'Download saved routing targets and schedules as unencrypted JSON? This file cannot restore preferences.',
  restore: 'Allow retained rules to apply when remembering is enabled?',
  schedule: 'Delete the preference database on uninstall? Existing backups will remain.',
  delete: 'Permanently delete all Jev routing preferences now? Existing backups and chats will remain.'
};
export const store = createStore('jevStorage', {
  view: null, busy: false, generation: 0,
  cleanup() { this.generation++; this.view = null; this.busy = false; },
  async run(action = 'status') {
    if (this.busy || (action !== 'status' && !this.view?.version)) return;
    if (prompts[action] && !window.confirm(prompts[action])) return;
    const id = ++this.generation;
    this.busy = true;
    try {
      const result = await callJsonApi('plugins/jev_router/routing_storage', {
        action, version: this.view?.version, confirmed: Boolean(prompts[action])
      });
      if (id !== this.generation) return;
      if (!result?.ok) throw new Error(result?.error || 'Refresh storage status.');
      if (action === 'export') {
        if (typeof result.archive !== 'string') throw new Error('Export unavailable.');
        const link = document.createElement('a');
        const url = URL.createObjectURL(new Blob([result.archive], { type: 'application/json' }));
        try {
          link.href = url;
          link.download = 'jev-preferences.json';
          link.click();
        } finally {
          setTimeout(() => URL.revokeObjectURL(url), 30000);
        }
        return;
      }
      this.view = result;
      if (action !== 'status') toastFrontendSuccess('Storage choice applied.', 'Jev Router');
    } catch (error) {
      if (id !== this.generation) return;
      this.view = null;
      toastFrontendError(error.message, 'Jev Router');
    } finally {
      if (id === this.generation) this.busy = false;
    }
  }
});
