"""Tests for app.services.kube"""

import pytest
from unittest.mock import patch

from kubernetes import client
from kubernetes.config import ConfigException

from app.services import kube
from app.services.kube import (
    load_kube_configuration,
    resolve_kube_configuration,
    _reset_kube_configuration,
)

_ENV_VARS = (
    "KUBECONFIG",
    "KUBERNETES_API_URL",
    "KUBERNETES_API_TOKEN",
    "KUBERNETES_API_CA_FILE",
    "SSL_CERT_FILE",
    "INSECURE_SKIP_TLS",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Start every test without Kubernetes-related env vars and with nothing loaded."""
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    _reset_kube_configuration()
    yield
    _reset_kube_configuration()


@pytest.fixture
def mock_loaders():
    with patch("app.services.kube.config.load_incluster_config") as incluster, \
         patch("app.services.kube.config.load_kube_config") as kubeconfig:
        yield incluster, kubeconfig


# ---------------------------------------------------------------------------
# resolve_kube_configuration: resolution order
# ---------------------------------------------------------------------------

class TestResolveKubeConfiguration:
    def test_kubeconfig_env_wins_over_everything(self, monkeypatch, mock_loaders):
        incluster, kubeconfig = mock_loaders
        monkeypatch.setenv("KUBECONFIG", "/tmp/kubeconfig")
        monkeypatch.setenv("KUBERNETES_API_URL", "https://api.example.com")
        monkeypatch.setenv("KUBERNETES_API_TOKEN", "tok")

        configuration = resolve_kube_configuration()

        kubeconfig.assert_called_once_with(client_configuration=configuration)
        incluster.assert_not_called()

    def test_env_url_and_token(self, monkeypatch, mock_loaders):
        incluster, kubeconfig = mock_loaders
        monkeypatch.setenv("KUBERNETES_API_URL", "https://kubernetes.default.svc")
        monkeypatch.setenv("KUBERNETES_API_TOKEN", "openshell:resolve:env:LIZ_K8S_TOKEN")
        monkeypatch.setenv("KUBERNETES_API_CA_FILE", "/etc/ca/k8s.pem")
        monkeypatch.setenv("SSL_CERT_FILE", "/etc/ca/sandbox.pem")

        configuration = resolve_kube_configuration()

        incluster.assert_not_called()
        kubeconfig.assert_not_called()
        assert configuration.host == "https://kubernetes.default.svc"
        assert configuration.get_api_key_with_prefix("BearerToken") == \
            "Bearer openshell:resolve:env:LIZ_K8S_TOKEN"
        assert configuration.ssl_ca_cert == "/etc/ca/k8s.pem"
        assert configuration.verify_ssl is True

    def test_env_url_and_token_ca_falls_back_to_ssl_cert_file(self, monkeypatch, mock_loaders):
        monkeypatch.setenv("KUBERNETES_API_URL", "https://kubernetes.default.svc")
        monkeypatch.setenv("KUBERNETES_API_TOKEN", "tok")
        monkeypatch.setenv("SSL_CERT_FILE", "/etc/ca/sandbox.pem")

        configuration = resolve_kube_configuration()

        assert configuration.ssl_ca_cert == "/etc/ca/sandbox.pem"

    def test_env_url_and_token_without_ca_uses_client_default(self, monkeypatch, mock_loaders):
        monkeypatch.setenv("KUBERNETES_API_URL", "https://kubernetes.default.svc")
        monkeypatch.setenv("KUBERNETES_API_TOKEN", "tok")

        configuration = resolve_kube_configuration()

        assert configuration.ssl_ca_cert is None

    @pytest.mark.parametrize("name", ["KUBERNETES_API_URL", "KUBERNETES_API_TOKEN"])
    def test_env_url_or_token_alone_is_an_error(self, monkeypatch, mock_loaders, name):
        incluster, kubeconfig = mock_loaders
        monkeypatch.setenv(name, "value")

        with pytest.raises(ConfigException):
            resolve_kube_configuration()

        incluster.assert_not_called()
        kubeconfig.assert_not_called()

    def test_in_cluster_by_default(self, mock_loaders):
        incluster, kubeconfig = mock_loaders

        configuration = resolve_kube_configuration()

        incluster.assert_called_once_with(client_configuration=configuration)
        kubeconfig.assert_not_called()

    def test_falls_back_to_default_kubeconfig_outside_cluster(self, mock_loaders):
        incluster, kubeconfig = mock_loaders
        incluster.side_effect = ConfigException("not in cluster")

        configuration = resolve_kube_configuration()

        kubeconfig.assert_called_once_with(client_configuration=configuration)

    def test_raises_when_nothing_is_configured(self, mock_loaders):
        incluster, kubeconfig = mock_loaders
        incluster.side_effect = ConfigException("not in cluster")
        kubeconfig.side_effect = ConfigException("no kubeconfig")

        with pytest.raises(ConfigException):
            resolve_kube_configuration()

    def test_insecure_skip_tls_disables_verification(self, monkeypatch, mock_loaders):
        monkeypatch.setenv("INSECURE_SKIP_TLS", "true")

        configuration = resolve_kube_configuration()

        assert configuration.verify_ssl is False

    def test_does_not_change_the_default_configuration(self, monkeypatch, mock_loaders):
        monkeypatch.setenv("KUBERNETES_API_URL", "https://api.example.com")
        monkeypatch.setenv("KUBERNETES_API_TOKEN", "tok")
        with patch("app.services.kube.client.Configuration.set_default") as set_default:
            resolve_kube_configuration()
        set_default.assert_not_called()


# ---------------------------------------------------------------------------
# load_kube_configuration: load once, install as default
# ---------------------------------------------------------------------------

class TestLoadKubeConfiguration:
    def test_installs_resolved_configuration_as_default(self, monkeypatch):
        monkeypatch.setenv("KUBERNETES_API_URL", "https://api.example.com")
        monkeypatch.setenv("KUBERNETES_API_TOKEN", "tok")
        previous = client.Configuration._default
        try:
            load_kube_configuration()
            default = client.Configuration.get_default_copy()
            assert default.host == "https://api.example.com"
            assert default.get_api_key_with_prefix("BearerToken") == "Bearer tok"
        finally:
            client.Configuration._default = previous

    def test_loads_only_once(self):
        with patch("app.services.kube.resolve_kube_configuration") as resolve, \
             patch("app.services.kube.client.Configuration.set_default") as set_default:
            load_kube_configuration()
            load_kube_configuration()
        resolve.assert_called_once()
        set_default.assert_called_once_with(resolve.return_value)

    def test_retries_after_failure(self):
        with patch("app.services.kube.resolve_kube_configuration") as resolve, \
             patch("app.services.kube.client.Configuration.set_default"):
            resolve.side_effect = [ConfigException("boom"), client.Configuration()]
            with pytest.raises(ConfigException):
                load_kube_configuration()
            load_kube_configuration()
        assert resolve.call_count == 2
        assert kube._loaded is True
