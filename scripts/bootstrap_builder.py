import asyncio
import logging
import os
from secrets import token_bytes
from typing import List

from jamcodec.base import JamBytes
from jamcodec.types import U16, VarInt64

from pyjamaz.hashing import blake2b_256_hash
from pyjamaz.logger import setup_logging
from pyjamaz.models.builder import BOOTSTRAP_SERVICE_REGISTRY_KEY, CreateServiceInstruction, Instruction, ServiceRegistry
from pyjamaz.models.common import RefinementContext, WorkPackage, WorkItem, WorkItemExtrinsic, Preimage
from pyjamaz.rpc.ws_client import WebsocketClient

JAM_RPC_SERVER = os.getenv('JAM_RPC_SERVER', "ws://127.0.0.1:19800")


async def get_service_registry(client) -> ServiceRegistry:
    best_block = await client.bestBlock()
    block_hash = best_block["header_hash"]
    services_registry = await client.serviceValue(block_hash, 0, BOOTSTRAP_SERVICE_REGISTRY_KEY)

    return ServiceRegistry.from_jam_bytes(JamBytes(services_registry))


async def create_empty_workpackage(client: WebsocketClient) -> WorkPackage:
    best_block = await client.bestBlock()
    block_hash = best_block["header_hash"]
    block_timeslot = best_block["slot"]

    state_root = await client.stateRoot(block_hash)
    beefy_root = await client.beefyRoot(block_hash)

    context = RefinementContext(
        anchor=block_hash,
        anchor_slot=block_timeslot,
        state_root=state_root,
        beefy_root=beefy_root,
        lookup_anchor=block_hash,
        lookup_anchor_slot=block_timeslot,
        lookup_anchor_state_root=state_root,
        prerequisites=[]
    )

    work_package = WorkPackage(
        authorization=b'',
        auth_code_host=0,
        auth_code_hash=bytes.fromhex('f8d86b97d65319a078e5840f1614c296a5254217794dcc910e72ca174e3c2e86'),
        authorizer_config=b'',
        context=context,
        items=[]
    )

    return work_package

async def create_bootservice_workpackage(
        client: WebsocketClient, instruction: CreateServiceInstruction, extrinsic: List[bytes],
) -> WorkPackage:
    work_package = await create_empty_workpackage(client)
    service_account = await client.serviceData(work_package.context.anchor, 0)
    if service_account is None:
        raise RuntimeError("Bootstrap service is absent at the work package anchor")
    # The bootstrap payload contains one instruction followed by a unique 32-byte salt.
    payload = (
        VarInt64.encode(1).to_bytes()
        + Instruction(CreateService=instruction).to_jam_bytes().to_bytes()
        + token_bytes(32)
    )
    work_package.items.append(
            WorkItem(
                accumulate_gas_limit=10000000,
                code_hash=service_account.code_hash,
                export_count=0,
                extrinsic=[WorkItemExtrinsic.from_blob(e) for e in extrinsic],
                import_segments=[],
                payload=payload,
                refine_gas_limit=1000000000,
                service=0
            )
    )

    return work_package

async def main():
    setup_logging(logging.INFO)

    try:
        async with WebsocketClient(JAM_RPC_SERVER) as client:
            # Init vars
            bootstrap_service_id = 0
            registration = "test123"

            # Write to a binary file
            with open("test_service.pvm", "rb") as f:
                new_service_preimage = f.read()

            preimage = Preimage.extract(new_service_preimage)

            create_instruction = CreateServiceInstruction(
                code_hash=blake2b_256_hash(new_service_preimage),
                code_len=len(new_service_preimage),
                endowment=100000,
                memo=bytes(128),
                min_item_gas=1000000,
                min_memo_gas=1000000,
                registration=registration.encode(),
            )

            extrinsic = [bytes(100), bytes(200), bytes(300)]

            work_package = await create_bootservice_workpackage(client, create_instruction, extrinsic)

            logging.info(f"Creating service '{preimage.program_name}'...")
            await client.submitWorkPackage(0, work_package, extrinsic)

            # Bootstrap storage variant 2 indexes instruction results by package and item.
            result_key = b'\x02' + work_package.hash() + U16.encode(0).to_bytes()
            new_service = await client.subscribeServiceValue(bootstrap_service_id, result_key)
            async for data in new_service:
                logging.info("Waiting for new service ID ...")
                if data:
                    # One result, Ok, ServiceId(u32).
                    if len(data) != 7 or not data.startswith(b'\x01\x00\x01'):
                        raise RuntimeError(f"Bootstrap service creation failed ({data.hex()})")
                    new_service_id = int.from_bytes(data[3:], byteorder='little')
                    logging.info('Created service %d', new_service_id)
                    break

            # Provide preimage
            await client.submitPreimage(new_service_id, new_service_preimage)

            sub_request = await client.subscribeServiceRequest(new_service_id, blake2b_256_hash(new_service_preimage), len(new_service_preimage))
            async for data in sub_request:
                logging.info(f"Waiting for preimage ... {data}")
                if len(data) == 1:
                    break

            # service_registry = await get_service_registry(client)

            work_package = await create_empty_workpackage(client)
            work_package.items.append(
                WorkItem(
                    accumulate_gas_limit=10000000,
                    code_hash=blake2b_256_hash(new_service_preimage),
                    # code_hash=service_registry.services[0][1].code_hash,
                    export_count=0,
                    extrinsic=[],
                    import_segments=[],
                    payload=b'Testing 1, 2, 3',
                    refine_gas_limit=5000000000,
                    service=new_service_id
                    # service=service_registry.services[0][1].id
                )
            )
            logging.info('Submitting work package for new service...')
            await client.submitWorkPackage(0, work_package, [])

            last_value = await client.subscribeServiceValue(new_service_id, b'last')
            logging.info("Waiting for new last value ...")
            async for data in last_value:
                if data:
                    logging.info(f'Last value = {data}')
                    break

            logging.info('✅ Done!')
    except ConnectionRefusedError:
        logging.error(f'⚠️ Cannot connect to PyJAMaz RPC server @ {JAM_RPC_SERVER}')


if __name__ == "__main__":
    asyncio.run(main())
