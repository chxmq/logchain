# LogChain

**Log analysis and incident resolution that runs entirely on your own hardware** — upload a log file, get a root-cause diagnosis and a grounded, source-cited fix. Parsing, correlation, narrative, and retrieval all run on a local 3B-parameter model. Nothing leaves your infrastructure.

Alongside the system, this repo ships a **250-record RCA benchmark built from real incidents**, the tooling that checks it for leaked answers, and every experiment behind the numbers below.

---

## Why this project is different

Some LLM-RCA benchmarks use logs that a language model wrote *from* the documented root cause. We found that this can quietly write the answer into the telemetry: our own benchmark had this flaw. Instead of shipping the inflated numbers, we measured the damage, rebuilt the dataset, and published both sides.

### 1. Answer leakage inflates RCA scores 2.5–4×

The **identical pipeline** scores a mean judge similarity of **0.52** on answer-leaking logs but **0.14** on regenerated, symptom-only logs for the same 200 incidents — a **3.70× inflation** (bootstrap 95% CI [3.35, 4.07], Claude Haiku 5.5 as judge; 2.50× to 3.97× across three judges). The incidents and the pipeline are the same; the logs differ, also in who wrote them and how. So we hold that fixed too: with the same writer and the same inputs, leaving out the instruction to hide the cause (and its check) still adds **0.15 to 0.22** (1.78× to 2.39×). Masking the root cause's words in the leaky logs removes **52% to 65%** of the gap; masking about as many other words removes about 3% at most. Scores rise with the leakage dose (Spearman ρ = 0.43–0.46 across the judges).

Passing the check is not enough: of the 200 logs whose writer was not told to hide the cause, 142 pass it and still score **0.11 to 0.19** higher than the gated logs.

![Share of the cause's words in leaky and gated logs, and score against that share for three judges](docs/results/leakage-inflation.png)

*(a) Share of the root cause's content words that the logs contain (E), one line per incident: mean 0.57 in the leaky logs (orange), 0.03 in the gated, symptom-only logs (blue). (b–d) Score on the leaky logs against E, with group means and 95% intervals. An automated gate (`research/tools/check_log_leakage.py`) enforces the 0.35 limit in CI.*

### 2. Rewriting the answer from the most similar other incident lowers the score

Across **750 incident–judge pairs**, rewriting the pipeline's answer with the most similar other incident lowered similarity in **347** cases and raised it in **132** (pooled per-incident delta −0.036, Wilcoxon p = 6.1×10⁻⁹, same sign under all three judge families). The loss comes from one kind of pairing: −0.061 for the 157 synthetic-log incidents whose neighbor is a real-log incident, +0.006 for the other 93. One document is the neighbor of 81 of the 250 incidents. We release per-incident deltas and distances.

![Number of incidents by change in score with retrieval, for three judges](docs/results/rag-helped-vs-hurt.png)

*Number of incidents by change in score, 250 per judge. The light gray column holds changes of at most 0.05, so the counts in the graph are smaller than those above, which count every change.*

### 3. On real logs, the faulty service is found mostly where error lines come from it or name it

On **360 real-telemetry failure cases** (117 distinct fault injections) from the public RCAEval benchmark — scored against the known faulty service, no LLM judges anywhere — ranking services by how many more symptom lines (errors, warnings, and lines with words such as "timeout") come from them or name them after the fault reaches **0.58 Avg@5 on code-level faults** (random order of the same candidates: 0.39) but only 0.26 on resource faults (CPU/memory/disk; random order: 0.19), where the faulty service rarely writes an error of its own. Ranking by the correlation structure alone is no better than random order over all cases (0.26 and 0.26). These are not leaderboard scores: a ranker that reads no log and only knows which services the benchmark ever breaks reaches 0.80 on code faults.

![RCAEval results by fault class, with the chance level](docs/results/real-log-validation.png)

*Mention: the ranking by symptom lines. Structural: the ranking by correlation structure alone. Thick black lines: random order of the same candidates. Thin lines: 95% interval of the difference from random order.*

### Results in plain numbers

- On the repaired benchmark, mean judge similarity is **0.15–0.31** across three independent judge families (Claude Haiku 5.5, Qwen3-32B, Llama-3.3-70B; inter-judge Spearman ρ = 0.78–0.84).
- The 3B on-prem pipeline **trails zero-shot prompting of those three models by 0.044** mean similarity (pooled per incident, p = 4.1×10⁻⁵): by 0.158 on the 50 real-log incidents and by 0.015 on the 200 synthetic-log ones.
- A judge score is a similarity, not a success rate: on texts that three people rated, nearly all scores of 0.5 or more went to texts that at least two of them called partly correct or better (61 of 65), but only 21 of the 65 to correct ones; no score below 0.1 went to a correct text.
- The 50 real-log incidents score higher than the 200 symptom-only synthetic ones under every judge (0.205 vs 0.142 with Claude Haiku 5.5; Mann–Whitney p < 0.007 for each judge), so the two strata are reported separately as well as pooled.

---

## The benchmark

`research/data/real_incidents/` — **250 records of real incidents from 110 organizations** (counted by name: GitLab, Cloudflare, Wikimedia, AWS, Google, Slack, Reddit, and 100+ more), each from a public postmortem. Many of the cause texts quote the public list [danluu/post-mortems](https://github.com/danluu/post-mortems), which states no license. Some outages have more than one record, so the 250 cover 207 outages; this and the other known flaws are listed in the [data card](research/data/real_incidents/README.md), with a check that the main result holds without them.

| File | Contents |
|---|---|
| `postmortem.md` | A short summary of the public incident report; it states the cause |
| `ground_truth.json` | Documented root cause, category, severity and source URL |
| `logs.txt` | **50 incidents**: real published telemetry. **200 incidents**: symptom-only synthetic logs — generated by a *different model family* than the system under test, and gated so that no log states more than 35% of the root cause's content words (mean 3%) |
| `logs_leaky.txt` | The original answer-leaking generation, preserved as the positive-control treatment arm |

Three tools made the logs and check them; the last one runs in CI. **The first one overwrites the 200 synthetic `logs.txt`**, to which all published results belong: run it only on a copy.

```bash
python research/tools/regenerate_symptom_logs.py   # symptom-only regeneration, cross-family
python research/tools/fix_log_artifacts.py         # deterministic cleanup (trace ids, timestamps)
python research/tools/check_log_leakage.py         # leakage gate — exits non-zero on violation
```

---

## The system

```
raw logs ──► LLM parser ──► correlation chains ──► root-cause heuristic ──► narrative ──► grounded fix
             (llama3.2:3b)   (trace_id/request_id   (earliest high-severity   (LLM)        (RAG over your
              JSON-typed      temporal linking)      chain root)                            docs, cited)
```

1. **Parse** — template-free: a 3B LLM structures raw lines into typed entries (timestamp, level, component, correlation keys). BERTScore F1 **0.92–0.97** (message field; 0.50 and 0.83 after rescaling, exact match 26% and 24%, mostly because it keeps header words in front of the message) against LogHub BGL/HDFS ground truth on the lines it parses itself (93% of HDFS lines; 69% of BGL lines at the first attempt and 96% after up to four; the rest come from fixed rules or have no entry), no per-format engineering.
2. **Correlate** — entries sharing `trace_id`/`request_id` are chained to their most recent predecessor (component fallback within 30 s). The builder never invents edges: uncorrelated logs degrade to chronological order, honestly.
3. **Diagnose** — deterministic heuristic: the earliest ERROR, CRITICAL or FATAL entry that is a chain root. Fully auditable, no sampling.
4. **Explain & resolve** — an LLM articulates the causal narrative, and retrieval over *your* runbooks/docs grounds the suggested fix with cited sources.

Stack: FastAPI · React + TypeScript · MongoDB · Ollama. One `docker compose up` and no external API is ever called.

The web service runs this core inside a **hardened** profile by default: every field the model reports is checked against the line it came from, severity levels and timestamps are read off the line by rule, credentials are masked before anything reaches the model, and a long log is windowed around its first failure instead of cut at the top. `PIPELINE_PROFILE=benchmark` runs the core that the experiments below measured.

---

## Quick start

```bash
git clone https://github.com/chxmq/logchain.git
cd logchain
./app/run.sh          # builds and starts everything; the first run downloads ~2.3 GB of models
```

Open `http://localhost:5173` → upload a log file → optionally index your runbooks → run resolution.

`run.sh` writes `app/.env` with generated database passwords. Only the UI is published, and only on loopback; the API, the database and the model server are reachable from inside the compose network alone.

- **Hot reload:** `./app/run.sh dev` starts just the database and model server and prints the two commands that run the API and UI on the host.
- **GPU:** `cd app && docker compose -f docker-compose.yaml -f docker-compose.gpu.yaml up -d --build` (NVIDIA, Linux), after `./app/run.sh` has written `app/.env`.
- **No Docker:** `./app/run-gpu-server.sh` sets up a GPU box and binds everything to loopback; reach it through an SSH tunnel.

---

## Running it for other people

**Who can use it**

| Mode | How | What a caller can see |
|---|---|---|
| Public (default) | no key configured | Each browser gets an anonymous signed session. Its analyses and documents are invisible to every other session, and each session and the service as a whole have daily budgets. |
| Private | `API_KEY`, or named `API_KEYS=alice:…,ci:…` | Every request must carry the key. Each key name is one shared workspace. |

Credentials travel in request headers only (no cookies), so another website cannot make a visitor's browser act on the API.

**What is kept.** The uploaded file is not stored. The result (timeline with messages cut to 300 characters, summary, remediation) and indexed documentation are stored per session or workspace, expire after `ANALYSIS_RETENTION_HOURS` / `DOC_RETENTION_HOURS` (72 h and 7 days in public mode; 30 days and forever in private mode), and can be deleted from the UI at any time. Daily usage counters are kept for 3 days and survive that deletion; in public mode they are also kept per network address, stored as a keyed hash, never the address itself.

**What it costs.** One upload fans out into dozens of model calls, so limits are counted in work, not requests. With Docker Compose these variables go into `app/.env`; the bundled UI passes on requests of up to 12 MB:

| Variable | Default (public / private) | Meaning |
|---|---|---|
| `MAX_UPLOAD_BYTES`, `MAX_LOG_LINES` | 5 MB, 500 | Size of one upload, and how many log records of it are analysed |
| `MAX_CONCURRENT_ANALYSES`, `MAX_QUEUED_ANALYSES` | 2, 8 | Work in flight; beyond this uploads get `503` with `Retry-After` |
| `LLM_MAX_CONCURRENCY` | 4 | Simultaneous model calls across all analyses |
| `DAILY_LLM_CALLS` | 5000 / unlimited | Service-wide model calls per UTC day; once spent, analyses fall back to rule-only parsing instead of failing |
| `TENANT_DAILY_ANALYSES`, `TENANT_DAILY_RESOLUTIONS` | 20, 40 / unlimited | Per session or workspace, per UTC day |
| `IP_DAILY_LLM_CALLS` | a third of `DAILY_LLM_CALLS` / off | Model calls per network address per UTC day, public mode only, so opening new sessions cannot spend the service budget; `0` turns it off |
| `RATE_READ_PER_MINUTE`, `RATE_WRITE_PER_MINUTE` | 240, 20 | Request rate per session or workspace |

**Behind a proxy.** Set `ALLOWED_HOSTS` to the host names you serve, and tell the API where the client address comes from: `TRUSTED_PROXY_HOPS=1` behind one proxy you control, or `CLIENT_IP_HEADER=CF-Connecting-IP` behind an edge that sets it. Terminate TLS at the proxy. [`render.yaml`](render.yaml) describes the hosted demo.

**Remote model endpoint.** Point `OLLAMA_HOST` (`BACKEND_OLLAMA_HOST` in `app/.env` with Docker Compose) at any Ollama-compatible endpoint; `OLLAMA_HEADERS` (a JSON object) or `MODAL_KEY` + `MODAL_SECRET` add credentials. An endpoint that bills by the second must require them: [`research/tools/modal_ollama_server.py`](research/tools/modal_ollama_server.py) deploys with Modal proxy auth by default.

**Operating it.** `/healthz` is liveness, `/readyz` is 503 until the database answers, `/api/health` reports the database and the model (from real traffic; the service never probes a scale-to-zero endpoint), and `/metrics` serves Prometheus counters when `METRICS_TOKEN` is set. Logs are JSON with a request id. Analyses run as in-process jobs, one worker per container: scale by adding containers. Every setting, with its default, is in [`app/backend/app/settings.py`](app/backend/app/settings.py) and the common ones in [`app/.env.example`](app/.env.example).

---

## Reproduce the numbers

Each experiment is a checkpointed, resumable script; pre-computed outputs ship in `research/results/` so you can verify without re-running:

| Experiment | Measures | Headline result |
|---|---|---|
| `positive_control` | Leakage inflation, identical pipeline on leaky vs gated logs | 0.52 → 0.14, **3.70×** [3.35, 4.07] |
| `cause_masking` | What in the leaky logs raises the score: the cause's words masked, or about as many other words | the cause's words carry **52–65%** of the gap, other words 0–3% |
| `self_retrieval` | Retrieval under decoy contamination | retrieval evaluation is itself leakage-sensitive |
| `same_family` | Stylistic (second-order) leakage control | no significant effect (p=0.82, 50 incidents; p=0.81 on the 42 whose log passes the gate) |
| `accuracy` | RCA accuracy under 3 judge families | mean 0.15–0.31, inter-judge ρ 0.78–0.84 |
| `baselines` | Zero-shot vs pipeline vs pipeline+RAG | RAG pooled **−0.036** (p=6.1×10⁻⁹); zero-shot ahead by **0.044** |
| `rcaeval` | Real-log localization, service match, no LLM judge | mention ranking: code faults **0.58 Avg@5** (chance 0.39), resource faults 0.26 (chance 0.19) |
| `parser` | Parsing quality vs LogHub ground truth; latency breakdown | BERTScore F1 **0.92–0.97** (rescaled 0.50–0.83) on the lines it parses (HDFS 93%; BGL 69% at the first attempt, 96% after up to four); parsing dominates wall-clock |

All sixteen experiments are listed in [`research/experiments/README.md`](research/experiments/README.md).

```bash
uv sync                                                # once: installs what the scripts below need
uv run python research/tools/make_paper_numbers.py out # the paper's numbers and tables, from research/results/
uv run python research/tools/analyze_results.py        # bootstrap CIs, Wilcoxon, inter-judge agreement, from the same files
uv run python research/check_prerequisites.py          # what a full re-run needs (Ollama and the models)
uv run python research/run_all.py                      # the experiments, in order (those that need several model servers have their own steps: see its docstring)
```

The Claude judge needs `ANTHROPIC_API_KEY` in the environment; the Qwen and Llama judges run on Ollama servers (`QWEN_HOST`, `LLAMA_HOST`). Nothing else is external — the pipeline itself needs none. [`research/experiments/README.md`](research/experiments/README.md) gives the main result step by step.

---

## Layout

```
app/                 the product — backend, frontend, docker-compose, run scripts
research/
  data/              the 250-incident benchmark (the parser experiment fetches its LogHub samples; RCAEval is a manual download, see its README)
  experiments/       one folder per experiment
  results/           pre-computed outputs of every experiment above
  tools/             leakage gate, log regeneration, statistics, figures, dataset miners
docs/                figures used in this README
```

## Tests

```bash
uv sync                               # runtime, test and experiment dependencies, exactly as locked
uv run pytest                         # backend
cd app/frontend && npm ci && npm test # frontend
```

391 backend tests (93% line coverage, on Python 3.11, 3.12 and 3.13), including a storage contract run against a real MongoDB in CI (12 tests, skipped unless `TEST_MONGO_URI` is set), timing tests that hold every text-processing stage to linear time, and equivalence tests that pin the parsing core and its prompts to the benchmarked behaviour. 35 frontend tests.

The image installs from `app/backend/requirements.txt`, a hash-pinned export of the lockfile. After changing dependencies in `pyproject.toml`:

```bash
uv lock
uv export --frozen --no-default-groups --no-emit-project --format requirements-txt -o app/backend/requirements.txt
```

## Authors and license

Yash Saraogi, Krishnatejaswi Shenthar, and Mohana (RV College of Engineering, Bangalore).

The code is under the [MIT license](LICENSE). The benchmark, the stored outputs and the figures are under [CC BY-SA 4.0](research/data/real_incidents/LICENSE), except for the texts and log excerpts of others that are named there and the parts of other datasets that are named in [LICENSE](LICENSE).
