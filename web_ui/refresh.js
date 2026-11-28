(function () {
  const enabledKey = 'cloudsport.refresh.enabled';
  const intervalKey = 'cloudsport.refresh.interval';
  const supportedIntervals = ['1', '3', '5', '10', '30'];
  const callbacks = new Map();
  const toggle = document.getElementById('autoRefreshToggle');
  const intervalSelect = document.getElementById('autoRefreshInterval');
  const lastRefresh = document.getElementById('autoRefreshLast');
  const refreshButton = document.getElementById('refreshNowButton');
  let enabled = true, interval = '3';
  try {
    const savedEnabled=localStorage.getItem(enabledKey),savedInterval=localStorage.getItem(intervalKey);
    if(savedEnabled==='true' || savedEnabled==='false')enabled=savedEnabled==='true';
    if(supportedIntervals.includes(savedInterval))interval=savedInterval;
  } catch (_) { /* Preferences still work for this page without browser storage. */ }
  let timer = null;
  let running = null;
  let started = false;
  let domReady = document.readyState === 'complete';
  let pendingEnabledRefresh = false;

  function savePreferences() {
    try {localStorage.setItem(enabledKey,String(enabled));localStorage.setItem(intervalKey,interval);} catch (_) { /* Keep this page usable. */ }
  }

  function clearTimer() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  function schedule() {
    clearTimer();
    if (!started || !domReady || !enabled || document.hidden || running) return;
    timer = setTimeout(function () {
      timer = null;
      run(true);
    }, Number(interval) * 1000);
  }

  function run(automatic) {
    if (running) {
      if (automatic) pendingEnabledRefresh = true;
      return running;
    }
    clearTimer();
    if (refreshButton) refreshButton.disabled = true;
    const batch = Array.from(callbacks.values());
    running = Promise.allSettled(batch.map(function (callback) {
      return Promise.resolve().then(callback);
    })).then(function (results) {
      const succeeded = results.every(function (result) {
        return result.status === 'fulfilled' && result.value !== false;
      });
      if (automatic && succeeded && lastRefresh) {
        lastRefresh.textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
      }
      return succeeded;
    }).finally(function () {
      running = null;
      if (refreshButton) refreshButton.disabled = false;
      if (pendingEnabledRefresh && enabled && !document.hidden) {
        pendingEnabledRefresh = false;
        run(true);
        return;
      }
      pendingEnabledRefresh = false;
      schedule();
    });
    return running;
  }

  if (toggle) toggle.checked = enabled;
  if (intervalSelect) intervalSelect.value = interval;
  savePreferences();

  if (toggle) toggle.addEventListener('change', function () {
    enabled = toggle.checked;
    savePreferences();
    clearTimer();
    if (enabled && started && domReady && !document.hidden) run(true);
  });
  if (intervalSelect) intervalSelect.addEventListener('change', function () {
    if (supportedIntervals.includes(intervalSelect.value)) interval = intervalSelect.value;
    intervalSelect.value = interval;
    savePreferences();
    schedule();
  });
  if (refreshButton) refreshButton.addEventListener('click', function () {
    run(false);
  });
  document.addEventListener('visibilitychange', function () {
    clearTimer();
    if (!document.hidden && enabled && started && domReady) run(true);
  });

  document.addEventListener('DOMContentLoaded',function(){domReady=true;if(started)run(false);},{once:true});

  window.cloudsportRefresh = {
    register: function (name, callback) {
      if (typeof callback !== 'function') throw new TypeError('Refresh callback must be a function');
      callbacks.set(name, callback);
    },
    start: function () {
      if (started) return;
      started = true;
      if(domReady)run(false);
    },
    refreshNow: function () {
      return run(false);
    },
    getState: function () {
      return { enabled: enabled, interval: Number(interval), running: Boolean(running) };
    }
  };
}());
