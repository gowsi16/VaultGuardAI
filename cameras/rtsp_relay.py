"""Loopback RTSP authentication relay for SHA-256 Digest streams unsupported by FFmpeg."""
import base64
import hashlib
import re
import secrets
import socket
import struct
import threading
from urllib.parse import unquote, urlsplit


_PARAM_RE = re.compile(r'([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|([^,\s]+))')
_CONTENT_LEN_RE = re.compile(rb"(?im)^Content-Length:\s*(\d+)\r?$")
_CSEQ_RE = re.compile(rb"(?im)^CSeq:\s*(\d+)\r?$")


def _parse_params(text: str) -> dict[str, str]:
    return {
        m.group(1).lower(): m.group(2) if m.group(2) is not None else m.group(3)
        for m in _PARAM_RE.finditer(text)
    }


def build_rtsp_authorization(method: str, uri: str, username: str, password: str,
                             challenges: list[str], nc_box: list[int]) -> str | None:
    digest = next((c for c in challenges if c.lower().startswith("digest ")), None)
    if digest:
        params = _parse_params(digest[7:])
        realm = params.get("realm", "")
        nonce = params.get("nonce", "")
        alg_raw = params.get("algorithm", "MD5")
        alg_upper = alg_raw.upper()
        if alg_upper.startswith("SHA-512-256"):
            digest_fn = lambda s: hashlib.sha512(s.encode("utf-8")).hexdigest()[:64]
        elif alg_upper.startswith("SHA-256"):
            digest_fn = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()
        else:
            digest_fn = lambda s: hashlib.md5(s.encode("utf-8")).hexdigest()

        ha1 = digest_fn(f"{username}:{realm}:{password}")
        cnonce = secrets.token_hex(8)
        if alg_upper.endswith("-SESS"):
            ha1 = digest_fn(f"{ha1}:{nonce}:{cnonce}")
        ha2 = digest_fn(f"{method}:{uri}")

        qops = [q.strip().lower() for q in params.get("qop", "").split(",") if q.strip()]
        parts = [
            f'username="{username}"',
            f'realm="{realm}"',
            f'nonce="{nonce}"',
            f'uri="{uri}"',
        ]
        if "auth" in qops:
            nc_box[0] += 1
            nc = f"{nc_box[0]:08x}"
            resp = digest_fn(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}")
            parts.append(f'response="{resp}"')
            if "algorithm" in params:
                parts.append(f'algorithm="{alg_raw}"')
            parts.extend(["qop=auth", f"nc={nc}", f'cnonce="{cnonce}"'])
        else:
            resp = digest_fn(f"{ha1}:{nonce}:{ha2}")
            parts.append(f'response="{resp}"')
            if "algorithm" in params:
                parts.append(f'algorithm="{alg_raw}"')
        if "opaque" in params:
            parts.append(f'opaque="{params["opaque"]}"')
        return "Digest " + ", ".join(parts)

    basic = next((c for c in challenges if c.lower().startswith("basic")), None)
    if basic:
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"
    return None


def _recv_until_header(sock: socket.socket, buf: bytearray) -> tuple[bytes, bytes] | tuple[None, None]:
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(65536)
        if not chunk:
            return None, None
        buf.extend(chunk)
    idx = buf.index(b"\r\n\r\n")
    head = bytes(buf[:idx])
    del buf[:idx + 4]
    match = _CONTENT_LEN_RE.search(head)
    clen = int(match.group(1)) if match else 0
    while len(buf) < clen:
        chunk = sock.recv(65536)
        if not chunk:
            return None, None
        buf.extend(chunk)
    body = bytes(buf[:clen])
    del buf[:clen]
    return head, body


def probe_rtsp_sha256(url: str, timeout: float = 2.0) -> bool:
    """Return True if the RTSP server challenges DESCRIBE with SHA-256 Digest auth."""
    parsed = urlsplit(url)
    if parsed.scheme != "rtsp" or not parsed.hostname:
        return False
    host = parsed.hostname
    port = parsed.port or 554
    host_hdr = f"[{host}]" if ":" in host else host
    base = f"rtsp://{host_hdr}:{port}" if parsed.port else f"rtsp://{host_hdr}"
    target = f"{base}{parsed.path or '/'}" + (f"?{parsed.query}" if parsed.query else "")
    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=min(1.5, max(0.3, timeout)))
        sock.settimeout(min(1.5, max(0.3, timeout)))
        buf = bytearray()
        sock.sendall(f"OPTIONS {target} RTSP/1.0\r\nCSeq: 1\r\nUser-Agent: VaultGuardAI\r\n\r\n".encode("latin1"))
        _recv_until_header(sock, buf)
        sock.sendall(
            f"DESCRIBE {target} RTSP/1.0\r\nAccept: application/sdp\r\nCSeq: 2\r\nUser-Agent: VaultGuardAI\r\n\r\n"
            .encode("latin1")
        )
        head, _ = _recv_until_header(sock, buf)
        if not head or b" 401 " not in head.split(b"\r\n", 1)[0]:
            return False
        return b"sha-256" in head.lower() or b"sha-512-256" in head.lower()
    except OSError:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


class RtspAuthRelay:
    """Per-stream loopback RTSP-over-TCP relay handling SHA-256 Digest authentication."""

    def __init__(self, url: str, timeout: float = 3.0):
        parsed = urlsplit(url)
        if parsed.scheme != "rtsp" or not parsed.hostname:
            raise ValueError("Expected an RTSP camera URL.")
        self.username = unquote(parsed.username or "")
        self.password = unquote(parsed.password or "")
        self.remote_host = parsed.hostname
        self.remote_port = parsed.port or 554
        self.timeout = max(1.0, float(timeout))

        host_hdr = f"[{self.remote_host}]" if ":" in self.remote_host else self.remote_host
        self._real_base = (f"rtsp://{host_hdr}:{self.remote_port}" if parsed.port else f"rtsp://{host_hdr}").encode("latin1")
        self._real_with_port = f"rtsp://{host_hdr}:{self.remote_port}".encode("latin1")
        self._real_bare = f"rtsp://{host_hdr}".encode("latin1")

        self._stop = threading.Event()
        self._sockets_lock = threading.Lock()
        self._active_sockets: set[socket.socket] = set()
        self._handlers: list[threading.Thread] = []

        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(4)
        self._server.settimeout(0.25)
        self.local_port = self._server.getsockname()[1]
        self._local_base = f"rtsp://127.0.0.1:{self.local_port}".encode("latin1")

        path = parsed.path or "/"
        query = f"?{parsed.query}" if parsed.query else ""
        self.local_url = f"rtsp://127.0.0.1:{self.local_port}{path}{query}"

        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True, name="rtsp-relay")
        self._accept_thread.start()

    def _track(self, sock: socket.socket):
        with self._sockets_lock:
            self._active_sockets.add(sock)

    def _close_sock(self, sock: socket.socket | None):
        if sock is None:
            return
        with self._sockets_lock:
            self._active_sockets.discard(sock)
        try:
            sock.close()
        except OSError:
            pass

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                client, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._track(client)
            worker = threading.Thread(target=self._handle_client, args=(client,), daemon=True)
            self._handlers.append(worker)
            worker.start()

    def _rewrite_to_remote(self, data: bytes) -> bytes:
        return data.replace(self._local_base, self._real_base)

    def _rewrite_to_local(self, data: bytes) -> bytes:
        return data.replace(self._real_with_port, self._local_base).replace(self._real_bare, self._local_base)

    def _forward_rtsp_request(self, head: bytes, body: bytes, cam: socket.socket, sbuf: bytearray,
                              challenges: list[str], nc_box: list[int]) -> tuple[bytes | None, bytes | None]:
        req_line = head.split(b"\r\n", 1)[0].decode("latin1")
        parts = req_line.split(" ", 2)
        method = parts[0]
        uri = self._rewrite_to_remote(parts[1].encode("latin1")).decode("latin1") if len(parts) > 1 else ""

        def _send(use_auth: bool):
            rewritten = self._rewrite_to_remote(head)
            lines = [ln for ln in rewritten.split(b"\r\n") if not ln.lower().startswith(b"authorization:")]
            if use_auth and challenges:
                auth = build_rtsp_authorization(method, uri, self.username, self.password, challenges, nc_box)
                if auth:
                    lines.append(b"Authorization: " + auth.encode("latin1"))
            cam.sendall(b"\r\n".join(lines) + b"\r\n\r\n" + body)
            return _recv_until_header(cam, sbuf)

        rhead, rbody = _send(bool(challenges))
        if rhead is None:
            return None, None
        status = rhead.split(b"\r\n", 1)[0]
        if b" 401 " in status:
            new_challenges = [
                ln.split(b":", 1)[1].strip().decode("latin1")
                for ln in rhead.split(b"\r\n")[1:]
                if ln.lower().startswith(b"www-authenticate:")
            ]
            if new_challenges:
                challenges[:] = new_challenges
                nc_box[0] = 0
                rhead, rbody = _send(True)
        return rhead, rbody

    def _handle_client(self, cli: socket.socket):
        cam = None
        try:
            cli.settimeout(self.timeout)
            cam = socket.create_connection((self.remote_host, self.remote_port), timeout=self.timeout)
            self._track(cam)
            cam.settimeout(self.timeout)

            cbuf, sbuf = bytearray(), bytearray()
            challenges: list[str] = []
            nc_box = [0]

            while not self._stop.is_set():
                head, body = _recv_until_header(cli, cbuf)
                if head is None:
                    return
                req_line = head.split(b"\r\n", 1)[0].decode("latin1")
                method = req_line.split(" ", 1)[0]

                if method == "SETUP" and b"interleaved=" not in head.lower():
                    cseq_m = _CSEQ_RE.search(head)
                    cseq = cseq_m.group(1) if cseq_m else b"1"
                    cli.sendall(b"RTSP/1.0 461 Unsupported Transport\r\nCSeq: " + cseq + b"\r\n\r\n")
                    continue

                rhead, rbody = self._forward_rtsp_request(head, body, cam, sbuf, challenges, nc_box)
                if rhead is None:
                    return

                rbody = self._rewrite_to_local(rbody)
                rhead = self._rewrite_to_local(rhead)
                if rbody:
                    rhead = _CONTENT_LEN_RE.sub(f"Content-Length: {len(rbody)}".encode("latin1"), rhead)
                cli.sendall(rhead + b"\r\n\r\n" + rbody)

                if method == "PLAY" and b" 200 " in rhead.split(b"\r\n", 1)[0]:
                    self._relay_stream(cli, cam, cbuf, sbuf, challenges, nc_box)
                    return
        except OSError:
            pass
        finally:
            self._close_sock(cam)
            self._close_sock(cli)

    def _relay_stream(self, cli: socket.socket, cam: socket.socket, cbuf: bytearray,
                      sbuf: bytearray, challenges: list[str], nc_box: list[int]):
        def upstream_to_client():
            try:
                if sbuf:
                    cli.sendall(bytes(sbuf))
                    sbuf.clear()
                while not self._stop.is_set():
                    try:
                        chunk = cam.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    cli.sendall(chunk)
            except OSError:
                pass

        def client_to_upstream():
            try:
                while not self._stop.is_set():
                    while len(cbuf) >= 4 and cbuf[0] == 0x24:
                        pkt_len = 4 + struct.unpack("!H", cbuf[2:4])[0]
                        if len(cbuf) < pkt_len:
                            break
                        cam.sendall(bytes(cbuf[:pkt_len]))
                        del cbuf[:pkt_len]
                    if cbuf and cbuf[0] != 0x24 and b"\r\n\r\n" in cbuf:
                        idx = cbuf.index(b"\r\n\r\n")
                        head = bytes(cbuf[:idx])
                        match = _CONTENT_LEN_RE.search(head)
                        clen = int(match.group(1)) if match else 0
                        if len(cbuf) < idx + 4 + clen:
                            break
                        del cbuf[:idx + 4]
                        body = bytes(cbuf[:clen])
                        del cbuf[:clen]
                        req_line = head.split(b"\r\n", 1)[0].decode("latin1")
                        parts = req_line.split(" ", 2)
                        method = parts[0]
                        uri = self._rewrite_to_remote(parts[1].encode("latin1")).decode("latin1") if len(parts) > 1 else ""
                        rewritten = self._rewrite_to_remote(head)
                        lines = [ln for ln in rewritten.split(b"\r\n") if not ln.lower().startswith(b"authorization:")]
                        if challenges:
                            auth = build_rtsp_authorization(method, uri, self.username, self.password, challenges, nc_box)
                            if auth:
                                lines.append(b"Authorization: " + auth.encode("latin1"))
                        cam.sendall(b"\r\n".join(lines) + b"\r\n\r\n" + body)
                        continue
                    try:
                        chunk = cli.recv(4096)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    cbuf.extend(chunk)
            except OSError:
                pass

        t_up = threading.Thread(target=upstream_to_client, daemon=True)
        t_dn = threading.Thread(target=client_to_upstream, daemon=True)
        t_up.start()
        t_dn.start()
        t_up.join()
        t_dn.join()

    def close(self):
        self._stop.set()
        try:
            self._server.close()
        except OSError:
            pass
        with self._sockets_lock:
            sockets = list(self._active_sockets)
            self._active_sockets.clear()
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass
        self._accept_thread.join(timeout=1.0)
        for worker in self._handlers:
            worker.join(timeout=0.5)
