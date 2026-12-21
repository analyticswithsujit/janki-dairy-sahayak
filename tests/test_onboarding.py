"""A new customer gives name, type and full address before the first order; delivery follows the address."""

import pytest

from app.domain.agent import handle_turn
from app.llm.client import RulesLLM
from app.notify.base import ConsoleNotifier
from app.security.auth import Principal, Role
from app.timeutil import shop_today
from app.whatsapp.inbound import WaDeps, process_message
from app.whatsapp.media import SimMedia

pytestmark = pytest.mark.db
PHONE = "919812355501"
_n = iter(range(10_000))


def wa():
    deps = WaDeps(ConsoleNotifier(), RulesLLM(), lambda: None, SimMedia())

    def send(conn, text, name=None):
        return process_message(conn, deps, {"from": PHONE, "id": f"wamid.ob{next(_n)}", "type": "text",
                                            "text": {"body": text}}, name)
    return send


def cust(conn):
    return conn.execute("select * from customer_profile where phone = %s", ("+" + PHONE,)).fetchone()


def onboard(conn, send, first, address, landmark="Hanuman mandir ke paas", name="Sita Devi"):
    r = send(conn, first, name)
    assert "swagat" in r
    assert "1. Ghar" in send(conn, "haan")                 # keeps the WhatsApp profile name
    assert "Poora pata" in send(conn, "1")
    r = send(conn, address)
    if "kaunsa area" in r:
        return r
    assert "landmark" in r.lower()
    return send(conn, landmark)


def test_first_order_waits_for_details_then_is_quoted_to_the_saved_address(app_conn):
    send = wa()
    r = onboard(app_conn, send, "kal ke liye dhai kilo paneer ghar bhej dena", "12, Gali no. 3, Shivpuri, Boring Road")
    assert "jaankari save ho gayi" in r and "Boring Road dukaan se lagbhag 4.0 km" in r
    # ...and the order they sent first is read back right away, with the delivery address.
    assert "2.5 kg Fresh paneer" in r and "delivery is pate par: 12, Gali no. 3, Shivpuri, Boring Road" in r
    assert "landmark: Hanuman mandir ke paas" in r
    c = cust(app_conn)
    assert (c["name"], c["segment"], c["locality"], c["delivers_here"], c["tier"]) == \
        ("Sita Devi", "home", "Boring Road", True, "naya")
    assert c["profile_done_at"] is not None and c["onboarding"] is None
    assert "pakka ho gaya" in send(app_conn, "haan")
    o = app_conn.execute("select fulfilment, delivery_address from orders where customer_id = %s", (c["id"],)).fetchone()
    assert o == {"fulfilment": "delivery",
                 "delivery_address": "12, Gali no. 3, Shivpuri, Boring Road (landmark: Hanuman mandir ke paas)"}


def test_far_area_gets_pickup_with_the_reason(app_conn):
    send = wa()
    r = onboard(app_conn, send, "namaste", "House 40, Khagaul Road, Danapur", landmark="nahi")
    assert "Danapur dukaan se lagbhag 16.0 km" in r and "pickup" in r and "Ab boliye" in r
    assert cust(app_conn)["landmark"] is None
    r = send(app_conn, "kal 2 kilo ghee mere ghar bhej do")
    assert "pickup" in r and "Danapur (16.0 km) tak delivery nahi hoti, delivery 8 km tak hai" in r


def test_unknown_area_is_asked_and_saved_without_a_distance(app_conn):
    send = wa()
    r = onboard(app_conn, send, "hello", "Flat 2, Sai Niwas, Bhootnath Road")
    assert "kaunsa area" in r
    assert "landmark" in send(app_conn, "Bhootnath").lower()
    r = send(app_conn, "nahi")
    assert "Bhootnath hamari delivery list mein nahi hai" in r
    c = cust(app_conn)
    assert c["locality"] == "Bhootnath" and c["distance_km"] is None and c["delivers_here"] is False


def test_bad_answers_are_asked_again(app_conn):
    send = wa()
    send(app_conn, "1 kilo ghee")                          # no WhatsApp name
    assert "naam likhiye" in send(app_conn, "2 kilo")       # a quantity is not a name
    assert "1. Ghar" in send(app_conn, "Ramesh Kumar")
    assert "1. Ghar" in send(app_conn, "pata nahi")         # not a type
    assert "Poora pata" in send(app_conn, "shaadi ke liye")
    assert cust(app_conn)["segment"] == "event"
    assert "thoda poora" in send(app_conn, "patna")         # too short to deliver to


def test_devanagari_address_finds_the_area(app_conn):
    send = wa()
    onboard(app_conn, send, "नमस्ते", "मकान 5, शिवपुरी, बोरिंग रोड", landmark="नहीं")
    assert cust(app_conn)["locality"] == "Boring Road"


def test_change_address_any_time(app_conn):
    send = wa()
    onboard(app_conn, send, "hi", "12, Shivpuri, Boring Road")
    assert "Poora pata" in send(app_conn, "pata badlo")
    assert "landmark" in send(app_conn, "22, Road no. 4, Rajendra Nagar").lower()
    assert "Rajendra Nagar dukaan se lagbhag 3.0 km" in send(app_conn, "nahi")
    assert cust(app_conn)["address"] == "22, Road no. 4, Rajendra Nagar"


def test_app_and_voice_use_the_same_onboarding(app_conn):
    cid = app_conn.execute("insert into customers (name, phone, segment, locality, profile_done_at) "
                           "values ('App User', '+919812355599', 'home', 'WhatsApp', null) returning id").fetchone()["id"]
    p = Principal(0, "app", Role.CUSTOMER, customer_id=cid)
    r = handle_turn(app_conn, RulesLLM(), p, "2 kilo ghee", shop_today())
    assert r.intent == "onboarding" and "swagat" in r.reply


@pytest.mark.parametrize(("fulfilled", "no_shows", "tier"),
                         [(0, 0, "naya"), (2, 0, "normal"), (5, 0, "regular"), (40, 1, "regular"),
                          (1, 3, "dhyan_dein"), (5, 3, "dhyan_dein"), (6, 1, "normal")])
def test_customer_tier(app_conn, fulfilled, no_shows, tier):
    assert app_conn.execute("select customer_tier(%s, %s) t", (fulfilled, no_shows)).fetchone()["t"] == tier


def test_seeded_customers_are_complete(app_conn):
    n = app_conn.execute("select count(*) filter (where profile_done_at is null) open, count(*) filter "
                         "(where tier = 'regular') reg from customer_profile").fetchone()
    assert n["open"] == 0 and n["reg"] > 10


def test_shopkeeper_sees_customer_tiers_and_newest(client, shop_h, customer_h):
    r = client.get("/shop/customers", headers=shop_h)
    assert r.status_code == 200 and r.json()["tiers"]["regular"] > 10 and len(r.json()["newest"]) == 10
    assert client.get("/shop/customers", headers=customer_h).status_code == 403
