#!/usr/bin/env python3
"""
Local forwarder that adds Modal proxy-auth headers to Ollama requests.

The Modal endpoint (modal_ollama_server.py) refuses requests without
`Modal-Key` / `Modal-Secret` headers.  Scripts that build their own Ollama
client have no way to send them, so run this next to them and point
OLLAMA_HOST at it:

  export MODAL_KEY=wk-...  MODAL_SECRET=ws-...        # Modal dashboard -> Proxy Auth Tokens
  python research/tools/ollama_auth_proxy.py --upstream "$MODAL_OLLAMA_HOST" &
  export OLLAMA_HOST=http://127.0.0.1:11500
  python research/experiments/positive_control/run_experiment.py

It listens on 127.0.0.1 only: the credentials it holds are yours, and anyone
who can reach the port can spend them.  Standard library only.
"""

import argparse
import http.client
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Hop-by-hop headers are meaningful for one connection only and must not be forwarded.
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade", "host", "content-length",
}


def make_handler(upstream: urllib.parse.SplitResult, auth: dict[str, str], timeout: float):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _forward(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            connection_class = http.client.HTTPSConnection if upstream.scheme == "https" else http.client.HTTPConnection
            connection = connection_class(upstream.hostname, upstream.port, timeout=timeout)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            headers.update(auth)
            try:
                connection.request(self.command, self.path, body=body, headers=headers)
                response = connection.getresponse()
            except (OSError, http.client.HTTPException) as e:
                self.send_error(502, f"upstream unreachable: {type(e).__name__}")
                return
            try:
                self.send_response(response.status)
                for name, value in response.getheaders():
                    if name.lower() not in HOP_BY_HOP:
                        self.send_header(name, value)
                has_body = self.command != "HEAD" and response.status not in (204, 304)
                if has_body:
                    self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                if has_body:
                    # Relay as it arrives, so streamed generations stay streamed.
                    while chunk := response.read1(65536):
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                connection.close()

        do_GET = do_POST = do_DELETE = do_HEAD = do_PUT = _forward

        def log_message(self, fmt: str, *args) -> None:
            if os.environ.get("PROXY_VERBOSE"):
                sys.stderr.write("proxy: " + (fmt % args) + "\n")

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Add Modal proxy-auth headers to local Ollama requests")
    parser.add_argument("--upstream", default=os.environ.get("MODAL_OLLAMA_HOST", ""),
                        help="Modal endpoint URL (default: $MODAL_OLLAMA_HOST)")
    parser.add_argument("--port", type=int, default=11500)
    parser.add_argument("--timeout", type=float, default=1800.0, help="seconds to wait on the upstream")
    args = parser.parse_args()

    key, secret = os.environ.get("MODAL_KEY", ""), os.environ.get("MODAL_SECRET", "")
    if not key or not secret:
        sys.exit("MODAL_KEY and MODAL_SECRET must be set (Modal dashboard -> Proxy Auth Tokens)")
    upstream = urllib.parse.urlsplit(args.upstream)
    if upstream.scheme not in ("http", "https") or not upstream.hostname:
        sys.exit("--upstream must be an http(s) URL (or set MODAL_OLLAMA_HOST)")

    handler = make_handler(upstream, {"Modal-Key": key, "Modal-Secret": secret}, args.timeout)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    # flush: this line is how a wrapper script knows the proxy is listening,
    # and stdout is block-buffered when it is not a terminal.
    print(f"forwarding http://127.0.0.1:{args.port} -> {upstream.scheme}://{upstream.hostname} with proxy-auth headers",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
