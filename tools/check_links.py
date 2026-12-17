"""Check every link of the built site, as files and (with --http) through a server under /skqe-guide/.

Also: every rule, check and registry code has its page; reports page sizes.

usage: python tools/check_links.py [--site site] [--http]
"""
import argparse
import csv
import html.parser
import http.client
import json
import os
import posixpath
import sys
import threading
import urllib.parse

import build
import serve

ROOT = build.ROOT


class Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.found, self.base, self.canonical, self.refresh = [], None, None, None
        self.ids, self.inside, self.outside_toc, self.twice = set(), False, [], []

    def handle_endtag(self, tag):
        if tag == "nav":
            self.inside = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            if a["id"] in self.ids:
                self.twice.append(a["id"])
            self.ids.add(a["id"])
        if tag == "nav" and a.get("class") == "toc":
            self.inside = True
        # a link to a place on its own page belongs in the table of contents
        if tag == "a" and a.get("href", "").startswith("#") and not self.inside:
            self.outside_toc.append(a["href"])
        if tag == "base":
            self.base = a.get("href")
        elif tag == "link" and a.get("rel") == "canonical":
            self.canonical = a.get("href")
        elif tag == "meta" and a.get("http-equiv") == "refresh":
            self.refresh = a["content"].split("url=", 1)[1]
            self.found.append(self.refresh)
        else:
            for key in ("href", "src"):
                if key in a:
                    self.found.append(a[key])


def resolve(page, link, base):
    """Site-relative target of a link, or None for an external one."""
    u = urllib.parse.urlsplit(link)
    if u.scheme or u.netloc:
        return None
    if u.path.startswith("/"):
        raise ValueError("root-absolute link")
    if base:
        page = base[len("/skqe-guide/"):] + "x"
    if not u.path:
        return page
    target = posixpath.normpath(posixpath.join(posixpath.dirname(page), u.path))
    if target.startswith(".."):
        raise ValueError("link leaves the site")
    return target


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default=os.path.join(ROOT, "site"))
    ap.add_argument("--http", action="store_true")
    args = ap.parse_args()
    pages = {}
    all_files = {}
    for folder, _, names in os.walk(args.site):
        for n in names:
            path = os.path.join(folder, n)
            all_files[os.path.relpath(path, args.site).replace("\\", "/")] = os.path.getsize(path)
    problems, links, external = [], 0, set()
    graph = {}
    for rel in all_files:
        if not rel.endswith(".html"):
            continue
        parser = Links()
        with open(os.path.join(args.site, rel), encoding="utf-8") as f:
            parser.feed(f.read())
        pages[rel] = parser
        graph[rel] = []
        for link in parser.found:
            links += 1
            try:
                target = resolve(rel, link, parser.base)
            except ValueError as e:
                problems.append("%s: %s: %s" % (rel, e, link))
                continue
            if target is None:
                external.add(urllib.parse.urlsplit(link).netloc)
            elif target not in all_files:
                problems.append("%s: broken link %s" % (rel, link))
            else:
                graph[rel].append(target)
        c = parser.canonical
        if rel != "404.html":
            if not c or not c.startswith(build.SITE_URL):
                problems.append("%s: canonical outside the site" % rel)
            else:
                tail = c[len(build.SITE_URL):]
                if (tail + "index.html" if tail.endswith("/") or not tail else tail) not in all_files:
                    problems.append("%s: canonical names no page" % rel)
    for rel, parser in pages.items():
        problems += ["%s: link within the page outside its contents: %s" % (rel, x) for x in parser.outside_toc]
        problems += ["%s: id used twice: %s" % (rel, x) for x in parser.twice]
        for link in parser.found:
            u = urllib.parse.urlsplit(link)
            if not u.fragment or u.scheme or u.netloc:
                continue
            target = resolve(rel, link, parser.base)
            # anchors of a value (#f-...) on a page whose layout is described on another may be absent
            if target in pages and urllib.parse.unquote(u.fragment) not in pages[target].ids:
                problems.append("%s: no such place: %s" % (rel, link))
    with open(os.path.join(args.site, "assets", "search-index.js"), encoding="utf-8") as f:
        index = json.loads(f.read().split("=", 1)[1].rstrip(";\n"))
    for e in index:
        if e[1] not in all_files:
            problems.append("search index: no page " + e[1])

    with open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8") as f:
        catalog = json.load(f)
    with open(os.path.join(ROOT, "data", "check_codes.csv"), encoding="utf-8", newline="") as f:
        registry = list(csv.DictReader(f))
    by_old = {r["old_id"]: r["code"] for r in registry}
    if len(by_old) != len(registry) or len(set(by_old.values())) != len(registry):
        problems.append("registry: an id or a code appears twice")
    need = [r["id"] for r in catalog["rules"]] + [c["id"] for c in catalog["checks"]] + [a["id"] for a in catalog["assets"]]
    for old in need:
        if old not in by_old:
            problems.append("no registry code for " + old)
    for old, code in by_old.items():
        for rel in ("codes/%s/index.html" % code, "codes/%s/index.html" % old):
            if rel not in all_files:
                problems.append("missing page " + rel)
    for r in catalog["rules"]:
        if r["status"] != "off" and len(r["places"]) > 1:
            for p in r["places"]:
                rel = build.key_url(by_old[r["id"]], p["key"])
                if rel not in all_files:
                    problems.append("missing field page " + rel)

    seen, todo = set(), ["index.html"]
    while todo:
        rel = todo.pop()
        if rel in seen:
            continue
        seen.add(rel)
        todo += graph.get(rel, [])
    redirects = {r for r, p in pages.items() if p.refresh}
    orphans = [r for r in pages if r not in seen and r not in redirects and r != "404.html"]
    problems += ["not reachable from the home page: " + r for r in orphans]

    fetched = 0
    if args.http:
        server = serve.make_server(args.site, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
        targets = sorted(set(t for ts in graph.values() for t in ts) | redirects)
        for rel in targets:
            for name in [rel] + ([rel[:-len("index.html")]] if rel.endswith("index.html") else []):
                try:
                    connection.request("GET", "/skqe-guide/" + urllib.parse.quote(name))
                    answer = connection.getresponse()
                    answer.read()
                    if answer.status != 200:
                        problems.append("server: %s: status %d" % (name, answer.status))
                        connection.close()
                    fetched += 1
                except (OSError, http.client.HTTPException) as e:
                    problems.append("server: %s: %s" % (name, e))
                    connection.close()
        server.shutdown()

    for p in problems[:30]:
        print(p)
    sizes = sorted(((v, k) for k, v in all_files.items() if k.endswith((".html", ".js", ".css"))), reverse=True)
    print("files %d, html pages %d, redirects %d, links %d, external hosts %s, fetched over http %d"
          % (len(all_files), len(pages), len(redirects), links, sorted(external), fetched))
    html_sizes = sorted(v for k, v in all_files.items() if k.endswith(".html"))
    print("total %.1f MB; median page %d B; largest: %s"
          % (sum(all_files.values()) / 1e6, html_sizes[len(html_sizes) // 2], ", ".join("%s %d B" % (k, v) for v, k in sizes[:4])))
    print("check_links: %d problem(s)" % len(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
