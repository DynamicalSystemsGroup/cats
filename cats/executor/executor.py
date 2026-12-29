import json
import uuid
from datetime import datetime
from pathlib import Path

from cats.executor.function import Function
from cats.executor.structure import Structure
from cats.network.cas import content_uri, ref_id, ref_uri, set_ref


def _output_getter(outputs: dict):
    def get_output(name):
        value = outputs.get(name)
        if value is None:
            return ''
        return str(value)

    return get_output


def ports_from_handoff(structure, outputs: dict):
    """Plant port and object store from a caller map. No Terraform."""
    if not isinstance(outputs, dict) or not outputs:
        raise RuntimeError(
            'structure handoff must be a non-empty JSON object '
            'of terraform output names'
        )
    getter = _output_getter(outputs)
    plant_utils = structure.plant._load_plant_utils()
    obj_utils = structure.infraStructure._load_obj_store_module()
    plant_ctx = plant_utils.PlantContext.from_terraform_outputs(getter)
    object_store = obj_utils.ObjectStore.from_terraform_outputs(getter)
    plant = plant_utils.plant_port_from_context(plant_ctx)
    plant_snapshot = plant_ctx.snapshot(
        rebuilt=False,
        applied_structure_id=None,
    )
    return object_store, plant, plant_snapshot


def open_structure_ports(structure, order_request):
    """Apply Structure on the peer path. The one-shot path uses the handoff.

    ``apply_structure`` missing or true reconciles and heals. False never
    calls reconcile, Terraform output, or the Ray-head heal.
    """
    if order_request.get('apply_structure', True):
        plant_snapshot = structure.reconcile()
        from cats.executor.structure.ray_heal import heal_live_ray_head

        plant_ctx = structure.plant.context()
        heal_live_ray_head(
            kube_context=plant_ctx.kubeconfig_context,
            job_endpoint=plant_ctx.job_endpoint,
        )
        object_store = structure.infraStructure.obj_store_context()
        plant = structure.plant.plant_port()
    else:
        handoff = order_request.get('structure_handoff')
        if not isinstance(handoff, dict):
            raise RuntimeError(
                'structure handoff required: '
                '--structure-handoff or CATS_STRUCTURE_HANDOFF'
            )
        object_store, plant, plant_snapshot = ports_from_handoff(
            structure, handoff
        )
    transport = structure.infraStructure.transport_context()
    return object_store, plant, transport, plant_snapshot


class Executor:
    def __init__(self,
        runtime, structure, function
    ):
        self.runtime = runtime
        self.CAT_HOME = None

        self.structure: Structure = structure
        self.function: Function = function
        self.bom_json_id: str = self.runtime.bom_json_id
        self.enhanced_bom, self.bom = self.runtime.contentMesh.getEnhancedBom(
            self.bom_json_id, self.runtime.INPUT_HOME, self.runtime.OUTPUT_HOME
        )
        self.orderCID = None
        self.invoiceCID = None

        self.ingress_data_id = None
        self.integration_data_id = None
        self.egress_data_id = None

    def catStore(self):
        self.CAT_HOME = self.runtime.CAT_HOME = self.runtime.contentMesh.CAT_HOME = \
            f"""{self.runtime.JOB_HOME}/cat={datetime.utcnow().isoformat()}"""
        self.runtime.INGRESS_HOME = self.runtime.contentMesh.INGRESS_HOME = f"{self.CAT_HOME}/ingress"
        self.runtime.INTEGRATION_HOME = self.runtime.contentMesh.INTEGRATION_HOME = f"{self.CAT_HOME}/integration"
        self.runtime.EGRESS_HOME = self.runtime.contentMesh.EGRESS_HOME = f"{self.CAT_HOME}/egress"
        self.runtime.EGRESS_INPUT_DATA = self.runtime.contentMesh.EGRESS_INPUT_DATA = f"{self.runtime.EGRESS_HOME}/outputs"
        self.runtime.PROCESS_HOME = self.runtime.contentMesh.PROCESS_HOME = f"{self.CAT_HOME}/process"

        Path(self.runtime.INGRESS_HOME).mkdir(parents=True, exist_ok=True)
        Path(self.runtime.INTEGRATION_HOME).mkdir(parents=True, exist_ok=True)
        Path(self.runtime.EGRESS_HOME).mkdir(parents=True, exist_ok=True)
        Path(self.runtime.EGRESS_INPUT_DATA).mkdir(parents=True, exist_ok=True)
        Path(self.runtime.PROCESS_HOME).mkdir(parents=True, exist_ok=True)

    def execute(self, order_request):
        self.catStore()

        cats_home = self.runtime.CATS_HOME
        self.invoiceCID = ref_id(
            self.enhanced_bom, 'invoice', cats_home=cats_home
        )
        self.orderCID = ref_id(
            self.enhanced_bom['invoice'], 'order', cats_home=cats_home
        )
        object_store, plant, transport, plant_snapshot = open_structure_ports(
            self.structure, order_request
        )
        from cats.executor.run_report import (
            note_failure,
            note_finished,
            note_started,
        )

        report = order_request.get('run_emitter')
        note_started(report)
        self.function.processor.run_emitter = report
        try:
            self.ingress_data_id, self.integration_data_id, self.egress_data_id = \
                self.function.execute(
                    object_store=object_store,
                    plant=plant,
                    transport=transport,
                )
        except Exception as exc:
            note_failure(report, exc)
            raise
        finally:
            self.function.processor.run_emitter = None

        # function / structure: as-Code; structure_as_executed on the Invoice
        # records what Plant / InfraStructure actually ran.
        mesh = self.runtime.contentMesh
        function_locator = ref_uri(self.enhanced_bom['order'], 'function') or ref_id(
            self.enhanced_bom['order'], 'function', cats_home=cats_home
        )
        structure_locator = ref_uri(self.enhanced_bom['order'], 'structure') or ref_id(
            self.enhanced_bom['order'], 'structure', cats_home=cats_home
        )
        self.enhanced_bom['function'] = json.loads(mesh.cat(function_locator))
        self.enhanced_bom['structure'] = json.loads(mesh.cat(structure_locator))

        object_store_as_executed_id = mesh.put_json(object_store.snapshot())
        infrastructure_as_executed_id = mesh.put_json(
            self.structure.infraStructure.snapshot(
                object_store_as_executed_id=object_store_as_executed_id,
            )
        )
        plant_as_executed_id = mesh.put_json(plant_snapshot)
        structure_as_executed = {}
        set_ref(structure_as_executed, 'plant_as_executed', plant_as_executed_id)
        set_ref(
            structure_as_executed,
            'infrastructure_as_executed',
            infrastructure_as_executed_id,
        )
        structure_as_executed_id = mesh.put_json(structure_as_executed)
        self.enhanced_bom['log'] = {
            'plant_rebuilt': plant_snapshot['rebuilt'],
            # Non-secret object-store scratch URI for Structure-lifetime
            # correlation; durable retrieval remains integration_data (CAS).
            'object_store_result_uri': self.function.processor.object_store_result_uri,
            # Durable Entity Relationship correlators (None until promote is used).
            'durable_er_uri': self.function.processor.durable_er_uri,
            'durable_er_pointer': self.function.processor.durable_er_pointer,
        }
        # Invoice feedback (Seed deferred / #187): stage refs on Invoice until
        # Seed holds the Process replay dictionary.
        invoice = self.enhanced_bom['invoice']
        # Egress equality for link*/registry (unchanged).
        set_ref(invoice, 'data', self.function.invoice_data_id)
        # Nested stage URIs (egressed / integrated / ingressed); no flat
        # ingress_data / integration_data siblings on new Invoices.
        data_stages: dict = {}
        set_ref(data_stages, 'egressed_data', self.function.invoice_data_id)
        set_ref(data_stages, 'integrated_data', self.integration_data_id)
        set_ref(data_stages, 'ingressed_data', self.ingress_data_id)
        from cats.network.cas.invoice_stages import assert_egressed_matches_data

        assert_egressed_matches_data(
            invoice, data_stages, cats_home=cats_home
        )
        data_stages_id = mesh.put_json(data_stages)
        set_ref(invoice, 'data_stages', data_stages_id)
        set_ref(invoice, 'structure_as_executed', structure_as_executed_id)
        from cats.network.bom import attach_runtime_sbom

        attach_runtime_sbom(
            invoice,
            mesh,
            structure_as_executed=structure_as_executed,
            structure_as_executed_id=structure_as_executed_id,
            structure=self.enhanced_bom.get('structure'),
        )
        log_id = mesh.put_json(self.enhanced_bom['log'])
        set_ref(self.enhanced_bom, 'log', log_id)
        # Prefer explicit content_uri when available (set_ref already sets
        # log_uri; refresh if CAS LDP URI is resolvable).
        log_uri = content_uri(log_id)
        if log_uri:
            self.enhanced_bom['log_uri'] = log_uri

        # Process replay dictionary (CFL §4B / #187). num_partitions is the
        # count this run used, copied from the Order Process. The seed records
        # it after ingress and the Ray job; it does not choose the next run.
        # rng_seed: Process/NumPy-usable int (np.random.default_rng); also
        # Ray Data seed=-acceptable via a Plant ComputePort adapter, should a
        # stochastic step ever forward it - Process itself must not import Ray.
        n = getattr(self.function.processor, 'num_partitions', 1)
        seed_hex = uuid.uuid4().hex
        seed = {
            'seed': seed_hex,
            'rng_seed': int(seed_hex[:8], 16) & 0x7FFFFFFF,
            'num_partitions': int(n),
        }
        seed_id = mesh.put_json(seed)
        set_ref(invoice, 'seed', seed_id)

        # Invoice content id: produced here (by the Executor), not by
        # Runtime.execute() - so "Invoice CIDs are produced by the
        # Executor" holds at the class level. Backfilling order with
        # the real, already-submitted order_request['order_id'] directly
        # (as opposed to the placeholder order ref getEnhancedBom() may
        # have fetched into self.enhanced_bom['order']) is what makes the
        # Invoice point at "the original CID-ed Order" (see
        # docs/NodeProductFlow.md#2b). Assembler.accept threads this same
        # order id into the bootstrap Invoice via Runtime.initBOMcar /
        # ContentMesh.initBOMjson, so the locally materialized order.json
        # and this final Invoice's order ref are the exact same id for
        # every execution, not just a re-hash that happens to match it.
        order_id = order_request['order_id']
        set_ref(invoice, 'order', order_id)
        from cats.network.ldp.resource_store import published_abom, stamp_abom

        stamp_abom(invoice)
        invoice_id = mesh.put_json(invoice)
        # Phase 2b: publish Invoice LDP resource (URI address of record).
        from cats.network.cas import LocatorIndex
        from cats.network.ldp import InvoiceLdpStore, invoice_ldp_uri

        inv_uri = invoice_ldp_uri(invoice_id)
        InvoiceLdpStore(self.runtime.CATS_HOME).put(
            invoice_id, published_abom(invoice, inv_uri)
        )
        LocatorIndex(self.runtime.CATS_HOME).put(
            invoice_id, uri=inv_uri, media_type='application/json'
        )
        self.enhanced_bom['invoice_uri'] = inv_uri

        del self.enhanced_bom['bom_json_id']
        self.enhanced_bom.pop('init_data_cid', None)
        self.enhanced_bom.pop('init_data_uri', None)
        note_finished(order_request.get('run_emitter'))
        return self.enhanced_bom, invoice_id
