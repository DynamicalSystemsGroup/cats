"""Intra-run PROV stageLineage (wasDerivedFrom) on ExecutionBom."""
import pytest

from cats.network.cas import stage_content_uri, stage_lineage, to_ni
from cats.network.feedback import build_execution_bom, sign_execution_bom, verify_execution_bom
from cats.network.feedback.envelope import EXECUTOR_RUN_ID
from cats.network.identity.node_did import node_did


def _by_id(lineage: list, node_id: str) -> dict:
    for ent in lineage:
        if ent.get('@id') == node_id:
            return ent
    raise AssertionError(f'no stageLineage entity {node_id!r}')


def _activity(node_id: str, used: str | None = None) -> dict:
    activity = {'@id': node_id, '@type': 'prov:Activity'}
    if used:
        activity['prov:used'] = {'@id': used}
    activity['dct:isPartOf'] = {'@id': EXECUTOR_RUN_ID}
    return activity


def test_stage_lineage_derivation_chain():
    bom = build_execution_bom(
        log_id='log1',
        invoice_id='inv1',
        node_did='did:key:zTest',
        order_id='ord1',
        input_data_id='inputData',
        ingress_data_id='ingress',
        integration_data_id='integration',
        data_id='egress',
        structure_as_executed_id='structExec',
    )
    activity = bom['prov:wasGeneratedBy']
    assert activity['@id'] == EXECUTOR_RUN_ID
    assert activity['@type'] == 'prov:Activity'
    assert activity['prov:used'] == {'@id': 'ipfs://ord1'}
    assert activity['prov:generated'] == {'@id': 'ipfs://inv1'}

    lineage = bom['stageLineage']
    assert len(lineage) == 4

    expected = [
        ('#ingressData', 'ingress', '#ingress', 'ipfs://inputData'),
        ('#integrationData', 'integration', '#integration', '#ingressData'),
        ('#egressData', 'egress', '#egress', '#integrationData'),
    ]
    for node_id, cid, act, source in expected:
        assert _by_id(lineage, node_id) == {
            '@id': node_id,
            '@type': 'prov:Entity',
            'prov:specializationOf': {'@id': f'ipfs://{cid}'},
            'prov:wasDerivedFrom': {'@id': source},
            'prov:wasGeneratedBy': _activity(act, source),
        }

    assert _by_id(lineage, '#structureAsExecuted') == {
        '@id': '#structureAsExecuted',
        '@type': 'prov:Entity',
        'prov:specializationOf': {'@id': 'ipfs://structExec'},
        'prov:wasGeneratedBy': _activity('#reconcile'),
    }


def test_identical_content_keeps_distinct_stages():
    digest = 'a' * 64
    uri = f'http://n/ldp/cas/{digest}'
    bom = build_execution_bom(
        log_id='log1',
        invoice_id='inv1',
        integration_data_id=to_ni(digest),
        integration_data_uri=uri,
        data_id=to_ni(digest),
        data_uri=uri,
    )
    integration, egress = bom['stageLineage']
    assert integration['@id'] == '#integrationData'
    assert egress['@id'] == '#egressData'
    assert egress['prov:wasDerivedFrom'] == {'@id': '#integrationData'}
    for entity in (integration, egress):
        assert entity['contentId'] == to_ni(digest)
        assert entity['prov:specializationOf'] == {'@id': uri}


def test_stage_lineage_reader_resolves_named_entries_in_any_order():
    bom = build_execution_bom(
        log_id='log1',
        invoice_id='inv1',
        input_data_id='in',
        input_data_uri='http://n/ldp/cas/in',
        ingress_data_id='a',
        ingress_data_uri='http://n/ldp/cas/a',
        integration_data_id='b',
        integration_data_uri='http://n/ldp/cas/b',
        data_id='c',
        data_uri='http://n/ldp/cas/c',
    )
    bom['stageLineage'].reverse()
    stages = stage_lineage(bom)
    assert list(stages) == ['ingress', 'integration', 'egress']
    assert stages['ingress'].derived_from_uri == 'http://n/ldp/cas/in'
    assert stages['ingress'].derived_from_content_id == 'in'
    egress = stages['egress']
    assert egress.content_uri == 'http://n/ldp/cas/c'
    assert egress.content_id == 'c'
    assert egress.activity == '#egress'
    assert egress.derived_from == '#integrationData'
    assert egress.derived_from_uri == 'http://n/ldp/cas/b'
    assert egress.derived_from_content_id == 'b'
    assert stage_content_uri(egress.entity) == 'http://n/ldp/cas/c'


def test_stage_lineage_reader_accepts_positional_entries():
    bom = {
        'stageLineage': [
            {
                '@id': 'http://n/a',
                'contentId': 'a',
                'prov:wasGeneratedBy': {'@id': EXECUTOR_RUN_ID},
                'prov:wasDerivedFrom': {'@id': 'http://n/in'},
            },
            {'@id': 'http://n/b', 'prov:wasDerivedFrom': {'@id': 'http://n/a'}},
            {'@id': 'http://n/c', 'prov:wasDerivedFrom': {'@id': 'http://n/b'}},
            {'@id': 'http://n/s'},
        ]
    }
    stages = stage_lineage(bom)
    assert list(stages) == [
        'ingress', 'integration', 'egress', 'structure_as_executed',
    ]
    assert stages['ingress'].content_uri == 'http://n/a'
    assert stages['ingress'].content_id == 'a'
    assert stages['ingress'].activity == EXECUTOR_RUN_ID
    assert stages['egress'].derived_from_uri == 'http://n/b'
    assert stages['structure_as_executed'].derived_from_uri is None
    assert stage_content_uri(bom['stageLineage'][3]) == 'http://n/s'
    assert stage_lineage({}) == {}


def test_stage_lineage_omits_null_stages():
    bom = build_execution_bom(
        log_id='log1',
        invoice_id='inv1',
        ingress_data_id='ingress',
        data_id='egress',
    )
    lineage = bom['stageLineage']
    assert [e['@id'] for e in lineage] == [
        '#ingressData',
        '#egressData',
    ]
    # No integration → egress has no wasDerivedFrom (no invented edges).
    egress = _by_id(lineage, '#egressData')
    assert 'prov:wasDerivedFrom' not in egress
    assert egress['prov:wasGeneratedBy'] == _activity('#egress')
    ingress = _by_id(lineage, '#ingressData')
    assert 'prov:wasDerivedFrom' not in ingress
    assert list(stage_lineage(bom)) == ['ingress', 'egress']


def test_stage_lineage_absent_when_no_stage_cids():
    bom = build_execution_bom(log_id='log1', invoice_id='inv1')
    assert 'stageLineage' not in bom
    assert bom['prov:wasGeneratedBy']['@id'] == EXECUTOR_RUN_ID
    assert 'prov:used' not in bom['prov:wasGeneratedBy']
    assert bom['prov:wasGeneratedBy']['prov:generated'] == {'@id': 'ipfs://inv1'}


def test_stage_lineage_covered_by_data_integrity(tmp_path):
    did = node_did(cats_home=str(tmp_path))
    bom = build_execution_bom(
        log_id='log1',
        invoice_id='inv1',
        node_did=did,
        ingress_data_id='ingress',
        integration_data_id='integration',
        data_id='egress',
    )
    signed = sign_execution_bom(bom, cats_home=str(tmp_path))
    verify_execution_bom(signed)

    # Tamper a lineage edge → proof fails.
    signed['stageLineage'][0]['prov:wasDerivedFrom'] = {'@id': 'ipfs://evil'}
    with pytest.raises(ValueError, match='verification failed'):
        verify_execution_bom(signed)


def test_context_binds_stage_lineage():
    bom = build_execution_bom(
        log_id='log1',
        invoice_id='inv1',
        ingress_data_id='ingress',
    )
    ctx = bom['@context'][1]
    assert ctx['stageLineage'] == 'cats:stageLineage'
    assert ctx['dct'] == 'http://purl.org/dc/terms/'
