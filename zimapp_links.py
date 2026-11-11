"""Dashboard link tiles on ZimaOS 1.8.0: list, add, remove.

A link tile opens a fixed URL — the only way to give an app a tile that always opens
e.g. its Tailnet address: an app tile builds its URL from the origin the dashboard was
opened with (KB "App aus dem Dashboard-Grid ausblenden + feste Link-Kachel").

Measured 2026-11-11 on a v1.8.0 box:
- The 1.7-era recipe (/var/lib/casaos/1/link.json + app_order.json) has no effect any
  more: the entry was written, no tile appeared after a hard reload.
- Links live in the dashboard database. The UI's "add link" dialog calls
  POST /v2/dashboard/links {"name","url","icon"} -> 200 + the new row (id).
  GET /v2/dashboard/links lists them; the tile source /v2/dashboard/list carries each as
  {"type": "link", "id": "zimaapp://link/dbid/<id>"}.
- DELETE /v2/dashboard/links?id=<id> is how the shipped UI bundle removes one.

Every write is read back from the tile list, not from its own answer: a 200 from the
endpoint that stores the link says nothing about whether the dashboard shows it.
"""

import base64
import json
import mimetypes
import os
import urllib.parse

LINKS_PATH = "/v2/dashboard/links"
GRID_PATH = "/v2/dashboard/list?filter=type%3Ane%3Acontainer"


class LinkError(Exception):
    pass


def _api():
    import zimapp_core as core
    return core.api


def _json(status, raw, what):
    if status != 200:
        raise LinkError(f"{what}: HTTP {status}: {raw[:200]}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise LinkError(f"{what}: no JSON in the answer: {raw[:200]}") from e


def list_links(host, token, api=None):
    api = api or _api()
    data = _json(*api(host, "GET", LINKS_PATH, token), "reading the links").get("data")
    if not isinstance(data, list):
        raise LinkError(f"reading the links: unexpected answer shape ({type(data).__name__})")
    return data


def grid_link_ids(host, token, api=None):
    """Link ids the tile list actually carries."""
    api = api or _api()
    data = _json(*api(host, "GET", GRID_PATH, token), "reading the tile list").get("data")
    # v1.8.0 (measured 2026-11-11): {"data": {"items": [...], "revision": n}}
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise LinkError("reading the tile list: unexpected answer shape "
                        f"(data is {type(data).__name__}, expected an object with an 'items' list)")
    ids = set()
    for item in items:
        if item.get("type") == "link":
            tail = str(item.get("id", "")).rsplit("/", 1)[-1]
            if tail.isdigit():
                ids.add(int(tail))
    return ids


def check_url(url):
    p = urllib.parse.urlparse(url or "")
    if p.scheme not in ("http", "https") or not p.netloc:
        raise LinkError(f"not an http(s) URL: {url!r}")
    return url


def icon_value(icon):
    """An icon URL or data: URI passes unchanged; a local file becomes a data: URI."""
    if not icon or icon.startswith(("data:", "http://", "https://")):
        return icon or ""
    if not os.path.isfile(icon):
        raise LinkError(f"icon file not found: {icon}")
    mime = mimetypes.guess_type(icon)[0] or ""
    if not mime.startswith("image/"):
        raise LinkError(f"icon is not an image file: {icon} ({mime or 'unknown type'})")
    with open(icon, "rb") as fh:
        return f"data:{mime};base64,{base64.b64encode(fh.read()).decode()}"


def add_link(host, token, name, url, icon="", api=None):
    api = api or _api()
    if not name:
        raise LinkError("a link needs a name")
    check_url(url)
    icon = icon_value(icon)
    if any(r.get("name") == name for r in list_links(host, token, api)):
        raise LinkError(f"a link named {name!r} already exists — remove it first or pick another name")
    row = _json(*api(host, "POST", LINKS_PATH, token, json.dumps({"name": name, "url": url, "icon": icon})),
                "adding the link").get("data") or {}
    new_id = row.get("id")
    stored = [r for r in list_links(host, token, api) if r.get("id") == new_id]
    if not stored or stored[0].get("url") != url:
        raise LinkError(f"the link was accepted but is not stored as sent (id {new_id})")
    if new_id not in grid_link_ids(host, token, api):
        raise LinkError(f"link {new_id} is stored but missing from the tile list "
                        f"({GRID_PATH.split('?')[0]}) — no tile will show")
    return {"id": new_id, "name": name, "url": url, "in_grid": True}


def remove_link(host, token, name_or_id, api=None):
    api = api or _api()
    rows = list_links(host, token, api)
    hits = [r for r in rows if r.get("name") == name_or_id]
    if not hits and str(name_or_id).isdigit():
        hits = [r for r in rows if r.get("id") == int(name_or_id)]
    if not hits:
        present = ", ".join("{}={}".format(r.get("id"), r.get("name")) for r in rows) or "none"
        raise LinkError(f"no link named or numbered {name_or_id!r} (there are: {present})")
    if len(hits) > 1:
        raise LinkError(f"{len(hits)} links are named {name_or_id!r} (ids "
                        f"{', '.join(str(r.get('id')) for r in hits)}) — remove by id")
    target = hits[0]["id"]
    status, raw = api(host, "DELETE", f"{LINKS_PATH}?id={target}", token)
    if status != 200:
        raise LinkError(f"removing link {target}: HTTP {status}: {raw[:200]}")
    if any(r.get("id") == target for r in list_links(host, token, api)):
        raise LinkError(f"link {target} answered 200 to DELETE but is still listed")
    if target in grid_link_ids(host, token, api):
        raise LinkError(f"link {target} is gone from the links but still in the tile list")
    return {"id": target, "name": hits[0].get("name")}
