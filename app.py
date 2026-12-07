import json, os, re, time
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from huggingface_hub import hf_hub_download

from contract import SYSTEM_PROMPT, TOOLS

load_dotenv(Path(__file__).with_name(".env"))
st.set_page_config(page_title="Incident triage", page_icon=":material/emergency:", layout="wide")

# "ollama" = local model on this laptop, "space" = fine-tuned model on the HF Space (GPU)
BACKEND = os.getenv("BACKEND", "space").lower()
OLLAMA_MODEL = "incident-triage"
SPACE_ID = os.getenv("SPACE_ID", "GowthamAIML24/incident-triage-api")
BACKEND_INFO = {
    "ollama": ("running locally in Ollama (GGUF Q4_K_M)",
               "Model is thinking on CPU (about 15-60 s)...", "Is Ollama running?"),
    "space": ("served from a Hugging Face Space (ZeroGPU)",
              "Calling the model on Hugging Face (5-20 s, up to 2 min if the Space is waking up)...",
              "Is the Space running?"),
}

NAMES = {"teacher gpt-4o-mini": "Teacher (gpt-4o-mini)", "Qwen3-4B base": "Qwen3-4B base",
         "Qwen3-4B fine-tuned": "Fine-tuned v1", "Qwen3-4B fine-tuned v2": "Fine-tuned v2"}
METRICS = ["valid", "severity", "category", "action", "all3"]
SEV_COLOR = {"P1": "red", "P2": "orange", "P3": "blue", "P4": "gray"}
SAMPLES = {
    "Checkout outage (payments)": """Source: api-gateway alerts
2026-12-02 10:01:12 ERROR payment-svc: 502 Bad Gateway (upstream timeout) x 340 in 60s
2026-12-02 10:01:30 ERROR checkout: order submission failed for 27% of users
2026-12-02 10:02:05 WARN  payment-svc: connection pool exhausted (200/200)""",
    "Suspicious admin login": """Source: auth-service audit log
2026-12-02 03:14:07 INFO  login success user=admin ip=185.220.101.4 (new country: RO)
2026-12-02 03:15:22 WARN  admin exported 48,210 customer records to external bucket
2026-12-02 03:16:01 WARN  MFA disabled for user=admin""",
    "HDFS block warnings": """Source: HDFS logs
081109 204005 35 INFO dfs.DataNode$PacketResponder: Received block blk_-1608999687919862906 of size 91178 from /10.250.10.6
081109 204106 329 WARN dfs.DataNode$DataXceiver: 10.251.43.115:50010:Got exception while serving blk_-5009020203888190378 to /10.251.43.115
081109 204132 26 INFO dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: blockMap updated""",
    "Routine cron job": """Source: Linux syslog
Dec  2 06:25:01 web-03 CRON[21344]: (root) CMD (test -x /usr/sbin/anacron || run-parts --report /etc/cron.daily)
Dec  2 06:25:02 web-03 systemd[1]: logrotate.service: Succeeded.
Dec  2 06:25:02 web-03 systemd[1]: Finished Rotate log files.""",
}


@st.cache_data(ttl="1h", show_spinner="Loading eval results from Hugging Face...")
def load_results():
    path = hf_hub_download(f"{os.environ['HF_USER']}/incident-toolcalls", "eval/results.json",
                           repo_type="dataset", token=os.environ["HF_TOKEN"])
    return pd.DataFrame(json.load(open(path))).T.rename(index=NAMES)


def triage_ollama(incident):
    import ollama  # only needed locally
    r = ollama.chat(model=OLLAMA_MODEL, tools=TOOLS, options={"temperature": 0},
                    messages=[{"role": "system", "content": SYSTEM_PROMPT},
                              {"role": "user", "content": incident}])
    calls = [{"name": c.function.name, "arguments": dict(c.function.arguments)}
             for c in (r.message.tool_calls or [])]
    if not calls:  # fallback: raw <tool_call> text
        calls = [json.loads(m) for m in re.findall(r"<tool_call>\s*(\{.*?\})\s*</tool_call>",
                                                   r.message.content or "", re.S)]
    return calls


@st.cache_resource(show_spinner="Connecting to the Hugging Face Space...")
def space_client():
    import inspect
    from gradio_client import Client
    token = os.getenv("HF_TOKEN")
    kw = "token" if "token" in inspect.signature(Client).parameters else "hf_token"
    return Client(SPACE_ID, **({kw: token} if token else {}))


def triage_space(incident):
    res = space_client().predict(incident, api_name="/triage")
    if isinstance(res, str):
        res = json.loads(res)
    return res.get("calls", [])


def triage(incident):
    return triage_ollama(incident) if BACKEND == "ollama" else triage_space(incident)


def use_sample():
    st.session_state.incident = SAMPLES[st.session_state.sample]


where, spinner_text, error_title = BACKEND_INFO.get(BACKEND, BACKEND_INFO["space"])
st.title("Incident triage with a fine-tuned Qwen3-4B")
st.caption(f"QLoRA fine-tune distilled from gpt-4o-mini, {where}.")

view = st.segmented_control("View", ["Triage", "Eval results"], default="Triage",
                            label_visibility="collapsed", required=True, key="view")

if view == "Triage":
    if "incident" not in st.session_state:
        st.session_state.incident = SAMPLES["Checkout outage (payments)"]

    left, right = st.columns([1, 1], gap="large")
    with left:
        st.selectbox("Sample incident", list(SAMPLES), key="sample", on_change=use_sample)
        st.text_area("Incident (logs, alert or ticket)", key="incident", height=260)
        run = st.button("Triage", icon=":material/bolt:", type="primary", width="stretch", key="run",
                        disabled=not st.session_state.incident.strip())

    with right:
        if run:
            with st.spinner(spinner_text):
                t0 = time.time()
                try:
                    st.session_state.calls = triage(st.session_state.incident)
                    st.session_state.secs = time.time() - t0
                    st.session_state.answered_for = st.session_state.incident
                except Exception as e:
                    st.session_state.calls = None
                    st.error(f"Could not reach the model: {e}", title=error_title)

        # Only show a result if it belongs to the incident currently in the text box
        same_text = st.session_state.get("answered_for") == st.session_state.incident
        calls = st.session_state.get("calls") if same_text else None
        if calls:
            t = next((c["arguments"] for c in calls if c["name"] == "triage_incident"), None)
            action = next((c for c in calls if c["name"] != "triage_incident"), None)
            if t is None:
                st.warning("The model did not call triage_incident.", title="Invalid output")
            else:
                sev = t.get("severity", "?")
                with st.container(horizontal=True):
                    st.metric("Severity", sev, border=True)
                    st.metric("Category", t.get("category", "?"), border=True)
                    st.metric("Next step", action["name"] if action else "none", border=True)
                st.badge(f"{sev} incident", color=SEV_COLOR.get(sev, "gray"))
                with st.container(border=True):
                    st.markdown(f"**Summary:** {t.get('summary', '')}")
                    st.markdown(f"**Probable cause:** {t.get('probable_cause', '')}")
                if action:
                    with st.container(border=True):
                        st.markdown(f"**Tool call:** `{action['name']}`")
                        st.json(action["arguments"])
                st.caption(f"Answered in {st.session_state.secs:.1f} s")
            with st.expander("Raw tool calls"):
                st.json(calls)
        elif not run:
            st.info("Pick a sample or paste an incident, then click **Triage**.",
                    icon=":material/info:")

else:
    df = load_results()
    t, v2 = df.loc["Teacher (gpt-4o-mini)"], df.loc["Fine-tuned v2"]
    base = df.loc["Qwen3-4B base"]

    st.subheader("Fine-tuned v2 on the 250-incident golden set")
    with st.container(horizontal=True):
        for m in ["severity", "category", "action", "all3"]:
            st.metric(m.capitalize(), f"{v2[m]:.1%}", f"{(v2[m] - base[m]) * 100:+.1f} pts vs base", border=True)

    gates = pd.DataFrame([
        ("Valid tool calls", v2["valid"], 0.98),
        ("Severity", v2["severity"], t["severity"] - 0.05),
        ("Category", v2["category"], t["category"] - 0.05),
        ("Action", v2["action"], t["action"] - 0.07),
    ], columns=["Gate", "v2 score", "Required"])
    gates["Result"] = gates["v2 score"] >= gates["Required"]

    if gates["Result"].all():
        st.success("All release gates passed for v2.", title="Decision: SHIP", icon=":material/check_circle:")
    else:
        st.error("At least one gate failed.", title="Decision: BLOCKED", icon=":material/block:")

    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            st.markdown("**Scores by model**")
            long = df[METRICS].reset_index(names="model").melt("model", var_name="metric", value_name="score")
            st.bar_chart(long, x="metric", y="score", color="model", stack=False,
                         alt="Scores by model: fine-tuned v2 close to the teacher, far above base")
    with right:
        with st.container(border=True):
            st.markdown("**Release gates (v2 vs teacher)**")
            st.dataframe(gates, hide_index=True, alt="Release gate results for v2",
                         column_config={"v2 score": st.column_config.NumberColumn(format="%.3f"),
                                        "Required": st.column_config.NumberColumn(format="%.3f"),
                                        "Result": st.column_config.CheckboxColumn("Pass")})

    with st.container(border=True):
        st.markdown("**All results**")
        st.dataframe(df, alt="Golden-set scores for every model",
                     column_config={m: st.column_config.ProgressColumn(m, min_value=0, max_value=1, format="%.3f")
                                    for m in METRICS}
                     | {"sec_per_item": st.column_config.NumberColumn("Sec / item", format="%.2f")})