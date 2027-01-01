"""Read ``stageLineage`` from a signed ExecutionBom, in either shape.

Named shape: each entry is a per-stage ``prov:Entity`` (``#egressData``)
that points at its bytes through ``prov:specializationOf`` and at the
activity that produced it (``#egress``) through ``prov:wasGeneratedBy``.

Positional shape (BOMs signed earlier): each entry's ``@id`` is the content
URI, and the stage follows from its place in the list.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class StageSpec:
    """Fixed identity of one stage in the named shape."""

    name: str
    entity_id: str
    activity_id: str
    source: str | None = None


# Payload chain first, in execution order; ``source`` names the prior stage.
STAGE_SPECS: tuple[StageSpec, ...] = (
    StageSpec('ingress', '#ingressData', '#ingress'),
    StageSpec('integration', '#integrationData', '#integration', 'ingress'),
    StageSpec('egress', '#egressData', '#egress', 'integration'),
    StageSpec('structure_as_executed', '#structureAsExecuted', '#reconcile'),
)
STAGE_SPEC_BY_NAME = {spec.name: spec for spec in STAGE_SPECS}
_SPEC_BY_ENTITY_ID = {spec.entity_id: spec for spec in STAGE_SPECS}


@dataclass(frozen=True)
class StageEntry:
    """One ``stageLineage`` entry with its content resolved."""

    stage: str
    entity: dict[str, Any]
    content_uri: str | None
    content_id: str | None
    activity: str | None
    derived_from: str | None
    derived_from_uri: str | None
    derived_from_content_id: str | None


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def ref_node_id(node: Any) -> str | None:
    """``@id`` of a JSON-LD node, or ``None``."""
    return _text(node.get('@id')) if isinstance(node, dict) else None


def is_named_stage(entity: Any) -> bool:
    """True when ``entity`` carries its own per-stage identity."""
    return isinstance(entity, dict) and (
        'prov:specializationOf' in entity
        or ref_node_id(entity) in _SPEC_BY_ENTITY_ID
    )


def stage_content_uri(entity: Any) -> str | None:
    """URI of the bytes behind a ``stageLineage`` entry or reference."""
    if is_named_stage(entity):
        return ref_node_id(entity.get('prov:specializationOf'))
    return ref_node_id(entity)


def stage_content_ref(entity: Any) -> dict[str, Any]:
    """``{@id, contentId}`` of the bytes behind an entry."""
    ref: dict[str, Any] = {}
    uri = stage_content_uri(entity)
    if uri:
        ref['@id'] = uri
    content_id = _text(entity.get('contentId')) if isinstance(entity, dict) else None
    if content_id:
        ref['contentId'] = content_id
    return ref


def _entry(stage: str, entity: dict[str, Any], by_id: dict[str, dict]) -> StageEntry:
    derived = entity.get('prov:wasDerivedFrom')
    derived_id = ref_node_id(derived)
    if derived_id and derived_id.startswith('#'):
        derived = by_id.get(derived_id)
    source = stage_content_ref(derived)
    own = stage_content_ref(entity)
    return StageEntry(
        stage=stage,
        entity=entity,
        content_uri=own.get('@id'),
        content_id=own.get('contentId'),
        activity=ref_node_id(entity.get('prov:wasGeneratedBy')),
        derived_from=derived_id,
        derived_from_uri=source.get('@id'),
        derived_from_content_id=source.get('contentId'),
    )


def stage_lineage(bom: dict[str, Any]) -> dict[str, StageEntry]:
    """Map stage name → ``StageEntry``, in execution order.

    Names are ``ingress``, ``integration``, ``egress``, and
    ``structure_as_executed``. Stages the BOM omits are absent. Entries in
    the positional shape take these names by list position.
    """
    lineage = bom.get('stageLineage') if isinstance(bom, dict) else None
    if not isinstance(lineage, list):
        return {}
    entities = [entity for entity in lineage if isinstance(entity, dict)]
    if not any(is_named_stage(entity) for entity in entities):
        return {
            spec.name: _entry(spec.name, entity, {})
            for spec, entity in zip(STAGE_SPECS, entities)
        }
    by_id = {
        node_id: entity
        for entity in entities
        if (node_id := ref_node_id(entity)) in _SPEC_BY_ENTITY_ID
    }
    return {
        spec.name: _entry(spec.name, by_id[spec.entity_id], by_id)
        for spec in STAGE_SPECS
        if spec.entity_id in by_id
    }
