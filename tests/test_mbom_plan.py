"""The minted Order is a prov:Plan. @id is only on the LDP copy."""
import json

from cats.network.cas import ref_id, set_ref
from cats.network.content_mesh import ContentMesh
from cats.network.ldp import OrderLdpStore, order_ldp_uri
from cats.network.order import MBOM_CONTEXT, published_mbom, stamp_mbom


def test_stamp_keeps_uri_fields_and_puts_id_on_ldp_copy(tmp_path):
    mesh = ContentMesh(ipfsClient=None, CATS_HOME=str(tmp_path))
    function_id = mesh.put_json({'role': 'function'})
    structure_id = mesh.put_json({'role': 'structure'})
    invoice_id = mesh.put_json({'role': 'invoice'})
    order = {
        'structure_filepath': 'structure',
        'JOB_HOME': '/tmp/job',
        'endpoint': 'http://127.0.0.1:5000',
    }
    set_ref(order, 'function', function_id)
    set_ref(order, 'structure', structure_id)
    set_ref(order, 'invoice', invoice_id)
    uris = {
        'function_uri': order['function_uri'],
        'structure_uri': order['structure_uri'],
        'invoice_uri': order['invoice_uri'],
    }

    order['@id'] = 'http://example/prior'
    stamp_mbom(order)

    assert order['@context'] == MBOM_CONTEXT
    assert order['@type'] == 'prov:Plan'
    assert order['function_uri'] == uris['function_uri']
    assert order['structure_uri'] == uris['structure_uri']
    assert order['invoice_uri'] == uris['invoice_uri']
    assert order['structure_filepath'] == 'structure'
    assert order['JOB_HOME'] == '/tmp/job'
    assert order['endpoint'] == 'http://127.0.0.1:5000'
    assert '@id' not in order
    assert 'equatesTo' not in order
    assert 'subproc' not in order
    assert '@graph' not in order
    assert ref_id(order, 'function', cats_home=str(tmp_path)) == function_id
    assert ref_id(order, 'structure', cats_home=str(tmp_path)) == structure_id
    assert ref_id(order, 'invoice', cats_home=str(tmp_path)) == invoice_id

    order_id = mesh.put_json(order)
    stored = mesh.cat(order_id)
    text = stored.decode('utf-8') if isinstance(stored, bytes) else stored
    hashed = json.loads(text)
    assert '@id' not in hashed

    published = published_mbom(order, order_ldp_uri(order_id))
    assert '@id' not in order
    assert published['@id'] == order_ldp_uri(order_id)
    assert published['@type'] == 'prov:Plan'
    OrderLdpStore(str(tmp_path)).put(order_id, published)
    ldp = OrderLdpStore(str(tmp_path)).get(order_id)
    assert ldp['@id'] == order_ldp_uri(order_id)
    assert ldp['function_uri'] == uris['function_uri']
