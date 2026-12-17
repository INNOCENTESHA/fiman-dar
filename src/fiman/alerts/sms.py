"""Send SMS through Africa's Talking (works with Vodacom, Airtel, Yas/Tigo and Halotel).

Credentials come from environment variables / GitHub secrets:
AT_USERNAME, AT_API_KEY, optional AT_SENDER_ID. Use username "sandbox" to test
without sending real messages.
"""

from __future__ import annotations

import os

import requests

LIVE_URL = "https://api.africastalking.com/version1/messaging"
SANDBOX_URL = "https://api.sandbox.africastalking.com/version1/messaging"


def send_sms(recipients: list[str], message: str, timeout: int = 30) -> dict:
    username = os.environ["AT_USERNAME"]
    url = SANDBOX_URL if username == "sandbox" else LIVE_URL
    data = {"username": username, "to": ",".join(recipients), "message": message}
    if os.environ.get("AT_SENDER_ID"):
        data["from"] = os.environ["AT_SENDER_ID"]
    resp = requests.post(
        url,
        data=data,
        headers={"apiKey": os.environ["AT_API_KEY"], "Accept": "application/json"},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()
