from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    display_name: str


class LineIn(BaseModel):
    product: str = Field(min_length=1, max_length=64, description="SKU or spoken name, e.g. 'desi ghee'")
    qty: Decimal = Field(gt=0, le=500)


class QuoteIn(BaseModel):
    lines: list[LineIn] = Field(min_length=1, max_length=20)
    due_date: date
    fulfilment: Literal["pickup", "delivery"] = "pickup"
    is_event: bool | None = None
    customer_id: int | None = Field(default=None, description="Shopkeeper only: order on behalf of a customer")


class ConfirmIn(BaseModel):
    quote_id: str
    channel: Literal["voice", "chat", "whatsapp", "walk_in", "phone"] = "chat"


class StatusIn(BaseModel):
    status: Literal["out_for_delivery", "fulfilled", "no_show", "confirmed"]


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    language: Literal["hi", "en", "hinglish"] = "hinglish"


class ChatOut(BaseModel):
    intent: str
    reply: str
    reply_source: str
    grounded: bool
    data: dict


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class SettingIn(BaseModel):
    value: float | int | str
