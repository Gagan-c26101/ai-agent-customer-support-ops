import base64
import json
import os
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from langgraph.checkpoint.serde.base import CipherProtocol
from langgraph.checkpoint.serde.encrypted import EncryptedSerializer
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer


class AesGcmKeyringCipher(CipherProtocol):
    """AES-256-GCM checkpoint cipher with key IDs for controlled rotation."""

    def __init__(self, keys: dict[str, bytes], active_key_id: str):
        if active_key_id not in keys:
            raise ValueError("Active checkpoint encryption key ID is not configured")
        self._keys = keys
        self._active_key_id = active_key_id

    def encrypt(self, plaintext: bytes) -> tuple[str, bytes]:
        nonce = os.urandom(12)
        ciphertext = AESGCM(self._keys[self._active_key_id]).encrypt(nonce, plaintext, None)
        return f"aesgcm-v1:{self._active_key_id}", nonce + ciphertext

    def decrypt(self, ciphername: str, ciphertext: bytes) -> bytes:
        algorithm, separator, key_id = ciphername.partition(":")
        if algorithm != "aesgcm-v1" or not separator or key_id not in self._keys:
            raise ValueError("Unsupported checkpoint encryption algorithm or key ID")
        if len(ciphertext) < 12 + 16:
            raise ValueError("Checkpoint ciphertext is truncated")
        nonce, encrypted = ciphertext[:12], ciphertext[12:]
        return AESGCM(self._keys[key_id]).decrypt(nonce, encrypted, None)


def build_checkpoint_serializer(
    keyring_json: str,
    active_key_id: str,
    app_env: str,
) -> EncryptedSerializer | None:
    """Build an encrypted serializer; production refuses to start without keys."""
    if not keyring_json:
        if app_env.lower() in {"production", "prod"}:
            raise RuntimeError("Checkpoint encryption keyring is required in production")
        return None

    try:
        encoded_keys: Any = json.loads(keyring_json)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Checkpoint encryption keyring must be valid JSON") from exc
    if not isinstance(encoded_keys, dict) or not encoded_keys:
        raise ValueError("Checkpoint encryption keyring must be a non-empty JSON object")

    keys: dict[str, bytes] = {}
    for key_id, encoded_key in encoded_keys.items():
        if not isinstance(key_id, str) or not key_id or not isinstance(encoded_key, str):
            raise ValueError("Checkpoint keyring entries must map non-empty IDs to base64 strings")
        try:
            key = base64.b64decode(encoded_key, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Checkpoint key '{key_id}' is not valid base64") from exc
        if len(key) != 32:
            raise ValueError(f"Checkpoint key '{key_id}' must decode to exactly 32 bytes")
        keys[key_id] = key

    cipher = AesGcmKeyringCipher(keys, active_key_id)
    return EncryptedSerializer(cipher, serde=JsonPlusSerializer())
