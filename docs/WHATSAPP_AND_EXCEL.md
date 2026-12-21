# WhatsApp ordering and the shopkeeper's Excel

Most customers will order on WhatsApp, not in the app. This page shows how that works, how to try
it on your own PC in 2 minutes without any Meta account, how to connect the real WhatsApp number,
and how every order lands in an Excel file the shopkeeper can open.

## 1. What happens when a customer sends a WhatsApp message

```
Customer's WhatsApp ──► Meta Cloud API ──► POST /webhooks/whatsapp   (signature checked, answers 200 at once)
                                                │
                                                ▼  in the background
                                  wa_inbound table (same message never handled twice)
                                                │
                     text ◄─────────────────────┴─────────────────────► voice note (.ogg)
                       │                                                   │ download from Meta, ffmpeg → 16 kHz,
                       │                                                   │ faster-whisper → text
                       ▼                                                   ▼
             phone number → customer (a new number is registered automatically)
                                                │
              "haan" to a reminder? ──yes──► confirm order, raise trust score
                                                │ no
                                                ▼
                         the same agent as the app: quote_order → read-back → "haan" → confirm_order
                                                │
                                                ▼
                       reply sent on WhatsApp  +  Excel / Google Sheet rebuilt 3 s later
```

It is the same agent, the same database tools and the same grounding check as the app and the voice
call. WhatsApp is only another door in. Code: `app/whatsapp/inbound.py`, `app/api/routers/shop.py`.

## 2. Try it now with the simulator (no Meta account needed)

Start the app as in [RUN_ON_WINDOWS.md](RUN_ON_WINDOWS.md), then open
**http://localhost:8000/whatsapp-demo**.

The simulator builds exactly the JSON that Meta sends, and calls the same code as the real webhook.
Replies show as WhatsApp bubbles. Reminders, which WhatsApp sends as templates, have a green edge.

| Try this | What you should see |
|---|---|
| Pick **New number**, type `namaste, kal ke liye 6 kilo desi ghee chahiye` | Read-back with price, and "₹1,410 advance dena hoga" (over 5 kg, new customer) |
| Type `haan` | "Order number … pakka ho gaya" |
| Click **Aaj 18:05 (reminder 2)** | The day-before reminder arrives as a template |
| Reply `haan pakka` | "Order pakka", and the Excel column "Customer ne pakka kiya" turns to `haan` |
| Click **Kal 08:05 (call alert)** for an order nobody confirmed | The shopkeeper dashboard shows a call-to-confirm card |
| Pick a customer, click **🎧 Sample voice note** | "🎙️ Suna: …" shows what Whisper heard, then the read-back (needs the voice extra, see RUN_ON_WINDOWS step 6) |
| Click **🎤**, speak, click again | Your own voice note, same path |

| Text order and reminder | Voice note |
|---|---|
| ![](screenshots/6-whatsapp-text-order.png) | ![](screenshots/7-whatsapp-voice-note.png) |

The simulator pages switch off when `APP_ENV=production`.

## 3. Connect the real WhatsApp number (free test number)

You need: a Facebook account, and a way for Meta to reach your PC (a free tunnel).

1. Go to [developers.facebook.com](https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started),
   **Create app** → type **Business** → add the **WhatsApp** product. Meta gives you a free test
   phone number.
2. In **WhatsApp → API Setup**, add up to **5 recipient numbers** (your own phone, family). Each one
   gets a code on WhatsApp to verify. The test number can only message these 5.
3. Copy the **temporary access token** (lasts 24 hours; for longer, create a System User token in
   Business Settings) and the **Phone number ID**.
4. Put them in `.env`:
   ```
   NOTIFIER=whatsapp_cloud
   WHATSAPP_TOKEN=<access token>
   WHATSAPP_PHONE_NUMBER_ID=<phone number id>
   WHATSAPP_VERIFY_TOKEN=<any long random word you choose>
   WHATSAPP_APP_SECRET=<App settings → Basic → App secret>
   ```
5. Start the app, then open a free tunnel in a second window:
   `cloudflared tunnel --url http://localhost:8000` (install: `winget install Cloudflare.cloudflared`).
   It prints a `https://….trycloudflare.com` address.
6. In **WhatsApp → Configuration → Webhook**: Callback URL `https://….trycloudflare.com/webhooks/whatsapp`,
   Verify token = your `WHATSAPP_VERIFY_TOKEN`. Click **Verify and save**, then **subscribe** to the
   `messages` field.
7. In **WhatsApp Manager → Message templates**, create a Utility template named `order_reminder`
   (language Hindi or English) with the body
   `Namaste {{1}} ji, Janki Ghee Bhandar se. Kal {{2}} ke liye aapka order number {{3}} ({{4}}) taiyaar ho raha hai. Kul {{5}}. Pakka karne ke liye HAAN likhiye, cancel ke liye NAHI.`
   Reminders go out as this template because WhatsApp blocks free text outside a 24-hour chat window.
8. From a verified phone, send "kal ke liye 2 kilo ghee" to the test number.

For a real shop, the shop's own number is registered as a WhatsApp Business number in the same app;
no code changes. Messages the customer starts are free within the 24-hour window; template
reminders are charged per Meta's current pricing.

## 4. The shopkeeper's Excel

The shopkeeper never touches Postgres. After every order change (app, voice or WhatsApp), the app
rebuilds **`exports/janki_orders.xlsx`** within about 3 seconds. Open it in Excel.

| Sheet | What is in it |
|---|---|
| **Aaj aur Kal** | Today's and tomorrow's orders: customer, phone, area, items in words ("2.5 kg Fresh paneer"), total, advance, status, delivery or pickup, whether the customer confirmed, and where the order came from |
| **Sabhi Orders** | Last 120 days and all future orders, with filters on every column |
| **Customers** | Name, phone, area, trust score, orders kept and missed |
| **Maal aur Rate** | Products, Hindi names, rates, stock |

![](screenshots/8-excel-orders.png)

Other ways to get it:
- Shopkeeper dashboard → **Excel download** (or `GET /shop/export.xlsx`, shopkeeper login only).
- `python -m app.jobs sheet` rebuilds it by hand; the 15-minute `tick` job also rebuilds it.

**Google Sheet instead (optional, free):** so the shopkeeper can see it on his phone.
1. In Google Cloud Console, create a project, enable the **Google Sheets API**, create a **service
   account** and download its JSON key.
2. Create an empty Google Sheet and share it with the service account's email (Editor).
3. `pip install -e ".[sheets]"`, then in `.env`:
   ```
   GOOGLE_SHEET_KEY=<the long id in the sheet's URL>
   GOOGLE_CREDENTIALS_FILE=C:\path\to\key.json
   ```

The sheet is **one way**, database → sheet. It is a view for the shopkeeper, so a typo in Excel can
never change an order or a price. Changes go through the dashboard, which checks roles and writes an
audit trail.
