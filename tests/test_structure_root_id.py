"""Structure root_id staging and apply-complete getEnhancedBom materialize."""
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from cats.network import (
    STRUCTURE_ROOT_FILES,
    ContentMesh,
    is_structure_apply_residue,
    materialize_structure_root_files,
    stage_structure_root,
)
from cats.network.cas import ref_id


def _write_structure_fixture(structure: Path, *, with_noise=True):
    structure.mkdir(parents=True, exist_ok=True)
    (structure / 'main.tf').write_text('module "plant" { source = "./plant" }\n')
    (structure / 'outputs.tf').write_text('output "x" { value = 1 }\n')
    (structure / '.terraform.lock.hcl').write_text('# lock\n')
    (structure / 'plant').mkdir()
    (structure / 'infrastructure').mkdir()
    (structure / 'plant' / 'main.tf').write_text('# plant\n')
    (structure / 'infrastructure' / 'main.tf').write_text('# infra\n')
    if with_noise:
        (structure / 'terraform.tfstate').write_text('{}')
        (structure / '.applied-structure.cid').write_text('QmOld')
        (structure / '.applied-structure.id').write_text('QmNew')
        (structure / '.terraform-data').mkdir()
        (structure / '.terraform-data' / 'x').write_text('y')


def test_applied_structure_marker_prefers_new_and_falls_back(tmp_path):
    """read prefers .applied-structure.id; falls back to legacy .cid."""
    from cats.executor.structure._tf import (
        APPLIED_STRUCTURE_MARKER,
        LEGACY_APPLIED_STRUCTURE_MARKER,
        read_applied_structure_id,
        write_applied_structure_id,
    )

    home = tmp_path / 'structure'
    home.mkdir()
    assert read_applied_structure_id(str(home)) is None

    (home / LEGACY_APPLIED_STRUCTURE_MARKER).write_text('ni:///sha-256;legacy\n')
    assert read_applied_structure_id(str(home)) == 'ni:///sha-256;legacy'

    write_applied_structure_id(str(home), 'ni:///sha-256;new')
    assert (home / APPLIED_STRUCTURE_MARKER).read_text() == 'ni:///sha-256;new'
    assert not (home / LEGACY_APPLIED_STRUCTURE_MARKER).exists()
    assert read_applied_structure_id(str(home)) == 'ni:///sha-256;new'


def test_structure_pairing_stable_when_plant_has_apply_residue(tmp_path):
    """Second mint after terraform apply residue still carries Structure."""
    clean = tmp_path / 'clean'
    dirty = tmp_path / 'dirty'
    _write_structure_fixture(clean, with_noise=False)
    _write_structure_fixture(dirty, with_noise=False)
    (dirty / 'plant' / 'terraform.tfstate').write_text('{"serial": 2}\n')
    (dirty / 'infrastructure' / '.terraform').mkdir()
    (dirty / 'infrastructure' / '.terraform' / 'x').write_text('y')

    client = ContentMesh(ipfsClient=MagicMock(), CATS_HOME=str(tmp_path / 'cas'))
    p0 = client.structure_pairing(str(clean))
    p1 = client.structure_pairing(str(dirty))
    assert ref_id(p0, 'plant') == ref_id(p1, 'plant')
    assert ref_id(p0, 'infrastructure') == ref_id(p1, 'infrastructure')
    assert ref_id(p0, 'root') == ref_id(p1, 'root')
    assert is_structure_apply_residue('terraform.tfstate')
    assert is_structure_apply_residue('.terraform/providers')


def test_stage_structure_root_copies_allowlist_only(tmp_path):
    """stage_structure_root copies only STRUCTURE_ROOT_FILES allowlisted files."""
    structure = tmp_path / 'structure'
    _write_structure_fixture(structure)
    staging_parent = tmp_path / 'stage'
    staging_parent.mkdir()
    staging = stage_structure_root(str(structure), staging_parent=str(staging_parent))
    assert Path(staging).name == 'structure-root'
    names = {p.name for p in Path(staging).iterdir()}
    assert names == set(STRUCTURE_ROOT_FILES)
    assert 'terraform.tfstate' not in names
    assert 'plant' not in names


def test_stage_structure_root_fails_if_allowlist_incomplete(tmp_path):
    """stage_structure_root raises when required root files are missing."""
    structure = tmp_path / 'structure'
    structure.mkdir()
    (structure / 'main.tf').write_text('x\n')
    with pytest.raises(FileNotFoundError, match='missing'):
        stage_structure_root(str(structure), staging_parent=str(tmp_path / 'stage'))


def test_materialize_structure_root_files_preserves_siblings(tmp_path):
    """materialize_structure_root_files writes root files without clobbering siblings."""
    fetched = tmp_path / 'fetched'
    fetched.mkdir()
    (fetched / 'main.tf').write_text('root-main\n')
    (fetched / 'outputs.tf').write_text('root-out\n')
    (fetched / '.terraform.lock.hcl').write_text('lock\n')
    home = tmp_path / 'structure'
    home.mkdir()
    (home / 'terraform.tfstate').write_text('keep-me')
    (home / 'plant').mkdir()
    (home / 'plant' / 'main.tf').write_text('plant\n')

    materialize_structure_root_files(str(fetched), str(home))
    assert (home / 'main.tf').read_text() == 'root-main\n'
    assert (home / 'terraform.tfstate').read_text() == 'keep-me'
    assert (home / 'plant' / 'main.tf').read_text() == 'plant\n'


def test_get_enhanced_bom_requires_root_cid(monkeypatch, tmp_path):
    """getEnhancedBom fails when structure_cid lacks root_cid."""
    fake = MagicMock()
    client = ContentMesh(ipfsClient=fake, CATS_HOME=str(tmp_path))
    monkeypatch.setattr(client, 'ensure_bootstrap_content_store', lambda: None)

    input_home = tmp_path / 'input'
    output_home = tmp_path / 'output'
    input_home.mkdir()
    output_home.mkdir()

    bom = {'invoice_cid': 'QmInv', 'log_cid': None, 'init_data_cid': 'QmData'}
    invoice = {'order_cid': 'QmOrder'}
    order = {
        'structure_cid': 'QmStruct',
        'structure_filepath': 'structure',
        'function_cid': 'QmFn',
        'invoice_cid': 'QmInv2',
    }
    structure = {
        'plant_cid': 'QmPlant',
        'infrastructure_cid': 'QmInfra',
    }

    def _get(content_id, filepath, output=None):
        dest_root = Path(output or tmp_path)
        path = dest_root / filepath
        path.parent.mkdir(parents=True, exist_ok=True)
        if filepath == 'bom.json':
            path.write_text(json.dumps(bom))
        elif filepath == 'invoice.json':
            path.write_text(json.dumps(invoice))
        elif filepath == 'order.json':
            path.write_text(json.dumps(order))
        return filepath

    function = {
        'process_cid': 'QmProcBind',
        'infrafunction_cid': 'QmIfrBind',
        'process_source_cid': 'QmProcSrc',
        'infrafunction_source_cid': 'QmIfrSrc',
    }

    def _cat(content_id):
        if content_id == 'QmStruct':
            return json.dumps(structure)
        if content_id == 'QmFn':
            return json.dumps(function)
        return '{}'

    monkeypatch.setattr(client, 'get', _get)
    monkeypatch.setattr(client, 'cat', _cat)

    with pytest.raises(RuntimeError, match='root_cid'):
        client.getEnhancedBom(
            'QmBom', INPUT_HOME=str(input_home), OUTPUT_HOME=str(output_home)
        )


def test_get_enhanced_bom_materializes_root_then_modules(monkeypatch, tmp_path):
    """getEnhancedBom materializes root_cid files then plant/infrastructure modules."""
    fake = MagicMock()
    client = ContentMesh(ipfsClient=fake, CATS_HOME=str(tmp_path))
    monkeypatch.setattr(client, 'ensure_bootstrap_content_store', lambda: None)

    input_home = tmp_path / 'input'
    output_home = tmp_path / 'output'
    input_home.mkdir()
    output_home.mkdir()

    bom = {'invoice_cid': 'QmInv', 'log_cid': None, 'init_data_cid': 'QmData'}
    invoice = {'order_cid': 'QmOrder'}
    order = {
        'structure_cid': 'QmStruct',
        'structure_filepath': 'structure',
        'function_cid': 'QmFn',
        'invoice_cid': 'QmInv2',
    }
    structure = {
        'root_cid': 'QmRoot',
        'plant_cid': 'QmPlant',
        'infrastructure_cid': 'QmInfra',
    }
    function = {
        'process_cid': 'QmProcBind',
        'infrafunction_cid': 'QmIfrBind',
        'process_source_cid': 'QmProcSrc',
        'infrafunction_source_cid': 'QmIfrSrc',
    }
    gets = []

    def _get(content_id, filepath, output=None):
        gets.append((content_id, filepath, output))
        dest_root = Path(output or tmp_path)
        path = dest_root / filepath
        path.parent.mkdir(parents=True, exist_ok=True)
        if filepath == 'bom.json':
            path.write_text(json.dumps(bom))
        elif filepath == 'invoice.json':
            path.write_text(json.dumps(invoice))
        elif filepath == 'order.json':
            path.write_text(json.dumps(order))
        elif filepath == 'structure-root':
            path.mkdir(parents=True, exist_ok=True)
            (path / 'main.tf').write_text('from-order-root\n')
            (path / 'outputs.tf').write_text('out\n')
            (path / '.terraform.lock.hcl').write_text('lock\n')
        elif filepath.endswith('/plant'):
            path.mkdir(parents=True, exist_ok=True)
            (path / 'main.tf').write_text('plant\n')
        elif filepath.endswith('/infrastructure'):
            path.mkdir(parents=True, exist_ok=True)
            (path / 'main.tf').write_text('infra\n')
        elif filepath.endswith('function/process'):
            path.mkdir(parents=True, exist_ok=True)
            (path / '__init__.py').write_text('# process\n')
        elif filepath.endswith('function/infrafunction'):
            path.mkdir(parents=True, exist_ok=True)
            (path / '__init__.py').write_text('# ifr\n')
        return filepath

    def _cat(content_id):
        if content_id == 'QmStruct':
            return json.dumps(structure)
        if content_id == 'QmFn':
            return json.dumps(function)
        return '{}'

    monkeypatch.setattr(client, 'get', _get)
    monkeypatch.setattr(client, 'cat', _cat)

    # Pre-existing state must survive root materialize.
    structure_home = input_home / 'structure'
    structure_home.mkdir()
    (structure_home / 'terraform.tfstate').write_text('state')

    enhanced, _ = client.getEnhancedBom(
        'QmBom', INPUT_HOME=str(input_home), OUTPUT_HOME=str(output_home)
    )
    assert enhanced['order']['structure_filepath'] == 'structure'
    assert (structure_home / 'main.tf').read_text() == 'from-order-root\n'
    assert (structure_home / 'terraform.tfstate').read_text() == 'state'
    assert (structure_home / 'plant' / 'main.tf').read_text() == 'plant\n'
    assert (structure_home / 'infrastructure' / 'main.tf').read_text() == 'infra\n'
    assert (input_home / 'function' / 'process' / '__init__.py').is_file()
    assert (input_home / 'function' / 'infrafunction' / '__init__.py').is_file()

    # Root fetch before plant/infra module fetches.
    module_gets = [(c, f) for c, f, _ in gets if c in ('QmRoot', 'QmPlant', 'QmInfra')]
    assert module_gets[0] == ('QmRoot', 'structure-root')
    assert ('QmPlant', 'structure/plant') in module_gets
    assert ('QmInfra', 'structure/infrastructure') in module_gets
    assert module_gets.index(('QmRoot', 'structure-root')) < module_gets.index(
        ('QmPlant', 'structure/plant')
    )


def test_get_enhanced_bom_materializes_named_input(monkeypatch, tmp_path):
    """A named input lands under data/inputs/<name> and does not write its sibling."""
    fake = MagicMock()
    client = ContentMesh(ipfsClient=fake, CATS_HOME=str(tmp_path))
    monkeypatch.setattr(client, 'ensure_bootstrap_content_store', lambda: None)

    input_home = tmp_path / 'inputs'
    output_home = tmp_path / 'output'
    input_home.mkdir()
    output_home.mkdir()
    (input_home / 'iris' / 'structure').mkdir(parents=True)

    bom = {'invoice_cid': 'QmInv', 'log_cid': None, 'init_data_cid': 'QmData'}
    invoice = {'order_cid': 'QmOrder'}
    order = {
        'structure_cid': 'QmStruct',
        'structure_filepath': 'spacecraft/structure',
        'function_cid': 'QmFn',
        'invoice_cid': 'QmInv2',
    }
    structure = {
        'root_cid': 'QmRoot',
        'plant_cid': 'QmPlant',
        'infrastructure_cid': 'QmInfra',
    }
    function = {
        'process_cid': 'QmProcBind',
        'infrafunction_cid': 'QmIfrBind',
        'process_source_cid': 'QmProcSrc',
        'infrafunction_source_cid': 'QmIfrSrc',
    }

    def _get(content_id, filepath, output=None):
        dest_root = Path(output or tmp_path)
        path = dest_root / filepath
        path.parent.mkdir(parents=True, exist_ok=True)
        if filepath == 'bom.json':
            path.write_text(json.dumps(bom))
        elif filepath == 'invoice.json':
            path.write_text(json.dumps(invoice))
        elif filepath == 'order.json':
            path.write_text(json.dumps(order))
        elif filepath == 'structure-root':
            path.mkdir(parents=True, exist_ok=True)
            (path / 'main.tf').write_text('from-order-root\n')
            (path / 'outputs.tf').write_text('out\n')
            (path / '.terraform.lock.hcl').write_text('lock\n')
        elif filepath.endswith('/plant'):
            path.mkdir(parents=True, exist_ok=True)
            (path / 'main.tf').write_text('plant\n')
        elif filepath.endswith('/infrastructure'):
            path.mkdir(parents=True, exist_ok=True)
            (path / 'main.tf').write_text('infra\n')
        elif filepath.endswith('function/process'):
            path.mkdir(parents=True, exist_ok=True)
            (path / '__init__.py').write_text('# process\n')
        elif filepath.endswith('function/infrafunction'):
            path.mkdir(parents=True, exist_ok=True)
            (path / '__init__.py').write_text('# ifr\n')
        return filepath

    def _cat(content_id):
        if content_id == 'QmStruct':
            return json.dumps(structure)
        if content_id == 'QmFn':
            return json.dumps(function)
        return '{}'

    monkeypatch.setattr(client, 'get', _get)
    monkeypatch.setattr(client, 'cat', _cat)

    client.getEnhancedBom(
        'QmBom', INPUT_HOME=str(input_home), OUTPUT_HOME=str(output_home)
    )
    spacecraft = input_home / 'spacecraft'
    assert (spacecraft / 'structure' / 'main.tf').read_text() == 'from-order-root\n'
    assert (spacecraft / 'function' / 'process' / '__init__.py').is_file()
    assert not (input_home / 'iris' / 'function').exists()
    assert not (input_home / 'function').exists()
    assert (input_home / 'iris' / 'structure').is_dir()
    assert not (input_home / 'iris' / 'structure' / 'main.tf').exists()

