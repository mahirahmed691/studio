// studio's service worker: makes the dashboard installable, shows render notifications, and a friendly page when
// the studio Mac can't be reached. It caches nothing private: pages and data always come from the Mac.
const OFFLINE = `<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0a0a0a"><title>studio</title>
<body style="margin:0;min-height:100vh;display:grid;place-items:center;background:#0a0a0a;color:#ecece6;font:14px/1.6 ui-monospace,Menlo,monospace;padding:24px;text-align:center">
<div><div style="width:56px;height:56px;margin:0 auto 18px;background:#ffd60a;border-radius:12px;display:grid;place-items:center;color:#000;font-weight:700">&gt;_</div>
<b style="font-size:17px">Can't reach your studio</b><p style="color:#8c8c86">You're offline, or the studio Mac is asleep or off.<br>It'll pick up where you left off.</p>
<button onclick="location.reload()" style="background:#ffd60a;border:0;padding:12px 22px;font:700 14px ui-monospace,monospace;border-radius:4px">try again</button></div>`;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", e => {
  if (e.request.mode !== "navigate") return;                    // everything else goes straight to the network
  e.respondWith(fetch(e.request).catch(() => new Response(OFFLINE, {headers: {"Content-Type": "text/html"}})));
});

// the push itself is empty: ask the studio (with this person's own sign-in) what happened
self.addEventListener("push", e => {
  e.waitUntil(fetch("/api/push/inbox", {credentials: "include", cache: "no-store"})
    .then(r => r.ok ? r.json() : {})
    .catch(() => ({}))
    .then(n => self.registration.showNotification(n.title || "studio", {
      body: n.body || "A render finished", icon: "/icons/icon-192.png", badge: "/icons/badge-96.png",
      tag: n.tag || "studio", data: {url: n.url || "/#/activity"}})));
});

self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = new URL(e.notification.data && e.notification.data.url || "/#/", self.location.origin).href;
  e.waitUntil(self.clients.matchAll({type: "window", includeUncontrolled: true}).then(cs => {
    const c = cs.find(x => x.url.startsWith(self.location.origin));
    if (c) return c.focus().then(w => (w || c).navigate ? (w || c).navigate(url) : null);
    return self.clients.openWindow(url);
  }));
});
