"""Adapter factory: build the right LMSAdapter for a stored connection."""

from apps.lms.adapter import LMSAdapter, LMSProviderError
from apps.lms.crypto import decrypt_token
from apps.lms.models import LmsConnection
from apps.lms.providers import get_provider


def adapter_for_connection(connection: LmsConnection) -> LMSAdapter:
    """Return a provider adapter bound to ``connection``.

    Credentials are decrypted server-side only here; the plaintext
    never leaves this call. ``token`` providers get the decrypted
    bearer token; ``oauth2`` providers get the decrypted JSON token
    bundle (the adapter refreshes it as needed). Raises
    ``LMSProviderError`` for unknown providers and
    ``LMSCredentialError`` when the stored credential cannot be
    decrypted.
    """
    try:
        spec = get_provider(connection.provider)
    except KeyError:
        raise LMSProviderError(f"Unsupported LMS provider '{connection.provider}'.") from None
    credential: str | None = None
    if spec.credential in ("token", "oauth2"):
        if not connection.credentials_encrypted:
            raise LMSProviderError(f"{spec.name} connection has no stored credential.")
        credential = decrypt_token(connection.credentials_encrypted)
    return spec.build_adapter(
        connection_id=str(connection.pk),
        base_url=connection.base_url,
        credential=credential,
        connection=connection,
    )
