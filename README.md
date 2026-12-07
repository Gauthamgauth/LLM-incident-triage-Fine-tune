# Incident Triage LLM

Incident Triage LLM is a fine-tuned **Qwen3-4B** model that reads raw logs, alerts or tickets and triages them the
way an SRE would, by **calling tools**: it records a severity, category, summary and probable cause, then picks
**one next step** (search logs, query metrics, check recent deploys, restart, page on-call or open a ticket).
The model was trained with **QLoRA** on data **distilled from gpt-4o-mini**, evaluated on a **human-reviewed
golden set**, and shipped only after passing **release gates**.

**Live demo:** https://incident-triage-llm.streamlit.app

| | Link |
|---|---|
| Streamlit app (UI + eval dashboard) | https://incident-triage-llm.streamlit.app |
| Model API (Hugging Face Space, ZeroGPU) | https://huggingface.co/spaces/GowthamAIML24/incident-triage-api |
| LoRA adapter (v2) | https://huggingface.co/GowthamAIML24/qwen3-4b-incident-lora-v2 |
| GGUF Q4_K_M (Ollama / llama.cpp) | https://huggingface.co/GowthamAIML24/qwen3-4b-incident-gguf |
| Dataset + eval results | https://huggingface.co/datasets/GowthamAIML24/incident-toolcalls |

## 1. Overview

---

The project builds a small, self-hostable model for incident triage. Given an incident, the model:

- Classifies its **severity** (P1 to P4) and **category** (database, network, storage, compute, application,
  security, auth, deployment, hardware, other).
- Writes a one-sentence **summary** and a **probable cause**.
- Chooses the **most useful next action** as a structured tool call, or no action for routine noise.

Example output for a checkout outage:

```json
[
  {"name": "triage_incident",
   "arguments": {"severity": "P2", "category": "application",
                 "summary": "Multiple 502 Bad Gateway errors and order submission failures reported.",
                 "probable_cause": "Upstream timeout issues affecting payment service."}},
  {"name": "page_oncall",
   "arguments": {"team": "payment-svc",
                 "message": "P2 incident: 502 errors and order submission failures. Immediate attention required."}}
]
```

## 2. Motivation

---

On-call engineers lose time reading noisy logs and deciding what matters. Large hosted models can triage well,
but they are costly per call, add latency, and send internal logs to a third party. A **4B model fine-tuned for
this one job** can run on a laptop or a small GPU, keep data in-house, and return **structured tool calls** that
an automation system can execute directly. The goal was to get a small model **close to the teacher's quality**
and prove it with a fair evaluation.

## 3. Success Metrics

---

All metrics are measured on a **250-incident golden set** that was never trained on and was reviewed by hand.

- **Valid tool calls:** exactly one `triage_incident` call and only known tools.
- **Severity, category, action accuracy** against the reviewed labels.
- **All 3:** severity, category and action all correct for the same incident.

**Release gates.** The fine-tuned model ships only if:

| Gate | Rule |
|---|---|
| Valid tool calls | >= 0.98 |
| Severity | >= teacher - 0.05 |
| Category | >= teacher - 0.05 |
| Action | >= teacher - 0.07 |

## 4. Requirements & Constraints

---

### 4.1 Functional Requirements

- Accept free-form incidents (logs, alerts, tickets) and return tool calls in a fixed schema.
- Always produce one triage decision; one next step for P1 to P3; no action for P4.
- Show the model's results and the evaluation (scores, gates, decision) in a web app.

### 4.2 Non-functional Requirements

- Every output must be machine-parseable (valid JSON tool calls).
- The same tools and prompt must be used for labeling, training, evaluation and serving.
- The pipeline must be reproducible (fixed seeds, deterministic splits) and resumable.

### 4.3 Constraints

- **Hardware:** free Kaggle **Tesla T4 (16 GB)** for training; development laptop with 8 GB RAM and no GPU.
- **Budget:** teacher API spend kept **under $1**, with every paid step confirmation-gated.
- **Hosting:** free tiers only (Hugging Face ZeroGPU, Streamlit Community Cloud).

### 4.4 Out-of-scope

- Actually executing the tools (the model decides; it does not restart services or page anyone).
- Multi-turn investigation (reading tool results and continuing).

## 5. Methodology

---

### 5.1 Problem Statement

Fine-tune a small open model to imitate a strong teacher's triage decisions as tool calls, then measure honestly
how close it gets, on labels a human has checked.

### 5.2 Data

| Source | What | Count |
|---|---|---|
| **Loghub** (real logs) | 16 systems (HDFS, Hadoop, BGL, HPC, Linux, Windows, Mac, Android, Spark, Proxifier, ...). Each log cut into 6 to 15 line windows: 90 around error keywords + 20 healthy windows per system. Capped at 1,100 | 1,100 |
| **Synthetic** (gpt-4o-mini) | Realistic alerts, tickets, Slack messages and k8s events for cases real logs lack: outages, deploys, security. Severity is never written in the text | 396 |
| **Labels** | gpt-4o-mini (temperature 0, tool choice required) produces the tool calls | 1,496 |
| **Split** | Deterministic shuffle, seed 42 | train 1,146 / validation 100 / golden 250 |

Golden set mix: P3 144, P4 65, P2 38, P1 3. Loghub 197, synthetic 53.

### 5.3 Techniques

- **Tool-calling contract** ([contract.py](contract.py)): 7 tools in OpenAI function schema, fixed label lists,
  and a system prompt with a severity rubric and calibration rules.
- **Teacher distillation with two-call labeling:** when the teacher returned only the triage call for a P1 to P3
  incident, a second request offered only the action tools. P4 actions are dropped.
- **Human golden review** ([apply_review.py](apply_review.py)): 38 of 250 teacher labels corrected
  (21 over-alerts, 15 routine-noise cases, 2 normal FTP sessions).
- **QLoRA fine-tuning** with Unsloth + TRL: 4-bit base, LoRA r=16 / alpha=32 on all attention and MLP
  projections (33M trainable params, **0.81%**), loss **only on the assistant's tool calls**.
- **Evaluation against teacher and base** with release gates, plus error analysis of every severity mistake.
- **Data-centric fix** ([relabel.py](relabel.py)) when v1 failed the gates (see 6.3).
- **Quantization** to GGUF Q4_K_M for CPU inference.

## 6. Results

---

### 6.1 Scores on the golden set

| Model | Valid | Severity | Category | Action | All 3 | Sec / item (T4) |
|---|---|---|---|---|---|---|
| Teacher: gpt-4o-mini | 1.000 | 0.912 | 0.892 | 0.924 | 0.848 | n/a |
| Qwen3-4B base | 0.888 | 0.708 | 0.612 | 0.256 | 0.108 | 4.15 |
| Fine-tuned v1 | 1.000 | 0.808 | 0.844 | 0.792 | 0.668 | 3.68 |
| **Fine-tuned v2 (shipped)** | **1.000** | **0.868** | **0.852** | **0.856** | **0.720** | **3.68** |

- Action accuracy **25.6% → 85.6%**; all three correct **10.8% → 72.0%**; invalid outputs **11% → 0%**.
- The teacher scores 91.2% on severity because the golden labels were corrected by hand.

### 6.2 Release gates (v2)

| Gate | v2 | Required | Result |
|---|---|---|---|
| Valid tool calls | 1.000 | 0.980 | PASS |
| Severity | 0.868 | 0.862 | PASS |
| Category | 0.852 | 0.842 | PASS |
| Action | 0.856 | 0.854 | PASS |

**Decision: SHIP.**

### 6.3 From v1 (blocked) to v2 (shipped)

- v1 failed the severity and action gates (0.808 and 0.792).
- Error analysis of the 48 severity mistakes showed **17 were copied teacher label noise**: 49 training rows still
  labeled routine Hadoop and Proxifier warnings as P2 + `page_oncall`, the same pattern already corrected in the
  golden review.
- `relabel.py` applied the review rule to the training and validation data (P3 + `search_logs`), and v2 was
  retrained with identical settings: **severity +6.0 pts, action +6.4 pts, all 3 +5.2 pts**.

Fixing the data, not tuning hyperparameters, is what moved the result.

### 6.4 Training (v2)

| Setting | Value |
|---|---|
| Base model | `unsloth/Qwen3-4B-Instruct-2507` (4-bit) |
| Data | 1,146 examples, packed into 529 rows, context 4,096 tokens |
| Optimizer | AdamW 8-bit, lr 2e-4, cosine, 13 warmup steps, weight decay 0.01 |
| Batch | 2 per device x 4 gradient accumulation |
| Schedule | 2 epochs, 266 steps, about 1h45m on a T4 |

| Step | Train loss | Validation loss |
|---|---|---|
| 50 | 0.159 | 0.218 |
| 100 | 0.162 | 0.209 |
| 150 | 0.116 | 0.198 |
| 200 | 0.114 | 0.188 |
| 250 | 0.112 | 0.186 |

Validation loss keeps falling, with no sign of overfitting.

## 7. Architecture

---

```
          LOCAL (laptop)                       KAGGLE (Tesla T4)                  DEPLOYMENT
 ┌─────────────────────────────┐  HF Hub  ┌──────────────────────────┐   ┌───────────────────────────┐
 │ build_dataset.py             │ ───────► │ baseline eval             │   │ HF Space (Gradio, ZeroGPU) │
 │   Loghub + synthetic         │ dataset  │ QLoRA training (Unsloth)  │──►│   base + v2 adapter        │
 │   teacher labels, split      │          │ golden eval + gates       │   │          ▲ gradio_client   │
 │ apply_review.py (golden)     │ ◄─────── │ GGUF Q4_K_M export        │   │ Streamlit Cloud (UI)       │
 │ relabel.py (label noise fix) │ results  └──────────────────────────┘   │ Laptop: Ollama + GGUF      │
 └─────────────────────────────┘                                          └───────────────────────────┘
```

- The **Hugging Face Hub is the bridge**: data is built and fixed locally, pushed to the Hub, loaded on Kaggle,
  and the adapter, GGUF, scores and raw model outputs are pushed back. Nothing depends on a Kaggle session surviving.
- **Serving:** the HF Space loads the base model and v2 adapter, merges them and serves `/triage` on an on-demand
  GPU (about 4 to 8 s per incident). The Streamlit app calls it with `gradio_client`. Locally, the same app can use
  the GGUF in Ollama on CPU (about 45 to 70 s per incident).

## 8. Pipeline

---

`Contract`: one file defines the tools, labels and system prompt used by every later step.

`Real logs`: Loghub logs are downloaded and cut into error windows and healthy windows.

`Synthetic incidents`: the teacher writes realistic incidents for categories real logs lack.

`Teacher labeling`: gpt-4o-mini labels each incident with tool calls, in parallel (8 workers), validated, and
appended to disk as it goes so the run is resumable and never pays twice.

`Split`: deterministic train / validation / golden split, pushed to the Hugging Face Hub.

`Golden review`: the 250 test labels are reviewed by hand and 38 are corrected.

`Baseline`: the untuned Qwen3-4B is scored on the golden set (Kaggle).

`Training`: QLoRA fine-tuning on Kaggle; the adapter is pushed to the Hub when training ends.

`Evaluation + gates`: the adapter is reloaded from the Hub, scored, compared with the teacher, and given a
SHIP or BLOCKED decision. Scores and raw outputs are saved to the Hub.

`Error analysis + relabel`: v1's mistakes were traced to label noise, the data was fixed, and v2 was trained.

`Export`: the v2 model is quantized to GGUF Q4_K_M and pushed to the Hub.

`Serving`: HF Space (GPU API) + Streamlit Cloud (UI) for the public demo; Ollama for local use.

## 9. Challenges & How I Solved Them

---

| Challenge | Solution |
|---|---|
| The teacher often returned only the triage call, so most incidents had no action label | Two-call labeling: a second request restricted to the action tools |
| The teacher over-alerted on routine logs (P2 + paging for warnings) | Calibration rules in the prompt + a human review of the golden set |
| v1 was blocked by the release gates | Error analysis found copied label noise; relabeled the training data and retrained as v2 |
| Prompts with tools + logs reached ~3,000 tokens and were truncated | Raised the context from 2,048 to 4,096 and reduced the eval batch size |
| Kaggle kernel crashes, session resets and GPU out-of-memory after training | Pushed every artifact to the Hub and evaluated after a clean restart by reloading from the Hub |
| Docker Spaces are paid; free CPU Spaces were unavailable | Served the model with Gradio on free ZeroGPU |
| ZeroGPU attaches a GPU only during a request, so loading the adapter at startup failed | Loaded and merged the adapter on CPU, moved to GPU per request |
| The demo had to run both in the cloud and offline | One Streamlit app with a backend switch: HF Space or local Ollama |

## 10. Limitations & Next Steps

---

**Limitations**
- **P1 recall is the weakest point.** P1s are rare (3 in the golden set, about 32 in training), so the model
  tends to rate full outages as P2. It still pages on-call in the outage cases tested, but one golden P1 was rated P3.
- The gates passed **narrowly** (severity 0.868 vs 0.862, action 0.856 vs 0.854).
- Remaining errors are mostly P3 vs P4 boundary cases and over-paging on synthetic incidents.
- The golden set is small (250) and reviewed by one person; a distilled model is capped near its teacher.
- The relabel rule is source-based, so a truly serious Hadoop or Proxifier incident would also be downgraded.

**Next steps (v3)**
- About 100 targeted P1 and security incidents, plus a **P1-recall release gate**.
- Per-severity metrics and a confusion matrix in the dashboard.
- A larger golden set with a second reviewer.
- Dedicated GPU serving (vLLM) for steady latency.

## Technologies Used

- **Qwen3-4B-Instruct-2507:** base model.
- **Unsloth, TRL, PEFT, bitsandbytes:** 4-bit QLoRA fine-tuning.
- **OpenAI gpt-4o-mini:** teacher for synthetic data and labels.
- **Kaggle (Tesla T4):** training and evaluation.
- **Hugging Face Hub:** datasets, adapter, GGUF, eval results.
- **llama.cpp GGUF + Ollama:** local CPU inference.
- **Gradio + ZeroGPU (HF Spaces):** model API.
- **Streamlit:** web app and evaluation dashboard.
- **Python, pandas, Transformers.**

## Installation

To run the app locally:

1. Clone the repository:
```
git clone https://github.com/Gauthamgauth/LLM-incident-triage-Fine-tune.git
cd LLM-incident-triage-Fine-tune
```

2. Install the dependencies:
```
pip install -r requirements.txt
pip install ollama
```

3. Create a `.env` file in the project root:
```
HF_USER=GowthamAIML24
HF_TOKEN=your_hugging_face_token
BACKEND=space          # or "ollama" to use the local model
OPENAI_API_KEY=...     # only needed to rebuild the dataset
```

4. (Optional, for `BACKEND=ollama`) Download `Qwen3-4B-Instruct-2507.Q4_K_M.gguf` from the GGUF repo into `models/`, then:
```
ollama create incident-triage -f Modelfile
python test_ollama.py
```

5. Run the application:
```
python -m streamlit run app.py
```

To rebuild the dataset (paid steps ask for confirmation, and `--test` runs a small sample first):
```
python build_dataset.py loghub
python build_dataset.py synthetic --test
python build_dataset.py synthetic
python build_dataset.py label --test
python build_dataset.py label
python build_dataset.py split
```

## Usage

1. Open the app (live link above, or http://localhost:8501 locally).
2. On the **Triage** tab, pick a sample incident or paste your own logs, alert or ticket.
3. Click **Triage** to see severity, category, the next-step tool call, the summary and the raw tool calls.
4. Open the **Eval results** tab for the scores, release gates and the SHIP decision.

## Sample Incidents

- `ALERT: checkout-api health check failing on all 12 pods. 100% of requests returning 503 for 10 minutes.`
- `Ticket: Since the 14:00 deploy of search-api v2.3, search latency went from 200ms to 4s for about 40% of users.`
- `ALERT: db-primary replication lag 900s. Read replicas serving stale data; customers report missing orders.`
- `Auth logs: 40 failed logins for user=admin from IP 45.13.22.9 in 5 minutes. No successful login.`
- `INFO nightly backup completed in 42 min. INFO cache warmed. INFO health check OK on all nodes.`

## Repository Structure

| Path | What it is |
|---|---|
| [contract.py](contract.py) | Tools, labels and system prompt shared by every stage |
| [build_dataset.py](build_dataset.py) | Dataset pipeline: Loghub windows, synthetic incidents, teacher labels, split |
| [apply_review.py](apply_review.py) | The 38 golden-set corrections |
| [relabel.py](relabel.py) | The label-noise fix that produced v2 |
| [train_eval_export.ipynb](train_eval_export.ipynb) | **Start here:** documented Kaggle notebook (baseline, training, eval, gates, GGUF) |
| [training_notebook.ipynb](training_notebook.ipynb) | The original Kaggle run with its raw outputs |
| [app.py](app.py) | Streamlit app (Triage + Eval results) |
| [test_ollama.py](test_ollama.py), [Modelfile](Modelfile) | Local inference with Ollama |
| `data/` | Training data, teacher labels, synthetic incidents, reviewed golden set (raw Loghub windows not included) |

## Credits

- Real logs from **Loghub** (LogPAI): Jieming Zhu, Shilin He, Pinjia He, Jinyang Liu, Michael R. Lyu.
  *Loghub: A Large Collection of System Log Datasets for AI-driven Log Analytics.* ISSRE 2023.
  https://github.com/logpai/loghub
- Base model **Qwen3-4B-Instruct-2507** by the Qwen team (Apache 2.0), via Unsloth.
- Teacher labels and synthetic incidents generated with OpenAI gpt-4o-mini.
