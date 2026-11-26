import logging
import ssl
import httpx
import os
import urllib3
from typing import cast
from kubernetes import client

from .kube import load_kube_configuration

_ssl_context = None
_ssl_context_loaded = False

_rancher_url = None
_rancher_url_loaded = False

_api_token_warned = False


def get_rancher_session_token(cookies) -> str:
    """
    Return the Rancher session token that identifies the requesting user.

    The user's R_SESS cookie is always used when present. RANCHER_API_TOKEN is a
    local-development fallback: it is used only when the cookie is absent and
    ALLOW_RANCHER_API_TOKEN is ``true``, because every request without a cookie
    then acts with the identity of that token.

    Args:
        cookies: Request or WebSocket cookies, or None.

    Returns:
        The session token, or an empty string when none is available.
    """
    global _api_token_warned

    token = cookies.get("R_SESS", "") if cookies else ""
    if token:
        return token

    api_token = os.environ.get("RANCHER_API_TOKEN", "")
    if not api_token:
        return ""

    allowed = os.environ.get("ALLOW_RANCHER_API_TOKEN", "false").lower() == "true"
    if not _api_token_warned:
        _api_token_warned = True
        if allowed:
            logging.warning(
                "Requests without an R_SESS cookie use RANCHER_API_TOKEN "
                "(ALLOW_RANCHER_API_TOKEN=true). Use this for local development only."
            )
        else:
            logging.warning(
                "RANCHER_API_TOKEN is set but ignored. Set ALLOW_RANCHER_API_TOKEN=true "
                "to use it when a request has no R_SESS cookie (local development only)."
            )
    return api_token if allowed else ""


def _load_cacerts_ssl_context():
    """
    Load the CA certificate of the Rancher server, trusted in addition to the default CAs.

    The CA is read from the file in RANCHER_CA_FILE when set, otherwise from the
    Rancher internal-cacerts Setting in the cluster.
    """
    global _ssl_context, _ssl_context_loaded

    if _ssl_context_loaded:
        return _ssl_context

    ca_file = os.environ.get("RANCHER_CA_FILE", "").strip()
    if ca_file:
        try:
            ctx = ssl.create_default_context()
            ctx.load_verify_locations(cafile=ca_file)
            _ssl_context = ctx
            logging.info("Loaded Rancher CA certificate from RANCHER_CA_FILE")
        except Exception as e:
            logging.error("Failed to load RANCHER_CA_FILE %s: %s", ca_file, e)
        _ssl_context_loaded = True
        return _ssl_context

    try:
        load_kube_configuration()
        api = client.CustomObjectsApi()
        result = cast(dict, api.get_cluster_custom_object(
            group="management.cattle.io",
            version="v3",
            plural="settings",
            name="internal-cacerts",
        ))
        ca_pem: str = result.get("value", "")
        if ca_pem:
            ctx = ssl.create_default_context()
            ctx.load_verify_locations(cadata=ca_pem)
            _ssl_context = ctx
            logging.info("Loaded CA certificate from internal-cacerts setting")
        else:
            logging.warning("internal-cacerts setting is empty, using default system CAs")
    except Exception as e:
        logging.error("Failed to load internal-cacerts from cluster: %s", e)

    _ssl_context_loaded = True
    return _ssl_context


def _reset_cacerts_cache():
    """Invalidate the cached CA certificate so it will be reloaded on next use."""
    global _ssl_context, _ssl_context_loaded
    _ssl_context = None
    _ssl_context_loaded = False


def _load_rancher_url() -> str | None:
    """Load the Rancher server URL from the internal-server-url Setting in the cluster."""
    global _rancher_url, _rancher_url_loaded

    if _rancher_url_loaded:
        return _rancher_url

    try:
        load_kube_configuration()
        api = client.CustomObjectsApi()
        result = cast(dict, api.get_cluster_custom_object(
            group="management.cattle.io",
            version="v3",
            plural="settings",
            name="internal-server-url",
        ))
        url: str = result.get("value", "")
        if url:
            _rancher_url = url
            logging.info("Loaded Rancher URL from internal-server-url setting")
        else:
            logging.warning("internal-server-url setting is empty")
    except Exception as e:
        logging.error("Failed to load Rancher URL from cluster: %s", e)

    _rancher_url_loaded = True
    return _rancher_url


def _is_tls_error(exc: Exception) -> bool:
    """Return True if the exception is (or wraps) an SSL/TLS error."""
    cause = getattr(exc, "__cause__", None) or exc
    return isinstance(cause, ssl.SSLError)


def _get_tls_verify():
    """Return the appropriate verify parameter for httpx."""
    if os.environ.get('INSECURE_SKIP_TLS', 'false').lower() == 'true':
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        return False

    ctx = _load_cacerts_ssl_context()
    if ctx is not None:
        return ctx
    return True


async def get_user_id(host: str, token: str) -> str | None:
    """
    Retrieves the user ID from the Rancher API using the session token.
    """
    url = f"{host}/v3/users?me=true"
    headers = {
        "Cookie": f"R_SESS={token}",
        "Accept": "application/json",
    }
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=5.0, verify=_get_tls_verify()) as http_client:
                resp = await http_client.get(url, headers=headers)
                payload = resp.json()

                if (payload.get("type") == "error") or (resp.status_code != 200) or ("data" not in payload) or (len(payload["data"]) == 0):
                    logging.error("user API returned error: %s - %s", resp.status_code, payload)
                    raise Exception("Failed to retrieve user ID from Rancher API")

                user_id = payload["data"][0]["id"]

                if user_id:
                    return user_id
                break
        except httpx.ConnectError as e:
            if attempt == 0 and _is_tls_error(e):
                logging.warning("TLS error connecting to Rancher API, reloading CA certificate and retrying")
                _reset_cacerts_cache()
                continue
            logging.error("TLS: user API call failed: %s", e)
            break
        except Exception as e:
            logging.error("user API call failed: %s", e)
            break

    return None

async def get_user_id_from_token(cookies) -> str | None:
    """
    Retrieves the user ID from the Rancher API using the session token extracted
    from the given cookies (see get_rancher_session_token).
    """
    token = get_rancher_session_token(cookies)
    if not token:
        logging.warning("R_SESS token not found")
        return None
    
    rancher_url = os.environ.get("RANCHER_URL", "").strip()
    if not rancher_url:
        rancher_url = _load_rancher_url()
    if not rancher_url:
        logging.error("Rancher URL is not configured and could not be fetched from the cluster")
        return None


    return await get_user_id(rancher_url, token)