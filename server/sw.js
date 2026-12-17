// SmartRecord service worker: shows the notifications the server sends to this phone (api.php notify).
// It caches nothing: the meeting list always comes from the server. The empty fetch handler is only there because
// browsers want one before they offer to install the page.

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});

self.addEventListener('push', event => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {body: event.data ? event.data.text() : ''};
  }
  event.waitUntil(self.registration.showNotification(data.title || 'SmartRecord', {
    body: data.body || '',
    tag: data.tag || undefined,      // the same meeting start replaces its notification instead of adding one
    icon: './icon-192.png',
    badge: './icon-192.png',
    data: {url: data.url || './'},
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = new URL((event.notification.data && event.notification.data.url) || './', self.registration.scope).href;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    for (const client of windows) {
      if (client.url.startsWith(self.registration.scope) && 'focus' in client) return client.focus();
    }
    return self.clients.openWindow(url);
  })());
});
