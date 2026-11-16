"""Adapter factory: build the right LMSAdapter for a stored connection."""

from apps.lms.adapter import LMSAdapter, LMSProviderError
from apps.lms.canvas import CanvasAdapter
from apps.lms.crypto import decrypt_token
from apps.lms.fake import FakeLMSAdapter
from apps.lms.models import LmsConnection


def adapter_for_connection(connection: LmsConnection) -> LMSAdapter:
    """Return a provider adapter bound to ``connection``.

    Canvas tokens are decrypted server-side only here; the plaintext
    never leaves this call. Raises ``LMSProviderError`` for unknown
    providers and ``LMSCredentialError`` when the stored credential
    cannot be decrypted.
    """
    if connection.provider == LmsConnection.Provider.FAKE:
        return FakeLMSAdapter(connection_id=str(connection.pk))
    if connection.provider == LmsConnection.Provider.CANVAS:
        if not connection.credentials_encrypted:
            raise LMSProviderError("Canvas connection has no stored credential.")
        token = decrypt_token(connection.credentials_encrypted)
        return CanvasAdapter(
            connection_id=str(connection.pk),
            base_url=connection.base_url,
            token=token,
        )
    raise LMSProviderError(f"Unsupported LMS provider '{connection.provider}'.")
