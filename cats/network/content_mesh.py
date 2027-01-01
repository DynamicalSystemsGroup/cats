"""ContentMesh — content-store mesh API (Orders/BOMs/binds + Node submit).

Reads (``cat`` / ``catObj``) use ``AddressStore`` (CAS ``ni:`` / ``hl:`` / HTTP).
Writes use CAS when ``CATS_HOME`` is set. Plant CoD transport is
``cats.network.plant_transport.CoDTransport``, not this class.
"""
from __future__ import annotations

import importlib
import json
import os
import pickle
import shutil
import sys
import tempfile
import time
from copy import deepcopy
from pprint import pprint

import requests

from cats.network.address_store import AddressStore
from cats.network.bootstrap import (
    _bootstrap_content_store_utils_path,
    _load_bootstrap_content_store_module,
)
from cats.network.cas import equality_id, from_ni, ref_id, ref_uri, set_ref
from cats.network.named_binds import (
    is_stock_function_callable,
    named_bind_payload,
    named_bind_source_id,
    parse_named_bind_leaf,
)
from cats.network.node_http import _activity_spinner
from cats.network.order import OrderOps
from cats.network.packaging import (
    STRUCTURE_ROOT_DIRNAME,
    is_structure_apply_residue,
    materialize_structure_root_files,
    stage_structure_root,
)

# JSON stems nested under parent ``flat`` (uri slots stay on the parent).
# Opaque data / source / directory / stage bytes are never expanded.
_FLAT_STEM_ORDER = (
    'order',
    'seed',
    'data_stages',
    'structure_as_executed',
    'runtime_sbom',
    'function_sbom',
    'structure_sbom',
    'input_data_sbom',
    'function',
    'structure',
    'invoice',
    'plant_as_executed',
    'infrastructure_as_executed',
    'object_store_as_executed',
    'log',
)


def _reload_file_module(module):
    """Re-exec a file-backed module so a live peer does not keep the first import."""
    path = getattr(module, '__file__', None)
    if not isinstance(path, str) or not os.path.isfile(path):
        return module
    return importlib.reload(module)


def _rebind(obj):
    """Return ``obj`` from its module after that module is re-read from disk."""
    module_name = getattr(obj, '__module__', None)
    qualname = getattr(obj, '__qualname__', None)
    if not isinstance(module_name, str) or not isinstance(qualname, str):
        return obj
    if module_name.startswith('builtins'):
        return obj
    try:
        module = importlib.import_module(module_name)
    except ImportError:
        return obj
    module = _reload_file_module(module)
    target = module
    try:
        for part in qualname.split('.'):
            target = getattr(target, part)
    except AttributeError:
        return obj
    return target


class ContentMesh(OrderOps):
    def __init__(self, ipfsClient, CATS_HOME=None, addressStore=None):
        self.CATS_HOME = None
        self.DATA_HOME = None
        self.JOB_HOME = None
        self.CACHE_HOME = None
        self.INPUT_HOME = None
        self.OUTPUT_HOME = None
        self.OUTPUT_DATA_HOME = None
        self.INPUT_STRUCTURE_HOME = None
        self.INPUT_DATA_HOME = None
        if CATS_HOME is not None:
            self.catStore(CATS_HOME)
        # Bootstrap ContentStore readiness is lazy (ensure_bootstrap_content_store),
        # not at import — soft-warn only (§6r/§6s); never Order-bound ensure.
        self._bootstrap_content_store_ensured = False

        self.INGRESS_HOME = None
        self.INTEGRATION_HOME = None
        self.INTEGRATION_INPUT_CACHE = None
        self.INTEGRATION_INPUT_DATA_CACHE = None
        self.EGRESS_INPUT_DATA = None
        self.EGRESS_HOME = None

        self.CAT_HOME = None
        self.CAR_HOME = None
        self.ipfsClient = ipfsClient
        # Reads via AddressStore (CAS ni: / hl: / HTTP; legacy CID fail closed §6s).
        self.addressStore = addressStore if addressStore is not None else AddressStore(
            ipfsClient,
            cats_home=CATS_HOME,
        )
        self.ingress_job_id = None
        self.ingressed_data_cid = None

    def ensure_bootstrap_content_store(self):
        """Lazy default-tree ContentStore readiness check (no ensure/heal).

        Soft-warns once if the HTTP API is down. Does not call
        ``ContentStore.ensure`` — operator heal is ``node ensure`` /
        ``content-store-ensure``; automatic Order mutate is TF
        ``host_ipfs_daemon`` create. Not Order-bound (repo default tree only).
        """
        if self._bootstrap_content_store_ensured:
            return
        path = _bootstrap_content_store_utils_path(self.CATS_HOME)
        if path is None or not os.path.isfile(path):
            print(
                'WARNING: bootstrap content_store_utils.py missing; '
                'skipping ContentMesh ContentStore readiness check '
                f'(path={path!r})',
                flush=True,
            )
            self._bootstrap_content_store_ensured = True
            return
        try:
            module = _load_bootstrap_content_store_module(self.CATS_HOME)
            if not module.ContentStore.is_ready():
                print(
                    'WARNING: host IPFS ContentStore API not ready; '
                    'run make content-store-ensure or python -m cats.node ensure '
                    '(ContentMesh does not auto-ensure).',
                    flush=True,
                )
        except (RuntimeError, FileNotFoundError, OSError) as exc:
            print(
                f'WARNING: host IPFS bootstrap content store probe failed: {exc}',
                flush=True,
            )
        self._bootstrap_content_store_ensured = True

    def fetch_ipfs_object(self, content_id):
        try:
            binary_content = self.catObj(content_id)
            return pickle.loads(binary_content)
        except Exception as e:
            print(f"An error occurred while fetching the object from IPFS: {e}")
            return None

    def catStore(self, CATS_HOME):
        self.CATS_HOME = CATS_HOME
        self.DATA_HOME = self.CATS_HOME + '/data'
        self.JOB_HOME = self.DATA_HOME + '/jobs'
        if getattr(self, 'addressStore', None) is not None:
            self.addressStore.cats_home = CATS_HOME

    def catSubmit(self, order_request):
        """POST an Order to ``/cat/node/init`` (§6d: ``order_uri`` / ``content_id``).

        The output of the submission is the signed ExecutionBom (CAT BOM),
        returned in full under ``bom``. The terminal shows the Order (MES),
        the Invoice (ERP), and last a compact view of the ExecutionBom (SLM).

        ``create_order_request`` returns ``{content_id, order_uri, invoice_uri}``.
        Legacy ``order_cid`` on the request dict is still accepted for local
        resolve only — it is never forwarded in the HTTP body.
        """
        from cats.network.cas import content_id_from_uri, is_http_uri

        order_id = (
            order_request.get('content_id')
            or order_request.get('order_id')
            or order_request.get('order_cid')
        )
        order_uri = order_request.get('order_uri')
        if not order_id and order_uri:
            if is_http_uri(order_uri):
                order_id = content_id_from_uri(
                    order_uri, cats_home=self.CATS_HOME
                )
                if order_id is None and self.CATS_HOME:
                    from cats.network.cas import LocatorIndex

                    order_id = LocatorIndex(self.CATS_HOME).find_content_id_for_uri(
                        order_uri
                    )
            else:
                order_id = order_uri
        if not order_id and not order_uri:
            raise RuntimeError(
                'order_request requires content_id, order_uri, or legacy order_cid'
            )

        print("Manufacturing Execution System (MES):")
        print(" -    Class: Order")
        print(" -   Format: mBOM (Manifacturing BOM)")
        print(" - Ontology: prov:Plan")
        # Fetch by equality id (CAS / legacy CID); order_uri is for HTTP intake only.
        order = json.loads(self.cat(order_id))
        print()
        pprint(order)
        print()

        endpoint = order["endpoint"]
        # §6d intake body: prefer order_uri; never send order_cid/bom_cid/data_cid.
        body = {
            k: v
            for k, v in order_request.items()
            if k not in ('order_cid', 'bom_cid', 'data_cid')
        }
        if not order_uri and order_id:
            from cats.network.ldp import order_ldp_uri

            order_uri = order_ldp_uri(order_id)
        if order_uri:
            body['order_uri'] = order_uri
        body.pop('content_id', None)  # order equality goes via order_uri only

        # Demo-friendly curl equivalent (execution uses requests, same as Kubo RPC).
        curl_cmd = (
            "curl -X POST -H \"Content-Type: application/json\" -d '"
            + json.dumps(body)
            + f"' {endpoint}"
        )
        print(curl_cmd)
        print()
        print(f'POST {endpoint} …', flush=True)
        t0 = time.perf_counter()
        with _activity_spinner(label='Waiting on Node'):
            # Cold Structure reconcile (kind + Helm) can exceed 10m on first apply.
            response = requests.post(endpoint, json=body, timeout=1800)
        elapsed = time.perf_counter() - t0
        if not response.ok:
            detail = ''
            try:
                detail = response.text[:500]
            except Exception:
                pass
            print(
                f'HTTP {response.status_code} after {elapsed:.1f}s: {detail}',
                flush=True,
            )
        response.raise_for_status()
        print(
            f'done in {elapsed:.1f}s → {response.status_code} '
            f'({len(response.content)} bytes)',
            flush=True,
        )
        output_bom = response.json()
        output_bom['POST'] = curl_cmd
        bom = output_bom.get('bom') if isinstance(output_bom, dict) else None
        invoice_uri = bom.get('invoice_uri') if isinstance(bom, dict) else None
        invoice_printed = False
        if isinstance(invoice_uri, str):
            invoice_id = content_id_from_uri(
                invoice_uri, cats_home=self.CATS_HOME
            )
            if invoice_id:
                raw = self.cat(invoice_id)
                text = (
                    raw.decode('utf-8')
                    if isinstance(raw, (bytes, bytearray))
                    else raw
                )
                invoice = json.loads(text)
                print()
                print("Enterprise Resource Planning (ERP):")
                print(" -    Class: Invoice")
                print(" -   Format: aBOM (as-built BOM)")
                print(" - Ontology: prov:Entity")
                print()
                pprint(invoice)
                print()
                invoice_printed = True
        if isinstance(bom, dict):
            # Compact view of the CAT BOM; the response keeps the full envelope.
            proof = bom.get('proof')
            bom_view = {
                'bom_ldp_uri': output_bom.get('bom_ldp_uri'),
                'invoice_uri': invoice_uri,
                'log_uri': bom.get('log_uri'),
                'node_did': bom.get('node_did'),
                'signature': (
                    proof.get('proofValue') if isinstance(proof, dict) else None
                ),
            }
            if not invoice_printed:
                print()
            print("Service Lifecycle Management (SLM):")
            print(" -    Class: ExecutionBom")
            print(" -   Format: Service BOM (as-maintained BOM)")
            print(" - Ontology: prov:Bundle")
            print()
            pprint(bom_view, sort_dicts=False)
            print()
        return output_bom
    def put_bytes(self, data: bytes, *, media_type: str | None = None) -> str:
        """CAS-only put; return ``ni:`` and register Node locator."""
        if self.CATS_HOME is None:
            raise RuntimeError('ContentMesh.CATS_HOME required for CAS put_bytes')
        from cats.network.cas import CasHttpStore, LocatorIndex

        content_id = CasHttpStore(self.CATS_HOME).put(bytes(data))
        LocatorIndex(self.CATS_HOME).put_cas_node_locator(
            content_id, media_type=media_type
        )
        return content_id

    def put_json(self, obj, *, media_type: str = 'application/json') -> str:
        """CAS-only JSON put; return ``ni:``."""
        return self.put_bytes(
            (json.dumps(obj) + '\n').encode('utf-8'),
            media_type=media_type,
        )

    def put_tree(self, directory: str, *, ignore=None) -> str:
        """CAS directory manifest put; return ``ni:`` of the manifest."""
        if self.CATS_HOME is None:
            raise RuntimeError('ContentMesh.CATS_HOME required for CAS put_tree')
        from cats.network.cas import CasHttpStore, LocatorIndex, put_tree

        store = CasHttpStore(self.CATS_HOME)
        content_id = put_tree(store, directory, ignore=ignore)
        LocatorIndex(self.CATS_HOME).put_cas_node_locator(
            content_id, media_type='application/json'
        )
        return content_id

    def put_dir(self, filepath: str, *, ignore=None):
        self.ensure_bootstrap_content_store()
        if self.CATS_HOME is None:
            raise RuntimeError(
                'CATS_HOME is required for put_dir/put_file '
                '(CAS-only; no Kubo add fallback)'
            )
        name = filepath.split('/')[-1]
        dir_id = self.put_tree(filepath, ignore=ignore)
        return dir_id, name

    def put_file(self, filepath):
        self.ensure_bootstrap_content_store()
        if self.CATS_HOME is None:
            raise RuntimeError(
                'CATS_HOME is required for put_dir/put_file '
                '(CAS-only; no Kubo add fallback)'
            )
        file_name = os.path.basename(filepath)
        with open(filepath, 'rb') as handle:
            file_id = self.put_bytes(handle.read())
        return file_id, file_name

    def structure_pairing(self, structure_filepath) -> dict:
        """Apply-complete Structure pairing from a Structure home path.

        Returns uri-only ``{root_uri, plant_uri, infrastructure_uri}``
        (directory content ids). Used by ``create_order_request`` and
        ``linkStructure``.
        """
        self.ensure_bootstrap_content_store()
        structure_filepath = structure_filepath.rstrip('/')
        # Root compose glue: main.tf / outputs.tf / lock (not plant/infra).
        staging_parent = tempfile.mkdtemp(prefix='cats-structure-root-')
        try:
            root_staging = stage_structure_root(
                structure_filepath, staging_parent=staging_parent
            )
            root_id, _ = self.put_dir(root_staging)
        finally:
            shutil.rmtree(staging_parent, ignore_errors=True)
        plant_id, _ = self.put_dir(
            os.path.join(structure_filepath, 'plant'),
            ignore=is_structure_apply_residue,
        )
        infrastructure_id, _ = self.put_dir(
            os.path.join(structure_filepath, 'infrastructure'),
            ignore=is_structure_apply_residue,
        )
        pairing = {}
        set_ref(pairing, 'root', root_id)
        set_ref(pairing, 'plant', plant_id)
        set_ref(pairing, 'infrastructure', infrastructure_id)
        return pairing

    def bundle_digest(self, structure_content_id: str) -> str:
        """``sha256:`` spelling of a Structure pairing content id.

        ``structure_content_id`` is the ``ni:`` id ``put_json`` returns for
        the pairing object. The hex is ``from_ni`` of that id, not a second
        hash. Demo Orders keep the ``ni:`` form.
        """
        return 'sha256:' + from_ni(structure_content_id)

    def _fetch_ref(self, obj, stem):
        """Load JSON for ``stem`` via ``*_uri`` or legacy ``*_cid`` / equality id."""
        key = ref_uri(obj, stem) or ref_id(obj, stem, cats_home=self.CATS_HOME)
        if not key:
            return None
        return json.loads(self.cat(key))

    def _flatten_keep_uris(self, obj, max_depth, visited):
        """Copy ``obj``, nest allowlisted JSON refs under ``flat``.

        ``max_depth`` is remaining expansions (same counter as
        ``flatten_uri_dict``). At 0, uri slots stay and ``flat`` is omitted.
        """
        if not isinstance(obj, dict):
            return obj
        out = dict(obj)
        if max_depth <= 0:
            return out
        bag = {}
        for stem in _FLAT_STEM_ORDER:
            key = ref_uri(obj, stem) or ref_id(
                obj, stem, cats_home=self.CATS_HOME
            )
            if not key:
                continue
            if key in visited:
                continue
            payload = self._fetch_ref(obj, stem)
            if payload is None:
                continue
            child_visited = visited | {key}
            if isinstance(payload, dict):
                payload = self._flatten_keep_uris(
                    payload, max_depth - 1, child_visited
                )
            bag[stem] = payload
        if bag:
            out['flat'] = bag
        return out

    def flatten_bom(self, bom_response, *, max_depth: int = 4):
        """Fetch Invoice + log into an inspect tree (uri slots + ``flat``).

        Reads ``bom_response["bom"]`` only. Does **not** mutate the execute
        envelope. ``max_depth`` counts JSON expansions from the BOM (default 4
        reaches ``object_store_as_executed``; Function ``process`` is not
        inlined). ``max_depth <= 0`` returns uri slots only (no fetches).
        """
        bom = bom_response["bom"]
        invoice_key = ref_uri(bom, 'invoice') or ref_id(
            bom, 'invoice', cats_home=self.CATS_HOME
        )
        log_key = ref_uri(bom, 'log') or ref_id(
            bom, 'log', cats_home=self.CATS_HOME
        )
        if max_depth <= 0:
            return {
                'invoice': None,
                'log': None,
                'invoice_uri': invoice_key,
                'log_uri': log_key,
            }
        invoice = self._fetch_ref(bom, 'invoice')
        if invoice is None:
            raise RuntimeError('BOM missing invoice_uri / invoice_cid')
        visited = {invoice_key} if invoice_key else set()
        invoice = self._flatten_keep_uris(invoice, max_depth - 1, visited)
        log = self._fetch_ref(bom, 'log')
        if log is not None:
            log_visited = set(visited)
            if log_key:
                log_visited.add(log_key)
            log = self._flatten_keep_uris(log, max_depth - 1, log_visited)
        return {
            'invoice': invoice,
            'log': log,
        }

    def initBOMjson(self,
        structure_id: str, structure_filepath: str, function_id: str, init_data_id: str,
        order_id: str = None, seed_id=None
    ):
        if order_id is not None:
            # Reuse the real, already-submitted Order's own content id directly,
            # so the order.json materialized by getEnhancedBom() and the
            # order ref Executor.execute() later backfills into the final
            # Invoice both refer to the exact same id for this execution -
            # rather than each independently minting their own "equivalent
            # but not identical" copy of the Order (see docs/NodeProductFlow.md#2b's
            # "the original CID-ed Order").
            resolved_order_id = order_id
        else:
            # No real Order to reference yet (initBOMjson without order_id)
            # — mint a standalone placeholder (uri-only refs).
            placeholder_invoice = {}
            if seed_id is not None:
                set_ref(placeholder_invoice, 'seed', seed_id)
            placeholder_invoice_id = self.put_json(placeholder_invoice)
            placeholder_order = {
                'structure_filepath': structure_filepath,
            }
            set_ref(placeholder_order, 'invoice', placeholder_invoice_id)
            set_ref(placeholder_order, 'function', function_id)
            set_ref(placeholder_order, 'structure', structure_id)
            resolved_order_id = self.put_json(placeholder_order)

        invoice = {}
        set_ref(invoice, 'order', resolved_order_id)
        if seed_id is not None:
            set_ref(invoice, 'seed', seed_id)
        invoice_id = self.put_json(invoice)

        init_bom = {}
        set_ref(init_bom, 'invoice', invoice_id)
        set_ref(init_bom, 'init_data', init_data_id)
        init_bom_json_id = self.put_json(init_bom)
        return init_bom_json_id

    def initBOMcar(self,
            structure_id: str, structure_filepath: str, function_id: str, init_data_id: str,
            init_bom_filename: str, order_id: str = None, seed_id=None
        ):
        init_bom_json_id = self.initBOMjson(
            structure_id, structure_filepath, function_id, init_data_id,
            order_id=order_id, seed_id=seed_id,
        )
        car_bom_id, init_bom_json_id = self.convertBOMtoCAR(init_bom_json_id, init_bom_filename)
        return car_bom_id, init_bom_json_id

    def linkData(self, content_id, subdir='outputs'):
        """Return content id of the link matching ``subdir`` (name fragment).

        CAS directory manifests match entry prefixes / path fragments.
        Legacy CIDs fail closed (§6s).
        """
        from cats.network.cas.digest import is_ni_or_digest
        from cats.network.cas.manifest import is_directory_manifest

        self.ensure_bootstrap_content_store()
        needle = subdir.strip(' -/')
        if not needle:
            needle = 'outputs'
        if not is_ni_or_digest(content_id):
            raise RuntimeError(
                f'Legacy CID {content_id!r} is unsupported (§6s); remint to ni: / HTTP uri'
            )
        obj = json.loads(self.cat(content_id))
        if not is_directory_manifest(obj):
            raise RuntimeError(
                f'CAS content {content_id!r} is not a directory manifest'
            )
        for path, file_id in obj['entries'].items():
            if needle in path or path.startswith(needle):
                return file_id
        raise RuntimeError(
            f'No manifest entry matching {needle!r} under {content_id!r}; '
            f'paths={list(obj["entries"])}'
        )

    def get(self, content_id: str, filepath: str, output: str = None):
        self.ensure_bootstrap_content_store()
        if output is None:
            output = self.CATS_HOME
        dest = os.path.join(output, filepath)
        self.addressStore.get(content_id, dest)
        return filepath

    def testGet(self, content_id: str, output: str):
        self.ensure_bootstrap_content_store()
        self.addressStore.get(content_id, output)
        print(f'IPFS download of {output} completed successfully.')

    def cat(self, content_id: str):
        self.ensure_bootstrap_content_store()
        return self.addressStore.cat(content_id)

    def catObj(self, content_id: str):
        self.ensure_bootstrap_content_store()
        return self.addressStore.cat_bytes(content_id)

    def add_named_bind(self, source_id: str, module: str, qualname: str) -> str:
        """Content-address a named-bind JSON leaf for an Order slot."""
        return self.put_json(named_bind_payload(source_id, module, qualname))

    def bind_subproc(self, obj, source_id: str) -> str:
        """Content-address a stock named bind or pickle leaf for ``obj``."""
        self.ensure_bootstrap_content_store()
        if is_stock_function_callable(obj):
            return self.add_named_bind(source_id, obj.__module__, obj.__qualname__)
        return self.put_bytes(pickle.dumps(obj))

    def resolve_subproc(self, slot_id: str, *, expected_source_id: str):
        """Load a slot leaf: named-bind JSON import, else pickle."""
        raw = self.catObj(slot_id)
        spec = parse_named_bind_leaf(raw)
        if spec is None:
            return _rebind(pickle.loads(raw))
        leaf_id = named_bind_source_id(spec)
        expected_id = equality_id(expected_source_id)
        if leaf_id != expected_id:
            raise RuntimeError(
                f'named bind source {leaf_id!r} does not match '
                f'Order package id {expected_id!r} '
                f'(module={spec["module"]!r}, qualname={spec["qualname"]!r})'
            )
        if self.CATS_HOME and self.CATS_HOME not in sys.path:
            sys.path.insert(0, self.CATS_HOME)
        try:
            module = importlib.import_module(spec['module'])
        except ImportError as exc:
            raise RuntimeError(
                f'named bind failed to import module {spec["module"]!r}: {exc}'
            ) from exc
        module = _reload_file_module(module)
        try:
            target = module
            for part in spec['qualname'].split('.'):
                target = getattr(target, part)
        except AttributeError as exc:
            raise RuntimeError(
                f'named bind qualname {spec["qualname"]!r} not found on '
                f'module {spec["module"]!r}: {exc}'
            ) from exc
        return target

    def getCar(self, cid: str, filepath: str):
        raise RuntimeError(
            f'Legacy CID {cid!r} is unsupported (§6s); remint to ni: / HTTP uri'
        )

    def convertBOMtoCAR(self, bom_id: str, filepath: str):
        from cats.network.cas.digest import is_ni_or_digest

        if is_ni_or_digest(bom_id):
            # CAS blobs are already the address of record; no Kubo CAR re-add.
            raw = self.catObj(bom_id)
            parent = os.path.dirname(filepath)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(filepath, 'wb') as handle:
                handle.write(raw)
            return bom_id, bom_id
        raise RuntimeError(
            f'Legacy CID {bom_id!r} is unsupported (§6s); remint to ni: / HTTP uri'
        )

    def getEnhancedBom(self, bom_json_id: str, INPUT_HOME: str = None, OUTPUT_HOME: str = None):
        if INPUT_HOME is None:
            INPUT_HOME = self.INPUT_HOME
        if OUTPUT_HOME is None:
            OUTPUT_HOME = self.OUTPUT_HOME
        self.CAR_HOME = OUTPUT_HOME + '/bom.car'
        self.get(content_id=bom_json_id, output=OUTPUT_HOME, filepath='bom.json')
        bom = json.loads(open(f'{OUTPUT_HOME}/bom.json', 'r').read())
        enhanced_bom = deepcopy(bom)
        enhanced_bom['bom_json_id'] = bom_json_id

        invoice_locator = ref_uri(bom, 'invoice') or ref_id(
            bom, 'invoice', cats_home=self.CATS_HOME
        )
        if not invoice_locator:
            raise RuntimeError('BOM missing invoice_uri / invoice_cid')
        self.get(content_id=invoice_locator, output=OUTPUT_HOME, filepath='invoice.json')
        enhanced_bom['invoice'] = json.loads(
            open(f'{OUTPUT_HOME}/invoice.json', 'r').read()
        )

        order_locator = ref_uri(enhanced_bom['invoice'], 'order') or ref_id(
            enhanced_bom['invoice'], 'order', cats_home=self.CATS_HOME
        )
        if not order_locator:
            raise RuntimeError('Invoice missing order_uri / order_cid')
        with tempfile.TemporaryDirectory(prefix='cats-order-') as tmp:
            self.get(content_id=order_locator, output=tmp, filepath='order.json')
            enhanced_bom['order'] = json.loads(
                open(os.path.join(tmp, 'order.json'), 'r').read()
            )

        # Structure pairing nests root / plant / infrastructure (uri or legacy
        # cid) — see create_order_request(). Materialize all three so Structure
        # home is terraform apply-complete from the Order.
        structure_locator = ref_uri(enhanced_bom['order'], 'structure') or ref_id(
            enhanced_bom['order'], 'structure', cats_home=self.CATS_HOME
        )
        if not structure_locator:
            raise RuntimeError('Order missing structure_uri / structure_cid')
        structure = json.loads(self.cat(structure_locator))
        structure_filepath = enhanced_bom['order']['structure_filepath']
        rel = structure_filepath.replace('\\', '/').strip('/')
        parent = os.path.dirname(rel)
        input_root = os.path.join(INPUT_HOME, parent) if parent else INPUT_HOME
        os.makedirs(input_root, exist_ok=True)
        with open(os.path.join(input_root, 'order.json'), 'w', encoding='utf-8') as handle:
            json.dump(enhanced_bom['order'], handle)
        root_id = ref_id(structure, 'root', cats_home=self.CATS_HOME)
        plant_id = ref_id(structure, 'plant', cats_home=self.CATS_HOME)
        infrastructure_id = ref_id(
            structure, 'infrastructure', cats_home=self.CATS_HOME
        )
        if not root_id:
            raise RuntimeError(
                'structure is missing root_uri / root_cid; recreate the Order '
                'with create_order_request after apply-complete Structure '
                'pairing ({root_uri, plant_uri, infrastructure_uri}).'
            )
        if not plant_id or not infrastructure_id:
            raise RuntimeError(
                'structure is missing plant / infrastructure refs; '
                'recreate the Order.'
            )
        root_locator = ref_uri(structure, 'root') or root_id
        plant_locator = ref_uri(structure, 'plant') or plant_id
        infra_locator = ref_uri(structure, 'infrastructure') or infrastructure_id
        structure_home = os.path.join(INPUT_HOME, structure_filepath)
        with tempfile.TemporaryDirectory(prefix='cats-root-fetch-') as tmp:
            fetch_dir = os.path.join(tmp, STRUCTURE_ROOT_DIRNAME)
            self.get(content_id=root_locator, output=tmp, filepath=STRUCTURE_ROOT_DIRNAME)
            materialize_structure_root_files(fetch_dir, structure_home)
        self.get(
            content_id=plant_locator, output=INPUT_HOME,
            filepath=os.path.join(structure_filepath, 'plant')
        )
        self.get(
            content_id=infra_locator, output=INPUT_HOME,
            filepath=os.path.join(structure_filepath, 'infrastructure')
        )

        # Function nests process / infrafunction binds plus Process /
        # InfraFunction source directory refs — see create_order_request().
        # Materialize source trees for provenance (execution still uses binds).
        function_locator = ref_uri(enhanced_bom['order'], 'function') or ref_id(
            enhanced_bom['order'], 'function', cats_home=self.CATS_HOME
        )
        if not function_locator:
            raise RuntimeError('Order missing function_uri / function_cid')
        function = json.loads(self.cat(function_locator))
        process_source_id = ref_id(
            function, 'process_source', cats_home=self.CATS_HOME
        )
        infrafunction_source_id = ref_id(
            function, 'infrafunction_source', cats_home=self.CATS_HOME
        )
        if not process_source_id or not infrafunction_source_id:
            raise RuntimeError(
                'function is missing process_source / infrafunction_source '
                'refs; recreate the Order with create_order_request after '
                'hybrid Function source ids.'
            )
        process_source_locator = (
            ref_uri(function, 'process_source') or process_source_id
        )
        infrafunction_source_locator = (
            ref_uri(function, 'infrafunction_source') or infrafunction_source_id
        )
        self.get(
            content_id=process_source_locator, output=input_root,
            filepath=os.path.join('function', 'process'),
        )
        self.get(
            content_id=infrafunction_source_locator, output=input_root,
            filepath=os.path.join('function', 'infrafunction'),
        )
        return deepcopy(enhanced_bom), bom
