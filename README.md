# zimapp — compose URL → ZimaOS app

Takes a **URL to a `docker-compose.yml`** (or a `Dockerfile`, or a
Docker image), builds a ZimaOS-conformant compose with an `x-casaos` block from
it, validates it against the known pitfalls and installs it via the official
ZimaOS API. **Multi-service stacks (app + database + cache) become exactly
one ZimaOS app.**

There is a **web UI** (color scheme from the ZFW dashboard) and a CLI.

![The web UI after analyzing the paperless-ngx compose: the source it followed,
the three detected services with the WebUI service marked `main`, and the app
metadata that becomes the `x-casaos` block](docs/screenshot-convert.jpg)

The generated compose is editable and re-validated before it is installed —
and it can be saved as a blueprint, downloaded or handed straight to ZimaOS:

![The result step: the generated ZimaOS compose, the notes that came out of the
conversion, and the install form](docs/screenshot-result.jpg)

Verified on **ZimaOS v1.7.0-beta1** (on the test NAS), as of 19.07.2026:
paperless-ngx (webserver + postgres + redis) generated from the upstream URL,
installed, container `healthy`, tile in the grid, login as superuser proven.
zimapp itself runs there as an app on port 8790 — since 21.07.2026 from the
released image, applied to the running installation with `zimapp.py update`
(see the header of `zimapp-zimaos.yml` for what was measured).

> **A note on the `§` references.** They point into a private ZimaOS knowledge
> base that is not part of this repository — measurements of undocumented ZimaOS
> behaviour collected while building this. They are kept in the text because they
> say *where a rule comes from*, not because you can look them up. Every rule they
> back is spelled out in full here as well.

## Why

ZimaOS expects a compose with an `x-casaos` block. Its rules are not
documented, and the system acknowledges violations either with a cryptic
message or — worse — with nothing at all: the app runs, but never shows up in
the grid. On top of that, a compose from the net builds on things that do not
exist on ZimaOS: an `.env` next to it, relative paths like `./data`, named
volumes, arbitrary host ports. `zimapp` translates that once, instead of
guessing it anew per app.

## Web UI

```bash
pip install pyyaml          # only dependency
python3 zimapp.py serve     # http://127.0.0.1:8790
```

Flow: throw in a URL → look at the detected stack (who is WebUI, who is
database) → fill in metadata and variables → generate compose → validate →
install. Generated passwords are displayed in cleartext, because otherwise they
would only be in the compose.

Instead of a URL, **Open .yml…** reads a file from the machine the browser runs
on. Typing a path into the URL field does *not* do that — the server would look
for it inside its own container. A file and a URL never apply at the same time:
opening one clears the other, with a note saying which source is in use.

The UI binds to `127.0.0.1` on purpose: it accepts ZimaOS credentials and loads
arbitrary URLs. `--bind 0.0.0.0` works, but has to be set deliberately (and
then needs an open ZFW port, the ZimaOS firewall (ZFW) docs).

⚠️ **There is no login yet, so do not publish the port to your network.**
Running it as a ZimaOS app does exactly that: the container binds to `0.0.0.0`
and the generated compose publishes the port, which makes the whole API reachable
for anyone on the LAN. A real user management is planned and will cover this.

Until then, publish the port on `127.0.0.1` and reach it over SSH or Tailscale,
or put an authenticating reverse proxy in front. Installing and uninstalling
always needs your own ZimaOS credentials, which zimapp never stores.

## Install on ZimaOS

**[`zimapp-zimaos.yml`](zimapp-zimaos.yml) is ready to install** — image from
Docker Hub (amd64 + arm64), nothing to build:

```bash
git clone https://github.com/chicohaager/zimapp && cd zimapp
pip install pyyaml
ZIMA_HOST=<your-zimaos> ZIMA_USER=<you> ZIMA_PASS='…' \
    python3 zimapp.py install zimapp-zimaos.yml
```

Tile "zimapp" in the grid, WebUI on port 8790. It is an ordinary compose file,
so `docker compose -f zimapp-zimaos.yml up -d` works on any other machine too —
the `x-casaos` block is simply ignored there.

The image is `chicohaager/zimapp:2.0.0` (`:latest` follows it). For a look
without ZimaOS, and without publishing anything to the network:

```bash
docker run --rm -p 127.0.0.1:8790:8790 chicohaager/zimapp:latest
```

⚠️ **`update`, `drift` and the three framework checks are in `main`, not yet in
the released `2.0.0` image.** Whoever installs the image above gets the state of
the tag — the *Compare with installation* button is not in it. From a checkout
everything described here is there; the UI says `v2.1-dev` instead of `v2.0` so
the two cannot be confused.

The bind mount in it is where **Save as blueprint** writes; ZimaOS creates the
directory on first install (measured 2026-07-21: `root:root`, mode 777, so the
container's own user can write in it). Without that mount, saving is switched
off and says so.

> **Note on the ZimaOS UI.** App Store → *Install custom app* has a `YAML` tab,
> but that is a **preview of the form** with a copy button, not a paste field —
> a finished compose cannot be typed into it. (Its own output writes
> `memory: 14,92GB` with a comma, which is exactly what Rule 6 below forbids.)
> The `Import` button next to it was not tested.

### Building the image yourself

Not needed for the released image — this is the path for a modified zimapp, and
it needs no registry account:

```bash
# 1. Put the build context on the host and build it there
ssh youruser@192.168.10.100 'mkdir -p /DATA/AppData/zimapp/src'
scp Dockerfile zimapp*.py youruser@192.168.10.100:/DATA/AppData/zimapp/src/
scp -r static youruser@192.168.10.100:/DATA/AppData/zimapp/src/
ssh youruser@192.168.10.100 'export DOCKER_CONFIG=/DATA/AppData/.dockercfg; \
    cd /DATA/AppData/zimapp/src && docker build -t zimapp:local .'

# 2. Generate own compose and install
python3 zimapp.py convert zimapp-src.yml --name zimapp --title zimapp \
    --category Developer --icon "http://192.168.10.100:8790/icon.svg" \
    --no-icon-check -o zimapp-app.yml           # icon only exists after startup
python3 zimapp.py install zimapp-app.yml
```

Then: **<http://192.168.10.100:8790>**, tile "zimapp" in the ZimaOS grid.

🔴 **After a rebuild, `docker restart` is not enough** — the existing container
keeps running with the old image. A new image needs a recreate.

`update` does not help here: it applies a **changed definition**, and a rebuild
under the same tag changes nothing in the compose — the command stops at "no
differences". Either give the rebuild a new tag (then `update --file` switches
to it, keeping the data directory), or use the loop below.

🔴 **`uninstall` deletes the image the container was created from** — by ID, not
by tag (verified 2026-07-19). So the recreate loop is **rebuild → uninstall →
install**, never the other way round:

- `build → install → uninstall` leaves the tag **gone**, and the next install has
  nothing to start from. There is no error anywhere; the app simply never appears
  in the grid.
- `rebuild → uninstall` moves the tag to a fresh image ID first, so the deletion
  hits the old, now-dangling one and the tag survives.

`install` catches the broken case and names the missing image. Images that come
from a registry are unaffected — the next install just pulls them again.

For apps that hold data, `uninstall` also removes `/DATA/AppData/<app>/`
(`delete_config_folder=true`) — so this loop is only harmless for stateless apps
like zimapp itself.

### What does not work inside the container

`inspect` and `generate` (the single-image path) need SSH to the host — the
image ships no SSH client at all. Converting, validating, the port check and
installing work fully. This applies to both ways of installing above.

## CLI

```bash
export ZIMA_HOST=192.168.10.100
export ZIMA_USER=youruser
export ZIMA_PASS='…'

# compose URL → ZimaOS app (the main path)
python3 zimapp.py convert \
    https://github.com/immich-app/immich/blob/main/docker/docker-compose.yml \
    --name immich --title "Immich" --category Media \
    --icon "https://cdn.jsdelivr.net/gh/selfhst/icons/svg/immich.svg" -o immich.yml
# (icon.casaos.io has no immich.png — measured 404 on 2026-07-21. The web UI
#  looks an icon up automatically; on the CLI, check the URL before using it.)

# set values for ${VARIABLES} from the source (otherwise: default, otherwise a
# random value for passwords, otherwise an error). ${TZ}, ${PUID}, ${PGID} and
# ${AppID} are left for ZimaOS, which fills in the box's own values on install
# — pass --var TZ=… only to override that.
python3 zimapp.py convert <url> --var DB_USERNAME=immich

# Dockerfile URL — needs a prebuilt image, ZimaOS does not build
python3 zimapp.py convert <dockerfile-url> --image ghcr.io/dir/app:1.2 --port 8080

# single image (reads EXPOSE/VOLUME/ENV via SSH from the host)
python3 zimapp.py inspect  louislam/uptime-kuma:1
python3 zimapp.py generate louislam/uptime-kuma:1 --title "Uptime Kuma" > kuma.yml

# validate, install, remove
python3 zimapp.py validate  immich.yml
python3 zimapp.py install   immich.yml     # waits and checks; --no-wait skips that
python3 zimapp.py uninstall immich

# change an installed app without uninstalling it
python3 zimapp.py update immich --blueprint immich          # dry run: what would change
python3 zimapp.py update immich --blueprint immich --apply  # and now do it
```

### `update` — changing an app without destroying it

`uninstall` + `install` is not an update: it deletes the app's **images** and its
**data directory**. `update` changes the installation in place
(`PUT /v2/app_management/compose/<app>`), which keeps both.

It starts from what ZimaOS actually has, not from a file lying around here:

1. read the installed compose back from the host,
2. build the new one — from `--source <URL>`, `--blueprint <name>`, a
   `--file`, or the blueprint that carries the app's own name,
3. show what would change, field by field,
4. only with `--apply`: send it and wait until the app really runs it.

Without `--apply` nothing is sent and the exit code is **2 if there are
differences**, 0 if there are none — that is the drift check for a cron job.

The **web UI has the same two steps** in section 7: *Compare with installation*
reads what ZimaOS really has and lists the differences without sending anything,
and *Apply update* appears only after that. It applies **exactly the text that
was compared** — edit the compose in between and it refuses, because the list on
screen then describes a different file.

```text
5 difference(s) between the installation and the new definition:
  ~ services.webserver.image
      'ghcr.io/paperless-ngx/paperless-ngx:2.14'  ->  'ghcr.io/paperless-ngx/paperless-ngx:2.15'
  ~ x-casaos.tagline.en_us
      'Dokumentenarchiv mit OCR'  ->  'Document archive with OCR'
```

**Values that already run are kept.** A regenerated `POSTGRES_PASSWORD` against
an existing database volume means the app never comes up again, so anything
zimapp *generated* is taken from the installation instead. Values a source or a
blueprint states explicitly stay a visible difference — `--keep NAME` keeps
those too, `--var NAME=VALUE` overrides.

🔴 **What ZimaOS reports about an update cannot be believed** (measured
2026-07-21). A `PUT` whose image cannot be pulled answers `HTTP 200`, appears in
the stored compose — in one run for 7 seconds, in the next for over 21 — and the
app keeps reporting `running` the whole time, because the old container never
stopped. The app grid is no second opinion: its `image` field flips along with
the stored file. `update` therefore waits for
`GET /v2/app_management/compose/<app>/containers`, which reports the image a
container actually runs, and fails loudly when the app is still on the old one:

```text
  RUNNING: app: runs chicohaager/zimapp:2.0.0, should run chicohaager/zimapp:1.9
ERROR: The app does not run the new definition. Nothing was destroyed — the old
container is still up, which is exactly why neither the app status nor the
stored compose shows a problem.
```

🔴 **An image check alone misses a change that keeps the image** (measured
2026-10-12, v1.8.0-beta2): after a `PUT` that only changed an environment value,
the stored compose already said `MARK=v3` and the image matched — while the
container still ran `MARK=v2`; the new one started seconds later. `update`
therefore notes the container IDs before the `PUT` and counts a changed service
as applied only once it runs in a **new** container.

🔴 **An update does not fill in ZimaOS's variables — only an install does**
(same measurement). After a `PUT` with `TZ=$TZ` the container ran with the
literal `TZ=$TZ`. `update` writes the values the installed app already has into
the text before sending it (`$AppID` is the app name, `$TZ`/`$PUID`/`$PGID` are
read off the installed environment) and refuses when one cannot be learned that
way, rather than sending a `$` that breaks the app.

Not compared, because the API does not return it: the per-service `x-casaos`
block (port and volume descriptions) and `x-casaos.store_app_id`. The command
says so every time rather than quietly leaving it out.

### After the install

`install` does not stop at the API's "accepted". It polls the app grid until the
app reports `running`, then waits for **the URL the tile actually opens** —
`scheme://host:port_map` plus `x-casaos.index` — to answer with something other
than a 5xx, and, if a blueprint of that name exists, runs its expectations:

```text
Waiting for the app (HTTP 200 means accepted, not done)…
  t+   0s  not in the grid yet
  t+   3s  running
  [ok  ] app in the grid — status 'running' after 3s
  [ok  ] the tile opens http://192.168.10.100:8790/ — HTTP 200
```

It used to probe the bare port, which is a different thing from what it claimed.
Ubooquity answers `500 Could not find matching provider (wrong URL)` at `/` and
`200` at `/ubooquity/` — so probing the root reports a healthy app as broken
when the index is set correctly, and, with the form's default `index: /`, a
green port next to a tile that opens a Jetty error page. Both directions were
measured on a real install on 2026-08-16.

When something fails, the check names the cause instead of the symptom:

| Symptom | What it reports |
| --- | --- |
| app never appears | which referenced images are missing on the host (and that `uninstall` deleted them) |
| port unreachable, ZFW active | open the port, then `zfw apply` **and** `zfw commit` — without apply the rule does nothing (§13.2.2) |
| port unreachable, no ZFW | not the firewall — check `docker logs` |
| port open, but 5xx behind it | neither firewall nor missing container — and it names **both** candidates, because from there they cannot be told apart: the app behind the webserver is not up yet, *or* the app is fine and serves nothing at that path, and `x-casaos.index` is the line to change |
| index path 5xx, root answers | says outright that the app is up and only the index is wrong — the one case where the two *can* be separated, so it does not offer a choice |
| no SSH for the diagnosis | says so, instead of guessing |

The 5xx row is there because this check used to report `[ok] reachable — HTTP
502` and finish with "the app is up". It was measured on the Invoice Ninja
install: nginx answers within seconds while the app behind it is still migrating
its database for another ~90s. Any answer at all still proves the port is open —
that is why it is a separate line and not a firewall hint — but "the port is
open" is not "the app works", and only one of the two may be printed as a tick.

## Blueprints — and what "tested" is allowed to mean

A blueprint is **not** a stored compose file. It holds only what cannot be
derived from upstream, plus the expectations that get executed against the
running installation:

```bash
python3 zimapp.py blueprints                          # catalogue + how old each proof is
python3 zimapp.py convert --blueprint paperless-ngx -o app.yml
python3 zimapp.py install app.yml
python3 zimapp.py verify paperless-ngx                # runs the expect block live
```

Why a delta and not a copy: upstream changes image tags, volume paths and env
names. A stored compose rots silently and hands out a "tested" file months later
that no longer matches reality. A blueprint pins the source (`pin: <commit>`) and
stores only the difference.

What the converter cannot know, and a blueprint supplies — all of it observed on
paperless-ngx: upstream's `env_file` contains nothing but comments, so the stack
starts with **no admin account**; `PAPERLESS_URL` must carry host *and* port or
Django rejects the login POST (§4.4.2); the secret key defaults to a published
value.

`${generate:N}`, `${host}`, `${port}`, `${app}` and `${scheme}` are expanded
**after** the conversion — only then is the assigned host port known, and
`PAPERLESS_URL` needs exactly that one, not the port upstream happened to use.

### Saving one from the web UI

**Save as blueprint** in step 6 stores the current form — source URL, metadata,
the values that were typed. Not the generated compose: a stored compose is the
copy this whole section argues against.

Set `ZIMAPP_BLUEPRINT_DIR` to a writable directory and mount it into the
container; without it the button says saving is off, because the directory in the
image is read-only and disappears with the next container recreate:

```yaml
    environment:
      - ZIMAPP_BLUEPRINT_DIR=/blueprints
    volumes:
      - type: bind
        source: /DATA/AppData/zimapp/blueprints   # any path — an encrypted folder works
        target: /blueprints
```

The directory has to be writable **by the uid the container runs as** (1000
here), not by the user who created it. Saved blueprints carry **no `verified:`
block** — that field is for what was actually observed, so it stays absent until
`zimapp verify` has run and something really held. Files are written 0660, and
values that look like secrets are named after saving; `${generate:24}` instead of
a literal password stores nothing sensitive at all.

### Drift: has upstream moved?

A blueprint pins what upstream looked like when someone proved it — as a
**fingerprint**, not as a copy:

```bash
python3 zimapp.py drift                 # all blueprints
python3 zimapp.py drift paperless-ngx
```

It fetches every source, compares its sha256 against `verified.source_sha256`,
re-converts and validates the result. Exit code **0** unchanged, **2** moved or
never fingerprinted, **1** a recipe that no longer converts.

Why a hash and not the generated compose: a stored copy is exactly what makes a
catalogue rot. A fingerprint holds no content — it answers one question, "is this
still the file someone looked at", and that is the question a "tested" badge
cannot answer for itself.

🔴 **This needs the network, not a ZimaOS host — and therefore says nothing
about any installation.** `.github/workflows/blueprint-drift.yml` runs it weekly
and opens (or comments on) an issue, with that limitation written into the issue
text. The live half is `zimapp.py update <app> --blueprint <name>` (exit 2 on
drift) and `zimapp.py verify <name>`.

### The expect block

```yaml
expect:
  - http: /accounts/login/
    status: 200
    contains: [csrfmiddlewaretoken, 'name="login"']   # the form really rendered
    absent: [Internal Server Error]
    min_bytes: 500
  - http: /api/ui_settings/
    status: 401        # API is up and enforcing auth
  - http: /
    status: 302        # unauthenticated root redirects
```

Assertions are on the **payload**, not just the status code — an app answering
200 with an empty body is broken, and a status-only check would call it healthy.
Redirects are **not** followed by default (`follow: true` opts in), otherwise a
302 would silently arrive as the 200 of its target.

`verify` exits non-zero when an expectation fails, so it works in CI. Each
blueprint records what was actually observed and when:

```yaml
verified:
  date: 2026-07-19
  host: ZimaOS v1.7.0-beta1 (test NAS)   # NB: 'host', not 'on' — see below
  result: >-
    Converted, installed, all three containers up, webserver healthy, tile in
    the grid, superuser login proven via POST (302).
```

⚠️ Two YAML traps that bit us here: a bare `on:` is the **boolean True** in
YAML 1.1 (so `verified.on` is unreadable by name), and an unquoted `2026-07-19`
becomes a `datetime.date` that `json.dumps` refuses — which took down
`/api/defaults` with an empty response. Both are covered by tests now.

## `invoiceninja.yml` — a finished file for a stack the converter cannot handle

Not every upstream compose can be translated automatically, and Invoice Ninja is
the clearest example in this repo. Upstream's
[`debian/docker-compose.yml`](https://github.com/invoiceninja/dockerfiles/tree/debian/debian)
(the maintained branch — `master` carries a deprecation notice) has a `build:`
section, an `env_file`, named volumes **and** `./nginx:/etc/nginx/conf.d:ro` — a
bind to a directory of config *files* that only exists in a git checkout. ZimaOS
would create that directory empty; nginx then starts with no server block at all
and answers nothing. There is no rule that turns that into a working app, so
this one is hand-built and verified instead of generated:

```bash
python3 zimapp.py validate invoiceninja.yml
python3 zimapp.py install invoiceninja.yml --host <ip> --user <zimaos-user>
```

Four services, one ZimaOS app: `invoiceninja/invoiceninja-debian` (php-fpm,
queue worker, scheduler, Chrome for PDFs), `nginx:alpine`, `mysql:8`,
`redis:alpine`. All four images exist for amd64 **and** arm64 (checked against
their manifests). The nginx container writes upstream's two config files itself
on start, which keeps the whole thing one self-contained file.

**Change three things before installing** — the file says so at the top too:
`APP_URL` (host *and* port, it ends up in PDFs and mails), `APP_KEY` (the file
ships one, so every copy of the file shares it) and `IN_PASSWORD` (the first
admin account, created once on first start). The shipped values are real and
they work, which is exactly why they are worthless as secrets: they are printed
in this repository, and the verification install below ran with them so that the
tested bytes and the shipped bytes are the same bytes.

🔴 **The trap this file exists to document: a literal `$` does not survive the
install API.** The nginx config needs `$uri`, so the compose held the usual
escape `$$uri`. Measured on v1.7.0-beta1: ZimaOS stores that as `$uri`, and the
`docker compose up` that follows reads it as one of *its* variables and
substitutes the empty string. nginx came up with `try_files  / /index.php?;`,
died with `invalid number of arguments`, went into a restart loop — and the app
status stayed **`running`** the whole time, because the other three containers
were fine. Writing `$$$$` would fix ZimaOS and break a plain `docker compose up`;
a file with no `$` at all is right on both paths, so the config carries `@uri`
and the container translates it (`tr '@' '\044'`) one line before nginx starts.
The validator now blocks any literal `$` in a value — including a generated
password that happens to contain one.

⚠️ `docker compose config` cannot prove this either way: it re-escapes `$` back
to `$$` in its output, so "escape survived" and "escape was consumed" look
identical. The witnesses are the stored compose on the host and the file inside
the running container.

![Invoice Ninja running as a ZimaOS app: the dashboard after logging in with the
admin account the compose created on first start](docs/screenshot-invoiceninja.jpg)

*Verified 2026-07-24 on ZimaOS v1.7.0-beta1 (ZimaCube, amd64): installed from this
file, all four containers up, app container `healthy`, `/health` returning
`{"status":"ok"}`, tile in the grid with the Invoice Ninja icon, and the admin
account logged in through the browser to the dashboard above. Also re-checked
after a container restart, and `RestartPolicy` really is `unless-stopped` on all
four (§28).*

## `soulsync.yml` — a finished file the converter got 80 % of the way

[SoulSync](https://github.com/Nezreka/SoulSync) (music discovery, download and
library automation, plus a video library) is the counter-example to Invoice
Ninja: `zimapp.py convert` on upstream's own `docker-compose.yml` produces
something that installs and runs. What it *cannot* know is where the files
belong on ZimaOS, and that is most of what makes this app useful:

- Upstream leaves the **output mount commented out** (`# - ./Transfer:/app/Transfer`),
  with a comment explaining that the app needs one. A converter has nothing to
  translate there; a finished package has to name a folder.
- ZimaOS has **its own opinion about where media goes**, and it is not in the
  app data directory. Measured in the firmware's app UI bundle on
  v1.7.0-beta1: a container path containing `Music` is offered `/Media/Music`,
  `movies` → `/Media/Movies`, `tv` → `/Media/TV Shows`, `download` →
  `/Downloads`, `config` → `/AppData/<app>/…`. This file follows exactly that,
  which is also what a Plex/Jellyfin/Navidrome next door already reads.
- `/app/scripts` is the one directory that is **not empty in the image** (four
  example scripts). The bind hides them; the header carries the one-line
  `docker run` that copies them into the host directory, and that command was
  run, not just written down.
- The mounts were then chosen to **match the config the app writes itself**:
  read back after the install, `soulseek.download_path` is `/app/downloads` and
  `soulseek.transfer_path` is `/app/Transfer` — the two paths that matter for
  music need no UI step at all. Only the video libraries have to be added in the
  UI, because the default config has no video paths in it.

🔴 **The permission rule this file pins down.** The container runs as uid 1000,
so every mount has to be writable for uid 1000 — and who creates a missing bind
source decides whether it is: **ZimaOS creates it mode 0777** (measured on
install: `/DATA/AppData/soulsync/*` as `1000:1000 0777`, and
`/DATA/Media/YouTube` as `root:root 0777`, i.e. also outside the app data
directory), while **`docker compose up` by hand creates it `root:root 0755`**
and uid 1000 is then denied. Same file, same paths, two different outcomes.
Anyone re-pointing a mount at an existing folder has to check it themselves —
the app starts either way, the tile is green either way, and only the container
log says "Host bind-mount perms likely mismatch the PUID/PGID env vars".

```bash
python3 zimapp.py validate soulsync.yml
python3 zimapp.py install  soulsync.yml --host <ip> --user <zimaos-user>
```

*Verified 2026-07-28 on ZimaOS v1.7.0-beta1 (ZimaCube, amd64): installed from
this file, app in the grid after 3 s, container `healthy`, 0 restarts,
`RestartPolicy` `unless-stopped`. All eleven mounts appear in `docker inspect`
— including `/DATA/Media/TV Shows`, so the space in that path survives the
install API — and all eleven are writable as uid 1000, tested from inside the
running container. WebUI on 8008 clicked through in the browser (setup wizard →
dashboard, "Media scan completed", Deezer and Hybrid `Connected`), and the tile
carries SoulSync's own logo — the same mark the app draws in its own wizard,
checked by eye. Not verified: a real Soulseek download (needs slskd and an
account), the OAuth round-trip, and arm64 (the image exists for it per the
manifest; nothing here ran on it).*

## `slskd.yml` — the download backend, and how two ZimaOS apps are wired together

SoulSync needs a Soulseek client, so this repo ships one:
[slskd](https://github.com/slskd/slskd) as its own ZimaOS app, pinned to
`slskd/slskd:0.26.0`. Upstream has no compose file to convert — their
`docs/docker.md` documents `docker run` and a compose *example* — so this one is
hand-built from `docs/docker.md` and `docs/config.md`, and every environment
variable in it was read off the table in those docs rather than copied from
somebody else's compose comment.

**The wiring is one shared folder, not a network.** Two ZimaOS apps are two
compose projects in two bridge networks, so service names do not resolve between
them; that is why `soulsync.yml` carries `extra_hosts: host.docker.internal`.
slskd writes finished downloads into `/DATA/Downloads` (`SLSKD_DOWNLOADS_DIR`),
which is the same host folder SoulSync reads as `/app/downloads`. Both containers
run as uid 1000, so SoulSync may move what slskd wrote. Incomplete downloads stay
in `/app/incomplete` inside slskd's own data directory, so a half-written file
never shows up in the shared folder.

In SoulSync only **one field** has to be filled: **Settings → Downloads →
"Source Settings"** (expand it — the fields sit under the *Test all sources*
button, labelled `slskd URL:` and `API Key:`), then *Save Settings* top right.
Clicked through on the running app, v3.1.9. The URL is already correct, because
`slskd_url: http://host.docker.internal:5030` is SoulSync's own shipped default
(read out of `/defaults/config.json` in the image), and the `api_key` default is
the literal placeholder `SoulseekAPIKey` — which is why slskd's log fills with
`Unauthorized request … Unknown API key beginning with: Soul` until the real key
is pasted. That line is the two apps meeting, not a broken install.

**The Soulseek account goes into slskd's own config**, in the `soulseek:` block
at the bottom of `/DATA/AppData/slskd/app/slskd.yml` (`username:`, `password:`)
— and it goes there **through the web UI**, System → Options, not by editing the
file: the file belongs to uid 1000 while a ZimaOS shell user is uid 999
(`Permission denied`, measured), and the UI writes it with
`PUT /api/v0/options/yaml`, which is JWT-and-Administrator-only and validates the
YAML before writing (upstream's `OptionsController.cs`). The same policy is why
the API key SoulSync uses cannot read that config at all — 401 by design, so the
key drives transfers, not configuration.

⚠️ **Change what the compose sets as an environment variable in the compose, not
in that YAML.** Upstream documents the YAML file as loaded *after* environment
variables, but on this install the opposite held: writing
`directories: downloads:` into it while `SLSKD_DOWNLOADS_DIR` was set changed
nothing in 15 s and produced no reload signal (`pendingRestart` stayed false, no
log line). Whether that is precedence or a watcher that did not fire was **not**
established — so the env vars are the authority here, and the YAML is for what
the compose does not set: the account, shares, rooms, limits.

**What the file does not do, deliberately:** it does not share your library.
Sharing is the etiquette on Soulseek, and sharing nothing is how individual users
come to ignore or block you — but a package should not switch on "upload to
strangers" for you. (SoulSync's setup guide calls not sharing a ban risk; the
official Soulseek FAQ documents no automatic network ban for it, and the
protocol's `BANNED` login rejection is marked obsolete. It is per-user blocking,
not a server rule.) The music library is mounted **read-only** at `/music` and
left undeclared; one line in `environment` (`SLSKD_SHARED_DIR=/music`) or one
entry in the UI turns it into a share.

And it does not invent a Soulseek account: without one slskd starts, answers, and
connects to nothing (measured — the API reports `soulseek.username: null`). There
is no second piece of software to install for it, and no registration site
either: slskd *is* the Soulseek client, and a username is claimed by the login
itself — the protocol's login rejection list carries `SVRPRIVATE` ("server does
not accept registrations") next to `INVALIDPASS` ("password for existing user is
incorrect"), so an unused name is created on first login. Worth knowing before
you pick one: the official FAQ says usernames are recycled after "a full month of
the person not logging in".

Two ZimaOS facts came out of it, both measured on the install: the API takes
`user: '1000:1000'` (so the process is never root — upstream calls that
objectively better than the PUID/PGID method) and it takes `read_only: true` on a
long-form volume. Also worth knowing before you pick a category: a ZimaOS box
carries **two category vocabularies** — the nine the maintained stores use, and
the 20 CasaOS names the bundled `default` store still ships, which is where a
`Downloader` category would come from. `Media` exists in both.

The validator accepts only the nine, and since 2026-08-16 the web UI's dropdown
offers only the nine as well, preselecting `Others`. It used to carry its own
copy of the CasaOS list: 9 of its 15 options failed zimapp's own check, `AI`,
`Home` and `Others` could not be picked at all, and the preselected `Utilities`
meant every conversion through the form ended with a category note about a value
nobody had chosen. The list now comes from `/api/defaults`, so there is only one.

```bash
python3 zimapp.py validate slskd.yml
python3 zimapp.py install  slskd.yml --host <ip> --user <zimaos-user>
```

*Verified 2026-07-28 on ZimaOS v1.7.0-beta1 (ZimaCube, amd64), installed from
this file next to SoulSync: app in the grid after 9 s, 0 restarts,
`unless-stopped`, `docker inspect` shows `User=1000:1000` and `id` inside the
container agrees, `/music` mounted `RW=false`. slskd's own log: listening on
5030, 5031 and 50300, "Aborting shared file scan; no shares configured" — sharing
really is off. Its effective config (`GET /api/v0/options`) reports
`downloads: /downloads`, `incomplete: /app/incomplete`, `shares: []`. The API
answers 200 with the shipped key and 401 without it; the shipped web credentials
return a JWT over `POST /api/v0/session` and a wrong password gets 401. From
inside the SoulSync container, `http://host.docker.internal:5030` answers 200
with the key and 401 without — the cross-app path works. A file written by slskd
into `/downloads` was read and deleted from SoulSync as uid 1000, which is the
hand-off the two apps do for real. The tile carries slskd's own logo, compared
against the favicon in their repository. Not verified: an actual Soulseek
transfer (needs a Soulseek account), port forwarding for 50300, and arm64.*

## `jellyfin.yml` — the other end of the chain, with the GPU passed through

The library SoulSync fills wants a server that plays it, so this repo ships one:
[Jellyfin](https://github.com/jellyfin/jellyfin) pinned to
`jellyfin/jellyfin:10.11.11` (the newest stable release — `12.0-rc3`, `preview`
and `unstable` also exist on Docker Hub and are not it). Built from upstream's
own compose example on jellyfin.org.

**ZimaOS already has a Jellyfin** in its bundled `default` store, and it works —
but it publishes 8097/8921 instead of the canonical ports, still mounts
`/opt/vc/lib` (a Raspberry-Pi-era leftover) and passes **no GPU device**, so
every transcode runs on the CPU. This file is the same server wired for the
machine it runs on.

- `/DATA/Media` is mounted **read-only** at `/media`. Jellyfin keeps metadata and
  artwork in `/config`, so it never needs to write into the library — and a media
  server that cannot touch your files cannot damage them. One line to change if
  you want NFO/artwork written next to the media.
- `/config` and `/cache` are separate directories under `/DATA/AppData/jellyfin/`
  — the cache is the one that grows and the one that is safe to delete.
- `devices: /dev/dri` passes the render node in. That is all a compose can do;
  the rest is one click in Dashboard → Playback (VAAPI, `/dev/dri/renderD128`).
- `7359/udp` is published for client autodiscovery. DLNA (1900/udp) is not: it
  was already in use on the host this was tested on, and Jellyfin's DLNA server
  is off by default anyway.
- `JELLYFIN_PublishedServerUrl` is deliberately absent — an address belongs to a
  machine, not to a file that gets copied.

Two more things the ZimaOS install API turned out to accept, both measured here
for the first time: **`devices:`** and a port with **`protocol: udp`**. Together
with `user:` from the slskd package, that means an app can use the GPU without
running as root — as long as the render node allows it. On this ZimaCube
(Ryzen 7 6800H with Radeon graphics) `/dev/dri/renderD128` is `crw-rw-rw-`, so
uid 1000 may open it; `/dev/dri/card0` is `crw-rw----` and is not usable, which
VAAPI does not need.

```bash
python3 zimapp.py validate jellyfin.yml
python3 zimapp.py install  jellyfin.yml --host <ip> --user <zimaos-user>
```

*Verified 2026-07-28 on ZimaOS v1.7.0-beta1 (ZimaCube, amd64): installed from
this file, app in the grid after 36 s, 0 restarts, `User=1000:1000`,
`HostConfig.Devices` shows `/dev/dri->/dev/dri`, `PortBindings` shows
`7359/udp=7359` next to `8096/tcp=8096`, and `/DATA/Media` is mounted
`RW=false`. From inside the container as uid 1000: `/dev/dri/renderD128` is
writable (so VAAPI can be switched on), the library lists all six folders, and a
write into `/media` is refused — read-only is real, not just declared. The setup
wizard came up in the browser and the tile carries the Jellyfin logo. Not
verified: an actual hardware transcode, and arm64.*

## `onlyoffice.yml` — one container, and three mounts that other packages get wrong

[ONLYOFFICE Docs](https://github.com/ONLYOFFICE/Docker-DocumentServer) Community
Edition, pinned to `onlyoffice/documentserver:9.4.0.1` — on 2026-08-07 also what
`latest` resolved to (same digest `sha256:3ab6ebc7…`). Upstream's own compose
cannot be converted: it carries a `build:` block, which ZimaOS refuses (§4.4.1),
and puts everything into anonymous volumes.

It is an **engine, not a portal**. Opening it gives a status page — measured, a
302 to `/welcome/`. It earns its place next to a file app: Nextcloud, Seafile or
ownCloud point at `http://<zimaos-ip>:8090/` with the same `JWT_SECRET`.

- **JWT_SECRET is an obvious placeholder**, not a random-looking string. JWT has
  been on by default since 7.2, and upstream would generate a secret you then
  have to dig out of the container; this file sets one you are meant to replace.
  The check is `documentserver-jwt-status.sh` inside the container, not the line
  in the compose.
- **Three mounts, not six.** The CasaOS package for this image mounts
  `/var/lib/postgresql`, `/var/lib/rabbitmq` and `/var/lib/redis` as well. In the
  Community Edition those three do nothing: none of the directories exists in the
  image, there is no `postgres`, `rabbitmq-server` or `redis-server` binary in
  it, and upstream's entrypoint gates all three behind `PRODUCT_EDITION` — which
  `docker image inspect` shows as **empty** here. They would create three empty
  host directories and suggest a database that is not there.
- **443 is not published.** Upstream exposes it, but without a certificate it
  answers nothing useful; the header names the two paths to fill in instead of
  shipping a port that looks like HTTPS and is not.
- **`x-casaos.version` is `9.4.0`, the image tag is `9.4.0.1`** — and that gap is
  deliberate. A v2 store build drops a version it cannot parse as semver
  (`WARN … skipping version in index.json`, exit 0, app published without a
  version), and the fourth digit is ONLYOFFICE's image rebuild anyway. The
  product version was measured, not shortened: the running server reports
  `buildVersion: 9.4.0`, `buildNumber: 129` at `/info/info.json`, and the
  package inside the container is `onlyoffice-documentserver 9.4.0-129`.

```bash
python3 zimapp.py validate onlyoffice.yml
python3 zimapp.py install  onlyoffice.yml --host <ip> --user <zimaos-user>
```

*Verified 2026-08-07 on ZimaOS v1.7.0 (ZimaCube, amd64): installed from this
file, tile after 3 s, `healthy`, 0 restarts, 365 MiB of the 6 GB limit at idle.
From the LAN: `/` → 302 → `/welcome/` → 200, and `/web-apps/apps/api/documents/api.js`
→ 200. A JWT-signed conversion through `/ConvertService.ashx` returned
`endConvert: true` and the downloaded .docx carries the source text — with the
negative control that the same request signed with a wrong secret is refused
(`error: -8`, `checkJwt error: invalid signature` in the log), so the token is
enforced and not decorative. The editor was opened in a browser through the
image's built-in test example, text typed, status bar "All changes saved"; that
service was started at runtime and stopped again — this file does not enable it.
Not verified: arm64, HTTPS, and an actual third-party connector.*

## `kopia.yml` — a backup tool, and why the store entry is not one

[Kopia](https://github.com/kopia/kopia) pinned to `kopia/kopia:0.23.1` — the
newest stable release (`GET /repos/kopia/kopia/releases/latest` returns exactly
this tag, and Docker Hub gives `latest`, `0.23` and `0.23.1` the same push date
of 2026-06-16). Built from upstream's own compose example on kopia.io.

**The BigBear store already has a Kopia**, registered on this machine as the
`github.com` source — and this is the case where "already has one" is not good
enough. It pins `ghcr.io/thespad/kopia-server:v0.17.0-spad3@sha256:e9e9256e…`,
whose image config says `created: 2024-05-05`: **Kopia v0.17.0, two years and
three months old**. thespad has published up to v0.23.1; only the pin never
moved. v0.23.1 is a bugfix release for "a rare race condition which might lead
to a data loss" — on a backup tool that is not cosmetic. That package also ships
working credentials in the file (`KOPIA_UI_PASSWORD=casaos`,
`KOPIA_PASSWORD=casaos`), so anyone who installs it and does not change them runs
a backup server whose password is printed in a public git repository.

- **The three passwords ship empty, on purpose.** Measured on 0.23.1 with an
  empty server password: *every* request answers `401` — no credentials, right
  credentials, wrong credentials, all of them, and the server still starts. So an
  install without them is **locked, not exposed**, and the failure announces
  itself with a login box that cannot be satisfied. A working default would have
  been the invisible failure. The instruction is in **`tips.before_install`**,
  which ZimaOS shows in its own modal before the install, and repeated shorter in
  `description` — because `tips` only reaches a user who installs from the
  **store**: the store build takes it out of the published compose and puts it in
  `apps/<id>/meta.json`, which the UI fetches separately. Whoever imports this
  file by hand never gets that record, and for them `description` is the whole
  warning (§34.7). What *does* reach a hand-imported install is the tile's
  **notebook**, which `zimapp install` now fills from the same field — see
  "The notebook" below.
- **CSRF checks stay on**, unlike upstream's own compose example. `validateCSRFToken`
  (`internal/server/server_authz_checks.go`) compares the page's
  `<meta name="kopia-csrf-token">` against the `Kopia-Session-Cookie` and looks at
  **no** `Origin`, `Host` or `Referer` header — so LAN access needs no relaxation.
  Measured both ways: the API answered `200` with the page's token even with
  `Origin:` and `Referer:` forged to a foreign host, and `401` with a wrong token.
- **`/DATA` is mounted read-only at `/data`.** A backup tool never writes into the
  data it protects, and restores come back through the UI as a download. If you
  snapshot `/data` whole, exclude `/data/AppData/kopia` — the repository is
  visible through that mount too, and a repository that backs itself up never
  stops growing.
- **It runs as root**, the only package here that does, and deliberately: a backup
  tool that may not read a file does not fail, it skips the file and reports
  success. The mount is read-only, so root buys reach, not write power.
- **`--insecure` is not laziness.** Without it Kopia exits with "TLS not
  configured. To start server without encryption pass --insecure". A self-signed
  certificate would put a browser warning behind every tile click, so this serves
  HTTP and puts HTTP basic auth in front. Behind a TLS-terminating proxy for
  anything beyond the LAN.
- **`Others`, because there is no `Backup`.** Counted on the host: the curated
  sources use nine categories (AI, Developer, Finance, Home, Media, Networking,
  Others, Productivity, Social) and none of them is a backup shelf. The bundled
  legacy `default` store does have one — with a single app in it.

```bash
python3 zimapp.py validate kopia.yml
python3 zimapp.py install  kopia.yml --host <ip> --user <zimaos-user>
```

Since 2026-08-14 this one is also in the "Lintuxer Apps" store, as
[`Apps/Kopia/`](https://github.com/chicohaager/zima-appstore/tree/main/Apps/Kopia).
The two files differ in exactly one place: the store copy points its icon at the
store repo instead of jsDelivr, same image bytes. Installing from the store is
the better route here, because `tips.before_install` — the warning about the
three passwords — only reaches a store install.

*Verified 2026-08-13 on ZimaOS v1.7.1-beta1 (ZimaCube Pro, amd64): installed from
this file, tile after 9 s, `health=healthy`, `RestartPolicy=unless-stopped`,
`Config.Cmd` exactly the five arguments written here, and the image's
`RepoDigest` is the `sha256:89fd95ee…` the header claims. All five mounts landed;
`/DATA -> /data` is `RW=false`, a write into `/data` is refused with "Read-only
file system" while the same write into `/repository` succeeds — so the flag is
real and the container is not simply broken. As shipped the app answered `401` to
everything; after filling the three variables in through `zimapp update` (a
3-line diff, nothing else moved) it answered `200` to the right credentials and
`401` to a wrong password, from the LAN. Then the whole point, end to end: a
filesystem repository was created (AES256-GCM / BLAKE2B-256-128, real blobs on
disk under `/DATA/AppData/kopia/repository`), `/data/StorageTest` was snapshotted,
and the file read back out of the encrypted repository has **the same sha256** as
the file on the host — `196c25a8…`, byte for byte. The UI was opened in a real
browser and shows the repository, the source and the snapshot, with CSRF checks
in place. The tile is in the grid and its rendered pixels match the real Kopia
logo in 51 of 64 sampled cells, against 8 of 64 for a different logo as a control.
Not verified: arm64, a cloud repository (S3/B2/SFTP), `kopia mount` restores
(needs FUSE and `SYS_ADMIN`, deliberately not granted), and scheduled snapshots
over time.*

## `mediacms.yml` — where a green curl test lied, and a named volume is not a bind

MediaCMS is a video portal: six containers, Django plus Postgres, Redis and two
Celery workers. Three things in it are worth reading even if you never install it,
because each one is a class of mistake rather than a quirk of this app.

**1. One dropped port, three symptoms — and a green `curl` login proved none of them
absent.** The bundled nginx forwards the Host header with nginx's `host` variable,
which carries no port. On any published port other than 80, Django then believes it
lives at `http://<host>` while the browser is at `http://<host>:8010`, and everything
derived from `request.get_host()` is wrong by exactly that port.

*Symptom one* was a 403 on every POST. The app answered 200, all twelve static assets
loaded, the login POST returned 302, `/admin/` went from 302 anonymous to 200 with a
"Log out" link, and a wrong password was refused — five checks, each with a control.
Then the first click on *Sign In* in a real browser returned **403, CSRF verification
failed**. One header explains it:

| POST to `/accounts/login` | result |
| --- | --- |
| no `Origin` (curl's default) | 302 |
| `Origin: http://<host>:8010` (a browser) | **403** |
| `Origin: http://<host>` (no port) | 302 |

*Symptom two* only showed up in the browser console, after the login worked:
`files/context_processors.py` sets the template variable `FRONTEND_HOST` from
`request.build_absolute_uri('/')` — shadowing the *setting* of the same name — so the
page shipped `api: 'http://<host>/api/v1'` without the port. Every XHR went to port 80,
i.e. to ZimaOS itself, and the browser reported "blocked by CORS policy". View counts
and watch history had stopped working silently. *Symptom three*: the canonical link,
`og:url` and the JSON-LD block carried the same portless address.

🔴 **The first fix was the symptom.** Setting `CSRF_TRUSTED_ORIGINS` made the login
green and left the other two alive; they surfaced one at a time. The repair belongs at
the cause — `web` rewrites that one nginx line to `http_host` before the server starts,
which fixes all three at once. The `CSRF_TRUSTED_ORIGINS` append stays as a second line
for HTTPS-proxy setups. The counter-test matters as much as the fix: a **foreign**
origin must still get 403, otherwise the protection was switched off rather than
repaired.

Two lessons generalise past this app. **A test client that sends less than the real one
tests less, and still reports green** — anything the server decides from headers a
browser adds by itself (CSRF, CORS, `SameSite`, frame protection, bot filters) is
invisible to a plain `curl`. And **when one cause feeds several derived values, fixing
one derivation does not fix the others** — they come back separately, each looking like
a new bug.

**2. A named volume is pre-populated from the image; a bind mount is not.** Upstream
puts a named volume on `/static/`, which holds 374 files and 68 MB of built frontend.
Rewriting that to a bind under `/DATA` — the ZimaOS convention — serves an **empty**
directory, and the portal renders as unstyled HTML while every container reports
healthy. Measured with both controls: bind → 0 files, no mount → 374, named volume →
374. The right answer here is no mount at all, because static files belong to the
image. Before converting any volume, run
`docker run --rm --entrypoint sh <image> -c 'find <path> -type f | wc -l'` — a number
above zero means a bind mount will hide something.

**3. An entrypoint that writes a secret to a file assumes a volume you may not have.**
MediaCMS generates its Django `SECRET_KEY` into `.secret_key` inside the app
directory, with a comment saying it is shared "via the host-mounted project volume" —
which is upstream's developer bind mount of the repository checkout, and a ZimaOS
package has no such thing. Without it every container writes its own key into its own
layer and every recreate produces a new one, so each app update would silently log out
every user. The entrypoint honours a pre-set `SECRET_KEY`, so the package sets one.

**4. The default avatar is in the repository, not in the image.** `users/models.py:22`
points every account at `userlogos/user.jpg` under `MEDIA_ROOT`, and
`.dockerignore:52` excludes `media_files/**` from the build — so the only copy lives in
the git checkout, reachable once more only through that repo bind mount. Result: a 404
on every page that shows a user. The `migrations` service now draws a neutral grey
placeholder with Pillow if, and only if, the file is missing.

That makes three separate things broken by the same assumption — the `SECRET_KEY`, the
static files and the avatar. **When an upstream compose bind-mounts the project
directory, treat every runtime-read file that `.dockerignore` excludes as missing until
you have found it inside the image.**

Upstream's main `docker-compose.yaml` cannot be used at all here: it mounts `./` over
`/home/mediacms.io/mediacms/`, which on a machine without a checkout replaces the
application with an empty directory. The package is built from upstream's own
`docker-compose/docker-compose-named-volumes.yaml` instead.

🔴 **amd64 only.** Asking the registry for a manifest list returns a plain
`manifest.v2+json` — there is no multi-arch index, so this does not run on a ZimaBoard.

## `prometheus.yml` — the config lives in the image, and a bind mount hides it

[Prometheus](https://prometheus.io) pinned to `prom/prometheus:v3.14.0` — the
newest stable release as of 2026-08-26 (the `latest` tag resolves to the same
digest, `sha256:5ce7540c…`, and `/bin/prometheus --version` in that image reports
`3.14.0`). Two services: a run-once `init` and the app.

Everything below was read out of the image, not out of a template:

```
docker inspect prom/prometheus:v3.14.0
  User        nobody               → uid/gid 65534
  Exposed     9090/tcp
  Volumes     /prometheus          → the time-series database
  Entrypoint  ["/bin/prometheus"]
  Cmd         ["--config.file=/etc/prometheus/prometheus.yml",
               "--storage.tsdb.path=/prometheus"]
```

**The trap this package exists for.** Prometheus is installed to scrape *your*
targets, so `prometheus.yml` has to be editable — but the image already ships one
at `/etc/prometheus/prometheus.yml`, and mounting a host directory there does not
add a config, it **hides** the one that is already there. Measured with the app
service alone against an empty mount: `restarting`, six restarts, `err="open
/etc/prometheus/prometheus.yml: no such file or directory"`. The second trap sits
right behind it: ZimaOS creates bind sources as `root:root`, the container runs as
`nobody`, so with a config in place but the directory still owned by root the next
failure is `create mmap-ed active query log: open /prometheus/queries.active:
permission denied` — again a restart loop, while the tile in the grid looks fine.

Both were reproduced separately before the fix was written, so the `init` service
is a measured answer and not a precaution. It runs the **Prometheus image itself**
as root, copies the image's own `prometheus.yml` into the mount if and only if the
file is absent, `chown`s both directories to 65534 and exits. Using the same image
means the seeded default always belongs to the release that is running, and the
package pulls no second image.

`command:` repeats the image's own two flags on purpose: Docker's `command`
**replaces** the image's `Cmd`. Adding only `--web.enable-lifecycle` would
silently drop `--config.file` and `--storage.tsdb.path`, and Prometheus would fall
back to its built-in defaults relative to the working directory.

⚠️ **Prometheus has no authentication.** Anyone who reaches port 9090 reads every
metric and can trigger a config reload. That is upstream's design — it expects a
reverse proxy in front — and the tip before install says so.

```bash
python3 zimapp.py validate prometheus.yml
python3 zimapp.py install  prometheus.yml --host <ip> --user <zimaos-user>
```

**Verified 2026-08-26 on a ZimaOS v1.7.1-beta1 test box.** `init` exited 0,
the app has been `running` with 0 restarts, `/DATA/AppData/prometheus/config/prometheus.yml`
was seeded (1128 bytes, owned by 65534) and the data directory handed over. Not
"HTTP 200" but the payload: `up{job="prometheus"} = 1`, the active target
`http://localhost:9090/metrics` reports `up`, and the TSDB writes (`wal`,
`chunks_head`). From the LAN — not from localhost on the host —
`http://<box>:9090/` answers 302 to `/query` and the UI renders; the query
`up` was typed into the web UI and returned its series. The tile is in the grid
(`status running`, `port 9090`, `index /`) and shows the Prometheus torch, checked
by looking at the icon rather than at its HTTP status.

Editing was verified against the running process, not against the file:
`scrape_interval` was changed to `30s`, `POST /-/reload` returned 200 and
`/api/v1/status/config` — the config Prometheus actually holds — reported `30s`.
Running `init` a second time left that edit untouched (exit 0, file unchanged), so
your own configuration survives restarts and reinstalls.

Not verified: arm64 (the manifest lists it, nothing was run on it), behaviour
behind an HTTPS reverse proxy, alerting against a real Alertmanager, and a version
upgrade of an existing installation.


## `prometheus-exporters.yml` — what Prometheus is supposed to look at

Prometheus alone watches nothing but itself. Measured on the ZimaOS host after
installing it: of **62 listening ports, exactly one** served a `/metrics`
endpoint in Prometheus format — Prometheus. This package supplies the two
targets that make the installation useful:

- `prom/node-exporter:v1.12.1` — the machine (CPU, memory, disks, filesystems,
  network, load, temperatures), host port 9100
- `ghcr.io/google/cadvisor:v0.60.5` — the containers, host port 8081 (8080 is
  taken on ZimaOS), with a small web UI of its own

🔴 **The cAdvisor image moved registries, and the old path still resolves.** The
current release is `v0.60.5`, but `gcr.io/cadvisor/cadvisor:v0.60.5` does not
exist — the tag list there ends at **v0.55.1**, while pulls of older tags keep
working. Upstream mentions it only in passing ("for versions prior to v0.53.0,
use gcr.io/cadvisor/cadvisor instead"). A compose copied from an older guide
therefore pins a 2024 release while looking current. This package uses ghcr.io,
where the tag exists — checked with `docker manifest inspect`, not assumed.

🔴 **node-exporter runs in the host namespaces on purpose** (`network_mode:
host`, `pid: host`, `/:/host:ro,rslave`, `--path.rootfs=/host`) — upstream's own
compose example. In a bridge network it would faithfully report *its own
container* instead of the machine: a failure mode that produces plausible
numbers and no error. The gegenprobe that rules it out is cheap and was run:
node-exporter reported 32 cores where `nproc` said 32, the root filesystem byte
for byte as `df` (2013991550976), and memory byte for byte as `/proc/meminfo`.

🔴 **The two exporters are reachable through different firewall chains, and only
one of them from the LAN.** cAdvisor publishes a port the ordinary way, so it
passes `DOCKER-USER`, whose last rule is `RETURN` — reachable. node-exporter
binds host-natively, so it goes through ZFW's `ZFW-IN`, which ends in `DROP`:
`*:9100` listens, the host itself gets HTTP 200, and the LAN gets no connection
at all. That is not a defect to fix — Prometheus reaches both through the docker
bridge gateway `172.17.0.1`, which was measured from inside the container. The
result is the better arrangement: the host exporter stays off the LAN entirely.

```bash
python3 zimapp.py validate prometheus-exporters.yml
python3 zimapp.py install  prometheus-exporters.yml --host <ip> --user <zimaos-user>
```

`validate` notes that these bind mounts lie outside `/DATA`. The note is correct
and expected: for an exporter the host filesystem *is* the payload. Nothing here
is stateful — remove the app and nothing is lost.

**Verified 2026-08-26 on ZimaOS v1.7.1-beta1.** Both containers `running`, 0
restarts. cAdvisor serves 10 690 metric lines and sees all **39** running
containers by name — checked as a set against `docker ps`, not as a count, after
the first comparison showed 40 and the extra entry turned out to be the unnamed
root cgroup my own filter had counted. Prometheus scrapes all three jobs `up`.
Its numbers were cross-checked against the machine: 16 cores (`nproc`), RAM
33 408 655 360 bytes (`/proc/meminfo`), uptime within 5 s of `/proc/uptime`.

⚠️ Neither exporter has a login, and both describe the machine in detail.


## The notebook — the same warning, after the install

Every installed app has a **Notebook** in its tile context menu: a Markdown note
that survives restarts and sits where someone looks when they have forgotten how
an app was wired. `install` and `update --apply` fill it from
`x-casaos.tips.before_install`, the same field the store's pre-install dialog
renders.

That is not duplication, it closes a gap. `tips.before_install` only ever reaches
someone who installs **from a store** — the store build moves the field out of the
published compose into `apps/<id>/meta.json`, and the UI fetches that separately.
Import a compose by hand and no such record exists, so the tip is never shown. The
notebook is the one channel that reaches both kinds of install.

The compose cannot carry it: the install path builds the dashboard resource config
from `display_name`, `icon`, `scheme`, `hostname`, `port_map` and `index`, and
`notes` is written in exactly one place in the whole shipped UI — the user's own
save. So zimapp writes it afterwards, through
`PUT /v2/dashboard/resource/configs` (§34.10).

**Your own notes are kept.** The text goes between two markers:

```markdown
<!-- zimapp:managed:begin -->
> ⚠️ zimapp writes this block … replaced on the next `zimapp update` — put your
> own notes outside them, those are kept.

…the tip from the compose…
<!-- zimapp:managed:end -->
```

An update replaces **only** what is between the markers. If there are no markers
because someone had already written in the notebook, the block goes **above** that
text rather than over it. HTML comments work as markers because the editor renders
with `marked` and the bundle ships no sanitizer, so they end up as comment nodes —
invisible in the preview, visible in the textarea while editing. (That last part is
inferred from the library, not seen on screen, which is why the marker also reads
as plain English.)

Rules it follows, each pinned by a test: a dry run writes nothing, running twice
changes nothing, a changed tip replaces the block and nothing else, a compose
without `tips.before_install` leaves the notebook alone, and a failure to write is
a warning rather than a failed install — the app is up at that point.

## What the converter translates

| From the source | Becomes |
| --- | --- |
| multiple services | one app; `x-casaos.main` = WebUI service, all in one bridge network |
| `ports: ["8080:80"]` | long form with `published: "8080"` (string!) + `port_map` |
| host port taken or reserved by ZimaOS | next free port, with a note (see "Port check" below) |
| named volume `pgdata:` | bind to `/DATA/AppData/<app>/pgdata` |
| relative bind `./data` | bind to `/DATA/AppData/<app>/data` |
| absolute bind `/srv/app/data` | bind to `/DATA/AppData/<app>/data`, every move named in the notes — ZimaOS' root is read-only, docker cannot create the directory and the container would not start |
| `/media/*`, `/mnt/*` | stays unchanged (real host locations) |
| `/var/run/docker.sock`, `/dev/*`, `/etc/localtime` | stays unchanged (socket/device/clock) |
| `env_file: .env` | the file next to the source is fetched, values move into `environment` |
| `${DB_PASSWORD}` without a default | random value, reported in cleartext |
| `${FOO:-bar}` | `bar` |
| `${FOO:-bar}` **and** `FOO=baz` in the env file | `baz` — the env file wins, exactly as compose reads a `.env`. The form shows `baz` and names the default it overrides |
| a value typed into the field | wins over both, and lands in `image:` **and** `environment:` |
| `build:` | error — ZimaOS only installs prebuilt images (§4.4.1) |
| image name | app ID (`immich-server` → `immich`), title, directory name |

The WebUI service is not guessed, but derived: services with known
infrastructure images (postgres, redis, valkey, meilisearch …) are not eligible
for it. Can be overridden manually via `--main` or the dropdown.

### Port check

`--check-ports` reads the taken host ports from two sources and uses whichever
answers. Neither is complete on its own, so the output always names the source:

| Source | Needs | Sees | Blind to |
| --- | --- | --- | --- |
| app grid API (`--port-source api`) | credentials | ZimaOS-managed apps | foreign containers, host-native services |
| docker via SSH (`--port-source ssh`) | key login | every published container port | host-native services |

`auto` (the default) tries both. Ports ZimaOS occupies itself (22, 80, 443,
7681 …) are hardcoded and always avoided. If **no** source works, that is an
error — a port check that silently returns "nothing taken" is worse than none.

The API path is what makes the containerised zimapp useful: the image has no
SSH client, so `ssh` degrades to a visible note and the API carries the check.

In the web UI the credentials sit in **step 5, "Target system"**, next to the
checkbox that needs them — same fields the install step uses further down. They
used to live in step 7, which the UI only reveals after a successful Generate:
ticking the box on a fresh page then sent two empty credentials, the check
failed, and step 7 stayed hidden, so there was no way to supply what the error
message was asking for (found 2026-08-16).

## The rules the validator enforces

All verified on the live system, not copied from the docs:

1. **Auth:** the JWT belongs **raw** in the `Authorization` header. With the prefix `Bearer` including the space
   ZimaOS answers `invalid or expired jwt` — looks like a token problem,
   but is a header format problem.
2. **Install:** `POST /v2/app_management/compose`, `Content-Type: application/yaml`,
   body = raw compose.
3. **Uninstall:** `DELETE /v2/app_management/compose/{name}?delete_config_folder=true`
4. **Top-level `name:`** is mandatory — that is the app ID and the directory name.
5. 🔴 **`port_map` MUST be a string.** An int breaks the parser, and the app
   then disappears **silently** from the grid. Also applies to `published:`.
6. 🔴 **Decimal numbers need a period.** `memory: 14,92GB` → HTTP 400
   (`strconv.ParseFloat`). See "Known ZimaOS bug" below.
7. **Persistent data to `/DATA/AppData/<app>/`.** Drive-letter paths
   (`/media/sdb/…`) break after a reboot — use UUID-based paths.
   🔴 Absolute binds outside `/DATA` are moved under `/DATA/AppData/<app>/`,
   and each move is named. Two different reasons, both measured on 1.7.0-beta1:
   `/srv` and `/usr/local` are **not creatable** (root mounted read-only, docker
   fails at `mkdir /srv: read-only file system` and the container never starts),
   while `/etc`, `/opt` and `/var/lib` *are* writable as root but lie outside
   the app data area and are not persistence-safe. Untouched: `/media`, `/mnt`,
   sockets, devices, `/etc/localtime`, `/etc/timezone` and `/var/lib/docker`
   (the daemon's own state — an app mounting it means exactly that directory).
   If the source path already holds data, copy it over by hand.
8. **`icon` must be a reachable URL**, otherwise the tile stays empty.
   The validator checks this with a HEAD request and falls back to GET, because
   many small servers answer HEAD with 501. ⚠️ The CasaOS URL that reads like the
   obvious default, `…/all/default.png`, **404s** (checked 2026-07-19).
   🔴 **Reachable is not the same as right.** `…/all/box.png` resolves, so it
   passes this check — and puts the **Box.com logo** on the tile. It was the
   form's prefilled default until 2026-07-21 and shipped an Immich install that
   way. The field is empty now; after *Analyze*, zimapp looks the app id up at
   `icon.casaos.io`, then at `selfh.st/icons`, and only fills in what really
   answers. Nothing found → the field stays empty and says so. An empty tile is
   visible; a foreign logo looks like it worked.
9. 🔴 **No literal `$` in any value.** ZimaOS collapses the compose escape `$$`
   to `$` when it stores the file, and the `docker compose up` that follows
   substitutes that away (measured 2026-07-24 — see `invoiceninja.yml` above).
   The rule names the exact path (`services.nginx.command[2]`) and quotes the
   line, because the effect is invisible everywhere else: the container starts,
   the app status stays `running`, and only the container log knows why nothing
   answers. A `${VAR}` reference is *not* reported here — it has its own message.
10. 🔴 **ZimaOS fills in four variables, and only on install.** Measured
    2026-10-12 on v1.8.0-beta2 with a throwaway app and `docker inspect`:
    `$TZ` (the host's zone), `$PUID`/`$PGID` (`1000`) and `$AppID` (the app
    name, also in a volume source) arrive filled in — bare or in braces, and
    case-sensitive (`$appid` arrives empty). **Everything else arrives as an
    empty string**: `$PORT`, `$DATA_DIR` and `$APP_DATA_DIR`, although ZimaOS
    lists them as available, and every `${NAME:-default}` — the default is
    dropped, not used. The validator therefore lets those four through and
    blocks every other reference, bare `$NAME` included, naming where it sits.
    ZimaOS stores the substituted values (`TZ: Europe/Berlin`), and an update
    does not substitute at all — see `update` above.
11. ⚠️ **A single-file mount becomes a directory.** Measured 2026-10-12:
    `./nginx.conf:/etc/nginx/nginx.conf` converts to a bind from
    `/DATA/AppData/<app>/nginx-conf`; ZimaOS creates that as a **directory**,
    and the container stays `created` forever with *"Are you trying to mount a
    directory onto a file"* — the app status never says why. The validator
    warns when a mount target reads like a file name (it cannot inspect the
    image, so it is a warning, not a block). Prefer environment variables;
    otherwise put the file in place before installing.

### Store readiness (v2 app store protocol)

The ZimaOS app store (`IceWhaleTech/CasaOS-AppStore`, v2) requires three fields a
plain installation does not care about, so their absence is **warned** about, not
blocked — an app installs perfectly well without them, and that is exactly why
nobody notices they are missing until a store rejects the file:

- **`x-casaos.id`** — reverse-domain, at least two segments. Derived as
  `io.github.<owner>.<app>` **only** when the source is hosted on GitHub;
  otherwise the field stays empty. An invented domain in an identifier is worse
  than a missing one, because a store deduplicates on exactly this value.
  Set your own with `--app-id`.
- **`x-casaos.version`** — read off the image tag. An image on `:latest` cannot
  supply one, so the field stays empty rather than claiming "latest" is a
  version. Set it with `--app-version`.
- **`x-casaos.scheme`** — always `http` here, because that is all these generated
  port mappings ever are.

A malformed `id` *is* an error. Measured on 2026-07-24: ZimaOS v1.7.0-beta1 stores
all three unchanged on install (and adds `store_app_id` itself), so store metadata
costs nothing even for an app that never leaves the machine.

**Where such a file can go, measured the same day.** ZimaOS reads its app stores
from a list you can query (`GET /v2/app_management/appstore`) and add to
(`POST /appstore?url=…`, `DELETE /appstore/{id}`). Two things are worth knowing
before planning around it:

- v1.7.0-beta1 accepts **ZIP sources only**. Registering a v2 `store.json` URL
  answers `HTTP 200` and then does nothing — the source never appears in the
  list, and the service journal says `zip: not a valid zip file`. A store for
  today's ZimaOS therefore ships as a zip; the simplest form is a GitHub source
  archive of the store repo (`…/archive/refs/heads/main.zip`), which is exactly
  what the BigBear store does.
- The official store (`IceWhaleTech/CasaOS-AppStore`) documents a PR workflow,
  but on 2026-07-24 it had **30 open pull requests, the oldest 1039 days**, most
  of them "Add \<app\> to App Store" from outside contributors; the merged ones
  in that window came from maintainer accounts. Submitting is possible. Landing
  is a different question, and an own store is the path that does not depend on
  someone else's queue.

A worked example of that own store is
[chicohaager/zima-appstore](https://github.com/chicohaager/zima-appstore) ("Lintuxer
Apps"), which ships ten apps including the Invoice Ninja and Kopia files below.
Registering it, serving the apps through `GET /apps` and unregistering it again
without residue are all measured, and the App Store UI **does** render it as its
own group under community stores — the earlier note here said it did not, which
was the wrong protocol rather than missing metadata: the v3 catalog carries a
`repo_id` on every app record, and that is what the UI groups by.

🔴 **A registered store never syncs by itself.** No sync endpoint, no timer, and
a service restart does not trigger one either — a source is fetched when it is
registered and then never again, so a host can sit on a months-old catalog while
the published one has moved. The only way through is `DELETE` followed
immediately by `POST /v3/app_store/repo`. Measured again on 2026-08-14: after
publishing Kopia the host still knew 9 apps while the catalog had 10; after the
delete/re-register it knew 10. The witness is `GET /v3/app_store/hub/app/list`,
never the `POST`'s own answer.

Additionally validated: `x-casaos.main` points to an existing service,
`port_map` really is one of its published ports, no duplicate or
ZimaOS-reserved host ports, no `build:`, no `env_file:`, no
relative binds, no unresolved `${VAR}`, no `depends_on` pointing at nothing.

### Three traps that leave the app *running* and unusable

ZimaOS sees none of these: the container is up, the port answers, the tile is
there. They only show when someone tries to log in.

- **The app is told an address it is not reachable on.** A variable like
  `PAPERLESS_URL` / `APP_URL` naming port 8000 while the service publishes 8123
  → an app with an origin check (Django, Rails and friends) serves the page and
  rejects the login POST (§4.4.2). Correct as it stands only behind a reverse
  proxy — the warning says so.
- **A secret that is a well-known placeholder** (`change_me`, `secret`,
  `password`…) is an error: everyone who read the upstream compose knows it.
  An **empty** secret is only a warning, because whether it is fatal cannot be
  read off the file — measured on a live pterodactyl, where `MAIL_PASSWORD` is
  empty on purpose and everything works. Crying wolf here would teach people to
  ignore the whole class.
- **Half an admin account.** `*_ADMIN_USER` without `*_ADMIN_PASSWORD` (or the
  other way round): apps that create their superuser on first start create none,
  the app runs, and nobody gets in.

Each of these reads its evidence out of the compose file and quotes the value it
read. None of them guesses a framework from the image name — "looks like Django"
is not a measurement, and a warning built on it is noise on everything it gets
wrong. Measured against the six apps running here: zero false alarms, one honest
warning (that empty `MAIL_PASSWORD`).

## Known ZimaOS bug (v1.7.0-beta1)

The built-in "Benutzerdefinierte App installieren" UI (that is the label a German
browser locale shows — which is the whole point here) is **unusable in a German
browser locale**. It generates the memory limit with a
decimal comma (`memory: 14,92GB`), the Go backend parses it with
`strconv.ParseFloat` and rejects every installation:

```text
1 error(s) decoding:
* error decoding 'deploy.resources.limits.memory':
  strconv.ParseFloat: parsing "14,92": invalid syntax
```

Reproduced with two identical payloads that differ only in the separator:
comma → HTTP 400, period → HTTP 200.

`zimapp` is not affected by this, because it always writes values with a period
and validates that before sending.

## Link tiles — a tile that always opens the same address

An app tile builds its URL from the address the dashboard was opened with: open
ZimaOS via the LAN IP and the tile opens the LAN IP. An app that is only reachable
under one name (a Tailnet name served by `tailscale serve`, a reverse proxy domain,
anything with passkeys bound to its hostname) needs a **link tile** instead:

```bash
python3 zimapp.py link list --host 192.168.10.100
python3 zimapp.py link add "My App" https://node.example.ts.net:8447/ --icon icon.svg --host 192.168.10.100
python3 zimapp.py link rm "My App" --host 192.168.10.100      # by name or numeric id
```

`--icon` takes a URL, a `data:` URI or a local image file (embedded as a `data:` URI,
so the tile does not depend on a second server). A name that already exists is refused;
`rm` refuses an unknown or ambiguous name before deleting anything.

**ZimaOS 1.8.0:** links live in the dashboard database (`POST/GET/DELETE
/v2/dashboard/links`, the calls the dashboard's own "add link" dialog makes). The
1.7 recipe — appending to `/var/lib/casaos/1/link.json` — is written without error and
shows nothing. That is why `add` and `rm` do not trust their own 200: they read the
tile list (`/v2/dashboard/list`) back and fail if the link is not (or still) there.

## Tests

```bash
python3 -m unittest -v test_zimapp test_links    # without network and without host
```

Every test pins down a rule that has caused trouble before. Whoever changes a
rule has to come by there.

## Limitations

- **A Dockerfile is not built.** ZimaOS only installs prebuilt images
  (§4.4.1), which is why the Dockerfile source needs an `--image`. From the
  Dockerfile only `EXPOSE`/`VOLUME`/`ENV` are taken.
- **Network aliases and multiple networks are merged into one bridge
  network.** Service-to-service DNS via the service name is preserved;
  whoever builds on aliases has to rework it.
- **`docker inspect` runs on the ZimaOS host** via SSH — key login must be
  set up there (our ZimaOS notes §26.3/§26.4). Only `inspect`,
  `generate` and `--check-ports` need that; `convert` works without a host.
- **Do not forget after the deploy:** open the ZFW port, otherwise LAN timeout
  despite running containers (§13.2.2).

## Files

| File | Content |
| --- | --- |
| `zimapp.py` | CLI + the nine rules as a comment |
| `zimapp_core.py` | converter: fetch, detect, variables, rewrite, validate, API |
| `zimapp_web.py` | HTTP server and JSON API of the web UI |
| `static/` | UI (`index.html`, `app.js`, `styles.css` in the ZFW color scheme) |
| `zimapp_links.py` | link tiles on ZimaOS 1.8.0 (`zimapp.py link`) |
| `test_zimapp.py`, `test_links.py` | regression tests |
| `blueprints/` | tested recipes: pinned source, the values an app needs, expectations |
| `invoiceninja.yml` | finished, verified Invoice Ninja app (hand-built — the converter cannot do this one) |
| `soulsync.yml` | finished, verified SoulSync app (converted, then wired into ZimaOS' own media folders) |
| `slskd.yml` | finished, verified slskd app — SoulSync's download backend, sharing one folder with it |
| `jellyfin.yml` | finished, verified Jellyfin app — reads the same library read-only, GPU render node passed through |
| `onlyoffice.yml` | finished, verified ONLYOFFICE Docs app — one container, the editing engine a file app points at |
| `kopia.yml` | finished, verified Kopia app — encrypted backup of /DATA, read-only, passwords empty until you set them |
| `mediacms.yml` | finished, verified MediaCMS app — video portal, six containers; the one where a green curl login was wrong |
| `prometheus.yml` | finished, verified Prometheus app — metrics server; the one where the config lives in the image |
| `prometheus-exporters.yml` | finished, verified exporters app — node-exporter + cAdvisor, the targets `prometheus.yml` needs |
| `paperless-ngx.yml` | the compose the paperless-ngx blueprint generates, as installed |
| `zimapp-zimaos.yml` | ready-to-install ZimaOS compose on the released image |
| `Dockerfile`, `zimapp-src.yml` | build and deployment as a ZimaOS app |
| `docs/` | the screenshots in this README |
| `.github/workflows/` | the weekly blueprint drift check |

---

## ☕ Support

If this project saves you time, you can buy me a coffee — it keeps the side projects going.

<!-- bmc-button -->
[![Buy Me A Coffee](https://img.buymeacoffee.com/button-api/?text=Buy%20me%20a%20coffee&emoji=%E2%98%95&slug=holgi18114&button_colour=FFDD00&font_colour=000000&font_family=Cookie&outline_colour=000000&coffee_colour=ffffff)](https://buymeacoffee.com/holgi18114)

… or scan the code:

<a href="https://buymeacoffee.com/holgi18114"><img src=".github/bmc-qr.png" alt="Buy Me a Coffee QR code" width="160"></a>
