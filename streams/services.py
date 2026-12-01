import base64
import json
import secrets
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from django.conf import settings


class NativeStreamingConfigurationError(Exception):
    pass


class NativeStreamingServiceError(Exception):
    pass


def _media_server_settings():
    api_url = getattr(settings, "PLAYTRACE_STREAM_MTX_API_URL", "").rstrip("/")
    api_user = getattr(settings, "PLAYTRACE_STREAM_MTX_API_USERNAME", "")
    api_password = getattr(settings, "PLAYTRACE_STREAM_MTX_API_PASSWORD", "")
    rtmp_base = getattr(settings, "PLAYTRACE_STREAM_RTMP_BASE_URL", "")
    whep_base = getattr(settings, "PLAYTRACE_STREAM_WHEP_BASE_URL", "")
    hls_base = getattr(settings, "PLAYTRACE_STREAM_HLS_BASE_URL", "")
    if not all((api_url, api_user, api_password, rtmp_base, whep_base)):
        raise NativeStreamingConfigurationError(
            "Native streaming is unavailable until the MediaMTX API, ingest, and playback URLs are configured."
        )
    urls = [
        (api_url, {"http", "https"}),
        (rtmp_base, {"rtmp", "rtmps"}),
        (whep_base, {"http", "https"}),
    ]
    if hls_base:
        urls.append((hls_base, {"http", "https"}))
    for value, schemes in urls:
        parsed = urlsplit(value)
        if parsed.scheme not in schemes or not parsed.hostname or parsed.username or parsed.password:
            raise NativeStreamingConfigurationError("A native streaming service URL is invalid.")
    return api_url, api_user, api_password, rtmp_base, whep_base, hls_base


def _api_request(method, url, api_user, api_password, payload=None):
    credentials = base64.b64encode(f"{api_user}:{api_password}".encode("utf-8")).decode("ascii")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        url,
        data=data,
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=10) as response:
            if method == "GET":
                try:
                    return json.load(response)
                except (json.JSONDecodeError, UnicodeDecodeError, AttributeError) as exc:
                    raise NativeStreamingServiceError(
                        "Media server management returned an invalid response."
                    ) from exc
            return response.status
    except HTTPError as exc:
        if method == "DELETE" and exc.code == 404:
            return exc.code
        raise NativeStreamingServiceError(
            f"Media server management returned HTTP {exc.code}."
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise NativeStreamingServiceError("The configured media server could not be reached.") from exc


def provision_native_stream(session):
    api_url, api_user, api_password, rtmp_base, whep_base, hls_base = _media_server_settings()
    path = f"playtrace_{session.pk}_{secrets.token_hex(16)}"
    token = secrets.token_urlsafe(32)
    path_api_url = f"{api_url}/v3/config/paths/add/{quote(path, safe='')}"
    _api_request(
        "PUT",
        path_api_url,
        api_user,
        api_password,
        {
            "source": "publisher",
            "publishUser": "playtrace",
            "publishPass": token,
        },
    )

    rtmp = urlsplit(rtmp_base)
    ingest_url = urlunsplit((
        rtmp.scheme,
        f"playtrace:{quote(token, safe='')}@{rtmp.netloc}",
        f"{rtmp.path.rstrip('/')}/{path}",
        "",
        "",
    ))
    playback_url = f"{whep_base.rstrip('/')}/{path}/whep"
    hls_url = f"{hls_base.rstrip('/')}/{path}/index.m3u8" if hls_base else ""
    return {
        "native_path": path,
        "native_publish_token": token,
        "native_playback_url": playback_url,
        "native_hls_url": hls_url,
        "ingest_url": ingest_url,
    }


def native_ingest_url(session):
    if not session.native_path or not session.native_publish_token:
        return ""
    _, _, _, rtmp_base, _, _ = _media_server_settings()
    rtmp = urlsplit(rtmp_base)
    return urlunsplit((
        rtmp.scheme,
        f"playtrace:{quote(session.native_publish_token, safe='')}@{rtmp.netloc}",
        f"{rtmp.path.rstrip('/')}/{session.native_path}",
        "",
        "",
    ))


def provision_co_stream_source(invitation):
    api_url, api_user, api_password, rtmp_base, _, _ = _media_server_settings()
    path = f"playtrace_co_{invitation.pk}_{secrets.token_hex(16)}"
    token = secrets.token_urlsafe(32)
    path_api_url = f"{api_url}/v3/config/paths/add/{quote(path, safe='')}"
    _api_request(
        "PUT",
        path_api_url,
        api_user,
        api_password,
        {
            "source": "publisher",
            "publishUser": "playtrace",
            "publishPass": token,
        },
    )
    rtmp = urlsplit(rtmp_base)
    ingest_url = urlunsplit((
        rtmp.scheme,
        f"playtrace:{quote(token, safe='')}@{rtmp.netloc}",
        f"{rtmp.path.rstrip('/')}/{path}",
        "",
        "",
    ))
    return {"path": path, "publish_token": token, "ingest_url": ingest_url}


def co_stream_source_ingest_url(source):
    if not source.path or not source.publish_token:
        return ""
    _, _, _, rtmp_base, _, _ = _media_server_settings()
    rtmp = urlsplit(rtmp_base)
    return urlunsplit((
        rtmp.scheme,
        f"playtrace:{quote(source.publish_token, safe='')}@{rtmp.netloc}",
        f"{rtmp.path.rstrip('/')}/{source.path}",
        "",
        "",
    ))


def native_stream_is_ready(session):
    if not session.native_path:
        raise NativeStreamingConfigurationError(
            "The native stream has not been provisioned."
        )
    api_url, api_user, api_password, _, _, _ = _media_server_settings()
    path_url = f"{api_url}/v3/paths/get/{quote(session.native_path, safe='')}"
    path_state = _api_request(
        "GET",
        path_url,
        api_user,
        api_password,
    )
    if not isinstance(path_state, dict):
        raise NativeStreamingServiceError(
            "Media server management returned an invalid path status."
        )
    ready = path_state.get("online")
    if not isinstance(ready, bool):
        ready = path_state.get("ready")
    if not isinstance(ready, bool):
        raise NativeStreamingServiceError(
            "Media server management did not return a publisher readiness state."
        )
    return ready


def remove_native_path(path):
    if not path:
        return
    api_url, api_user, api_password, _, _, _ = _media_server_settings()
    path_api_url = f"{api_url}/v3/config/paths/delete/{quote(path, safe='')}"
    _api_request("DELETE", path_api_url, api_user, api_password)


def remove_native_stream(session):
    remove_native_path(session.native_path)
