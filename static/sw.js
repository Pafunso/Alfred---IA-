// Service Worker do Alfred: só cuida do clique nas notificações de aprovação pendente.
// Sem cache e sem interceptar requisições (nada de conteúdo velho, nada de modo offline).
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const id = (e.notification.data || {}).id || '';
  e.waitUntil((async () => {
    const abertas = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    for (const c of abertas) {
      if ('focus' in c) { await c.focus(); c.postMessage({tipo: 'foco', id}); return; }
    }
    if (self.clients.openWindow) await self.clients.openWindow('/');
  })());
});
