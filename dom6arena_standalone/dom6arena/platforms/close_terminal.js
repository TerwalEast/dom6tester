// Only a finished, single-tab window on this launcher's own terminal device.
// Do not rely on the active window or change any Terminal preferences.
function run([device, windowId]) {
  if (!/^\/dev\/ttys\d+$/.test(device)) return;
  const terminal = Application("com.apple.Terminal");
  if (!terminal.running()) return;
  const ids = windowId ? [Number(windowId)] : terminal.windows.id();
  for (const id of ids) {
    try {
      const win = terminal.windows.byId(id);
      if (win.tabs.length !== 1) continue;
      const tab = win.tabs[0];
      if (tab.tty() !== device) continue;
      if (!windowId) {
        if (tab.processes().length) return String(id);
        continue;
      }
      if (tab.busy() || tab.processes().length) return;
      if (win.tabs.length === 1 && tab.tty() === device) win.close();
      return;
    } catch (_) {
      // The user's Terminal profile may have already closed this window.
    }
  }
}
