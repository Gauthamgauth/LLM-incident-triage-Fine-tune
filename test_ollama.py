import json, re, time, ollama
from contract import TOOLS, SYSTEM_PROMPT

INCIDENT = """Source: api-gateway alerts
2026-12-02 10:01:12 ERROR payment-svc: 502 Bad Gateway (upstream timeout) x 340 in 60s
2026-12-02 10:01:30 ERROR checkout: order submission failed for 27% of users
2026-12-02 10:02:05 WARN  payment-svc: connection pool exhausted (200/200)"""

t0 = time.time()
r = ollama.chat(model="incident-triage", tools=TOOLS,
                messages=[{"role": "system", "content": SYSTEM_PROMPT},
                          {"role": "user", "content": INCIDENT}])
calls = [{"name": c.function.name, "arguments": c.function.arguments}
         for c in (r.message.tool_calls or [])]
if not calls:  # fallback: parse raw <tool_call> text
    calls = [json.loads(m) for m in re.findall(r"<tool_call>\s*(\{.*?\})\s*</tool_call>",
                                               r.message.content or "", re.S)]
print(json.dumps(calls, indent=2))
print(f"\n{time.time() - t0:.1f}s")