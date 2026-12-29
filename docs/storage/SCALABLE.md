# Scalable CAT Node storage

This note recommends storage **types** for a CAT Node that must grow past one
machine’s `{CATS_HOME}/.cats/` directory. It is a target shape. Landed stores
remain those in [`STORAGE.md`](./STORAGE.md), [`MinIO.md`](./MinIO.md),
[`SOLID.md`](../provenance/SOLID.md), and [`BomRegistry.md`](../provenance/BomRegistry.md).

Local `.cats` is the current single-Node development store: CAS bytes, LDP
JSON, the BOM registry, and the DID key. That layout matches exact-byte
identity (`ni:` / sha256) and HTTP locators (`*_uri`). It scales with one
disk and one Flask process. A Kubernetes PersistentVolume on a second kind
cluster is still one Node’s disk, claimed by Kubernetes.

Scale the parts that grow onto stores that match their plane. Keep `ni:`
equality, HTTP `*_uri` fetch, signed ExecutionBoms, and sha256 verify.

## Recommended storage types

| What | Storage type | Technology | Lifetime |
|------|--------------|------------|----------|
| CAS payloads (`ldp/cas`) | Digest-keyed **object store** | MinIO / S3, key `sha256/<hex>` | Node / mesh |
| Signed BOM publish | **Solid pod** (LDP + WAC) | Community Solid Server | Mesh |
| Node BOM cache | Small **document cache** | Keep `BomLdpStore` JSON, or cache in front of Solid | Node |
| Registry / discovery | **RDF/SPARQL store** | Oxigraph on each Node | Node, then federated |
| Mesh lookup | **Federated SPARQL** | SPARQL 1.1 `SERVICE` across Node endpoints | Mesh |
| Announce | **LDN** inbox | Existing Solid / LDN path | Mesh |
| DID signing key | **Secret** | Local file `0600`, or Kubernetes Secret | Node |
| Entity Relationship tables | **Object store** | Existing durable MinIO | Node |
| Ray job landing | **Object store** | Existing scratch MinIO | Structure |
| Plant compute | **Kubernetes** | Kind + KubeRay | Structure |
| Node leftovers (Oxigraph dir, optional LDP cache) | **Persistent volume** | Host disk now; Node PV later | Node |

## System of record by plane

| Plane | Store | Address of record |
|-------|--------|-------------------|
| **Data** | MinIO CAS, objects keyed by sha256 | `ni:` equality; HTTP `*_uri` fetch. Flask may gateway `GET /ldp/cas/<hex>`. |
| **Control** | Solid for published signed BOMs | `bom_solid_uri` when configured; Node `bom_ldp_uri` remains the local mirror. |
| **Index** | Oxigraph projection of verified registry records | SPARQL on one Node first; federated SPARQL later. |
| **Identity** | DID key as a secret | `node_did` on the signed BOM. Signing material stays off object storage, Solid, and the SPARQL graph. |

MinIO can hold CAS when objects are **keyed by digest** and S3 URLs are
locators only. Scratch MinIO stays Plant job landing. Durable MinIO stays
Entity Relationship tables. See [`MinIO.md`](./MinIO.md).

### CAS object layout

```text
bucket: cats-cas
key:    sha256/<hex>
```

Put is idempotent on digest. Get returns exact bytes. AddressStore still
sha256-verifies. Public fetch stays HTTP `*_uri`.

## Current `.cats` contents and scale path

| `.cats` path | Today | Scale path |
|--------------|--------|------------|
| `ldp/cas/` | Exact CAS bytes on local disk | Digest-keyed MinIO / S3 |
| `ldp/boms/`, `orders/`, `invoices/` | Node LDP JSON cache | Keep as Node cache; publish BOMs to Solid |
| `registry/` | Node-local JSON index | Oxigraph projection, then federated SPARQL |
| `node_did.json` | Local signing key | Remains a Node secret |
| `webid.jsonld` | Local WebID fallback | `SOLID_WEBID` when the pod is configured |

Signed BOM bytes stay the control-plane document. Loading JSON-LD into RDF
and serializing back changes bytes, so `content_id` and the Data Integrity
proof stay bound to the stored envelope. SPARQL indexes locators and PROV
edges; callers still fetch the envelope, verify the proof, then resolve
Invoice and stage refs.

## Federated SPARQL

Mesh discovery today is Node-local. `BomRegistry` answers data → BOM and
BOM → Order for runs that Node indexed. Mesh federation of the index is
deferred ([`W3C.md` §6g–§6h](../provenance/W3C.md#6g-and-6h-mesh-federation)).
SPARQL over the index is later work ([`BomRegistry.md`](../provenance/BomRegistry.md)).

**On one Node.** Load a projection of verified registry records into
Oxigraph. SPARQL replaces or sits behind `GET /ldp/registry/…`. Results are
locators. Verification of the signed BOM remains mandatory.

**Across Nodes.** Each Node publishes a mesh-reachable SPARQL endpoint for
its own graph. SPARQL 1.1 Federated Query uses `SERVICE` to ask a peer:

```sparql
PREFIX cats: <https://dynamicalsystemsgroup.github.io/cats/ns#>

SELECT ?bom ?order ?bomUri WHERE {
  SERVICE <https://node-a.example/sparql> {
    ?bom cats:data ?data ;
         cats:order ?order ;
         cats:bomSolidUri ?bomUri .
  }
  FILTER(?data = <ni:///sha-256;…>)
}
```

A mesh query can fan out over several endpoints. Several `?bom` bindings
stay explicit, the same policy as today’s 409 `{bom_ids}`.

| Piece | Federated SPARQL | Stays put |
|-------|------------------|-----------|
| Registry records / PROV projection | Query across Nodes | Each Node still writes its own index on `Runtime.execute` |
| Signed BOM envelopes | Locators only | Bytes stay on Solid / LDP / CAS |
| CAS payloads | Locators only | Bytes stay in the digest-keyed object store |
| DID private key | Never | Node secret |
| Action Plane catalog | SPARQL view over federated indexes | Catalog remains off-mesh management ([`DataProduct.md`](../architecture/DataProduct.md)) |

§6g (peer GET of `/ldp/registry/…`, merge by `ni:`) and §6h (Solid replica
of registry records) move or replicate the index. SPARQL is the query
language over the local index, then over peer endpoints. LDN remains
announce. SPARQL remains lookup.

Loopback `CAT_NODE_HOST` cannot serve federation. Remote graphs expose
verified public registry fields. ACL on the SPARQL endpoint follows the
same idea as Solid WAC on BOM PUT.

Jena / Fuseki remains a later option when the Flexo / SHACL JVM stack is
the query host. Oxigraph is the lighter first SPARQL store beside the
Python Node.

## Stores to keep in their current jobs

- **Kind + KubeRay** — Plant workers. Kind can host PersistentVolumes; the
  Plant kind cluster is Structure-lifetime and is the wrong owner for Node
  CAS, registry, or the DID key.
- **MinIO scratch** — Structure-lifetime Ray CSV landing.
- **MinIO durable** — Node-lifetime Entity Relationship tables.
- **Local `.cats`** — single-Node development store until CAS moves to
  digest-keyed MinIO.

## Adoption order

1. Move CAS bytes to digest-keyed MinIO; keep HTTP locators and sha256 verify.
2. Turn on Solid for BOM publish ([`SOLID.md`](../provenance/SOLID.md)).
3. Project the registry into Oxigraph and add SPARQL on one Node.
4. Federate SPARQL across Nodes, after §6g / §6h-style index exchange.

## Related docs

- [`STORAGE.md`](./STORAGE.md) — landed content-store, scratch, and durable Entity Relationship facets
- [`MinIO.md`](./MinIO.md) — operate scratch and durable MinIO
- [`SOLID.md`](../provenance/SOLID.md) — Solid dual-write, WAC, LDN
- [`BomRegistry.md`](../provenance/BomRegistry.md) — Node-local BOM query index
- [`W3C.md`](../provenance/W3C.md) — provenance planes, CAS-over-HTTP, mesh federation
- [`BOM.md`](../provenance/BOM.md) — signed ExecutionBom and HTTP locators
- [`DataProduct.md`](../architecture/DataProduct.md) — Action Plane catalog vs Data Plane
