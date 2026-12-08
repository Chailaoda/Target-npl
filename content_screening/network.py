"""Per-client routing only. Never mutates proxy environment or OS settings."""
import http.client
import ipaddress
import json
import re
import socket
import ssl
import urllib.error
import urllib.request
from urllib.parse import urlsplit

LOCAL_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})


class NetworkError(ValueError):
    pass


def _assert_public_ip(ip_text):
    addr = ipaddress.ip_address(ip_text)
    if not addr.is_global:
        raise NetworkError("目标域名解析到非公网地址，已阻断")
    return addr


def _resolve_public_ips(hostname, port):
    try:
        infos = socket.getaddrinfo(hostname, port or 443, type=socket.SOCK_STREAM)
    except OSError:
        raise NetworkError("目标域名解析失败；没有切换代理重试") from None
    if not infos:
        raise NetworkError("目标域名未返回可用公网地址，已阻断")
    verified = []
    for family, socktype, proto, _, sockaddr in infos:
        _assert_public_ip(sockaddr[0])
        verified.append((family, socktype, proto, sockaddr))
    return verified


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    """Connect only to DNS-resolved public IPs while preserving TLS SNI/cert verification."""

    def connect(self):
        verified = _resolve_public_ips(self.host, self.port)
        last_err = None
        raw_sock = None
        for family, socktype, proto, sockaddr in verified:
            s = None
            try:
                s = socket.socket(family, socktype, proto)
                if self.timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                    s.settimeout(self.timeout)
                s.connect(sockaddr)
                raw_sock = s
                break
            except OSError as err:
                last_err = err
                if s is not None:
                    s.close()
        if raw_sock is None:
            raise last_err or NetworkError("连接失败或超时；没有切换代理重试")
        ctx = self._context if getattr(self, "_context", None) is not None else ssl.create_default_context()
        self.sock = ctx.wrap_socket(raw_sock, server_hostname=self.host)


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPSConnection, req, context=self._context)


def check_url(url, hosts, *, allow_local_http=False):
    parsed = urlsplit(url)
    if allow_local_http and parsed.scheme == "http":
        if (parsed.hostname not in LOCAL_LOOPBACK_HOSTS or parsed.hostname not in hosts or
                parsed.username or parsed.password or parsed.port is None or not (1 <= parsed.port <= 65535)):
            raise NetworkError("仅允许已配置本机回环 HTTP 网关入口")
        return
    if (parsed.scheme != "https" or parsed.hostname not in hosts or
            parsed.username or parsed.password or parsed.port not in (None, 443)):
        raise NetworkError("仅允许已配置平台的 HTTPS 公网入口")


class RestrictedRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts, *, allow_local_http=False):
        self.hosts = hosts
        self.allow_local_http = allow_local_http

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            check_url(newurl, self.hosts, allow_local_http=self.allow_local_http)
        except ValueError:
            target = urlsplit(newurl)
            raise NetworkError(f"平台跳转已阻断：目标协议 {target.scheme}，主机 {target.hostname}；未放宽入口或切换代理") from None
        if req.has_header("Authorization"):
            raise NetworkError("携带模型凭证的请求不允许重定向")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def make_opener(mode, hosts, *, allow_local_http=False, verify_public_ip=False):
    if mode not in ("direct", "system"):
        raise ValueError("未知网络模式")
    if allow_local_http and mode != "direct":
        raise NetworkError("本机回环 HTTP 网关仅允许直连 direct，禁止使用代理")
    if verify_public_ip and mode != "direct":
        raise NetworkError("自定义外部 HTTPS 模型入口仅允许直连 direct，禁止使用系统代理")
    # An explicit empty mapping bypasses environment AND Windows registry proxies.
    proxy = urllib.request.ProxyHandler({}) if mode == "direct" else urllib.request.ProxyHandler()
    handlers = [proxy, RestrictedRedirect(hosts, allow_local_http=allow_local_http)]
    if verify_public_ip:
        handlers.append(_PublicHTTPSHandler(context=ssl.create_default_context()))
    return urllib.request.build_opener(*handlers)


def request(url, *, hosts, mode, payload=None, key=None, timeout=20, max_bytes=2_000_000,
            allow_local_http=False, verify_public_ip=False):
    from .runtime_context import current_context
    context = current_context()
    if not context.deployment.get("test_isolated"):
        context.require_external('network')
    if allow_local_http and mode != "direct":
        raise NetworkError("本机回环 HTTP 网关仅允许直连 direct，禁止使用代理")
    if verify_public_ip and mode != "direct":
        raise NetworkError("自定义外部 HTTPS 模型入口仅允许直连 direct，禁止使用系统代理")
    check_url(url, hosts, allow_local_http=allow_local_http)
    if verify_public_ip:
        parsed = urlsplit(url)
        _resolve_public_ips(parsed.hostname, parsed.port or 443)
    headers = {"User-Agent": "FestivalMatch/0.1", "Accept": "application/json,text/html"}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with make_opener(mode, hosts, allow_local_http=allow_local_http, verify_public_ip=verify_public_ip).open(req, timeout=timeout) as response:
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise NetworkError("响应超过读取上限，已停止；没有切换代理重试")
            return body, {"status": response.status, "content_type": response.headers.get("Content-Type", ""), "final_url": response.url, "proxy_mode": mode}
    except urllib.error.HTTPError as error:
        safe_code = ""
        if not key:
            try:
                detail = json.loads(error.read(8192))
                code = detail.get("error", {}).get("code", "")
                if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", code):
                    safe_code = f"，服务端错误码 {code}"
            except (ValueError, AttributeError, OSError):
                pass
        net_err = NetworkError(f"远端返回 HTTP {error.code}{safe_code}；未记录响应正文或凭证")
        net_err.http_status = error.code
        raise net_err from None
    except NetworkError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError):
        raise NetworkError("连接失败或超时；没有切换代理重试") from None
