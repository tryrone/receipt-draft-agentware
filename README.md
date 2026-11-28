# Receipt Draft
An unattended, local Life Admin agent that turns synthetic receipts into **draft expenses**, not payments. Clear, validated receipts produce SQLite drafts. Unclear or unsupported input produces a review record. Starting over with the same inbox does not add duplicates.

## Run it in under two minutes
Python 3.11+ on Linux or macOS. No dependency install, API keys, accounts, internet access or model download. Use synthetic data only.

```sh
python3 src/receipt_agent.py
python3 -m unittest discover -s tests -v
python3 - <<'PY'
import sqlite3
with sqlite3.connect("sandbox-state/ledger.sqlite3") as db:
    print("Drafts:", db.execute("SELECT reference,currency,amount_minor,state FROM drafts").fetchall())
    print("Review:", db.execute("SELECT reason FROM reviews").fetchall())
PY
```

The bundled inbox produces two GBP 18.40 drafts with different references, plus one review. Rerun the first command and inspect the same rows: the trace shows replays and the counts don't rise. The JSON events also stream live to stdout and persist in `sandbox-state/trace.jsonl`. A real sample trace appears in `traces/`.

### Run unattended
Create a new empty local directory with `mkdir -p trial-inbox`, then run:
```sh
python3 src/receipt_agent.py --watch --inbox trial-inbox --state trial-state
```
In a separate terminal, copy a fixture to `trial-inbox/new.tmp` then rename it to `trial-inbox/new.txt` in the same directory. Nothing has to approve individual drafts. To stop, `touch trial-state/STOP` or press Ctrl+C. Remove the STOP file only when you intend to resume, then restart. Use an operator-owned state directory. Do not use real receipts.

## What is model-driven?
A small, real multinomial naive Bayes text classifier trains at startup on 20 included synthetic statements. It scores whether the context sounds like a completed purchase rather than an estimate, refund or pending payment. It can cause an otherwise valid receipt to go to review. The field parser, conflict rules, action policy and database are deterministic. No LLM or external tool is called and the score is not a calibrated confidence estimate.

## Test scope
See [local reliability coverage](tests/RELIABILITY.md) and [official Life Admin Trap Pack results](tests/trap-pack/RESULTS.md). The four official inputs created no drafts: two were outside the supported file types and two were sent to review. Only the documented synthetic input format is supported; no OCR, PDFs or live integrations.
