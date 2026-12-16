# LangGraph checkpoint encryption

## Scope

The API now passes an AES-256-GCM serializer to `AsyncPostgresSaver` when a checkpoint keyring is configured. Every new serialized checkpoint and pending-write payload is encrypted before PostgreSQL persistence. Authentication tags are verified during reads; unsupported algorithms, unknown key IDs, truncated payloads and tampering fail closed.

The keyring is JSON mapping stable key IDs to base64-encoded 32-byte keys. The active key ID is used for new writes, while all configured IDs remain available for reads. This supports staged key rotation without making existing checkpoints unreadable.

## Configuration

Generate a key outside the repository:

```bash
openssl rand -base64 32
```

Store it in the deployment secret manager, then configure:

- `CHECKPOINT_ENCRYPTION_KEYS`: JSON object such as `{"v1":"<base64-32-byte-key>"}`
- `CHECKPOINT_ENCRYPTION_ACTIVE_KEY_ID`: `v1`

Production startup fails when the keyring is missing or malformed. Development can run without encryption, but must use synthetic data only. Never commit key material or place it in Docker image layers.

## Rotation

1. Add a new key ID and base64 key to the keyring while retaining the old key.
2. Change `CHECKPOINT_ENCRYPTION_ACTIVE_KEY_ID` to the new ID and deploy.
3. New checkpoint writes use the new key; reads can still decrypt checkpoints written with the old key.
4. Retain the old key until all checkpoints encrypted with it have expired or have been migrated using a separately tested offline procedure. Do not remove a key based only on the active key ID.

## Existing checkpoint data and limitations

Enabling the serializer does not retroactively encrypt rows already stored in PostgreSQL. LangGraph's serializer compatibility path can still read legacy unencrypted serialized entries; therefore, an existing database may contain a mixture of plaintext legacy payloads and newly encrypted payloads until a migration or retention-based cleanup is completed. Before using real customer data, inventory existing checkpoint rows, define a retention window, and either perform a tested offline re-serialization migration or securely retire legacy checkpoints after confirming no active human-review workflow depends on them.

The LangGraph PostgreSQL saver stores checkpoint metadata in separate database columns; this implementation encrypts serialized checkpoint and pending-write payloads, not arbitrary metadata columns, database logs, backups, or traffic. Use TLS, encrypted database volumes/backups, least-privilege database roles, and secret-manager access controls as additional layers.

This is an application-level encryption layer, not a certification of the deployment. Key backup, access review, restore drills, rotation operations and legacy-data migration remain release gates.
