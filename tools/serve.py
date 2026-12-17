"""Serve the built site locally under the same base path as GitHub Pages.

usage: python tools/serve.py [--site site] [--port 8123]   then open http://127.0.0.1:8123/skqe-guide/
"""
import argparse
import functools
import http.server
import os

PREFIX = "/skqe-guide/"


class Handler(http.server.SimpleHTTPRequestHandler):
    disable_nagle_algorithm = True  # or every small answer waits about 40 ms on Linux
    protocol_version = "HTTP/1.1"   # one connection for many requests: thousands of pages do not use up ports

    def translate_path(self, path):
        if not path.startswith(PREFIX):
            return os.path.join(self.directory, "no-such-page")
        return super().translate_path("/" + path[len(PREFIX):])

    def log_message(self, *args):
        pass


def make_server(site, port):
    handler = functools.partial(Handler, directory=os.path.abspath(site))
    return http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="site")
    ap.add_argument("--port", type=int, default=8123)
    args = ap.parse_args()
    print("http://127.0.0.1:%d%s" % (args.port, PREFIX))
    make_server(args.site, args.port).serve_forever()
