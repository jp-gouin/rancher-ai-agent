"""
Outbound TLS trust store.

``SSL_CERT_FILE`` is the single place to provide a CA bundle for outbound TLS:

- httpx / httpx2 clients created with ``verify=True`` load it instead of certifi.
- Contexts built with ``ssl.create_default_context()`` (Rancher CA, MCP ``caBundleRef``,
  OpenAI custom CA) load it through OpenSSL's default verify paths.
- botocore (Amazon Bedrock) and requests ignore it and use certifi, so
  :func:`configure_ca_bundle_env` points them at the same file.
"""

import logging
import os

# Environment variables that select the CA bundle of clients that ignore SSL_CERT_FILE.
_CA_BUNDLE_ENV_VARS = (
    "AWS_CA_BUNDLE",       # botocore
    "REQUESTS_CA_BUNDLE",  # requests
)


def configure_ca_bundle_env() -> None:
    """
    When ``SSL_CERT_FILE`` is set, use it as the CA bundle of botocore and requests,
    unless their own variable is already set.
    """
    ca_file = os.environ.get("SSL_CERT_FILE")
    if not ca_file:
        return
    for name in _CA_BUNDLE_ENV_VARS:
        if not os.environ.get(name):
            os.environ[name] = ca_file
            logging.info("%s not set, using SSL_CERT_FILE", name)
