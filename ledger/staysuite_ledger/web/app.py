"""The accounts app: StaySuite Ledger installed on a phone, tablet or PC as an app (a progressive web app).

Finance staff open the Ledger once in the browser and choose "Install" or "Add to Home Screen" (or use the installer
page on http://<server>:8081); after that it opens from its own navy icon, full screen. The service worker caches only
the look (style sheet, icons) and a "no connection" page: journals, invoices, bank lines and reports are never
stored on the device.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .common import render

router = APIRouter(include_in_schema=False)

VERSION = "accounts-app-1"       # change to make every device fetch the cached files again

MANIFEST = {
    "id": "/",
    "name": "StaySuite Accounts",
    "short_name": "Accounts",
    "description": "StaySuite Ledger: the hotel's accounts for the finance team",
    "start_url": "/?app=1",
    "scope": "/",
    "display": "standalone",
    "orientation": "any",
    "background_color": "#F6F7F5",
    "theme_color": "#1D3E6E",
    "icons": [
        {"src": "/static/ledger-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/static/ledger-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/static/ledger-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
    "shortcuts": [
        {"name": "HMS days", "url": "/hms", "icons": [{"src": "/static/ledger-192.png", "sizes": "192x192"}]},
        {"name": "Payments", "url": "/payments", "icons": [{"src": "/static/ledger-192.png", "sizes": "192x192"}]},
        {"name": "Bank", "url": "/bank", "icons": [{"src": "/static/ledger-192.png", "sizes": "192x192"}]},
        {"name": "Reports", "url": "/reports", "icons": [{"src": "/static/ledger-192.png", "sizes": "192x192"}]},
    ],
}

SERVICE_WORKER = """// StaySuite accounts app. Pages always come from the server; only the look and the offline page are cached.
const CACHE = '%s';
const SHELL = ['/offline', '/static/app.css', '/static/ledger-192.png', '/static/ledger-512.png'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const r = e.request;
  if (r.method !== 'GET') return;
  const url = new URL(r.url);
  if (url.origin !== location.origin) return;
  if (r.mode === 'navigate') {
    e.respondWith(fetch(r).catch(() => caches.match('/offline')));
  } else if (SHELL.includes(url.pathname)) {
    e.respondWith(fetch(r).then(res => {
      const copy = res.clone(); caches.open(CACHE).then(c => c.put(r, copy)); return res;
    }).catch(() => caches.match(r)));
  }
});
""" % VERSION


@router.get("/manifest.webmanifest")
def manifest():
    return JSONResponse(MANIFEST, media_type="application/manifest+json")


@router.get("/sw.js")
def service_worker():
    return Response(SERVICE_WORKER, media_type="text/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/offline", response_class=HTMLResponse)
def offline(request: Request):
    return render(request, "offline.html")
