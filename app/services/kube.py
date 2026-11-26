"""
Kubernetes client configuration shared by the application and the kopf operator.

The configuration is resolved in this order:

1. ``KUBECONFIG`` is set: load that kubeconfig file.
2. ``KUBERNETES_API_URL`` and ``KUBERNETES_API_TOKEN`` are set: connect to that
   API server URL with that bearer token. The server certificate is verified
   against ``KUBERNETES_API_CA_FILE``, or ``SSL_CERT_FILE`` when it is not set.
   This lets sandboxed runtimes (e.g. NVIDIA OpenShell) that inject credentials
   through environment variables run without generating a kubeconfig.
3. In-cluster service account (the normal Helm chart deployment).
4. Default kubeconfig (``~/.kube/config``), for local development.

When ``INSECURE_SKIP_TLS`` is ``true``, the API server certificate is not verified.
"""

import logging
import os
import threading

import urllib3
from kubernetes import client, config

KUBERNETES_API_URL_ENV = "KUBERNETES_API_URL"
KUBERNETES_API_TOKEN_ENV = "KUBERNETES_API_TOKEN"
KUBERNETES_API_CA_FILE_ENV = "KUBERNETES_API_CA_FILE"

_lock = threading.Lock()
_loaded = False


def _insecure_skip_tls() -> bool:
    return os.environ.get("INSECURE_SKIP_TLS", "false").lower() == "true"


def _configuration_from_env(url: str, token: str) -> client.Configuration:
    configuration = client.Configuration()
    configuration.host = url
    configuration.api_key = {"BearerToken": f"Bearer {token}"}
    ca_file = os.environ.get(KUBERNETES_API_CA_FILE_ENV) or os.environ.get("SSL_CERT_FILE")
    if ca_file:
        configuration.ssl_ca_cert = ca_file
    return configuration


def resolve_kube_configuration() -> client.Configuration:
    """
    Resolve a fresh Kubernetes client configuration, without changing the default one.

    Raises:
        kubernetes.config.ConfigException: no configuration could be resolved.
    """
    configuration = client.Configuration()

    if os.environ.get("KUBECONFIG"):
        config.load_kube_config(client_configuration=configuration)
        logging.debug("Kubernetes client configured from KUBECONFIG")
    else:
        url = os.environ.get(KUBERNETES_API_URL_ENV, "").strip()
        token = os.environ.get(KUBERNETES_API_TOKEN_ENV, "").strip()
        if url and token:
            configuration = _configuration_from_env(url, token)
            logging.debug("Kubernetes client configured from %s", KUBERNETES_API_URL_ENV)
        elif url or token:
            raise config.ConfigException(
                f"{KUBERNETES_API_URL_ENV} and {KUBERNETES_API_TOKEN_ENV} must be set together"
            )
        else:
            try:
                config.load_incluster_config(client_configuration=configuration)
                logging.debug("Kubernetes client configured in-cluster")
            except config.ConfigException:
                config.load_kube_config(client_configuration=configuration)
                logging.debug("Kubernetes client configured from the default kubeconfig")

    if _insecure_skip_tls():
        configuration.verify_ssl = False
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    return configuration


def load_kube_configuration() -> None:
    """
    Resolve the Kubernetes client configuration once and install it as the default
    of the ``kubernetes`` client. Later calls are no-ops.

    Token rotation is still handled: the in-cluster and kubeconfig loaders install
    a hook that refreshes the token when it expires.
    """
    global _loaded
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        client.Configuration.set_default(resolve_kube_configuration())
        _loaded = True


def _reset_kube_configuration():
    """Forget the loaded configuration, so the next call resolves it again (tests)."""
    global _loaded
    with _lock:
        _loaded = False
