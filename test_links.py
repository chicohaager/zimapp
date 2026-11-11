"""Tests for zimapp_links — dashboard link tiles on ZimaOS 1.8.0.

The fake API below reproduces what was measured on 2026-11-11 against a v1.8.0 box:
GET /v2/dashboard/links -> {"data": [{"id", "name", "url", "icon", "status"}], "message": "success"};
POST with {"name","url","icon"} -> 200 and the new row; the tile source /v2/dashboard/list
carries the link as {"data": {"items": [{"type": "link", "id": "zimaapp://link/dbid/<n>", ...}],
"revision": <n>}} (shape read off the live answer, after a fake with a bare list hid a crash).
The DELETE form (`?id=<n>`) is read off the shipped UI bundle (vendor-api-system-*.js).
"""

import json
import os
import tempfile
import unittest

import zimapp_links as links


class FakeZima:
    """In-memory /v2/dashboard/links + /v2/dashboard/list."""

    def __init__(self, rows=None, grid_follows=True):
        self.rows = [dict(r) for r in (rows or [])]
        self.next_id = max([r["id"] for r in self.rows], default=0) + 1
        self.grid_follows = grid_follows   # False = a box where links never reach the tiles
        self.calls = []

    def __call__(self, host, method, path, token=None, body=None, content_type="application/json",
                 timeout=60):
        self.calls.append((method, path, body))
        if token != "TOKEN":
            return 401, '{"message":"invalid or expired jwt"}'
        if method == "GET" and path == "/v2/dashboard/links":
            return 200, json.dumps({"data": self.rows, "message": "success"})
        if method == "POST" and path == "/v2/dashboard/links":
            b = json.loads(body)
            row = {"id": self.next_id, "name": b["name"], "url": b["url"], "icon": b.get("icon", ""),
                   "status": "running"}
            self.next_id += 1
            self.rows.append(row)
            return 200, json.dumps({"data": row, "message": "success"})
        if method == "DELETE" and path.startswith("/v2/dashboard/links?id="):
            i = int(path.split("=", 1)[1])
            before = len(self.rows)
            self.rows = [r for r in self.rows if r["id"] != i]
            return (200 if len(self.rows) < before else 404), '{"message":"ok"}'
        if method == "GET" and path.startswith("/v2/dashboard/list"):
            grid = [{"type": "link", "id": f"zimaapp://link/dbid/{r['id']}", "name": r["name"],
                     "url": r["url"]} for r in self.rows] if self.grid_follows else []
            grid.append({"type": "container", "id": "zimaapp://docker/x", "name": "x"})
            # Shape measured 2026-11-11 on a v1.8.0 box: data is an object, the tiles sit in data.items.
            return 200, json.dumps({"data": {"items": grid, "revision": 7}, "message": "success"})
        return 404, "not found"


EXISTING = [{"id": 2, "name": "DropBridge", "url": "http://node.example.ts.net:8787/", "icon": "",
             "status": "running"}]


class ListLinks(unittest.TestCase):
    def test_lists_the_rows(self):
        api = FakeZima(EXISTING)
        rows = links.list_links("h", "TOKEN", api=api)
        self.assertEqual([(r["id"], r["name"]) for r in rows], [(2, "DropBridge")])

    def test_a_refused_read_is_an_error_not_an_empty_list(self):
        api = FakeZima(EXISTING)
        with self.assertRaises(links.LinkError):
            links.list_links("h", "WRONG", api=api)


class AddLink(unittest.TestCase):
    def test_adds_and_confirms_in_the_tile_list(self):
        api = FakeZima(EXISTING)
        res = links.add_link("h", "TOKEN", "Haben", "https://node.example.ts.net:8447/",
                             "data:image/svg+xml;base64,PHN2Zy8+", api=api)
        self.assertEqual(res["id"], 3)
        self.assertTrue(res["in_grid"])
        self.assertIn(("Haben", "https://node.example.ts.net:8447/"),
                      [(r["name"], r["url"]) for r in api.rows])

    def test_a_link_that_never_reaches_the_tiles_is_an_error(self):
        # 2026-11-11: on this box the 1.7-era link.json write "succeeded" and no tile appeared.
        api = FakeZima(EXISTING, grid_follows=False)
        with self.assertRaises(links.LinkError) as cm:
            links.add_link("h", "TOKEN", "Haben", "https://a.example/", "", api=api)
        self.assertIn("tile list", str(cm.exception))

    def test_refuses_a_second_link_with_the_same_name(self):
        api = FakeZima(EXISTING)
        with self.assertRaises(links.LinkError):
            links.add_link("h", "TOKEN", "DropBridge", "https://b.example/", "", api=api)
        self.assertFalse([c for c in api.calls if c[0] == "POST"])

    def test_refuses_a_url_without_http_scheme(self):
        api = FakeZima(EXISTING)
        for bad in ("node.example:8447", "ftp://x.example/", "javascript:alert(1)", ""):
            with self.subTest(bad=bad), self.assertRaises(links.LinkError):
                links.add_link("h", "TOKEN", "X", bad, "", api=api)
        self.assertFalse([c for c in api.calls if c[0] == "POST"])


class GridShape(unittest.TestCase):
    def test_an_unknown_tile_list_shape_is_a_clear_error(self):
        api = FakeZima(EXISTING)
        orig = api.__call__

        def bare_list(host, method, path, token=None, body=None, **kw):
            if method == "GET" and path.startswith("/v2/dashboard/list"):
                return 200, json.dumps({"data": ["x"], "message": "success"})
            return orig(host, method, path, token, body, **kw)
        with self.assertRaises(links.LinkError) as cm:
            links.add_link("h", "TOKEN", "New", "https://a.example/", "", api=bare_list)
        self.assertIn("unexpected answer shape", str(cm.exception))


class IconValue(unittest.TestCase):
    def test_a_local_svg_becomes_a_data_uri(self):
        with tempfile.NamedTemporaryFile("wb", suffix=".svg", delete=False) as fh:
            fh.write(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
        try:
            v = links.icon_value(fh.name)
        finally:
            os.unlink(fh.name)
        self.assertTrue(v.startswith("data:image/svg+xml;base64,"))

    def test_a_url_and_a_data_uri_pass_unchanged(self):
        self.assertEqual(links.icon_value("https://x.example/i.png"), "https://x.example/i.png")
        self.assertEqual(links.icon_value("data:image/png;base64,AA=="), "data:image/png;base64,AA==")
        self.assertEqual(links.icon_value(""), "")

    def test_a_missing_file_is_an_error(self):
        with self.assertRaises(links.LinkError):
            links.icon_value("/nonexistent/icon.svg")


class RemoveLink(unittest.TestCase):
    def test_removes_by_name_and_confirms(self):
        api = FakeZima(EXISTING + [{"id": 3, "name": "Haben", "url": "https://a.example/", "icon": "",
                                    "status": "running"}])
        res = links.remove_link("h", "TOKEN", "Haben", api=api)
        self.assertEqual(res["id"], 3)
        self.assertEqual([r["name"] for r in api.rows], ["DropBridge"])

    def test_removes_by_id(self):
        api = FakeZima(EXISTING)
        links.remove_link("h", "TOKEN", "2", api=api)
        self.assertEqual(api.rows, [])

    def test_an_unknown_name_deletes_nothing(self):
        api = FakeZima(EXISTING)
        with self.assertRaises(links.LinkError):
            links.remove_link("h", "TOKEN", "Nope", api=api)
        self.assertFalse([c for c in api.calls if c[0] == "DELETE"])
        self.assertEqual(len(api.rows), 1)

    def test_an_ambiguous_name_deletes_nothing(self):
        api = FakeZima(EXISTING + [dict(EXISTING[0], id=5)])
        with self.assertRaises(links.LinkError):
            links.remove_link("h", "TOKEN", "DropBridge", api=api)
        self.assertEqual(len(api.rows), 2)


if __name__ == "__main__":
    unittest.main()
