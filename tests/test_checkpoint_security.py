import base64
import json

import pytest
from cryptography.exceptions import InvalidTag

from app.core.checkpoint_security import build_checkpoint_serializer


def encoded_key(byte: int) -> str:
    return base64.b64encode(bytes([byte]) * 32).decode("ascii")


def test_checkpoint_serializer_encrypts_and_round_trips_state():
    serializer = build_checkpoint_serializer(
        json.dumps({"key-1": encoded_key(1)}), "key-1", "development"
    )
    kind, ciphertext = serializer.dumps_typed({"customer_message": "private checkpoint data"})
    assert kind.endswith("+aesgcm-v1:key-1")
    assert b"private checkpoint data" not in ciphertext
    assert serializer.loads_typed((kind, ciphertext)) == {
        "customer_message": "private checkpoint data"
    }


def test_checkpoint_keyring_can_decrypt_previous_key_during_rotation():
    old_serializer = build_checkpoint_serializer(
        json.dumps({"old": encoded_key(2)}), "old", "development"
    )
    kind, ciphertext = old_serializer.dumps_typed({"status": "paused"})
    rotated_serializer = build_checkpoint_serializer(
        json.dumps({"old": encoded_key(2), "new": encoded_key(3)}),
        "new",
        "development",
    )
    assert rotated_serializer.loads_typed((kind, ciphertext)) == {"status": "paused"}
    new_kind, _ = rotated_serializer.dumps_typed({"status": "resumed"})
    assert new_kind.endswith("+aesgcm-v1:new")


def test_checkpoint_cipher_rejects_tampered_ciphertext():
    serializer = build_checkpoint_serializer(
        json.dumps({"key-1": encoded_key(4)}), "key-1", "development"
    )
    kind, ciphertext = serializer.dumps_typed({"secret": "value"})
    tampered = ciphertext[:-1] + bytes([ciphertext[-1] ^ 1])
    with pytest.raises(InvalidTag):
        serializer.loads_typed((kind, tampered))


def test_production_requires_checkpoint_encryption_keyring():
    with pytest.raises(RuntimeError, match="required in production"):
        build_checkpoint_serializer("", "v1", "production")


def test_development_can_run_without_checkpoint_encryption():
    assert build_checkpoint_serializer("", "v1", "development") is None


@pytest.mark.parametrize("keyring", [
    "not-json",
    json.dumps({"v1": "not-base64!"}),
    json.dumps({"v1": base64.b64encode(b"short").decode("ascii")}),
])
def test_invalid_checkpoint_keyrings_are_rejected(keyring):
    with pytest.raises(ValueError):
        build_checkpoint_serializer(keyring, "v1", "development")


def test_active_key_id_must_exist():
    with pytest.raises(ValueError, match="Active checkpoint encryption key ID"):
        build_checkpoint_serializer(json.dumps({"old": encoded_key(5)}), "new", "development")
