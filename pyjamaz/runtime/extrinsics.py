import logging
from typing import Dict, List, Optional, Sequence

from bandersnatch_vrfs import RingContext, vrf_output

from pyjamaz.graypaper_constants import ticket_entries, EPOCH_TIMESLOTS, TICKET_SUBMISSION_END_SLOT, \
    MAXIMUM_EXTRINSIC_TICKETS, MAXIMUM_EXTRINSIC_PREIMAGES, MAXIMUM_EXTRINSIC_PREIMAGE_BYTES
from pyjamaz.hashing import blake2b_256_hash
from pyjamaz.models.block import TicketEnvelope, Assurance, Preimage
from pyjamaz.models.common import TicketBody, WorkPackage, Guarantee
from pyjamaz.models.state import ServicesState
from pyjamaz.models.stf_output import SafroleErrorCode
from pyjamaz.signing import BandersnatchKeypair, jam_ring_context
from pyjamaz.utils import vrf_input_ticket_seal, format_hash


class BlockExtrinsicCollector:

    def __init__(self, ring_data: bytes):
        self.tickets_queue: Dict[bytes, TicketEnvelope] = {}
        self.own_tickets_next: List[bytes] = []
        self.own_tickets_current: List[bytes] = []
        self.guarentees_queue: Dict[bytes, Guarantee] = {}
        self.assurances_queue: Dict[tuple[bytes, int], Assurance] = {}
        self.preimage_queue: List[Preimage] = []
        self.ring_data = ring_data

    def create_ticket_body(
            self, ticket_data: TicketEnvelope, ring_context: RingContext, entropy: bytes,
            *, validator_count: int,
    ) -> TicketBody:
        # GP-0.8.0-eq:6.30: use the pending set before ring padding.
        if not 0 <= ticket_data.attempt < ticket_entries(validator_count):
            raise ValueError(SafroleErrorCode.bad_ticket_attempt)

        vrf_input_data = ticket_data.generate_vrf_input(entropy)

        aux_data = b''

        try:
            logging.DEBUG and logging.debug(f'Validating ticket with entropy {entropy.hex()}')
            ring_vrf_output = ring_context.ring_vrf_verify(vrf_input_data, aux_data, bytes(ticket_data.signature))

        except ValueError as e:
            raise ValueError(SafroleErrorCode.bad_ticket_proof)

        return TicketBody(id=ring_vrf_output, attempt=ticket_data.attempt)

    def add_ticket(self, ticket_data: TicketEnvelope, ring_public_keys: List[bytes], entropy: bytes):
        ring_context = jam_ring_context(self.ring_data, ring_public_keys)
        ticket_body = self.create_ticket_body(
            ticket_data, ring_context, entropy, validator_count=len(ring_public_keys),
        )
        self.tickets_queue[ticket_body.id] = ticket_data

    def can_add_own_ticket(self, timeslot: int, *, validator_count: int) -> bool:
        return (
            len(self.own_tickets_next) < ticket_entries(validator_count)
            and timeslot % EPOCH_TIMESLOTS < TICKET_SUBMISSION_END_SLOT
        )

    def add_own_ticket(
            self, ring_context: RingContext, entropy: bytes, keypair: BandersnatchKeypair, author_index: int,
            *, validator_count: int,
    ):

        if len(self.own_tickets_next) >= ticket_entries(validator_count):
            raise ValueError("Too many tickets")

        attempt = len(self.own_tickets_next)

        # GP-0.8.0-eq:6.32
        vrf_input_data = vrf_input_ticket_seal(entropy, attempt)
        aux_data = b''

        signature = ring_context.ring_vrf_sign(author_index, keypair.private_key, vrf_input_data, aux_data)

        ticket = TicketEnvelope(
            attempt=attempt,
            signature=signature
        )

        ticket_id = vrf_output(keypair.private_key, vrf_input_data)

        logging.info(f'🎫 Generated ticket: {format_hash(ticket_id)}')
        logging.DEBUG and logging.debug(f'Generated ticket: id = {format_hash(ticket_id)} with entropy {format_hash(entropy)}')

        self.tickets_queue[ticket_id] = ticket
        self.own_tickets_next.append(ticket_id)

    def collect_tickets(
            self, ticket_accumulator: Sequence[TicketBody] = (), *, submission_allowed: bool = True,
    ) -> List[TicketEnvelope]:
        """
        Collect tickets to include in a block

        Returns
        -------
        List[TicketEnvelope]
        """

        # GP-0.8.0-eq:6.31,6.33-6.35: respect the cutoff and retain only
        # new tickets which survive the lowest-E accumulator selection.
        if not submission_allowed:
            return []

        accumulator_ids = {ticket.id for ticket in ticket_accumulator}
        winning_ids = set(sorted(accumulator_ids | self.tickets_queue.keys())[:EPOCH_TIMESLOTS])
        for ticket_id in list(self.tickets_queue):
            if ticket_id in accumulator_ids or ticket_id not in winning_ids:
                self.tickets_queue.pop(ticket_id)

        collected_tickets = sorted(self.tickets_queue.items())[:MAXIMUM_EXTRINSIC_TICKETS]

        # Remove from queue
        for key in [key for key, _ in collected_tickets]:
            self.tickets_queue.pop(key)

        return [ticket for _, ticket in collected_tickets]

    def is_own_ticket(self, ticket_id: bytes) -> bool:
        pass

    def own_ticket_count(self) -> int:
        return len(self.own_tickets_next)

    def clear_own_tickets(self):
        for ticket_id in self.own_tickets_next:
            del self.tickets_queue[ticket_id]
        self.own_tickets_next = []

    def clear_tickets(self):
        self.tickets_queue = {}
        self.own_tickets_next = []

    def process_epoch_change(self):
        self.own_tickets_current = self.own_tickets_next
        self.own_tickets_next = []
        self.tickets_queue = {}

    def add_guarantee(self, guarantee: Guarantee):
        self.guarentees_queue[guarantee.report.hash()] = guarantee

    def collect_guarantees(self) -> List[Guarantee]:
        guarentees = list(self.guarentees_queue.values())
        self.guarentees_queue = {}
        return guarentees

    def add_assurance(self, parent_hash: bytes, assurance: Assurance) -> None:
        """Keep the latest assurance for a parent and validator index."""
        self.assurances_queue[(bytes(parent_hash), assurance.validator_index)] = assurance

    def collect_assurances(self, parent_hash: bytes) -> List[Assurance]:
        """Drain the queue and return the chosen parent's assurances in validator order."""
        assurances = [
            assurance for (signing_parent, _), assurance in self.assurances_queue.items()
            if signing_parent == parent_hash
        ]
        self.assurances_queue.clear()
        return sorted(assurances, key=lambda assurance: assurance.validator_index)

    def add_preimage(self, preimage: Preimage):
        self.preimage_queue.append(preimage)
        logging.info(f"🖼️ Added preimage: {format_hash(blake2b_256_hash(preimage.blob))} for service: {preimage.requester}")

    def collect_preimages(self, service_state: ServicesState) -> List[Preimage]:
        """GP-0.8.1-eq:12.35-12.38 | Collect requested preimages in service and payload order.

        Apply both block limits to the number of entries and their raw payload bytes.
        Duplicate and individually oversized entries are discarded. Unrequested
        data and otherwise eligible overflow stay queued for a later block.
        """
        preimages = []
        pending = []
        total_bytes = 0
        previous = None
        for preimage in sorted(self.preimage_queue, key=Preimage.sort_key):
            size = preimage.length()
            if preimage == previous or size > MAXIMUM_EXTRINSIC_PREIMAGE_BYTES:
                continue
            previous = preimage

            # GP-0.8.1-eq:12.35,12.38: keep otherwise eligible overflow for a later block.
            if (len(preimages) >= MAXIMUM_EXTRINSIC_PREIMAGES
                    or total_bytes + size > MAXIMUM_EXTRINSIC_PREIMAGE_BYTES
                    or not service_state.is_preimage_needed(preimage)):
                pending.append(preimage)
                continue
            preimages.append(preimage)
            total_bytes += size

        self.preimage_queue = pending

        return preimages


class WorkpackageExtrinsicCollector:

    def __init__(self):
        self.extrinsic_data: Dict[bytes, Dict[bytes, bytes]] = {}

    def add(self, work_package: WorkPackage, extrinsics: List[bytes]):
        self.extrinsic_data[work_package.hash()] = {blake2b_256_hash(e): e for e in extrinsics}

    def get(self, work_package: WorkPackage, extrinsic_hash: bytes, extrinsic_length: int) -> Optional[bytes]:
        extrinsic = self.extrinsic_data.get(work_package.hash(), {}).get(extrinsic_hash, None)

        if extrinsic is not None and extrinsic_length == len(extrinsic):
            return extrinsic
        else:
            return None

    def clear(self, work_package: WorkPackage):
        self.extrinsic_data.pop(work_package.hash(), None)
