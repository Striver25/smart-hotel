"""The staff app: the PMS installed on a phone, tablet or PC as an app (a progressive web app).

Staff open the PMS once in the browser and choose "Install" or "Add to Home Screen"; after that it opens from
its own icon, full screen, without an address bar. The service worker caches only the app's look (style sheet,
icons) and a "no connection" page: guest data and pages are never stored on the device.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .routes import render

router = APIRouter(include_in_schema=False)

VERSION = "staff-app-1"          # change to make every device fetch the cached files again

MANIFEST = {
    "id": "/",
    "name": "Zuma Rock Staff",
    "short_name": "Zuma Staff",
    "description": "Zuma Rock Resort hotel system for staff",
    "start_url": "/?app=1",
    "scope": "/",
    "display": "standalone",
    "orientation": "any",
    "background_color": "#F6F7F5",
    "theme_color": "#1F5C4A",
    "icons": [
        {"src": "/static/staff-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/static/staff-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/static/staff-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
    "shortcuts": [
        {"name": "Room map", "url": "/rooms/map", "icons": [{"src": "/static/staff-192.png", "sizes": "192x192"}]},
        {"name": "Housekeeping", "url": "/hk", "icons": [{"src": "/static/staff-192.png", "sizes": "192x192"}]},
        {"name": "Staff clock", "url": "/clock", "icons": [{"src": "/static/staff-192.png", "sizes": "192x192"}]},
        {"name": "Ask the assistant", "url": "/assistant",
         "icons": [{"src": "/static/staff-192.png", "sizes": "192x192"}]},
    ],
}

SERVICE_WORKER = """// Zuma Rock staff app. Pages always come from the server; only the look and the offline page are cached.
const CACHE = '%s';
const SHELL = ['/offline', '/static/app.css', '/static/staff-192.png', '/static/staff-512.png'];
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


@router.get("/app", response_class=HTMLResponse)
def install_help(request: Request):
    """How to install the staff app on each kind of device. Open to everyone, so it works before sign-in."""
    return render(request, "app_install.html")
