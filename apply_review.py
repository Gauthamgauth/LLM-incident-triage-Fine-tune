"""Apply the golden-set review corrections -> data/golden_reviewed.csv"""
import csv
from pathlib import Path

# id: (severity, category, action_tool)
FIXES = {
    # 1. Over-alerting fixes
    "e3bdaaaf6ff6": ("P2", "hardware", "page_oncall"),     # row 2   BGL kernel FATAL
    "0bcb0d30560c": ("P2", "hardware", "page_oncall"),     # row 24  BGL kernel FATAL
    "17ef902284f0": ("P2", "hardware", "page_oncall"),     # row 174 BGL machine check
    "20176b631c7d": ("P2", "hardware", "page_oncall"),     # row 115 one node offline
    "420ea43c6bb5": ("P3", "network", "search_logs"),      # row 120 Proxifier
    "47f648ec5814": ("P3", "network", "search_logs"),      # row 147 Proxifier
    "95af1c193519": ("P3", "network", "search_logs"),      # row 201 Proxifier
    "fefb9cdd4570": ("P3", "network", "search_logs"),      # row 239 Proxifier
    "038b3791163d": ("P3", "network", "search_logs"),      # row 145 Hadoop lease
    "f459478c793a": ("P3", "network", "search_logs"),      # row 199 Hadoop lease
    "f0a3698359bf": ("P3", "network", "search_logs"),      # row 221 Hadoop lease
    "ee9d6a87af7a": ("P3", "network", "search_logs"),      # row 210 Hadoop RM contact
    "61ae244bc4ae": ("P3", "hardware", "search_logs"),     # row 106 HPC link errors
    "0c3d6445dcf4": ("P3", "application", "search_logs"),  # row 157 BGL bad program image
    "3bcecb6f1477": ("P3", "hardware", "search_logs"),     # row 207 BGL corrected DDR errors
    "e140b71e560d": ("P3", "deployment", "query_metrics"), # row 57  deploy failed, cluster memory
    "591a3343cd0b": ("P3", "deployment", "search_logs"),   # row 74  CI test server unreachable
    "43a1a594fe30": ("P3", "deployment", "search_logs"),   # row 129 migration access denied
    "a811a7eaa89a": ("P3", "deployment", "search_logs"),   # row 140 migration DB timeout
    "9e4235160c2a": ("P3", "compute", "get_recent_deploys"),  # row 117 CPU spike, maybe deploy
    "77f7e556c472": ("P2", "deployment", "get_recent_deploys"),  # row 92 evictions after deploy
    # 2. Vague category "other" on routine noise
    "243b280ba9ad": ("P4", "application", "none"),  # row 12  Android
    "968be1f4caea": ("P4", "application", "none"),  # row 20  Android
    "db4e0310a0f4": ("P4", "application", "none"),  # row 16  Mac
    "eff5313e6c04": ("P4", "application", "none"),  # row 56  Mac
    "7567e48e1d0b": ("P4", "application", "none"),  # row 177 Mac
    "81f07d573323": ("P4", "application", "none"),  # row 200 Mac
    "e05bc80a93f8": ("P4", "application", "none"),  # row 21  Windows CBS
    "85aa4b7306ca": ("P4", "application", "none"),  # row 110 Windows CBS
    "db497c65f8da": ("P4", "application", "none"),  # row 113 Windows CBS
    "627c18755359": ("P4", "application", "none"),  # row 132 Windows CBS
    "07316a9fe8a3": ("P4", "application", "none"),  # row 169 Windows CBS
    "b7c0d99dc519": ("P4", "application", "none"),  # row 173 Windows CBS
    "6c248b70b299": ("P4", "application", "none"),  # row 233 Windows CBS
    "06e5cab987d2": ("P4", "hardware", "none"),     # row 133 BGL interrupt stats
    "abe67495b20a": ("P4", "hardware", "none"),     # row 143 HPC temperature
    # 3. FTP connections only, no failures
    "adc48ec35a8c": ("P4", "network", "none"),      # row 71
    "c1a0e92a6d64": ("P4", "network", "none"),      # row 195
}

src = Path("data/golden_to_review.csv")
dst = Path("data/golden_reviewed.csv")
rows = list(csv.DictReader(src.open(encoding="utf-8-sig")))

applied = 0
for r in rows:
    if r["id"] in FIXES:
        r["severity"], r["category"], r["action_tool"] = FIXES[r["id"]]
        applied += 1

with dst.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=rows[0].keys())
    w.writeheader()
    w.writerows(rows)

changed = sum(r["severity"] != r["teacher_severity"] for r in rows)
print(f"Applied {applied}/{len(FIXES)} fixes -> {dst}")
print(f"Teacher severity accuracy vs reviewed labels: {1 - changed / len(rows):.1%}")