"""The minted Invoice is a prov:Entity. @id is only on the LDP copy."""
import json

from cats.network.cas import ref_id, set_ref
from cats.network.content_mesh import ContentMesh
from cats.network.ldp import InvoiceLdpStore, invoice_ldp_uri
from cats.network.ldp.resource_store import ABOM_CONTEXT, published_abom, stamp_abom


def test_stamp_keeps_uri_fields_and_puts_id_on_ldp_copy(tmp_path):
    mesh = ContentMesh(ipfsClient=None, CATS_HOME=str(tmp_path))
    order_id = mesh.put_json({'role': 'order'})
    data_id = mesh.put_json({'role': 'data'})
    stages_id = mesh.put_json({'role': 'stages'})
    seed_id = mesh.put_json({'seed': 's', 'rng_seed': 1, 'num_partitions': 1})
    structure_id = mesh.put_json({'role': 'structure'})
    invoice = {}
    set_ref(invoice, 'order', order_id)
    set_ref(invoice, 'data', data_id)
    set_ref(invoice, 'data_stages', stages_id)
    set_ref(invoice, 'seed', seed_id)
    set_ref(invoice, 'structure_as_executed', structure_id)
    uris = {
        'order_uri': invoice['order_uri'],
        'data_uri': invoice['data_uri'],
        'data_stages_uri': invoice['data_stages_uri'],
        'seed_uri': invoice['seed_uri'],
        'structure_as_executed_uri': invoice['structure_as_executed_uri'],
    }

    invoice['@id'] = 'http://example/prior'
    stamp_abom(invoice)

    assert invoice['@context'] == ABOM_CONTEXT
    assert invoice['@type'] == 'prov:Entity'
    assert invoice['order_uri'] == uris['order_uri']
    assert invoice['data_uri'] == uris['data_uri']
    assert invoice['data_stages_uri'] == uris['data_stages_uri']
    assert invoice['seed_uri'] == uris['seed_uri']
    assert invoice['structure_as_executed_uri'] == uris['structure_as_executed_uri']
    assert '@id' not in invoice
    assert ref_id(invoice, 'order', cats_home=str(tmp_path)) == order_id
    assert ref_id(invoice, 'data', cats_home=str(tmp_path)) == data_id

    stored_id = mesh.put_json(invoice)
    stored = mesh.cat(stored_id)
    text = stored.decode('utf-8') if isinstance(stored, bytes) else stored
    hashed = json.loads(text)
    assert hashed['@type'] == 'prov:Entity'
    assert '@id' not in hashed
    assert hashed['@context']['order_uri'] == {'@type': '@id'}

    published = published_abom(invoice, invoice_ldp_uri(stored_id))
    assert '@id' not in invoice
    assert published['@id'] == invoice_ldp_uri(stored_id)
    assert published['@type'] == 'prov:Entity'
    InvoiceLdpStore(str(tmp_path)).put(stored_id, published)
    ldp = InvoiceLdpStore(str(tmp_path)).get(stored_id)
    assert ldp['@id'] == invoice_ldp_uri(stored_id)
    assert ldp['order_uri'] == uris['order_uri']
    assert ldp['data_uri'] == uris['data_uri']

    from cats.network.address_store.store import AddressStore
    from cats.network.cas import LocatorIndex

    inv_uri = invoice_ldp_uri(stored_id)
    LocatorIndex(str(tmp_path)).put(
        stored_id, uri=inv_uri, media_type='application/json'
    )
    loaded = json.loads(AddressStore(cats_home=str(tmp_path)).cat(inv_uri))
    assert loaded['@id'] == inv_uri
    assert loaded['@type'] == 'prov:Entity'
    assert loaded['data_uri'] == uris['data_uri']
