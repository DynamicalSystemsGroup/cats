"""Directory-manifest / stageLineage payload content-address equivalence."""
from __future__ import annotations

import pytest

from cats.network.cas import (
    MANIFEST_TYPE,
    assert_directory_manifest_equiv,
    assert_stage_lineage_payload_equiv,
)
from cats.network.feedback import build_execution_bom


def _store(bodies: dict):
    def http_get_json(url):
        if url not in bodies:
            raise KeyError(url)
        return bodies[url]

    return http_get_json


def _manifest(entries: dict[str, str]) -> dict:
    return {'@type': MANIFEST_TYPE, 'entries': dict(entries)}


def test_directory_manifest_equiv_same_uri():
    uri = 'http://n/ldp/cas/a'
    assert_directory_manifest_equiv(
        uri, uri, http_get_json=_store({})
    )


def test_directory_manifest_equiv_same_entries_different_uri():
    entries = {'x.csv': 'ni:///sha-256;aaaa'}
    a = 'http://n/ldp/cas/a'
    b = 'http://n/ldp/cas/b'
    bodies = {a: _manifest(entries), b: _manifest(dict(entries))}
    assert_directory_manifest_equiv(a, b, http_get_json=_store(bodies))


def test_directory_manifest_equiv_mismatch_raises():
    a = 'http://n/ldp/cas/a'
    b = 'http://n/ldp/cas/b'
    bodies = {
        a: _manifest({'x.csv': 'ni:///sha-256;aaaa'}),
        b: _manifest({'x.csv': 'ni:///sha-256;bbbb'}),
    }
    with pytest.raises(AssertionError, match='content mismatch'):
        assert_directory_manifest_equiv(a, b, http_get_json=_store(bodies))


def test_stage_lineage_payload_equiv_ok():
    input_uri = 'http://n/input'
    ingress_uri = 'http://n/ingress'
    integration_uri = 'http://n/integration'
    egress_uri = 'http://n/egress'
    entries_in = {'f.csv': 'ni:///sha-256;1111'}
    # ingress copies input; later stages may differ (transform) but
    # wasDerivedFrom must point at the prior stage URI/content.
    bodies = {
        input_uri: _manifest(entries_in),
        ingress_uri: _manifest(dict(entries_in)),
        integration_uri: _manifest({'f.csv': 'ni:///sha-256;2222'}),
        egress_uri: _manifest({'f.csv': 'ni:///sha-256;3333'}),
    }
    bom = {
        'stageLineage': [
            {
                '@id': ingress_uri,
                'prov:wasDerivedFrom': {'@id': input_uri},
            },
            {
                '@id': integration_uri,
                'prov:wasDerivedFrom': {'@id': ingress_uri},
            },
            {
                '@id': egress_uri,
                'prov:wasDerivedFrom': {'@id': integration_uri},
            },
            {'@id': 'http://n/sae'},  # no wasDerivedFrom — skipped
        ]
    }
    assert_stage_lineage_payload_equiv(
        bom, http_get_json=_store(bodies)
    )


def test_stage_lineage_payload_equiv_bad_pointer_raises():
    ingress_uri = 'http://n/ingress'
    integration_uri = 'http://n/integration'
    wrong = 'http://n/wrong'
    bodies = {
        ingress_uri: _manifest({'a': 'ni:///sha-256;1'}),
        wrong: _manifest({'a': 'ni:///sha-256;9'}),
        integration_uri: _manifest({'a': 'ni:///sha-256;2'}),
    }
    bom = {
        'stageLineage': [
            {
                '@id': ingress_uri,
                'prov:wasDerivedFrom': {'@id': ingress_uri},
            },
            {
                '@id': integration_uri,
                'prov:wasDerivedFrom': {'@id': wrong},
            },
        ]
    }
    with pytest.raises(AssertionError, match='content mismatch'):
        assert_stage_lineage_payload_equiv(
            bom, http_get_json=_store(bodies)
        )


def _named_bom(**overrides):
    ids = dict(
        input_data='in',
        ingress_data='a',
        integration_data='b',
        data='c',
        structure_as_executed='s',
    )
    ids.update(overrides)
    kwargs = {}
    for stem, cid in ids.items():
        if cid:
            kwargs[f'{stem}_id'] = cid
            kwargs[f'{stem}_uri'] = f'http://n/ldp/cas/{cid}'
    return build_execution_bom(log_id='log1', invoice_id='inv1', **kwargs)


def _named_store():
    same = _manifest({'f.csv': 'ni:///sha-256;1111'})
    return _store({
        'http://n/ldp/cas/in': same,
        'http://n/ldp/cas/a': same,
        'http://n/ldp/cas/x': _manifest({'f.csv': 'ni:///sha-256;9999'}),
    })


def _repoint(entity, target):
    entity['prov:wasDerivedFrom'] = {'@id': target}
    entity['prov:wasGeneratedBy']['prov:used'] = {'@id': target}


def test_named_stage_lineage_ignores_order():
    bom = _named_bom()
    bom['stageLineage'].reverse()
    assert_stage_lineage_payload_equiv(bom, http_get_json=_named_store())


def test_named_stage_lineage_without_input_or_ingress():
    # Positionally, the first derived entry here would be compared to its source.
    assert_stage_lineage_payload_equiv(
        _named_bom(input_data=None), http_get_json=_store({})
    )
    assert_stage_lineage_payload_equiv(
        _named_bom(ingress_data=None), http_get_json=_store({})
    )


def test_named_stage_lineage_ingress_mismatch_raises():
    with pytest.raises(AssertionError, match='content mismatch'):
        assert_stage_lineage_payload_equiv(
            _named_bom(input_data='x'), http_get_json=_named_store()
        )


def test_named_stage_lineage_bad_pointer_raises():
    # Same content under another stage is still the wrong pointer.
    bom = _named_bom(integration_data='a')
    _repoint(bom['stageLineage'][2], '#ingressData')
    with pytest.raises(AssertionError, match='#egressData wasDerivedFrom'):
        assert_stage_lineage_payload_equiv(bom, http_get_json=_named_store())


def test_named_stage_lineage_malformed_entries_raise():
    def check(bom, match):
        with pytest.raises(AssertionError, match=match):
            assert_stage_lineage_payload_equiv(bom, http_get_json=_named_store())

    bom = _named_bom()
    _repoint(bom['stageLineage'][3], '#egressData')
    check(bom, '#structureAsExecuted wasDerivedFrom')

    bom = _named_bom()
    del bom['stageLineage'][2]['prov:wasDerivedFrom']
    del bom['stageLineage'][2]['prov:wasGeneratedBy']['prov:used']
    check(bom, '#egressData wasDerivedFrom None')

    bom = _named_bom()
    bom['stageLineage'][2]['prov:wasGeneratedBy']['prov:used'] = {'@id': '#ingressData'}
    check(bom, '#egress used')

    bom = _named_bom()
    bom['stageLineage'][2]['prov:wasGeneratedBy']['@id'] = '#executorRun'
    check(bom, 'wasGeneratedBy')

    bom = _named_bom()
    bom['stageLineage'].append(bom['stageLineage'][0])
    check(bom, 'repeats #ingressData')

    bom = _named_bom()
    bom['stageLineage'].append({'@id': 'http://n/ldp/cas/z'})
    check(bom, 'not a known stage')
