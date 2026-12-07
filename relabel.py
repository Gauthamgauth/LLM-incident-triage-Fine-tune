"""Free fix: Hadoop/Proxifier P2 + page_oncall -> P3 + search_logs (same rule as the golden review)."""
import json, os
from dotenv import load_dotenv; load_dotenv()
from datasets import Dataset, DatasetDict

RULE_SOURCES = {"loghub/Hadoop", "loghub/Proxifier"}

def fix(rows):
    n = 0
    for r in rows:
        calls = json.loads(r["calls"])
        t = calls[0]["arguments"]
        if r["source"] in RULE_SOURCES and t["severity"] == "P2":
            t["severity"] = "P3"
            service = r["source"].split("/")[1]
            query = " ".join(t["probable_cause"].split()[:6]).rstrip(".")
            calls = [calls[0], {"name": "search_logs",
                                "arguments": {"service": service, "query": query}}]
            r["calls"] = json.dumps(calls)
            n += 1
    return n

data = {}
for split, path in [("train", "data/train.jsonl"), ("validation", "data/val.jsonl")]:
    rows = [json.loads(l) for l in open(path, encoding="utf-8")]
    print(f"{split}: relabeled {fix(rows)} rows")
    with open(path, "w", encoding="utf-8") as f:
        for r in rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    data[split] = rows

DatasetDict({k: Dataset.from_list(v) for k, v in data.items()}).push_to_hub(
    f"{os.environ['HF_USER']}/incident-toolcalls", private=True, token=os.environ["HF_TOKEN"])
print("Pushed to HF")