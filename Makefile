.PHONY: install db bootstrap run test lint backtest eval-stt eval-sql tick

install:            ## dev install (API, tests, forecasting)
	pip install -e ".[dev]" && pip install onnxruntime && pip install --no-deps silero-vad

install-voice:      ## + streaming STT and TTS
	pip install -e ".[voice]" && pip install --no-deps silero-vad

db:                 ## local Postgres 16 in Docker
	docker compose up -d db

bootstrap:          ## migrate, load the Patna calendar, seed synthetic data
	python -m scripts.bootstrap --reset

run:
	uvicorn app.api.main:app --reload --port 8000

test:
	pytest -q

lint:
	ruff check app scripts tests evals

backtest:
	python -m app.forecast.backtest --origins 12

eval-stt:
	python -m evals.stt.make_audio && python -m evals.stt.run_eval --model small

eval-sql:
	python -m evals.text2sql.run_eval

tick:               ## run the reminder / escalation job once
	python -m app.jobs tick
