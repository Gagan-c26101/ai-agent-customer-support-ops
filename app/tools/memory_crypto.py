"""Envelope encryption for customer memory values.

Production uses AWS KMS GenerateDataKey/Decrypt. Development uses an explicitly
configured local AES-256 key. Test mode has a deterministic test-only key.
"""
import asyncio
import base64
import hashlib
import secrets

import boto3
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value.encode("ascii"))


def _aad(tenant_id: str, customer_id: str, memory_key: str) -> bytes:
    return f"agentops-memory:v1:{tenant_id}:{customer_id}:{memory_key}".encode("utf-8")


async def encrypt_memory_value(value: str, tenant_id: str, customer_id: str, memory_key: str) -> dict:
    aad = _aad(tenant_id, customer_id, memory_key)
    nonce = secrets.token_bytes(12)
    if settings.memory_kms_key_id:
        def generate():
            client = boto3.client("kms", region_name=settings.aws_region)
            return client.generate_data_key(
                KeyId=settings.memory_kms_key_id,
                KeySpec="AES_256",
                EncryptionContext={"tenant_id": tenant_id, "customer_id": customer_id, "memory_key": memory_key},
            )
        result = await asyncio.to_thread(generate)
        ciphertext = AESGCM(result["Plaintext"]).encrypt(nonce, value.encode("utf-8"), aad)
        return {
            "encrypted_value": _b64(ciphertext),
            "encrypted_data_key": _b64(result["CiphertextBlob"]),
            "encryption_nonce": _b64(nonce),
            "encryption_key_id": result.get("KeyId", settings.memory_kms_key_id),
        }

    if settings.app_env.lower() == "test":
        master_key = hashlib.sha256(b"agentops-test-only-memory-key-do-not-deploy").digest()
        key_id = "test-only-v1"
    elif settings.app_env.lower() in {"development", "dev", "local"} and settings.memory_local_encryption_key:
        try:
            master_key = _unb64(settings.memory_local_encryption_key)
        except Exception as exc:
            raise RuntimeError("MEMORY_LOCAL_ENCRYPTION_KEY must be URL-safe base64") from exc
        if len(master_key) != 32:
            raise RuntimeError("MEMORY_LOCAL_ENCRYPTION_KEY must decode to exactly 32 bytes")
        key_id = "local-configured-v1"
    else:
        raise RuntimeError("Configure MEMORY_KMS_KEY_ID for production or MEMORY_LOCAL_ENCRYPTION_KEY for local development")

    ciphertext = AESGCM(master_key).encrypt(nonce, value.encode("utf-8"), aad)
    return {
        "encrypted_value": _b64(ciphertext),
        "encrypted_data_key": None,
        "encryption_nonce": _b64(nonce),
        "encryption_key_id": key_id,
    }


async def decrypt_memory_value(row) -> str:
    aad = _aad(row.tenant_id, row.customer_id, row.memory_key)
    nonce = _unb64(row.encryption_nonce)
    ciphertext = _unb64(row.encrypted_value)
    if row.encryption_key_id == "test-only-v1":
        key = hashlib.sha256(b"agentops-test-only-memory-key-do-not-deploy").digest()
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
    elif row.encryption_key_id == "local-configured-v1":
        if not settings.memory_local_encryption_key:
            raise RuntimeError("MEMORY_LOCAL_ENCRYPTION_KEY is required to decrypt existing local memories")
        key = _unb64(settings.memory_local_encryption_key)
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
    else:
        def decrypt_key():
            client = boto3.client("kms", region_name=settings.aws_region)
            return client.decrypt(
                KeyId=row.encryption_key_id,
                CiphertextBlob=_unb64(row.encrypted_data_key),
                EncryptionContext={"tenant_id": row.tenant_id, "customer_id": row.customer_id, "memory_key": row.memory_key},
            )["Plaintext"]
        data_key = await asyncio.to_thread(decrypt_key)
        plaintext = AESGCM(data_key).decrypt(nonce, ciphertext, aad)
    return plaintext.decode("utf-8")
