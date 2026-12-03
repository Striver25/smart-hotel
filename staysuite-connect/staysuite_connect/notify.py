"""Delivery of the Wi-Fi code to the guest. WhatsApp uses an approved template message."""
from __future__ import annotations

import logging
import os

import httpx

from .vouchers import Voucher

log = logging.getLogger("staysuite.notify")


class Notifier:
    def send_wifi(self, *, name: str, phone: str | None, email: str | None, v: Voucher) -> None:
        raise NotImplementedError


class LogNotifier(Notifier):
    """Used in development and tests: records what would be sent."""
    def __init__(self):
        self.sent: list[dict] = []

    def send_wifi(self, *, name, phone, email, v):
        msg = {"to": phone or email, "name": name, "username": v.username, "password": v.password,
               "link": v.login_url}
        self.sent.append(msg)
        log.info("wifi code for %s: %s", name, msg)


class WhatsAppNotifier(Notifier):
    """WhatsApp Business Platform (Cloud API) template message with the login link.

    Template must be approved in Meta Business Manager:
      'wifi_code'   (code-only, our system): {{1}} guest name, {{2}} Wi-Fi code, {{3}} login link
      'wifi_access' (user + password):       {{1}} guest name, {{2}} username, {{3}} password, {{4}} login link
    """
    def __init__(self, phone_number_id: str, token: str, api_version: str = "v21.0",
                 client: httpx.Client | None = None):
        self.url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
        self.http = client or httpx.Client(timeout=10, headers={"Authorization": f"Bearer {token}"})

    def send_wifi(self, *, name, phone, email, v):
        if not phone:
            return
        name_, values = (("wifi_code", (name, v.username, v.login_url)) if not v.password
                         else ("wifi_access", (name, v.username, v.password, v.login_url)))
        body = {
            "messaging_product": "whatsapp", "to": phone.lstrip("+"), "type": "template",
            "template": {"name": name_, "language": {"code": "en"},
                         "components": [{"type": "body", "parameters": [
                             {"type": "text", "text": t} for t in values]}]},
        }
        self.http.post(self.url, json=body).raise_for_status()


def notifier_from_env() -> Notifier:
    pid, token = os.getenv("ZC_WA_PHONE_NUMBER_ID"), os.getenv("ZC_WA_TOKEN")
    return WhatsAppNotifier(pid, token) if pid and token else LogNotifier()
