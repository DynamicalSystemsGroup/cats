### Manage CATs' Virtual Environment (via [uv](https://docs.astral.sh/uv/)):

CATs uses [uv](https://docs.astral.sh/uv/) to manage its Python interpreter, virtual environment, and locked
dependencies (`uv.lock`). uv creates/updates `./.venv` automatically — there's no separate `python -m venv` step.

##### 0. Install the pinned Python interpreter (from `.python-version`):
```bash
# CATs working directory
cd cats
pip install uv
uv python install
```
##### 1. Create/refresh `.venv` and install locked dependencies:
```bash
uv sync                                   # base install + dev group (pytest, build, pandas, cats[rtm])
uv sync --group inputs                    # + Ray, pyarrow, cloudpickle (run inputs and tests)
uv sync --group inputs --group notebooks  # + Marimo (mesh demo)
uv sync --extra rtm                       # + rdflib, pyshacl (already included by the dev group)
```
The base `dependencies` in `pyproject.toml` cover only what the `cats` package imports. The CAT Node runs
input code inside this same `.venv`, so install the `inputs` group before you submit an Order for `iris` or
for an input generated from it, or run the test suite. The `inputs` and `notebooks` groups replace the former
`ops` extra. `uv sync` removes any group you leave off, so repeat the groups you need each time. `uv run` keeps them.

Each directory under `data/inputs/` also has its own `pyproject.toml` and `uv.lock`, and the `inputs` group
reads its dependencies from the `iris` manifest. See
[Input dependency trees](../../data/inputs/README.md) for how they inherit from `cats`, how generated inputs
run, and the plan to package inputs separately.

The [`sysmlv2_aot_transpiler`](../../utils/sysmlv2_aot_transpiler/README.md) ahead-of-time transpiler that compiles SysML v2 models into inputs has its own
environment. `uv run --project utils/sysmlv2_aot_transpiler python utils/sysmlv2_aot_transpiler/sysmlv2_order.py --self-check` sets it up on first use.

The [MAC experiment](../../experiments/mac/MAC.md) isn't a package extra — it's installed separately with
`uv pip install -r experiments/mac/requirements-mac.txt` into the same `.venv`, since it's experiment-only
and not part of the `cats` package's published dependencies.

##### 1b. Operator / secrets (repo-root `.env`):

`cats` loads `.env` from the **repo root** on import (not from cwd). Shell-exported
variables win over the file. Create the file from the template **only if it does
not already exist** (never `cp` over an existing `.env` — that clobbers MAC keys
and other secrets):

```bash
test -f .env || cp .env.example .env
```

To add new operator keys, copy lines from `.env.example` into the existing `.env`.

| Variable | Default if unset | Role |
| --- | --- | --- |
| `CAT_NODE_HOST` / `CAT_NODE_PORT` | `127.0.0.1` / `5000` | Flask bind + client URL + `node_uri` |
| `CAT_NODE_DID` | `{CATS_HOME}/.cats/node_did.json` | Override Node `did:key` |
| `IPFS_API_HOST` / `IPFS_API_PORT` | `127.0.0.1` / `5001` | Optional Kubo HTTP API |
| `CATS_IO_VIA_JOB` | unset (false) | IoPort via Ray job when `1`/`true`/`yes`/`on` |
| `CATS_SBOM` | unset (false) | Software sBOM citations when `1`/`true`/`yes`/`on`. Software (Source sBOM): Order `function_sbom` / `structure_sbom` / `input_data_sbom` (SPDX 3, and DCAT 3 for the lot). Software (Analyzed sBOM): Invoice `runtime_sbom` (CycloneDX of the Plant image). The Software (Build sBOM) is a separate kind, one SPDX 3 document per image build (Plant and Executor); this flag does not write it. Default CFL demos stay off. The flag's citations are not the Specification (eBOM) and not the Service BOM (as-maintained). That role, owned by Service Lifecycle Management (SLM), belongs to the signed ExecutionBom, the final output of an Order submission. |
| `SOLID_*` | unset (Solid off) | Control-plane pod; see [`SOLID.md`](../provenance/SOLID.md) |

`.env` is gitignored. Do **not** put `CATS_HOME`, `TF_DATA_DIR`,
`INTEGRATION_INPUT_DATA_CACHE`, `RAY_ENABLE_UV_RUN_RUNTIME_ENV`, or
`WERKZEUG_RUN_MAIN` here — those are derived or written by `cats`.
Do not set empty `VAR=` lines (that overrides the code default with `""`).

#### 2. Run commands in the environment (no manual activate/deactivate needed)
```bash
make node-up                    # optional: content-store-ensure then node-start (see NodeLifeCycle.md)
make node-start                 # soft-probes ContentStore; Kubo not required for CAS-only
make node-stop                  # Flask only — never host Kubo
uv run pytest tests/test_provenance.py
```
**Optional — activate `.venv` directly** (traditional venv activate/deactivate, if you prefer it to `uv run`):
```bash
source ./.venv/bin/activate
# (.venv) $
deactivate
# $
```