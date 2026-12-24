from __future__ import annotations

from .backend_base import SignatureBackend
from .errors import BackendUnavailableError, KeyStoreError

try:
    import oqs
except ImportError:  # pragma: no cover - depends on local environment
    oqs = None


ML_DSA_44_PUBLIC_KEY_BYTES = 1312  # FIPS 204
ML_DSA_44_PRIVATE_KEY_BYTES = 2560


class OqsMlDsa44Backend(SignatureBackend):
    algorithm_name = 'ML-DSA-44'

    def __init__(self) -> None:
        if oqs is None:
            raise BackendUnavailableError(
                'Python package "oqs" is required for ML-DSA-44 signing and verification.'
            )

        enabled = set(oqs.get_enabled_sig_mechanisms())
        if self.algorithm_name not in enabled:
            raise BackendUnavailableError(
                f'{self.algorithm_name} is not enabled in the installed liboqs build.'
            )

    def sign(self, private_key: bytes, message: bytes) -> bytes:
        with oqs.Signature(self.algorithm_name, secret_key=private_key) as signer:
            return signer.sign(message)

    def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool:
        # Older liboqs-python versions pass a short key to C without checking it.
        if len(public_key) != ML_DSA_44_PUBLIC_KEY_BYTES:
            raise KeyStoreError(
                f'ML-DSA-44 public key must be {ML_DSA_44_PUBLIC_KEY_BYTES} bytes, got {len(public_key)}.'
            )
        with oqs.Signature(self.algorithm_name) as verifier:
            return verifier.verify(message, signature, public_key)
