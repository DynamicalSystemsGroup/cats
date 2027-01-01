"""Integration tests: live Order provenance records + CAT0/CAT1 data lineage.

Runs CAT0 and CAT1 once (module-scoped), then asserts full content-addressed
provenance (BOM.md / LineageOfProvenance.md) and data_cid payload equality on
the cached results — same coverage as the former per-test re-submits.
"""
import glob
import json
import os
import time
from pprint import pprint
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from cats import DATA_HOME, CONTENT_MESH as contentMesh
from cats import INPUT_STRUCTURE_HOME, INPUT_DATA_HOME
from cats.network import _node_init_endpoint
from cats.network.cas import (
    assert_stage_lineage_payload_equiv,
    ref_id,
    ref_uri,
    stage_lineage,
)
from cats.network.feedback import verify_execution_bom
from cats.network.registry import (
    assert_distinct_executions,
    assert_order_pairing_lineage,
    assert_plant_as_executed_snapshot,
)

from data.inputs.iris.function.process import (
    egress,
    ingress,
    integration_cache,
    process_0,
    process_1,
)
from data.inputs.iris.function.infrafunction import infrafunction_subproc

PROCESS_BIND_KEYS = (
    'ingress_subproc',
    'integrated_subproc',
    'egress_subproc',
    'integration_cache_subproc',
)
INFRAFUNCTION_BIND_KEYS = ('infrafunction_subproc',)
FUNCTION_PAIRING_KEYS = (
    'process',
    'infrafunction',
    'process_source',
    'infrafunction_source',
)
STRUCTURE_PAIRING_KEYS = ('root', 'plant', 'infrastructure')
INFRASTRUCTURE_SNAPSHOT_KEYS = (
    'minio_scratch_bucket',
    'minio_scratch_endpoint_host',
    'minio_scratch_endpoint_pod',
    'minio_durable_bucket',
    'minio_durable_endpoint_host',
    'minio_durable_endpoint_pod',
)

CAT_INPUT_PATH = f'{DATA_HOME}/testing/cat_input'
CAT_OUTPUT_PATH = f'{DATA_HOME}/testing/cat_output'


def _docker_up() -> bool:
    from cats.executor.structure.infrastructure import docker_daemon_ready

    return docker_daemon_ready()


requires_docker = pytest.mark.skipif(
    not _docker_up(),
    reason=(
        'Docker daemon not running (Structure MinIO/Plant; see docs/guide/DEMO.md)'
    ),
)


def files_to_pandasDF(output, format):
    files = glob.glob(os.path.join(output, format))
    dfs = list(pd.read_csv(f).assign(filename=f) for f in files)
    df = None
    for dfx in dfs:
        if df is None:
            df = dfx
        else:
            df = pd.concat([df, dfx], ignore_index=True)
    return df


def cid_to_pandasDF(cid, download_dir, format='*.csv'):
    os.makedirs(download_dir)
    contentMesh.testGet(cid, download_dir)
    return files_to_pandasDF(output=download_dir, format=format)


def _assert_job_handle_uri(object_store_result_uri):
    """JobHandle correlator shape (s3://<bucket>/<prefix>/result)."""
    assert object_store_result_uri, "log.object_store_result_uri should be set"
    assert object_store_result_uri.startswith('s3://'), (
        f"log.object_store_result_uri should be an s3 URI: "
        f"{object_store_result_uri}"
    )
    assert object_store_result_uri.endswith('/result'), (
        f"log.object_store_result_uri should end with JobHandle result_key "
        f"suffix /result: {object_store_result_uri}"
    )
    remainder = object_store_result_uri[len('s3://'):]
    assert '/' in remainder and not remainder.startswith('/'), (
        f"log.object_store_result_uri missing bucket/prefix: "
        f"{object_store_result_uri}"
    )
    bucket, _, key = remainder.partition('/')
    assert bucket and key and key.endswith('/result'), (
        f"log.object_store_result_uri not JobHandle-shaped: "
        f"{object_store_result_uri}"
    )


def _assert_named_bind_leaf(leaf_id, *, expected_source_id):
    """Stock leaf is named-bind JSON pinned to the package source id."""
    leaf = json.loads(contentMesh.cat(leaf_id))
    assert 'module' in leaf and 'qualname' in leaf
    assert 'source_cid' not in leaf
    source = leaf.get('contentId') or ref_id(leaf, 'source')
    assert source == expected_source_id, (
        f'named-bind source unexpected: {leaf!r}'
    )
    assert isinstance(leaf['module'], str) and leaf['module']
    assert isinstance(leaf['qualname'], str) and leaf['qualname']


def assert_provenance_record(bom_response, order_request, flat_bom):
    """Assert full Order / Invoice / BOM / log / as-executed provenance coverage.

    Envelope checks use ``bom_response`` (execute HTTP dict). Inspect checks
    use ``flat_bom`` from ``flatten_bom`` (not a key on the submit dict).
    """
    assert 'error' not in bom_response, bom_response.get('error')
    assert 'bom' in bom_response
    assert 'content_id' in bom_response and bom_response['content_id']
    assert 'bom_cid' not in bom_response
    # content_id is response-only; never written into the addressed bom dict.
    bom = bom_response['bom']
    assert 'bom_cid' not in bom
    assert 'content_id' not in bom

    assert bom.get('invoice_uri'), 'bom.invoice_uri should be set'
    assert bom.get('log_uri'), 'bom.log_uri should be set'
    assert 'invoice_cid' not in bom
    assert 'log_cid' not in bom
    assert bom.get('node_did'), 'bom.node_did should be set'
    assert str(bom['node_did']).startswith('did:'), (
        f'bom.node_did must be a DID, got {bom["node_did"]!r}'
    )
    assert bom.get('@context'), 'bom.@context should be set (JSON-LD Phase 1)'
    assert bom.get('@type'), 'bom.@type should be set (JSON-LD Phase 1)'
    assert 'prov:Bundle' in bom['@type'], (
        f'bom.@type should include prov:Bundle, got {bom["@type"]!r} '
        '(restart a Node started before this change)'
    )
    proof = bom.get('proof')
    assert isinstance(proof, dict), 'bom.proof should be set (Phase 1b)'
    assert proof.get('type') == 'DataIntegrityProof'
    assert proof.get('cryptosuite') == 'eddsa-jcs-2022'
    assert proof.get('proofValue'), 'bom.proof.proofValue missing'
    verify_execution_bom(bom)
    assert 'node_uri' not in bom
    assert 'plant_snapshot_cid' not in bom
    assert 'infrastructure_snapshot_cid' not in bom
    assert not any(
        isinstance(k, str) and k.endswith('_cid') for k in bom
    ), f'bom still has *_cid keys: {sorted(k for k in bom if str(k).endswith("_cid"))}'


    flat = flat_bom
    invoice = flat['invoice']
    order = invoice['flat']['order']
    function = order['flat']['function']
    structure = order['flat']['structure']
    input_invoice = order['flat']['invoice']
    log = flat['log']
    sae = invoice['flat']['structure_as_executed']
    plant = sae['flat']['plant_as_executed']
    infrastructure_as_executed = sae['flat']['infrastructure_as_executed']
    object_store_as_executed = infrastructure_as_executed['flat'][
        'object_store_as_executed'
    ]

    # --- Order (submitted) vs Invoice backfill ---
    order_id = order_request.get('content_id') or order_request.get('order_cid')
    assert order_id, 'order_request.content_id missing'
    assert ref_id(invoice, 'order') == order_id, (
        'Invoice.order ref must equal the submitted Order content id'
    )

    # --- Execution bind: the run used the Order and generated the Invoice ---
    activity = bom.get('prov:wasGeneratedBy')
    assert isinstance(activity, dict), 'bom.prov:wasGeneratedBy should be set'
    used = activity.get('prov:used')
    assert isinstance(used, dict), (
        f'#executorRun prov:used should be the Order alone, got {used!r}'
    )
    assert used.get('contentId') == order_id, (
        '#executorRun prov:used must be the submitted Order'
    )
    generated = activity.get('prov:generated')
    assert isinstance(generated, dict), (
        f'#executorRun prov:generated should be the output Invoice, '
        f'got {generated!r}'
    )
    assert generated.get('@id') == bom['invoice_uri'], (
        '#executorRun prov:generated must be the output Invoice'
    )
    assert generated.get('contentId') == ref_id(bom, 'invoice'), (
        '#executorRun prov:generated contentId must match bom.invoice_uri'
    )
    assert ref_id(order, 'function'), 'order.function ref missing'
    assert ref_id(order, 'structure'), 'order.structure ref missing'
    assert ref_id(order, 'invoice'), 'order.invoice ref missing'
    assert order.get('structure_filepath'), 'order.structure_filepath missing'
    assert not any(k.endswith('_cid') for k in order), (
        f'order still has *_cid keys: {sorted(k for k in order if k.endswith("_cid"))}'
    )

    # --- Function pairing (hybrid source refs) ---
    for stem in FUNCTION_PAIRING_KEYS:
        assert ref_id(function, stem), f'function.{stem} should be set'
    assert not any(k.endswith('_cid') for k in function), (
        f'function still has *_cid keys: '
        f'{sorted(k for k in function if k.endswith("_cid"))}'
    )

    process_id = ref_id(function, 'process')
    process_bind = json.loads(contentMesh.cat(ref_uri(function, 'process') or process_id))
    process_source = ref_id(function, 'process_source')
    for stem in PROCESS_BIND_KEYS:
        leaf_id = ref_id(process_bind, stem)
        assert leaf_id, f'process bind missing {stem}'
        _assert_named_bind_leaf(leaf_id, expected_source_id=process_source)

    ifr_id = ref_id(function, 'infrafunction')
    ifr_bind = json.loads(
        contentMesh.cat(ref_uri(function, 'infrafunction') or ifr_id)
    )
    ifr_source = ref_id(function, 'infrafunction_source')
    for stem in INFRAFUNCTION_BIND_KEYS:
        leaf_id = ref_id(ifr_bind, stem)
        assert leaf_id, f'infrafunction bind missing {stem}'
        _assert_named_bind_leaf(leaf_id, expected_source_id=ifr_source)

    # --- Structure pairing (apply-complete) ---
    for stem in STRUCTURE_PAIRING_KEYS:
        assert ref_id(structure, stem), f'structure.{stem} should be set'
    assert not any(k.endswith('_cid') for k in structure), (
        f'structure still has *_cid keys: '
        f'{sorted(k for k in structure if k.endswith("_cid"))}'
    )

    # --- Invoice: data + data_stages nest; Seed (#187) ---
    data_id = ref_id(invoice, 'data')
    data_stages = invoice['flat'].get('data_stages')
    if isinstance(data_stages, dict):
        ingress_id = ref_id(data_stages, 'ingressed_data')
        integration_id = ref_id(data_stages, 'integrated_data')
        egressed_id = ref_id(data_stages, 'egressed_data')
    else:
        # Pre-change flat Invoice siblings.
        ingress_id = ref_id(invoice, 'ingress_data')
        integration_id = ref_id(invoice, 'integration_data')
        egressed_id = data_id
    seed_id = ref_id(invoice, 'seed')
    assert data_id, 'invoice.data should be set'
    assert ref_id(invoice, 'data_stages') or (
        ingress_id and integration_id
    ), 'invoice.data_stages (or flat ingress/integration) should be set'
    assert ingress_id, 'ingressed/ingress stage should be set'
    assert integration_id, 'integrated/integration stage should be set'
    if egressed_id and data_id:
        from cats.network.cas.digest import from_ni, is_ni_or_digest

        def _key(cid):
            return from_ni(cid) if is_ni_or_digest(cid) else cid

        assert _key(egressed_id) == _key(data_id), (
            'data_stages.egressed_data must match invoice.data'
        )
    # --- stageLineage: one named entity and activity per stage ---
    stages = stage_lineage(bom)
    expected_stages = {
        'ingress': ('#ingressData', '#ingress', ingress_id),
        'integration': ('#integrationData', '#integration', integration_id),
        'egress': ('#egressData', '#egress', egressed_id or data_id),
        'structure_as_executed': (
            '#structureAsExecuted',
            '#reconcile',
            ref_id(invoice, 'structure_as_executed'),
        ),
    }
    assert list(stages) == list(expected_stages), (
        f'bom.stageLineage stages unexpected: {list(stages)!r}'
    )
    for name, (entity_id, activity_id, content_id) in expected_stages.items():
        entry = stages[name]
        assert entry.entity.get('@id') == entity_id, (
            f'{name} stage should be {entity_id}, got {entry.entity!r} '
            '(restart a Node started before this change)'
        )
        assert entry.activity == activity_id
        assert entry.content_id == content_id, (
            f'{entity_id} contentId must match the Invoice stage'
        )
        assert entry.entity['prov:wasGeneratedBy'].get('dct:isPartOf') == {
            '@id': '#executorRun'
        }
    assert stages['ingress'].derived_from_content_id == ref_id(input_invoice, 'data')
    assert stages['integration'].derived_from == '#ingressData'
    assert stages['egress'].derived_from == '#integrationData'
    assert stages['structure_as_executed'].derived_from is None
    assert_stage_lineage_payload_equiv(
        bom, http_get_json=lambda uri: json.loads(contentMesh.cat(uri))
    )

    assert seed_id, 'invoice.seed should be a real content id, not null'
    seed = invoice['flat'].get('seed')
    assert seed is not None, (
        'invoice.flat.seed should be resolved by flatten_bom from seed ref'
    )
    assert set(seed) == {'seed', 'rng_seed', 'num_partitions'}, (
        f'seed keys unexpected: {seed!r}'
    )
    assert isinstance(seed['seed'], str) and seed['seed'], (
        f"seed['seed'] should be a non-empty identity hex: {seed!r}"
    )
    assert isinstance(seed['rng_seed'], int) and 0 <= seed['rng_seed'] <= 0x7FFFFFFF, (
        f"seed['rng_seed'] should be a non-negative 31-bit int "
        f"(np.random.default_rng / Ray Data seed=-safe): {seed!r}"
    )
    assert isinstance(seed['num_partitions'], int) and seed['num_partitions'] >= 1, (
        f"seed['num_partitions'] should be a positive int: {seed!r}"
    )
    assert ref_id(invoice, 'structure_as_executed'), (
        'invoice.structure_as_executed should be set'
    )
    assert ref_id(input_invoice, 'data'), (
        'order.flat.invoice.data (input) should be set'
    )
    assert not any(k.endswith('_cid') for k in invoice if k != 'order'), (
        f'invoice still has *_cid keys: '
        f'{sorted(k for k in invoice if k.endswith("_cid"))}'
    )

    structure_as_executed = invoice['flat']['structure_as_executed']
    assert structure_as_executed is not None
    assert ref_id(structure_as_executed, 'plant_as_executed')
    assert ref_id(structure_as_executed, 'infrastructure_as_executed')
    assert infrastructure_as_executed is not None
    assert ref_id(infrastructure_as_executed, 'object_store_as_executed')

    # --- Log: JobHandle / rebuild correlators (stages live on data_stages) ---
    assert not ref_id(log, 'ingress_data')
    assert not ref_id(log, 'integration_data')
    assert not ref_id(log, 'egress_data')
    assert 'ingress_data_uri' not in log
    assert 'integration_data_uri' not in log
    assert 'egress_data_uri' not in log
    assert 'plant_rebuilt' in log
    assert isinstance(log['plant_rebuilt'], bool)
    _assert_job_handle_uri(log.get('object_store_result_uri'))
    assert not any(k.endswith('_cid') for k in log), (
        f'log still has *_cid keys: {sorted(k for k in log if k.endswith("_cid"))}'
    )

    # --- Plant as-executed (observed; flattened) ---
    assert_plant_as_executed_snapshot(
        plant, structure_id=ref_id(order, 'structure')
    )

    # --- ObjectStore as-executed (observed; nested under infrastructure) ---
    assert object_store_as_executed is not None
    for key in INFRASTRUCTURE_SNAPSHOT_KEYS:
        assert object_store_as_executed.get(key), (
            f'object_store as-executed missing {key}'
        )
    assert 'access_key' not in object_store_as_executed
    assert 'secret_key' not in object_store_as_executed

    return {
        'input_data_cid': ref_id(input_invoice, 'data'),
        'output_data_cid': data_id,
        'invoice': invoice,
        'seed': seed,
        'log': log,
        'function': function,
        'structure': structure,
        'plant': plant,
        'infrastructure': object_store_as_executed,
    }


def _create_order_request(*, integrated_subproc):
    order_request = contentMesh.create_order_request(
        ingress_subproc=ingress,
        integrated_subproc=integrated_subproc,
        egress_subproc=egress,
        integration_cache_subproc=integration_cache,
        infrafunction_subproc=infrafunction_subproc,
        data_dirpath=INPUT_DATA_HOME,
        structure_filepath=INPUT_STRUCTURE_HOME,
        endpoint=_node_init_endpoint(),
    )
    pprint(order_request)
    print()
    return order_request


def _submit_and_load(order_request):
    """Submit once: provenance assert + input/output DataFrames."""
    response = contentMesh.catSubmit(order_request)
    pprint(response)
    print()
    if 'error' in response:
        raise RuntimeError(
            f"CAT node returned an error: {response['error']}"
        )
    flat_bom = contentMesh.flatten_bom(response)
    pprint(flat_bom)
    print()

    provenance = assert_provenance_record(response, order_request, flat_bom)
    print(provenance['input_data_cid'])
    print()
    print(provenance['output_data_cid'])
    print()

    stamp = int(time.time())
    input_df = cid_to_pandasDF(
        cid=provenance['input_data_cid'],
        download_dir=f'{CAT_INPUT_PATH}_{stamp}',
    )
    input_df = input_df.drop(columns=['filename'])
    input_df = (
        input_df.apply(pd.to_numeric, errors='coerce')
        .astype(float)
        .sort_values(by=list(input_df.columns))
        .reset_index(drop=True)
    )

    output_df = cid_to_pandasDF(
        cid=provenance['output_data_cid'],
        download_dir=f'{CAT_OUTPUT_PATH}_{stamp}',
    )
    return SimpleNamespace(
        order_request=order_request,
        provenance=provenance,
        input_df=input_df,
        output_df=output_df,
    )


def _cat0_transfer_link(output_df):
    linked = (
        output_df.sort_values(by='id')
        .drop(columns=['id', 'filename', 'petal area (cm^2)'])
        .apply(pd.to_numeric, errors='coerce')
        .astype(float)
    )
    return linked.sort_values(by=list(linked.columns)).reset_index(drop=True)


def _cat1_transfer_link(output_df):
    linked = (
        output_df.drop(columns=['filename', 'DUPLICATE petal area (cm^2)'])
        .apply(pd.to_numeric, errors='coerce')
        .astype(float)
    )
    return linked.sort_values(by=list(linked.columns)).reset_index(drop=True)


@pytest.fixture(scope='module')
def cat_runs():
    """Execute CAT0 then CAT1 once; all tests assert against this cache."""
    cat0 = _submit_and_load(
        _create_order_request(integrated_subproc=process_0)
    )
    cat0.linked_output_df = _cat0_transfer_link(cat0.output_df)

    cat1 = _submit_and_load(
        _create_order_request(integrated_subproc=process_1)
    )
    cat1.linked_output_df = _cat1_transfer_link(cat1.output_df)

    return SimpleNamespace(cat0=cat0, cat1=cat1)


@requires_docker
class TestProvenanceCATs:
    """Live Node provenance + data lineage (one CAT0 + one CAT1 submit)."""

    def test_cat0_provenance_record(self, cat_runs):
        """CAT0 BOM/Invoice/Order/log/snapshots form a complete provenance record."""
        assert cat_runs.cat0.provenance is not None

    def test_cat1_provenance_record(self, cat_runs):
        """CAT1 BOM/Invoice/Order/log/snapshots form a complete provenance record."""
        assert cat_runs.cat1.provenance is not None

    def test_cat0_data_verification(self, cat_runs):
        """CAT0 output data equals CAT0 input after Process transform."""
        assert np.array_equal(
            cat_runs.cat0.input_df.values,
            cat_runs.cat0.linked_output_df.values,
        )

    def test_cat1_data_verification(self, cat_runs):
        """CAT1 output data equals CAT1 input after Process transform."""
        assert np.array_equal(
            cat_runs.cat1.input_df.values,
            cat_runs.cat1.linked_output_df.values,
        )

    def test_cat1_input_lineage_verification(self, cat_runs):
        """CAT0 and CAT1 share the same input Invoice data_cid content."""
        assert np.array_equal(
            cat_runs.cat0.input_df.values,
            cat_runs.cat1.input_df.values,
        )

    def test_cat1_output_lineage_verification(self, cat_runs):
        """CAT1 output matches CAT0 input (duplicate-petal Process lineage)."""
        assert np.array_equal(
            cat_runs.cat0.input_df.values,
            cat_runs.cat1.linked_output_df.values,
        )

    def test_catMesh_data_transfer_verification(self, cat_runs):
        """CAT0 output columns match CAT1 input (mesh transfer continuity)."""
        assert np.array_equal(
            cat_runs.cat0.linked_output_df.values,
            cat_runs.cat1.input_df.values,
        )

    def test_cat0_cat1_order_pairing_lineage(self, cat_runs):
        """Independent process_0 / process_1 Orders: Function mutated, Structure carried."""
        order0 = cat_runs.cat0.provenance['invoice']['flat']['order']
        order1 = cat_runs.cat1.provenance['invoice']['flat']['order']
        assert_order_pairing_lineage(
            order0, order1, function='mutated', structure='carried'
        )

    def test_cat0_cat1_seed_uniqueness(self, cat_runs):
        """CAT0 and CAT1 each mint a distinct Seed replay dict (#187)."""
        assert_distinct_executions(
            cat_runs.cat0.provenance['invoice'],
            cat_runs.cat1.provenance['invoice'],
            prior_seed=cat_runs.cat0.provenance['seed'],
            next_seed=cat_runs.cat1.provenance['seed'],
        )
