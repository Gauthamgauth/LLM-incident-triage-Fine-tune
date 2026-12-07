"""The contract shared by dataset building, training and inference.
Keep this file IDENTICAL everywhere (paste the same content into the training notebook)."""

SEV = ["P1", "P2", "P3", "P4"]
CATS = ["database", "network", "storage", "compute", "application", "security",
        "auth", "deployment", "hardware", "other"]


def fn(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": req}}}


TOOLS = [
    fn("triage_incident", "Record the triage decision. Always call exactly once.",
       {"severity": {"type": "string", "enum": SEV},
        "category": {"type": "string", "enum": CATS},
        "summary": {"type": "string", "description": "One-sentence summary"},
        "probable_cause": {"type": "string"}},
       ["severity", "category", "summary", "probable_cause"]),
    fn("search_logs", "Search a service's logs for a pattern.",
       {"service": {"type": "string"}, "query": {"type": "string"},
        "window_minutes": {"type": "integer"}},
       ["service", "query"]),
    fn("query_metrics", "Fetch a metric time series for a service.",
       {"service": {"type": "string"},
        "metric": {"type": "string",
                   "enum": ["cpu", "memory", "disk", "latency", "error_rate", "network"]},
        "window_minutes": {"type": "integer"}},
       ["service", "metric"]),
    fn("get_recent_deploys", "List deployments to a service in the last N hours.",
       {"service": {"type": "string"}, "hours": {"type": "integer"}}, ["service"]),
    fn("restart_service", "Restart a service or node.",
       {"service": {"type": "string"}, "reason": {"type": "string"}}, ["service", "reason"]),
    fn("page_oncall", "Page the on-call engineer. Only for P1/P2 needing a human now.",
       {"team": {"type": "string"}, "message": {"type": "string"}}, ["team", "message"]),
    fn("create_ticket", "Create a ticket for non-urgent follow-up.",
       {"team": {"type": "string"}, "title": {"type": "string"},
        "description": {"type": "string"}},
       ["team", "title"]),
]
TOOL_NAMES = {t["function"]["name"] for t in TOOLS}
ACTION_TOOLS = [t for t in TOOLS if t["function"]["name"] != "triage_incident"]

SYSTEM_PROMPT = """You are an SRE incident triage assistant.
For every incident:
1. Call triage_incident exactly once.
2. Then follow these rules for a second tool call:
   - P1, P2, P3: you MUST call exactly ONE more tool, the most useful next step.
   - P4: do NOT call a second tool.
Severity rubric:
- P1: full outage, data loss, or security breach
- P2: major degradation with clear evidence of user impact or widespread failure
- P3: partial/minor issue, single component, retries or workaround exist
- P4: informational, routine, or noise; no action needed
Calibration:
- Routine INFO logs and isolated warnings/retries in otherwise healthy logs are P4 or P3, not P2.
- Only use P1/P2 when the text shows real impact: many errors, failed requests, outage, data loss.
- Repeated errors from one component with no sign of failed jobs, affected users or data loss
  (e.g. exceptions serving individual blocks/requests) are P3: investigate with search_logs, do not page.
- Authentication failures: a few isolated ones are P4; repeated failures from the same source or
  across many users (possible brute force) are P3 "security"; confirmed unauthorized access is P1 "security".
- Use page_oncall only for P1, or P2 with clear user impact."""