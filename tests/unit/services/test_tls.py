"""Tests for app.services.tls and the SSL_CERT_FILE behavior of the TLS clients we rely on."""

import datetime
import os
import ssl

import httpx
import httpx2
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.services.agent.loader import build_ca_ssl_context
from app.services.tls import configure_ca_bundle_env

CUSTOM_CA_SUBJECT = ((("commonName", "custom-test-ca"),),)
SANDBOX_CA_SUBJECT = ((("commonName", "sandbox-test-ca"),),)


def _make_ca_pem(common_name: str) -> str:
    """Return a self-signed CA certificate (PEM) with the given common name."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR", "AWS_CA_BUNDLE", "REQUESTS_CA_BUNDLE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def ca_file(tmp_path, monkeypatch):
    path = tmp_path / "sandbox-ca.pem"
    path.write_text(_make_ca_pem("sandbox-test-ca"))
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    return str(path)


def _subjects(ctx: ssl.SSLContext) -> list:
    return [cert["subject"][:1] for cert in ctx.get_ca_certs()]


class TestConfigureCaBundleEnv:
    def test_noop_without_ssl_cert_file(self):
        configure_ca_bundle_env()
        assert "AWS_CA_BUNDLE" not in os.environ
        assert "REQUESTS_CA_BUNDLE" not in os.environ

    def test_sets_bundles_from_ssl_cert_file(self, ca_file):
        configure_ca_bundle_env()
        assert os.environ["AWS_CA_BUNDLE"] == ca_file
        assert os.environ["REQUESTS_CA_BUNDLE"] == ca_file

    def test_keeps_explicit_bundles(self, ca_file, monkeypatch):
        monkeypatch.setenv("AWS_CA_BUNDLE", "/etc/aws-ca.pem")
        configure_ca_bundle_env()
        assert os.environ["AWS_CA_BUNDLE"] == "/etc/aws-ca.pem"
        assert os.environ["REQUESTS_CA_BUNDLE"] == ca_file


class TestSslCertFileIsHonored:
    """Guards against dependency upgrades that would stop honoring SSL_CERT_FILE."""

    def test_httpx_default_verify(self, ca_file):
        ctx = httpx.create_ssl_context(verify=True)
        assert SANDBOX_CA_SUBJECT in _subjects(ctx)

    def test_httpx2_default_verify(self, ca_file):
        ctx = httpx2.create_ssl_context(verify=True)
        assert SANDBOX_CA_SUBJECT in _subjects(ctx)

    def test_stdlib_default_context(self, ca_file):
        ctx = ssl.create_default_context()
        assert SANDBOX_CA_SUBJECT in _subjects(ctx)

    def test_custom_ca_context_keeps_ssl_cert_file(self, ca_file):
        """build_ca_ssl_context (caBundleRef, OpenAI CA) trusts SSL_CERT_FILE and the custom CA."""
        ctx = build_ca_ssl_context(_make_ca_pem("custom-test-ca"))
        subjects = _subjects(ctx)
        assert SANDBOX_CA_SUBJECT in subjects
        assert CUSTOM_CA_SUBJECT in subjects
