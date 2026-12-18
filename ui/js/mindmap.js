// The mind map now opens inside the ORION core (memorymap.js). Old bookmarks of /mindmap.html land here: ask the
// open HUD window to fly into its core, then close this tab.
try { const channel = new BroadcastChannel('orion-hud'); channel.postMessage({ mindMap: 'open' }); channel.close(); } catch { /* unsupported */ }
setTimeout(() => window.close(), 400);
