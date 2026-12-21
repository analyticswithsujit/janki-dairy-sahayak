"""STT evaluation: WER, CER, entity accuracy and latency, by language and noise condition.

Every file is streamed through the *production* path (Silero VAD segmenter -> faster-whisper partials
and final), in 40 ms frames, so the numbers describe what the WebSocket endpoint does.

Usage:
  python -m evals.stt.make_audio                 # once, builds synthetic audio
  python -m evals.stt.run_eval --model small     # writes results/stt_<model>.md and .json
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import unicodedata
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
_DEV = str.maketrans("०१२३४५६७८९", "0123456789")


def norm(text: str) -> str:
    t = unicodedata.normalize("NFC", text).lower().translate(_DEV)
    t = re.sub(r"[^\w\s\u0900-\u097f.]", " ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def wer_cer(hyp: str, refs: list[str]) -> tuple[float, float]:
    import jiwer
    h = norm(hyp) or "<empty>"
    best = min(refs, key=lambda r: jiwer.wer(norm(r), h))
    return jiwer.wer(norm(best), h), jiwer.cer(norm(best), h)


def entities(text: str) -> set[tuple[str, Decimal]]:
    from app.domain.nlu import rule_parse
    from scripts.seed_synthetic import PRODUCTS
    cat = [{"id": i, "sku": p[0], "item": p[1], "name_en": p[2], "name_hi": p[3], "aliases": p[4], "unit": p[5]}
           for i, p in enumerate(PRODUCTS, 1)]
    r = rule_parse(text, cat, date.today())
    return {(ln.product, ln.qty.normalize()) for ln in r.lines} if r.intent == "place_order" else set()


def pct(xs: list[float], q: float) -> float:
    return float(np.percentile(xs, q)) if xs else float("nan")


def run(model: str, compute_type: str, language: str | None, limit: int | None) -> dict:
    import soundfile as sf

    from app.voice.session import VoiceSession
    from app.voice.stt import FasterWhisperSTT
    from app.voice.vad import Segmenter, SileroVAD

    rows = {r["id"]: r for r in map(json.loads, (HERE / "dataset.jsonl").read_text(encoding="utf-8").splitlines())}
    files = sorted((HERE / "audio").glob("*/*.wav"))[: limit or None]
    if not files:
        raise SystemExit("no audio: run `python -m evals.stt.make_audio` or add recordings under evals/stt/audio/real/")
    stt = FasterWhisperSTT(model, compute_type, language=language)
    results = []
    for f in files:
        uid = f.stem.split("_")[0]
        row = rows[uid]
        cond = "real" if f.parent.name == "real" else f.stem.rsplit("_", 1)[-1]
        audio, sr = sf.read(f, dtype="float32")
        assert sr == 16000, f"{f} must be 16 kHz"
        audio = np.concatenate([np.zeros(8000, np.float32), audio, np.zeros(16000, np.float32)])
        sess = VoiceSession(stt, Segmenter(SileroVAD()))
        events = []
        for i in range(0, len(audio), 640):
            events += sess.feed(audio[i:i + 640])
        finals = [e for e in events if e.type == "final"]
        hyp = " ".join(e.text for e in finals)
        refs = [row["ref"]] + ([row["alt_ref"]] if row.get("alt_ref") else [])
        w, c = wer_cer(hyp, refs)
        exp = {(s, Decimal(str(q)).normalize()) for s, q in row["expected"]}
        results.append({
            "file": f.name, "id": uid, "lang": row["lang"], "cond": cond, "hyp": hyp, "ref": row["ref"],
            "wer": w, "cer": c, "entity_ok": (entities(hyp) == exp) if exp else None,
            "final_stt_ms": sum(e.metrics["stt_ms"] for e in finals),
            "partial_stt_ms": [e.metrics["stt_ms"] for e in events if e.type == "partial"],
            "rtf": statistics.mean(e.metrics["rtf"] for e in finals) if finals else None,
            "n_segments": len(finals),
        })
    return {"model": model, "compute_type": compute_type, "language": language or "auto", "results": results}


def report(out: dict, hangover_ms: float = 400) -> str:
    res = out["results"]
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in res:
        groups[(r["lang"], r["cond"])].append(r)
        groups[("all", r["cond"])].append(r)
    lines = [f"# STT eval: faster-whisper `{out['model']}` ({out['compute_type']}, language={out['language']})", "",
             "| lang | condition | n | WER | CER | entity acc | final STT p50 / p95 ms "
             "| est. end-of-speech -> transcript p95 ms |",
             "|---|---|---|---|---|---|---|---|"]
    for (lang, cond), rs in sorted(groups.items()):
        ents = [r["entity_ok"] for r in rs if r["entity_ok"] is not None]
        fs = [r["final_stt_ms"] for r in rs]
        lines.append(f"| {lang} | {cond} | {len(rs)} | {statistics.mean(r['wer'] for r in rs):.1%} | "
                     f"{statistics.mean(r['cer'] for r in rs):.1%} | "
                     f"{(sum(ents) / len(ents)) if ents else float('nan'):.0%} | {pct(fs, 50):.0f} / {pct(fs, 95):.0f} | "
                     f"{hangover_ms + pct(fs, 95):.0f} |")
    partials = [p for r in res for p in r["partial_stt_ms"]]
    lines += ["", f"Partial transcript compute: p50 {pct(partials, 50):.0f} ms, p95 {pct(partials, 95):.0f} ms "
                  f"(one every 700 ms of speech).",
              f"Mean real-time factor (final): {statistics.mean(r['rtf'] for r in res if r['rtf']):.3f}.",
              "", "Entity accuracy = the parsed (product, quantity) set equals the expected set exactly. "
              "It matters more than WER: 'do kilo' vs 'do kilo ka' is a WER error, 'do' vs 'dus' is a wrong order.",
              "", "## Worst 10 by WER", "", "| file | ref | hyp | WER |", "|---|---|---|---|"]
    for r in sorted(res, key=lambda r: -r["wer"])[:10]:
        lines.append(f"| {r['file']} | {r['ref']} | {r['hyp']} | {r['wer']:.0%} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="small")
    p.add_argument("--compute-type", default="int8")
    p.add_argument("--language", default=None, help="force 'hi' or 'en'; default auto-detect")
    p.add_argument("--limit", type=int)
    p.add_argument("--rescore", action="store_true",
                   help="re-run only the NLU on saved transcripts (after an NLU change; no STT needed)")
    a = p.parse_args()
    tag = f"{a.model}_{a.language or 'auto'}"
    if a.rescore:
        out = json.loads((HERE / "results" / f"stt_{tag}.json").read_text())
        rows = {r["id"]: r for r in map(json.loads, (HERE / "dataset.jsonl").read_text("utf-8").splitlines())}
        for r in out["results"]:
            exp = {(s, Decimal(str(q)).normalize()) for s, q in rows[r["id"]]["expected"]}
            r["entity_ok"] = (entities(r["hyp"]) == exp) if exp else None
    else:
        out = run(a.model, a.compute_type, a.language, a.limit)
    (HERE / "results" / f"stt_{tag}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    md = report(out)
    (HERE / "results" / f"stt_{tag}.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
