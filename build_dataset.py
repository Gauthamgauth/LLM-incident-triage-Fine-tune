"""
Build the incident-triage tool-calling dataset, one step at a time.
Every step saves to data/. PAID steps ask for confirmation before spending.

Steps (run in order):
  loghub     - download and window Loghub logs           (no API calls)
  synthetic  - generate synthetic incidents via teacher  (API, confirmation-gated)
  label      - label incidents with teacher tool calls   (API, resumable, confirmation-gated)
  split      - golden/val/train split + push to HF Hub   (no API calls)

"""

import argparse
import csv
import hashlib
import json
import os
import random
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()

from contract import ACTION_TOOLS, CATS, SEV, SYSTEM_PROMPT, TOOL_NAMES, TOOLS

DATA = Path("data")
TEACHER = os.environ.get("TEACHER_MODEL", "gpt-4o-mini")
HF_USER = os.environ.get("HF_USER", "")




#  helpers

def save_json(path, obj):
    DATA.mkdir(exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Saved {len(obj)} items -> {path}")


def load_json(path):
    if not path.exists():
        sys.exit(f"Missing {path}. Run the earlier step first.")
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Wrote {len(rows):>5} rows -> {path}")


def confirm_paid(what, cost, args):
    print(f"\n*** PAID STEP: {TEACHER} will be called for {what}. Estimated cost: {cost}.")
    if args.yes:
        return
    if input("Continue? [y/N] ").strip().lower() != "y":
        sys.exit("Cancelled. Nothing was spent.")


def get_client():
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY is not set. Run setx, then restart VS Code.")
    from openai import OpenAI
    return OpenAI()


def run_parallel(fn, items, workers, on_result, every=10):
    """Run fn over items in threads. Ctrl+C stops cleanly without queuing more paid calls."""
    ex = ThreadPoolExecutor(max_workers=workers)
    futures = [ex.submit(fn, x) for x in items]
    try:
        for k, f in enumerate(as_completed(futures), 1):
            on_result(f.result())
            if k % every == 0 or k == len(items):
                print(f"  {k}/{len(items)} done")
    except KeyboardInterrupt:
        print("\nStopped by you. Everything finished so far is saved.")
        ex.shutdown(wait=False, cancel_futures=True)
        sys.exit(1)
    ex.shutdown()





#  loghub (free)

SYSTEMS = ["HDFS", "Hadoop", "Spark", "Zookeeper", "BGL", "HPC", "Thunderbird", "Linux",
           "OpenSSH", "OpenStack", "Apache", "Windows", "Mac", "Android", "HealthApp", "Proxifier"]
LOGHUB_URL = "https://raw.githubusercontent.com/logpai/loghub/master/{s}/{s}_2k.log"
KW = re.compile(r"error|fail|exception|fatal|denied|refused|timeout|timed out|critical|"
                r"warn|unable|lost|kill|panic|corrupt", re.I)


def make_windows(lines, rnd, n_err=90, n_ok=20):
    out, seen = [], set()
    err_idx = [i for i, line in enumerate(lines) if KW.search(line)]
    rnd.shuffle(err_idx)
    for i in err_idx:
        if len(out) >= n_err:
            break
        size = rnd.randint(6, 15)
        start = max(0, i - rnd.randint(0, size - 1))
        w = "\n".join(line[:300] for line in lines[start:start + size])
        if w not in seen:
            seen.add(w)
            out.append(w)
    tries = 0
    while len(out) < n_err + n_ok and tries < 500:
        tries += 1
        start = rnd.randint(0, len(lines) - 10)
        chunk = lines[start:start + rnd.randint(6, 12)]
        if not any(KW.search(line) for line in chunk):
            w = "\n".join(line[:300] for line in chunk)
            if w not in seen:
                seen.add(w)
                out.append(w)
    return out


def step_loghub(args):
    import requests
    out = DATA / "loghub.json"
    if out.exists() and not args.force:
        print(f"{out} already exists ({len(load_json(out))} items). Use --force to rebuild.")
        return
    rnd = random.Random(42)
    incidents = []
    for name in SYSTEMS:
        r = requests.get(LOGHUB_URL.format(s=name), timeout=60)
        if r.status_code != 200:
            print(f"  skip {name} (HTTP {r.status_code})")
            continue
        lines = [line for line in r.text.splitlines() if line.strip()]
        wins = make_windows(lines, rnd)
        incidents += [{"source": f"loghub/{name}", "incident": f"Source: {name} logs\n\n{w}"}
                      for w in wins]
        print(f"  {name:<12} {len(wins)} windows")
    save_json(out, incidents)




#  synthetic (PAID)

GEN = """Generate 10 realistic, diverse production incident reports.
Return JSON exactly like: {{"incidents": ["<incident 1 as plain text>", "<incident 2>", ...]}}
Each incident MUST be a single plain-text string (not an object).
Do NOT state the severity or category inside the text.
Mix formats: Prometheus/Datadog alerts, customer support tickets, on-call Slack messages,
Kubernetes events, CI/CD failures. Focus category: {cat}.
Vary severity from harmless noise to full outage. Invent service names (e.g. payments-api,
orders-db). Include concrete numbers, timestamps, error messages, and where natural a few
log lines or metric values. 3-8 lines each."""

LEAK_KEYS = {"severity", "category", "priority", "label", "type", "format"}


def as_text(t):
    if isinstance(t, str):
        return t.strip()
    if isinstance(t, dict):
        for k in ("text", "incident", "report", "content", "message", "description", "body"):
            if isinstance(t.get(k), str):
                return t[k].strip()
        return "\n".join(f"{k}: {v}" for k, v in t.items() if k.lower() not in LEAK_KEYS).strip()
    return str(t).strip()


def step_synthetic(args):
    n = 3 if args.test else args.batches
    out = DATA / ("synthetic_test.json" if args.test else "synthetic.json")
    if out.exists() and not args.force and not args.test:
        print(f"{out} already exists ({len(load_json(out))} items). Use --force to regenerate (PAID).")
        return
    confirm_paid(f"{n} generation calls", "< $0.01" if args.test else "about $0.10", args)
    client = get_client()

    def gen_batch(i):
        cat = CATS[i % len(CATS)]
        last = None
        for _ in range(3):
            try:
                r = client.with_options(timeout=60).chat.completions.create(
                    model=TEACHER, temperature=1.0, response_format={"type": "json_object"},
                    messages=[{"role": "user", "content": GEN.format(cat=cat)}])
                items = json.loads(r.choices[0].message.content).get("incidents", [])
                return [{"source": f"synthetic/{cat}", "incident": as_text(t)}
                        for t in items if len(as_text(t)) > 30]
            except Exception as e:
                last = e
                time.sleep(2)
        print(f"  failed batch {i}: {last}")
        return []

    results = []
    run_parallel(gen_batch, list(range(n)), args.workers, results.extend)
    save_json(out, results)
    for s in results[:2]:
        print("\n---\n" + s["incident"])



#  label (PAID)

def load_all_incidents():
    loghub = load_json(DATA / "loghub.json")
    random.Random(42).shuffle(loghub)
    items = loghub[:1100] + load_json(DATA / "synthetic.json")
    out, seen = [], set()
    for x in items:
        x["id"] = hashlib.md5(x["incident"].encode("utf-8")).hexdigest()[:12]
        if x["id"] not in seen:
            seen.add(x["id"])
            out.append(x)
    return out


def ask_teacher(client, messages, tools):
    r = client.with_options(timeout=60).chat.completions.create(
        model=TEACHER, temperature=0, tools=tools, tool_choice="required", messages=messages)
    return [{"name": tc.function.name, "arguments": json.loads(tc.function.arguments)}
            for tc in (r.choices[0].message.tool_calls or [])]


def label_one(client, item, reasons, retries=2):
    base = [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": item["incident"]}]
    for _ in range(retries):
        try:
            calls = ask_teacher(client, base, TOOLS)                   # call 1: triage
            tri = [c for c in calls if c["name"] == "triage_incident"]
            act = [c for c in calls if c["name"] != "triage_incident"]
            if len(tri) != 1:
                reasons["no/multiple triage"] += 1
                continue
            a = tri[0]["arguments"]
            if a.get("severity") not in SEV or a.get("category") not in CATS:
                reasons["bad severity/category"] += 1
                continue
            if a["severity"] == "P4":
                act = []                                               # P4: no action
            elif not act:                                              # call 2: next step
                follow = base + [{"role": "user", "content":
                                  f"Your triage: {json.dumps(a)}\nNow call exactly ONE tool: "
                                  f"the most useful next step for this incident."}]
                act = ask_teacher(client, follow, ACTION_TOOLS)
                if not act:
                    reasons["no follow-up action"] += 1
                    continue
            act = act[:1]
            if act and act[0]["name"] not in TOOL_NAMES:
                reasons["unknown tool"] += 1
                continue
            reasons["ok"] += 1
            return {**item, "calls": json.dumps(tri + act, ensure_ascii=False)}
        except Exception as e:
            reasons[f"error: {type(e).__name__}"] += 1
            time.sleep(2)
    return None


def step_label(args):
    incidents = load_all_incidents()
    reasons = Counter()

    if args.test:
        sample = random.Random(7).sample(incidents, min(10, len(incidents)))
        confirm_paid("10 incidents (up to 2 calls each)", "about $0.005", args)
        client = get_client()
        ok = [r for r in (label_one(client, x, reasons) for x in sample) if r]
        print(f"\n{len(ok)}/10 labeled | {dict(reasons)}\n")
        for t in ok:
            print(t["source"], "|", t["incident"][:150].replace("\n", " "))
            print("->", t["calls"], "\n")
        save_json(DATA / "labeled_test.json", ok)
        return

    out = DATA / "labeled.jsonl"
    done = {r["id"] for r in read_jsonl(out)}
    todo = [x for x in incidents if x["id"] not in done]
    if not todo:
        print(f"All {len(done)} incidents already labeled in {out}.")
        return
    confirm_paid(f"{len(todo)} incidents ({len(done)} already done, resuming)",
                 f"about ${len(todo) * 0.0004:.2f}", args)
    client = get_client()

    with out.open("a", encoding="utf-8") as f:
        def save_result(res):
            if res:
                f.write(json.dumps(res, ensure_ascii=False) + "\n")
                f.flush()                                              # saved immediately
        run_parallel(lambda x: label_one(client, x, reasons), todo, args.workers,
                     save_result, every=200)
    total = len(read_jsonl(out))
    print(f"\nDone. {total} labeled in {out} | {dict(reasons)}")
    print("Unlabeled incidents can be retried by running this step again (PAID, only for those).")





# split (free)

def step_split(args):
    rows = read_jsonl(DATA / "labeled.jsonl")
    if not rows:
        sys.exit("No data/labeled.jsonl yet. Run the label step first.")
    rows.sort(key=lambda r: r["id"])
    random.Random(42).shuffle(rows)
    golden, val, train = rows[:250], rows[250:350], rows[350:]

    write_jsonl(DATA / "train.jsonl", train)
    write_jsonl(DATA / "val.jsonl", val)
    write_jsonl(DATA / "golden_teacher.jsonl", golden)

    review = DATA / "golden_to_review.csv"
    with review.open("w", encoding="utf-8-sig", newline="") as f:          # utf-8-sig opens cleanly in Excel
        w = csv.writer(f)
        w.writerow(["id", "source", "incident", "teacher_severity", "teacher_category",
                    "teacher_action", "severity", "category", "action_tool"])
        for r in golden:
            c = json.loads(r["calls"])
            t = c[0]["arguments"]
            act = c[1]["name"] if len(c) > 1 else "none"
            w.writerow([r["id"], r["source"], r["incident"], t["severity"], t["category"], act,
                        t["severity"], t["category"], act])
    print(f"Wrote golden review sheet -> {review}")

    sev = Counter(json.loads(r["calls"])[0]["arguments"]["severity"] for r in rows)
    act = Counter((json.loads(r["calls"])[1:] or [{"name": "none"}])[0]["name"] for r in rows)
    print("Severity mix:", dict(sorted(sev.items())))
    print("Action mix:  ", dict(act.most_common()))

    if HF_USER and os.environ.get("HF_TOKEN"):
        from datasets import Dataset, DatasetDict
        DatasetDict({"train": Dataset.from_list(train), "validation": Dataset.from_list(val)}
                    ).push_to_hub(f"{HF_USER}/incident-toolcalls", private=True,
                                  token=os.environ["HF_TOKEN"])
        print(f"Pushed train/validation to https://huggingface.co/datasets/{HF_USER}/incident-toolcalls")
    else:
        print("HF_USER / HF_TOKEN not set: skipped the HF Hub upload.")



#  main

def main():
    p = argparse.ArgumentParser(description="Build the incident-triage tool-calling dataset.")
    p.add_argument("step", choices=["loghub", "synthetic", "label", "split"])
    p.add_argument("--test", action="store_true", help="small paid test run")
    p.add_argument("--force", action="store_true", help="redo a step whose output exists")
    p.add_argument("--yes", action="store_true", help="skip the paid-step confirmation")
    p.add_argument("--batches", type=int, default=120, help="synthetic batches (x10 incidents)")
    p.add_argument("--workers", type=int, default=8, help="parallel API calls")
    args = p.parse_args()
    {"loghub": step_loghub, "synthetic": step_synthetic,
     "label": step_label, "split": step_split}[args.step](args)


if __name__ == "__main__":
    main()