# Input dependency trees

Each directory under `data/inputs/` has its own `pyproject.toml` and `uv.lock`.
These files are the first step toward shipping **each input as a separate
package**. Every manifest records that intent as `packaging = "planned"` in
`[tool.cats-input]`. For now `[tool.uv] package = false` keeps the inputs as
dependency lists, and the CAT Node still imports their code inside its own
`.venv`.

The manifests sit at the root of each input, outside `function/` and
`structure/`, so editing them leaves Order content ids unchanged.

## What each tree declares

A manifest lists only the third-party packages that the input's own code
imports directly.

| Input | Inherited from `cats` | Own dependencies |
| --- | --- | --- |
| `structure` | `requests` | none |
| `iris` | none | `cloudpickle`, `ray[default,data]==2.56.0`, `pyarrow` |
| `airplane` | none | `cloudpickle`, `ray[default,data]==2.56.0`, `pyarrow`, `opensysml==0.12.1`, `numpy` |
| `flexo-mms` | none | none (standard library only) |

The `ray` pin and the Python range `>=3.12.5,<3.13` follow the
`2.56.0-py312` image tag in `structure/plant/variables.tf`. Imports of `cats`
are provided by the host today and are covered under
[Remaining work](#remaining-work).

## Inheritance from `cats`

A dependency is inherited when it also appears in `[project].dependencies` of
the root [`pyproject.toml`](../../pyproject.toml). For each inherited
dependency the input:

- copies the exact constraint from the root manifest;
- holds the version locked in the root `uv.lock` through
  `[tool.uv] constraint-dependencies`;
- lists the package name in `[tool.cats-input] inherited`.

Packages that appear only in a root extra or dependency group, such as
`numpy` in `dev`, belong to the input itself. Each input locks independently,
so no uv workspace merges the trees.

## Running under the CAT Node

The root `pyproject.toml` has an `inputs` dependency group that points at the
`iris` manifest. Install it from the repository root:

```bash
uv sync --group inputs
```

`uv run` and `make node-start` keep those packages. A plain `uv sync` removes
them, so pass `--group inputs` each time you sync. `structure` and
`flexo-mms` need nothing beyond the base install.

Inputs compiled by [`sysmlv2_aot_transpiler`](../../utils/sysmlv2_aot_transpiler/docs/OUTPUT.md),
such as `airplane`, stay out of the root group, so generating
or removing one never changes the root manifest or lock. They copy their
technology stack from `iris`, and the `inputs` group covers what the CAT Node
imports for them. Packages that only the simulation needs, such as
`opensysml`, are imported inside the Ray job. The generated
`structure/plant/image/Dockerfile` installs `opensysml` there when the
simulation script sets `runtime_model` and `runtime_image`.

If an input does need another package on the CAT Node, you can install its
lock directly for a trial. The next `uv sync` removes whatever the root lock
does not cover.

```bash
uv export --project data/inputs/<name> --no-hashes | uv pip install -r -
```

To give an input an isolated environment, run
`uv sync --project data/inputs/<name>`. That creates `<name>/.venv`.

## Refreshing a manifest

[`utils/sysmlv2_aot_transpiler/input_deps.py`](../../utils/sysmlv2_aot_transpiler/input_deps.py) writes these
manifests from the imports
it finds. `--write-sys-input` and `--write-sim-as-process` call it for
generated inputs. When a manifest changes, the writer removes the stale
`uv.lock` and prints the `uv lock --project <dir>` command to run.

Refresh a manifest by hand after changing an input's imports or the root
dependencies:

```bash
uv run python utils/sysmlv2_aot_transpiler/input_deps.py data/inputs/iris
cp uv.lock data/inputs/iris/uv.lock   # optional: prefer the root's versions
uv lock --project data/inputs/iris
uv lock                               # when the input is in the `inputs` group
uv sync --group inputs
```

An input in the `inputs` group holds its inherited versions in the root lock
too. To upgrade one of those, drop the input from the group, upgrade the root
lock, refresh the input, and then add it back.

`tests/test_input_dependencies.py` fails when a manifest drifts from its
imports or from the root manifest and lock.

## Remaining work

Before each input can be built and installed as its own package:

- Replace absolute `data.inputs.*` imports, and widen the `iris`-only check in
  `cats/network/named_binds.py`.
- Decouple `transport_utils.py` from `cats.network.cas` and
  `cats.network.address_store`, and give `cats.sysml_builder` a home that
  inputs can depend on. `run.py` also imports `cats` to submit an Order.
- Let the CAT Node provide per-input dependencies that go beyond the `iris`
  stack.
- Move `flexo-mms`'s dependency on `utils/sysmlv2_aot_transpiler/flexo_deploy.py` and
  its relative `../../../structure/infrastructure` Terraform module for the
  shared MinIO behind published interfaces.
- Ship the model that `airplane`'s `structure/plant/image/build.sh` currently
  looks for in a sibling checkout.
- Give each input a unique import name and a build backend.
