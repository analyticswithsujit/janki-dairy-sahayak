from collections.abc import Iterator

import psycopg
from fastapi import HTTPException

from app.db import transaction
from app.domain.orders import OrderError
from app.llm.client import LLM, get_llm

ERROR_STATUS = {"forbidden": 403, "not_found": 404, "unknown_quote": 404, "unknown_customer": 404,
                "quote_expired": 409, "not_cancellable": 409, "bad_transition": 409, "out_of_stock": 409}


def db() -> Iterator[psycopg.Connection]:
    with transaction() as conn:
        yield conn


def llm() -> LLM:
    return get_llm()


def order_http_error(e: OrderError) -> HTTPException:
    return HTTPException(ERROR_STATUS.get(e.code, 422), {"code": e.code, "detail": e.detail})
