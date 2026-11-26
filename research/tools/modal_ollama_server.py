"""
Serverless Ollama on Modal (https://modal.com) for LogChain research runs.

Exposes a standard Ollama HTTP API backed by a 24 GB GPU, so every existing
script (regenerate_symptom_logs.py, experiments 07/08) works unchanged by
pointing OLLAMA_HOST at the Modal URL.  Models are cached in a Modal Volume,
so they download once, not per container start.

Setup (one-time, on your laptop):
  pip install modal
  modal setup                      # opens browser to authenticate

Start the server (keeps running while the terminal is open; scales to zero
a few minutes after you stop sending requests, so idle time costs nothing):
  modal serve research/tools/modal_ollama_server.py

Or deploy it persistently (still scales to zero when idle):
  modal deploy research/tools/modal_ollama_server.py

Then, from your laptop:
  export OLLAMA_HOST=https://<your-username>--graphrca-ollama-serve.modal.run
  curl $OLLAMA_HOST/api/tags                       # sanity check
  curl $OLLAMA_HOST/api/pull -d '{"name": "qwen2.5-coder:32b"}'   # ~20 min, once
  python research/tools/regenerate_symptom_logs.py --model qwen2.5-coder:32b --dry-run

Security: the endpoint is deployed with Modal proxy auth, so a request
without valid `Modal-Key` / `Modal-Secret` headers is refused before it can
start (and bill) a GPU.  The URL is not a secret: it is derivable from the
workspace and app names.  Create a token in the Modal dashboard (Proxy Auth
Tokens) and export MODAL_KEY / MODAL_SECRET wherever you call the endpoint:

  * the LogChain backend and everything importing app.config send the
    headers automatically when both variables are set;
  * for scripts that create their own Ollama client, run
    `python research/tools/ollama_auth_proxy.py --upstream <modal url>` and
    point OLLAMA_HOST at http://127.0.0.1:11500 instead.

MODAL_REQUIRE_PROXY_AUTH=0 deploys an open endpoint.  Do that only for a
short-lived `modal serve` session; anyone who finds it can run and pull
models on your account.

Cost notes (check current pricing): A10G ~ $1.10/hr, L4 ~ $0.80/hr.  The
free monthly credits (~$30) buy roughly 25-35 GPU-hours.  If qwen2.5-coder:32b
feels tight on 24 GB, switch GPU_TYPE to "L40S" (48 GB, pricier).
"""

import os
import subprocess

import modal

GPU_TYPE = os.environ.get("MODAL_GPU", "A10G")  # A10G / L4 / L40S / A100
OLLAMA_PORT = 11434

# APP_NAME / MODAL_VOLUME / MODAL_MODELS let a second, larger-GPU server run
# alongside the default one, e.g. for llama3.3:70b:
#   APP_NAME=graphrca-ollama-70b MODAL_GPU=A100-80GB MODAL_VOLUME=graphrca-ollama-70b-models \
#   MODAL_MODELS=llama3.3:70b modal deploy research/tools/modal_ollama_server.py
SERVER_ENV = {
    "APP_NAME": os.environ.get("APP_NAME", "graphrca-ollama"),
    "MODAL_VOLUME": os.environ.get("MODAL_VOLUME", "graphrca-ollama-models"),
    "MODAL_MODELS": os.environ.get("MODAL_MODELS", "llama3.2:3b,qwen2.5-coder:32b,qwen3:32b,nomic-embed-text"),
    # concurrent request slots per loaded model (ollama default when unset)
    "OLLAMA_NUM_PARALLEL": os.environ.get("OLLAMA_NUM_PARALLEL", ""),
    # per-slot context; unset lets ollama size it to the GPU, which on an A100
    # means the model maximum (40k for qwen3) and a slow, fragile load
    "OLLAMA_CONTEXT_LENGTH": os.environ.get("OLLAMA_CONTEXT_LENGTH", ""),
    # "1" (default): requests must carry Modal proxy-auth headers.
    "MODAL_REQUIRE_PROXY_AUTH": os.environ.get("MODAL_REQUIRE_PROXY_AUTH", "1"),
}
REQUIRE_PROXY_AUTH = SERVER_ENV["MODAL_REQUIRE_PROXY_AUTH"].strip().lower() not in {"0", "false", "no"}
app = modal.App(SERVER_ENV["APP_NAME"])

image = (
    modal.Image.debian_slim()
    .apt_install("curl", "ca-certificates", "zstd", "pciutils")
    .run_commands("curl -fsSL https://ollama.com/install.sh | sh")
    .env(SERVER_ENV)  # the container re-imports this module and must see the same settings
)

# Persistent model cache: survives container restarts so `ollama pull`
# happens once per model, not once per session.
models_volume = modal.Volume.from_name(SERVER_ENV["MODAL_VOLUME"], create_if_missing=True)


# Models guaranteed available when the server reports ready.  First-time
# downloads land in the volume and are committed, so later cold starts are
# just a volume mount, not a re-download.
REQUIRED_MODELS = SERVER_ENV["MODAL_MODELS"].split(",")


@app.function(
    image=image,
    gpu=GPU_TYPE,
    volumes={"/root/.ollama": models_volume},
    timeout=60 * 60 * 6,        # allow long batch sessions
    scaledown_window=60 * 10,   # scale to zero after 10 idle minutes
    max_containers=1,           # single instance: no stale-volume split brain
)
@modal.web_server(port=OLLAMA_PORT, startup_timeout=60 * 30, requires_proxy_auth=REQUIRE_PROXY_AUTH)
def serve():
    import time
    import urllib.request

    models_volume.reload()  # pick up models committed by earlier containers

    env = os.environ.copy()
    env["OLLAMA_HOST"] = f"0.0.0.0:{OLLAMA_PORT}"
    # Keep the model loaded between requests within a session; reloading a
    # 32B model per request would dominate runtime.
    env["OLLAMA_KEEP_ALIVE"] = "30m"
    for key in ("OLLAMA_NUM_PARALLEL", "OLLAMA_CONTEXT_LENGTH"):
        if SERVER_ENV[key]:
            env[key] = SERVER_ENV[key]
    subprocess.Popen(["ollama", "serve"], env=env)

    # Wait for the local API before pulling.
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{OLLAMA_PORT}/api/tags", timeout=2)
            break
        except Exception:
            time.sleep(1)

    pulled_new = False
    have = subprocess.run(["ollama", "list"], capture_output=True, text=True, env=env).stdout
    for model in REQUIRED_MODELS:
        if model.split(":")[0] not in have:
            subprocess.run(["ollama", "pull", model], check=True, env=env)
            pulled_new = True
    if pulled_new:
        models_volume.commit()  # make downloads durable for future containers
