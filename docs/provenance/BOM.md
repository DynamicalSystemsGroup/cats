# What's Inside a BOM's Content Ids

## The CAT BOM as the SLM Service BOM

The signed `ExecutionBom` (the CAT BOM) is the final output of an Order submission. The Executor produces the Invoice and the log; `Runtime.execute()` then packages them as the `ExecutionBom`, signs it, and returns it. It plays the **Service BOM (as-maintained BOM)** role owned by **Service Lifecycle Management (SLM)**: the record of one delivered run, kept so that the run can be inspected, audited, and built on later.

| Owner | Class | Format | Ontology |
| --- | --- | --- | --- |
| Manufacturing Execution System (MES) | `Order` | mBOM (Manufacturing BOM) | `prov:Plan` |
| Enterprise Resource Planning (ERP) | `Invoice` | aBOM (as-built BOM) | `prov:Entity` |
| Service Lifecycle Management (SLM) | `ExecutionBom` | Service BOM (as-maintained BOM) | [`prov:Bundle`](https://www.w3.org/TR/prov-o/#Bundle) |

A `prov:Bundle` is a named set of provenance descriptions that is itself an entity, so the BOM can carry provenance about a run and also be attributed to a Node and signed. `@type` is `['prov:Entity', 'prov:Bundle', 'cats:ExecutionBom']`.

On `#executorRun`, `prov:used` names the Order the run consumed and `prov:generated` names the output Invoice the run produced. BOMs signed earlier list both under `prov:used`. They stay as signed, and `assert_execution_bind` reads either shape.

**Addressing note** (see [`W3C.md` workstream labels](W3C.md#workstream-labels)): **new** Order / Invoice / Function / Structure / stage / BOM JSON carries HTTP **`*_uri`** only (no `*_cid` keys). Equality stays **`ni:`** (envelope `contentId` / registry hash keys / URI path hex). Control-plane **Python** uses `*_id` / `content_id` and `put_dir` / `put_file` (no `cidDir` / `cidFile` aliases). Mesh / AddressStore reads take **`content_id=`** (`ni:` / `hl:` / HTTP; legacy CID fail closed). Named-bind leaves use `contentId` + optional `source_uri`. Structure reconcile marker on disk is **`.applied-structure.id`** (legacy `.applied-structure.cid` readable one cycle); plant as-executed uses **`applied_structure_id`**. Order-submitted Process/Plant/Ray ABI under `data/inputs/iris/` uses **`input_dir_id`**, Ray job **`input_id` / `layout_id`**, and obj_store **`structure_id`** (ER pointer write `structure_id`; read also accepts legacy `structure_cid`). Readers still accept legacy graph `*_cid` via `ref_id`. Fetch via AddressStore / `GET /ldp/cas/<hex>` / `GET /ldp/invoices|orders/…` (or mesh `cat` / `get`).

Each of the Architectural Quantum's four components (Function, InfraFunction, Structure, InfraStructure) is content-addressed independently, then paired back together as a small JSON object so the Order records both halves under a single content id:

- `order.function_uri` resolves to `{process_uri, infrafunction_uri, process_source_uri, infrafunction_source_uri}` — hybrid Function pairing. `process_uri` / `infrafunction_uri` are bind JSON maps of `*_subproc_uri` → **leaf content id**. Process [Composed Function] holds (`ingress_subproc_uri`, `integration_cache_subproc_uri`, `integrated_subproc_uri`, `egress_subproc_uri`); only `integrated_subproc_uri` is the Higher-Order Transfer Function (hotF). Each leaf is either **named-bind JSON** `{"contentId","source_uri?","module","qualname"}` (stock callables) or **pickle bytes**. `process_source_uri` / `infrafunction_source_uri` are whole-directory content ids of `function/process/` and `function/infrafunction/`. `getEnhancedBom()` materializes the source trees; Executor `resolve_subproc` imports named binds or unpickles (legacy `*_cid` graphs still read via `ref_id`).
- `order.structure_uri` resolves to `{root_uri, plant_uri, infrastructure_uri}` — apply-complete Structure pairing (compose glue / plant / infrastructure directory content ids). Recreate Orders created before `root` existed — `getEnhancedBom()` fails loud if it is missing.

Both are built in `create_order_request()` and unpacked back onto disk by `getEnhancedBom()` so the fetched Structure stays directly `terraform apply`-able from the Order alone (root files + `plant/` + `infrastructure/`) and Function source packages land under `function/process/` + `function/infrafunction/`. Directory content ids (`root` / `plant` / `infrastructure` / Function source trees) are CAS `ni:` digests via `put_dir()` (directory manifests). Function pairing maps remain small JSON objects mapping slots to leaf content ids. A real `function` payload fetched via CAS looks like:

```json
{
  "process_uri": "http://…/ldp/cas/<hex>",
  "infrafunction_uri": "http://…/ldp/cas/<hex>",
  "process_source_uri": "http://…/ldp/cas/<hex>",
  "infrafunction_source_uri": "http://…/ldp/cas/<hex>"
}
```

A stock named-bind leaf (`GET /ldp/cas/<hex>` / mesh `cat` of e.g. `integrated_subproc_uri`) looks like:

```json
{
  "contentId": "ni:///sha-256;…",
  "source_uri": "http://…/ldp/cas/<hex>",
  "module": "data.inputs.iris.function.process.callables",
  "qualname": "process_0"
}
```

A Structure pairing fetched via CAS (`structure_uri`) looks like:

```json
{
  "root_uri": "http://…/ldp/cas/<hex>",
  "plant_uri": "http://…/ldp/cas/<hex>",
  "infrastructure_uri": "http://…/ldp/cas/<hex>"
}
```

The sibling `order.structure_filepath` field just records the directory name (e.g. `structure`) so `getEnhancedBom()` knows where to materialize root glue and each fetched module locally (`structure_filepath/` for root files, `structure_filepath/plant`, `structure_filepath/infrastructure`); `flatten_bom()` surfaces the parsed `{root_uri, plant_uri, infrastructure_uri}` object under `invoice.flat.order.flat.structure` for inspection.

### CAT Node HTTP BOM response

`Runtime.execute()` returns `{ content_id, bom, bom_ldp_uri, bom_solid_uri, hl, … }` (**no** `bom_cid`; **no** top-level `invoice_uri` / `order_uri`). Invoice URI is on the signed `bom`; Order URI is on that Invoice. When the BOM id is a digest and a locator exists, **`hl`** is `to_hl(content_id, bom_solid_uri or bom_ldp_uri)`. Loopback `CAT_NODE_HOST` only **warns** (Solid URI preferred for mesh-reachable hints). The HTTP envelope's `bom` is a **JSON-LD + PROV-O** package (`build_execution_bom`) holding address refs only: `invoice_uri`, `log_uri`, `node_did`, plus `@context` / `@type` / `prov:wasAttributedTo` / `prov:wasGeneratedBy` (`#executorRun`, with `prov:used` → Order and `prov:generated` → output Invoice), and **`stageLineage`** (one named `prov:Entity` and `prov:Activity` per stage; see [Stage lineage](#stage-lineage)), then **signed** with a W3C Data Integrity proof (`sign_execution_bom`, cryptosuite `eddsa-jcs-2022`). Observed Plant / InfraStructure state is nested under the Invoice as `structure_as_executed_uri` — parallel to as-Code `order.structure_uri`, but different bytes (observation, not IaC). Executor mints that nest bottom-up **before** the Invoice content id. `infrastructure_as_executed` currently carries only `object_store_as_executed_uri` (`InfraStructure.snapshot`). `content_id` is response-only (never written into the signed `bom` object) and is the digest of the **signed** BOM. `bom_ldp_uri` is the Phase 2a Node LDP cache locator (`http://{CAT_NODE_HOST}:{CAT_NODE_PORT}/ldp/boms/{hex}`) — also persisted under `{CATS_HOME}/.cats/ldp/boms/` for `GET`. When Solid is configured (`SOLID_POD_BASE_URL`), `bom_solid_uri` is the dual-published pod locator; peers may `fetch_bom_envelope` on either URI, verify the proof, and resolve refs via AddressStore. See [`SOLID.md`](SOLID.md). HTTP Flask bind is Node lifecycle — **not** BOM attribution; attribution is `node_did` (`did:key:…` from `{CATS_HOME}/.cats/node_did.json`, or `CAT_NODE_DID` when it matches that keyfile).

```text
HTTP JSON response  (Runtime.execute → jsonify)
├── content_id    →  content-address of the `bom` object below (ni:/digest)
├── bom_ldp_uri   →  Node LDP GET locator (local cache)
├── bom_solid_uri →  Solid pod URI when configured (else null)
│
└── bom  →  signed JSON-LD / PROV-O ExecutionBom (Data Integrity)
    │
    ├── @context  (includes data-integrity/v2)
    ├── @type  →  [prov:Entity, prov:Bundle, cats:ExecutionBom]
    ├── invoice_uri  →  output Invoice JSON
    │   │   Minted by Executor after as-executed refs are written.
    │   │
    │   ├── order_uri  →  JSON-LD prov:Plan  (Order (mBOM); as-Code Quantum input)
    │   │   ├── invoice_uri          input Invoice
    │   │   ├── function_uri
    │   │   │   ├── process_uri / infrafunction_uri
    │   │   │   └── process_source_uri / infrafunction_source_uri
    │   │   └── structure_uri        as-Code Structure pairing
    │   │       ├── root_uri
    │   │       ├── plant_uri
    │   │       └── infrastructure_uri
    │   │
    │   ├── data_uri                 # egress bytes (link*/registry equality)
    │   ├── data_stages_uri  →  stage nest JSON
    │   │       ├── egressed_data_uri    # same content as data_uri
    │   │       ├── integrated_data_uri
    │   │       └── ingressed_data_uri
    │   ├── seed_uri  →  Seed JSON  (#187)
    │   │       {seed, rng_seed, num_partitions} — replay dictionary
    │   │
    │   └── structure_as_executed_uri  →  observed Structure pairing JSON
    │       ├── plant_as_executed_uri  →  Plant.snapshot() dict
    │       │       kind/Ray/applied_structure_id/rebuilt, …
    │       └── infrastructure_as_executed_uri  →  InfraStructure.snapshot() dict
    │           └── object_store_as_executed_uri  →  ObjectStore.snapshot() dict
    │                   minio endpoints/bucket (no secrets)
    │                   # later: transport_*, content_store_*, …
    │
    ├── log_uri  →  log JSON
    │       plant_rebuilt, object_store_result_uri,
    │       durable_er_uri / durable_er_pointer (optional)
    │
    ├── node_did  (DID string, not a content id; not the Flask HTTP URL)
    │       did:key:…  (keyfile; CAT_NODE_DID only if it matches)
    ├── prov:wasAttributedTo  →  { @id: node_did }
    ├── prov:wasGeneratedBy   →  #executorRun Activity
    │       ├── prov:used       →  Order entity (@id URI + contentId)
    │       └── prov:generated  →  output Invoice entity (@id URI + contentId)
    ├── stageLineage  →  [ prov:Entity … ]  (#egressData … + contentId)
    │       specializationOf content URI;
    │       wasGeneratedBy the stage activity (#egress …), isPartOf #executorRun;
    │       wasDerivedFrom along #egressData←#integrationData←#ingressData←input
    │       #structureAsExecuted: generated by #reconcile only (observation)
    └── proof  →  DataIntegrityProof (eddsa-jcs-2022)
            type, cryptosuite, created, verificationMethod,
            proofPurpose, proofValue (multibase z…)
```

Example `plant_as_executed` content (`Plant.snapshot()` after `Structure.reconcile()`):

```json
{"applied_structure_id":"QmXe7n5auVw94fv3Xu6rZQqQWfGpXZnMq5u6ubKCM6yYK1","kind_cluster_name":"iris","kubeconfig_context":"kind-iris","ray_dashboard_address":"http://127.0.0.1:8265","ray_release_name":"raycluster","rebuilt":false}
```

Example `object_store_as_executed` content (`ObjectStore.snapshot()` after `InfraStructure.obj_store_context()` — credentials excluded; scratch + durable Entity Relationship):

```json
{"minio_scratch_bucket":"cats-scratch","minio_scratch_endpoint_host":"http://127.0.0.1:9000","minio_scratch_endpoint_pod":"http://172.19.0.1:9000","minio_durable_bucket":"cats-durable","minio_durable_endpoint_host":"http://127.0.0.1:9130","minio_durable_endpoint_pod":"http://172.19.0.1:9130"}
```

Concretely, `InfraFunction` (`infrafunction_subproc`) dispatches `integrated_subproc` (Process `process_0` / `process_1` via **`ComputePort`** — no Ray in Process) onto Plant through **`PlantPort`** (this demo: `RayPlantPort` / Ray Job Submission). `ObjectStore.write_job_scratch` writes scratch MinIO config only; `RayPlantPort.submit_job` stages the Plant-owned entrypoint + **`RayComputePort`**. Demo batch ABI is `Dict[str, np.ndarray]` column batches. Workers land CSV shards under a **`JobHandle`** prefix in scratch MinIO; host-side retrieval uses `ObjectStore.download_job_result`. Durable Entity Relationship (structure namespace + `er/current` pointers) is a separate hard-isolated MinIO on the same `ObjectStore` façade — see [`MinIO.md`](../storage/MinIO.md). `object_store_as_executed_uri` records both stores’ credential-free endpoints.

Neither as-executed content id is re-consumed downstream to drive further behavior — their purpose is the permanent content-addressed record. `flatten_bom(max_depth=4)` returns `{invoice, log}`: uri slots stay on each JSON parent; fetched JSON is nested under that parent's `flat` (`invoice.flat.order` / `seed` / `data_stages` / `structure_as_executed`, SAE `flat.plant_as_executed` / `infrastructure_as_executed`, infra `flat.object_store_as_executed`). Default depth reaches object-store snapshot; Function `process` is not inlined. It does not mutate the HTTP execute envelope.

Lineage helpers (all chain Invoice `data` equality from a prior BOM): `linkProcess()` rebuilds Function and carries Structure; `linkStructure()` rebuilds apply-complete Structure and carries Function; `linkOrder()` mutates Function and/or Structure in one lineage step (single Invoice chain). Each accepts a prior HTTP `cat_response` **or** `content_id=` / `data_uri=` / `bom_uri=` resolved through the Node-local `BomRegistry` (indexed on `Runtime.execute`; see [`BomRegistry.md`](BomRegistry.md) / [`ControlFeedbackLoop.md`](../architecture/ControlFeedbackLoop.md)). Legacy `bom_cid=` / `data_cid=` kwargs are rejected.

### Stage lineage

Each `stageLineage` entry has its own `@id` and names the activity that produced it. [`prov:specializationOf`](https://www.w3.org/TR/prov-o/#specializationOf) and `contentId` point at the content, so two stages with identical bytes remain two entities.

| Stage | Entry `@id` | `prov:wasGeneratedBy` | `prov:wasDerivedFrom` |
| --- | --- | --- | --- |
| `ingress` | `#ingressData` | `#ingress` | input Invoice data (content URI + `contentId`) |
| `integration` | `#integrationData` | `#integration` | `#ingressData` |
| `egress` | `#egressData` | `#egress` | `#integrationData` |
| `structure_as_executed` | `#structureAsExecuted` | `#reconcile` | none |

```json
{
  "@id": "#egressData",
  "@type": "prov:Entity",
  "contentId": "ni:///sha-256;...",
  "prov:specializationOf": {"@id": "http://127.0.0.1:5000/ldp/cas/<egress>"},
  "prov:wasDerivedFrom": {"@id": "#integrationData"},
  "prov:wasGeneratedBy": {
    "@id": "#egress",
    "@type": "prov:Activity",
    "prov:used": {"@id": "#integrationData"},
    "dct:isPartOf": {"@id": "#executorRun"}
  }
}
```

A stage without content is left out, and so is any derivation from it. `cats.network.cas.stage_lineage(bom)` returns entries keyed by stage name, with `content_uri`, `content_id`, `activity`, `derived_from`, and `derived_from_uri` resolved. `stage_content_uri(entry)` gives the content URI of one entry.

`assert_stage_lineage_payload_equiv`, `assert_bom_stage_lineage_equiv`, and `assert_structure_as_executed_bind` use these names and links. `load_rtm` prefixes the `#` ids with a digest of the unsigned BOM so runs stay distinct, and maps each activity to a P-PLAN step (`ingress`, `hotF`, `egress`, `reconcile`).

BOMs signed earlier use the content URI as `@id` and identify stages by list position. They stay as signed, and the helpers above read either shape.

### Compact view in `catSubmit()`

`ContentMesh.catSubmit()` prints the Order, then the Invoice, and ends with a compact view of the `ExecutionBom`:

```text
Service Lifecycle Management (SLM):
 -    Class: ExecutionBom
 -   Format: Service BOM (as-maintained BOM)
 - Ontology: prov:Bundle

{'bom_ldp_uri': 'http://127.0.0.1:5000/ldp/boms/<hex>',
 'invoice_uri': 'http://127.0.0.1:5000/ldp/invoices/<hex>',
 'log_uri': 'http://127.0.0.1:5000/ldp/cas/<hex>',
 'node_did': 'did:key:…',
 'signature': 'z…'}
```

`signature` is `bom.proof.proofValue`. The view is for display only. `catSubmit()` returns the full response, and `GET` on `bom_ldp_uri` returns the full signed envelope.

### Node-local BOM registry

Full contract: **[`BomRegistry.md`](BomRegistry.md)** — append-only query index (`cats/network/registry/`), not the envelope store (`BomLdpStore` / Solid) and not LDN. `Runtime.execute` writes after LDP/Solid locators are known (fail closed). `POST /cat/node/init` accepts `order_uri`, `bom_ldp_uri` / `bom_solid_uri`, unique `content_id` / `data_uri` / `hl`, or `hl:` as a URI value via the index (`GET /ldp/registry/…`). Legacy `order_cid` / `bom_cid` / `data_cid` body keys → **400**. **CAS-over-HTTP** mints new Order/Invoice/stage bytes as `ni:` and registers `GET /ldp/registry/by-content/…` locators; new mints are URI-only (`*_uri` + envelope `contentId`); Runtime/LDN emit `hl:` and AddressStore resolves `hl:` on intake. Remaining gaps: mesh federation, Solid dual-write of registry records.

### Invoice stage refs + Seed

After `Executor.execute()` (`cats/executor/executor.py`), the Invoice records both the data-product stage refs (Control-Feedback Loop feedback) and the Process replay dictionary ([#187](https://github.com/DynamicalSystemsGroup/cats/issues/187)):

- `invoice.data_uri` — egress / output (fetch; equality via URI path / `ni:`; CAT N+1 `link*` / registry by-data)
- `invoice.data_stages_uri` — nest `{egressed_data_uri, integrated_data_uri, ingressed_data_uri}` (Executor-minted; no flat `ingress_data_uri` / `integration_data_uri` on new Invoices)
- `invoice.seed_uri` — Process replay dictionary, minted fresh each execution: `{'seed': <hex>, 'rng_seed': <31-bit int>, 'num_partitions': <int>}`. `seed` is a `uuid4().hex` identity string (differs per run, e.g. across CAT0/CAT1); `rng_seed` is derived from it (`int(seed[:8], 16) & 0x7FFFFFFF`) and is directly usable by `np.random.default_rng` / Ray Data `seed=`, though no Process step consumes it yet; `num_partitions` mirrors `Processor.num_partitions`, which is the Order Process field for that run, recorded after the run. `ContentMesh.flatten_bom()` resolves `seed_uri` → `invoice.flat.seed` (and `order_uri` → `invoice.flat.order`) on the returned inspect tree.
- `invoice.structure_as_executed_uri` — observed Structure pairing (see Nest tree above)
- `invoice.order_uri` — Order LDP URI when published

The BOM `log` records `plant_rebuilt` and `object_store_result_uri` (`s3://cats-scratch/jobs/<uuid>/result`) as a non-secret correlator for Structure-lifetime scratch MinIO — not a substitute for integration data equality. Stage content ids live on Invoice `data_stages` only (not duplicated on the log). Scratch objects expire via ILM (7 days) and are wiped on Structure destroy (`down -v`). Optional `durable_er_uri` / `durable_er_pointer` correlators are set when Entity Relationship promote is used (otherwise `null`); durable MinIO is Node-lifetime and GC’d only via `gc-er`. Access is InfraStructure-as-Code (Consoles / S3 / `infrastructure/obj_store_utils.py` / `ObjectStore` / `JobHandle`); there is no CAT Node jobs API (see [`MinIO.md`](../storage/MinIO.md) / [`STORAGE.md`](../storage/STORAGE.md)). Plant, object-store, and transport config are not Runtime fields — Executor threads `Plant.plant_port()`, `obj_store_context()`, and Executor-owned `as_transport_port(transport_context())` (`cats.executor.function`; Function owns the `TransportPort` Protocol only) into Function stages. Plant input for the hotF is the host path returned by `integration_cache` under `INTEGRATION_INPUT_DATA_CACHE`, not an Ingress side-channel path.

See also: [Design: How the Architectural Quantum is realized as content-addressed components](../architecture/DESIGN.md#how-the-architectural-quantum-is-realized-as-content-addressed-cids) and [Lineage of Provenance: How are CATs composed as a Lineage of Data Provenance on a Data Mesh?](LineageOfProvenance.md#how-are-cats-composed-as-a-lineage-of-data-provenance-on-a-data-mesh).
