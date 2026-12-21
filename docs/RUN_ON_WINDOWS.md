# Run Janki Dairy Sahayak on Windows

This takes about 20 minutes the first time. You need nothing paid.

## 1. Install the tools (once)

| Tool | Why | Get it |
|---|---|---|
| Git | to download the code | https://git-scm.com/download/win (keep the defaults) |
| Python 3.12 | runs the app | https://www.python.org/downloads/ (tick **"Add python.exe to PATH"** on the first screen) |
| Docker Desktop | runs the Postgres database | https://www.docker.com/products/docker-desktop/ (restart the PC after installing) |
| ffmpeg (optional, for the voice eval only) | converts audio | `winget install Gyan.FFmpeg` in PowerShell |

Open **PowerShell** (Start menu → type "PowerShell") and check:

```powershell
git --version
python --version
docker --version
```

Each should print a version. If `python` opens the Microsoft Store, reinstall Python and tick "Add to PATH".

## 2. Download the code

```powershell
cd $HOME\Documents
git clone https://github.com/analyticswithsujit/janki-dairy-sahayak.git
cd janki-dairy-sahayak
```

The repository is private, so Git asks you to sign in to GitHub in a browser window the first time.

## 3. Create a Python environment and install

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell says *running scripts is disabled*, run this once and then try again:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Your prompt now starts with `(.venv)`. Install:

```powershell
pip install -e ".[dev]"
pip install onnxruntime
pip install --no-deps silero-vad
```

## 4. Start the database

Start Docker Desktop first (whale icon in the taskbar, wait until it says *Engine running*). Then:

```powershell
docker compose up -d db
copy .env.example .env
python -m scripts.bootstrap --reset
```

The last command prints something like
`synthetic: {'products': 8, 'customers': 135, ... 'orders': 6290}`. That is the shop's database,
filled with two years of made-up sales and the real Patna festival calendar.

## 5. Run the app

```powershell
uvicorn app.api.main:app --reload --port 8000
```

Open **http://localhost:8000** in Chrome.

| Login | Password | What you see |
|---|---|---|
| `customer1` | `customer@demo` | chat to order, mic button, "Mere orders" |
| `shopkeeper` | `janki@demo` | call-to-confirm alerts, 14-day prep plan, ask questions in Hinglish, settings |
| `delivery1` | `delivery@demo` | today's deliveries with "Nikal gaya" / "Pahuncha diya" buttons |

Things to try as **customer1**, typed in the box:

1. `kal ke liye dhai kilo malai paneer aur 2 packet bread ghar bhej dena` → it reads the order back with prices
2. `haan` → the order is saved; it appears in "Mere orders"
3. `8 kilo paneer parson` → a bulk order; with this customer's history the advance is waived (trusted regular)
4. `mera order kahan hai`

As **shopkeeper**, in "Poochhiye": `aaj kitne order pending hain?`, `pichhle hafte kitna maal bika?`,
`kal ke order`. You see the SQL that ran and the rows.

**WhatsApp:** open **http://localhost:8000/whatsapp-demo** to order like a WhatsApp customer, by text
or voice note, and to fast-forward the reminder job. **Excel:** the file `exports\janki_orders.xlsx`
updates by itself after every order; the shopkeeper dashboard also has an "Excel download" button.
Details, and how to connect the real WhatsApp number: [WHATSAPP_AND_EXCEL.md](WHATSAPP_AND_EXCEL.md).
Voice notes need **ffmpeg**: `winget install Gyan.FFmpeg`, then open a new PowerShell window.

The API documentation with a "Try it out" button for every endpoint is at **http://localhost:8000/docs**.

## 6. Turn on the voice (optional)

```powershell
pip install -e ".[voice]"
pip install --no-deps silero-vad
```

Restart `uvicorn`. Now the yellow **Boliye** button works: allow the microphone in Chrome, speak, and
watch the live transcript appear. The first time, it downloads the Whisper model (about 500 MB).
Chrome only allows the microphone on `localhost` or HTTPS, so open `http://localhost:8000`, not your IP.

## 7. Turn on a real LLM (optional, free)

1. Install Ollama from https://ollama.com/download and run `ollama pull qwen3:8b`
2. In `.env` set `LLM_PROVIDER=openai_compat`
3. Restart `uvicorn`

Replies become more natural, and the text-to-SQL box can answer any question, not only the built-in
patterns. The number check still blocks any reply with a price or quantity that is not in the database.

## 8. Run the tests and evals

```powershell
pytest -q                                   # 220 tests (needs the Docker database running)
python -m app.forecast.backtest             # forecasting accuracy table
python -m evals.text2sql.run_eval           # text-to-SQL accuracy
python -m evals.stt.make_audio              # builds 180 test clips (needs ffmpeg + internet)
python -m evals.stt.run_eval --model small  # speech-to-text WER, entity accuracy, latency (slow on CPU)
```

## Daily use

```powershell
cd $HOME\Documents\janki-dairy-sahayak
.\.venv\Scripts\Activate.ps1
docker compose up -d db
uvicorn app.api.main:app --reload --port 8000
```

## When something goes wrong

| Message | Fix |
|---|---|
| `connection refused` on port 5432 | Docker Desktop is not running, or run `docker compose up -d db` again |
| `password authentication failed for user "janki_app"` | run `python -m scripts.bootstrap --reset` again (it resets the password from `.env`) |
| `Port 8000 is in use` | use `--port 8001` and open http://localhost:8001 |
| Mic button does nothing | install the voice extras (step 6) and allow the microphone in Chrome's address bar |
| `No module named app` | you are not in the project folder, or the `(.venv)` is not active |
