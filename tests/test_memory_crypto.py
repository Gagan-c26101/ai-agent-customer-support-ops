import pytest
from types import SimpleNamespace

from app.tools.memory_crypto import decrypt_memory_value, encrypt_memory_value


@pytest.mark.asyncio
async def test_local_test_envelope_encryption_round_trip_and_aad_binding():
    encrypted = await encrypt_memory_value("English", "tenant-a", "cus_1", "preferred_language")
    assert encrypted["encrypted_value"] != "English"
    row = SimpleNamespace(
        tenant_id="tenant-a", customer_id="cus_1", memory_key="preferred_language",
        encrypted_value=encrypted["encrypted_value"], encrypted_data_key=encrypted["encrypted_data_key"],
        encryption_nonce=encrypted["encryption_nonce"], encryption_key_id=encrypted["encryption_key_id"],
    )
    assert await decrypt_memory_value(row) == "English"
    row.customer_id = "cus_2"
    with pytest.raises(Exception):
        await decrypt_memory_value(row)
