from functools import lru_cache

from app.config import get_settings
from app.notify.base import ConsoleNotifier, Message, Notifier, SendResult, wa_me_link

__all__ = ["ConsoleNotifier", "Message", "Notifier", "SendResult", "get_notifier", "wa_me_link"]


@lru_cache
def get_notifier() -> Notifier:
    s = get_settings()
    if s.notifier == "whatsapp_cloud":
        from app.notify.whatsapp_cloud import WhatsAppCloudNotifier
        return WhatsAppCloudNotifier(s.whatsapp_token, s.whatsapp_phone_number_id, s.whatsapp_api_version)
    return ConsoleNotifier()
