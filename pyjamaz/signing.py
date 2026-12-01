from dataclasses import dataclass, field
from functools import lru_cache
from typing import Type, TypeVar

import ed25519_zebra
import bandersnatch_vrfs
from bandersnatch_vrfs import RingContext
from bip39 import bip39_to_mini_secret

from jamcodec.mixins import Serializable
from jamcodec.types import H256

from pyjamaz.graypaper_constants import valid_validator_count, VALIDATOR_COUNT

T = TypeVar('T')


@lru_cache(maxsize=8)
def _cached_ring_context(
    ring_data: bytes, public_keys: tuple[bytes, ...], ring_capacity: int,
) -> RingContext:
    # Native contexts are read-only; retain recent rings across epochs and forks.
    return bandersnatch_vrfs.RingContext(
        ring_data, list(public_keys), ring_capacity=ring_capacity,
    )


def jam_ring_context(ring_data: bytes, public_keys: list[bytes]) -> RingContext:
    """GP-0.8.1-section:G | Preserve the profile's draft-35 proof domain.

    The native library pads to the profile capacity for dynamic validator sets.
    An invalid validator key occupies its original position as padding and only
    valid supplied public keys can be used to sign.
    """
    keys = tuple(bytes(key) for key in public_keys)
    if not valid_validator_count(len(keys)) or any(len(key) != 32 for key in keys):
        raise ValueError("invalid JAM validator ring")
    return _cached_ring_context(bytes(ring_data), keys, VALIDATOR_COUNT)


class Keypair:

    private_key: bytes
    public_key: bytes

    @classmethod
    def from_seed(cls, seed: bytes) -> 'Keypair':
        raise NotImplementedError

    @classmethod
    def from_mnemonic(cls: Type[T], mnemonic: str) -> T:
        """
        Create a Keypair from given mnemonic

        Parameters
        ----------
        mnemonic: string containing 12 or 24 word mnemonic

        Returns
        -------
        Ed25519Keypair
        """
        seed_array = bip39_to_mini_secret(mnemonic, "", 'en')
        return cls.from_seed(bytearray(seed_array))

    @classmethod
    def from_public_key(cls: Type[T], public_key: bytes) -> T:
        return cls(private_key=bytes(32), public_key=bytes(public_key))

    @classmethod
    def from_private_key(cls: Type[T], private_key: bytes) -> T:
        raise NotImplementedError

    def sign(self, data: bytes) -> bytes:
        raise NotImplementedError

    def verify(self, data: bytes, signature: bytes) -> bool:
        raise NotImplementedError


@dataclass
class BandersnatchKeypair(Serializable, Keypair):
    private_key: bytes = field(metadata={'codec': H256})
    public_key: bytes = field(metadata={'codec': H256})

    @classmethod
    def from_seed(cls: Type[T], seed: bytes) -> T:
        """
        Derive a Bandersnatch keypair from a 32-byte draft-35 seed.

        Parameters
        ----------
        seed: bytes
            Exactly 32 bytes of seed material.

        Returns
        -------
        BandersnatchKeypair
        """
        private_key = bandersnatch_vrfs.secret_from_seed(seed)
        public_key = bandersnatch_vrfs.public_from_secret(private_key)
        return cls(private_key=private_key, public_key=public_key)

    @classmethod
    def from_public_key(cls: Type[T], public_key: bytes) -> T:
        return cls(private_key=bytes(32), public_key=public_key)

    def vrf_output(self, vrf_input: bytes) -> bytes:
        """Compute the 32-byte draft-35 VRF output hash for the input."""
        return bandersnatch_vrfs.vrf_output(self.private_key, vrf_input)

    def thin_vrf_sign(self, vrf_input: bytes, aux_data: bytes) -> bytes:
        """Return the 96-byte draft-35 Thin VRF signature over the input and auxiliary data."""
        return bandersnatch_vrfs.thin_vrf_sign(self.private_key, vrf_input, aux_data)

    def thin_vrf_verify(self, vrf_input: bytes, aux_data: bytes, signature: bytes) -> bytes:
        """Verify a Thin VRF signature and return its 32-byte VRF output hash.

        Raises `ValueError` if the signature or public key is malformed or the
        signature fails verification for the given input and auxiliary data.
        """
        return bandersnatch_vrfs.thin_vrf_verify(
            bytes(self.public_key),
            vrf_input,
            aux_data,
            bytes(signature)
        )


@dataclass
class Ed25519Keypair(Serializable, Keypair):
    """
    Allows generation of Keypairs from a variety of input combination, such as a public/private key combination,
    mnemonic or URI containing soft and hard derivation paths. With these Keypairs data can be signed and verified

    Parameters
    ----------
    private_key
    public_key
    """
    private_key: bytes = field(metadata={'codec': H256})
    public_key: bytes = field(metadata={'codec': H256})

    @classmethod
    def from_seed(cls: Type[T], seed: bytes) -> T:
        """
        Creates a Keypair from seed bytes.

        Parameters
        ----------
        seed

        Returns
        -------
        Ed25519Keypair
        """
        private_key, public_key = ed25519_zebra.ed_from_seed(seed)
        return cls(private_key=private_key, public_key=public_key)

    @classmethod
    def from_private_key(cls: Type[T], private_key: bytes) -> T:
        public_key = ed25519_zebra.ed_public_from_secret(private_key)
        return cls(private_key=private_key, public_key=public_key)

    def sign(self, data: bytes) -> bytes:
        """
        Creates a signature for given data

        Parameters
        ----------
        data

        Returns
        -------
        bytes
        """
        # if self.private_key == bytes(32):
        #     raise ValueError("Cannot sign, private key is not set")

        return ed25519_zebra.ed_sign(self.private_key, data)

    def verify(self, data: bytes, signature: bytes) -> bool:
        """
        Verifies data with specified signature

        Parameters
        ----------
        data
        signature

        Returns
        -------
        bool
        """
        return ed25519_zebra.ed_verify(signature, data, self.public_key)
