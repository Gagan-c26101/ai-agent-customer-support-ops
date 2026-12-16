# Customer memory encryption and migration runbook

## Production KMS configuration

1. Create an AWS KMS symmetric encryption key in the application's deployment region.
2. Configure AWS_REGION and MEMORY_KMS_KEY_ID (prefer a stable KMS alias).
3. Attach an IAM role to the API runtime with only kms:GenerateDataKey and kms:Decrypt on that key. Do not put AWS access keys in the repository or image.
4. Verify encryption and decryption in staging before enabling customer-memory scopes.
5. Protect the KMS key from deletion and retain it for the full database backup/retention window.

Each value uses a unique AES-256 data key, AES-256-GCM nonce, and authenticated associated data containing tenant ID, customer ID and memory key. The data key is wrapped by KMS and stored alongside ciphertext. Decryption uses the recorded KMS key ID. AAD prevents ciphertext from being moved between tenants, customers or memory keys without authentication failure.

## Legacy plaintext migration

Migration 0009 is deliberately non-destructive: it makes the old value column nullable and adds ciphertext fields. Existing rows remain plaintext until explicitly migrated. The service supports legacy reads only to avoid silent data loss during rollout. Before external production traffic, run the controlled job scripts.encrypt_legacy_customer_memory. It encrypts each legacy value using the row's tenant/customer/key AAD, writes ciphertext and wrapped data key, clears the plaintext in the same transaction, and audits counts only. Verify no row has a non-null legacy value before enabling customer-memory scopes.

Do not downgrade migration 0009 after encrypted rows are written: the downgrade cannot decrypt and restore ciphertext to plaintext.

## Rotation

Point MEMORY_KMS_KEY_ID at a new KMS key/alias, then run scripts.rotate_customer_memory_keys. The job uses KMS ReEncrypt to rewrap data keys without exposing plaintext or re-encrypting the AES-GCM payload. Retain old keys until rewrap and backup-retention windows are complete.

## Local development

Generate a local key with openssl rand -base64 32 and place it in an untracked .env as MEMORY_LOCAL_ENCRYPTION_KEY. Local mode is not KMS-backed and must never be used for production data. Test mode has a fixed test-only key and must never be deployed.
