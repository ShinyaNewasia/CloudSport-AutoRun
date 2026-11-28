'use strict';

(() => {
  const key = 'cloudsport.theme';
  const choices = new Set(['dark', 'light', 'system']);
  const root = document.documentElement;
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  let preference = 'light';

  try {
    const saved = localStorage.getItem(key);
    if (choices.has(saved)) preference = saved;
  } catch (_) {
    // The selected theme still works when browser storage is disabled.
  }

  function apply() {
    const dark = preference === 'dark' || (preference === 'system' && media.matches);
    const resolved = dark ? 'dark' : 'light';
    root.classList.toggle('dark', dark);
    root.dataset.theme = resolved;
    root.dataset.themePreference = preference;
    root.style.colorScheme = resolved;
    const meta = document.getElementById('colorSchemeMeta');
    if (meta) meta.content = resolved;
    const select = document.getElementById('themeSelect');
    if (select) select.value = preference;
  }

  apply();
  media.addEventListener('change', () => {
    if (preference === 'system') apply();
  });
  window.addEventListener('storage', event => {
    if (event.key !== key && event.key !== null) return;
    preference = choices.has(event.newValue) ? event.newValue : 'light';
    apply();
  });
  document.addEventListener('DOMContentLoaded', () => {
    const select = document.getElementById('themeSelect');
    if (!select) return;
    select.value = preference;
    select.addEventListener('change', () => {
      preference = choices.has(select.value) ? select.value : 'light';
      try { localStorage.setItem(key, preference); } catch (_) { /* Keep this tab usable. */ }
      apply();
    });
  });
})();
