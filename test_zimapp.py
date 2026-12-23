#!/usr/bin/env python3
"""
Regression tests for the converter — they run without a network and without a ZimaOS host.

Run with:  python3 -m unittest -v test_zimapp

Every test pins down exactly one rule that has already bitten us once.
Whoever changes a rule has to come by here.
"""

import json
import os
import sys
import tempfile
import textwrap
import unittest

import yaml

import zimapp_core as core

META = {"name": "demo", "title": "Demo", "category": "Utilities",
        "icon": "https://example.invalid/icon.png", "tagline": "Test"}


def build(compose_text, meta=None, options=None):
    doc = yaml.safe_load(textwrap.dedent(compose_text))
    result, info = core.convert(doc, dict(META, **(meta or {})), options or {})
    return result, info, core.dump(result)


class ComposeConversion(unittest.TestCase):

    def test_port_map_is_a_string(self):
        """Rule 5: an int breaks the ZimaOS parser, the tile vanishes wordlessly."""
        result, _, text = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
        """)
        self.assertIsInstance(result["x-casaos"]["port_map"], str)
        self.assertIn("port_map: '8080'", text)

    def test_published_is_a_string(self):
        _, _, text = build("""
            services:
              app: {image: nginx, ports: ["8080:80"]}
        """)
        self.assertIn("published: '8080'", text)

    def test_reserved_port_is_moved(self):
        """80 belongs to ZimaOS itself — otherwise the app collides with the gateway."""
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["80:80"]}
        """)
        self.assertNotEqual(result["x-casaos"]["port_map"], "80")

    def test_taken_host_port_is_moved(self):
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"]}
        """, options={"used_ports": {8080, 8081}})
        self.assertEqual(result["x-casaos"]["port_map"], "8082")

    def test_decimal_separator_is_a_period(self):
        """Rule 6: '14,92GB' → strconv.ParseFloat → HTTP 400."""
        _, _, text = build("""
            services:
              app: {image: nginx, ports: ["8080:80"]}
        """, meta={"memory": "14,92GB", "cpus": "2,00"})
        self.assertIn("memory: 14.92GB", text)
        self.assertNotIn(",", text.split("deploy:")[1].split("x-casaos:")[0])

    def test_named_volume_becomes_bind_under_data(self):
        """Rule 7: the ZimaOS redirections only take effect under /DATA/AppData."""
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["pgdata:/var/lib/data"]}
            volumes:
              pgdata:
        """)
        vol = result["services"]["app"]["volumes"][0]
        self.assertEqual(vol["type"], "bind")
        self.assertEqual(vol["source"], "/DATA/AppData/demo/pgdata")
        self.assertNotIn("volumes", result)   # top-level volumes block is dropped

    def test_relative_bind_is_rewritten(self):
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["./data:/data"]}
        """)
        self.assertEqual(result["services"]["app"]["volumes"][0]["source"],
                         "/DATA/AppData/demo/data")

    def test_socket_is_left_untouched(self):
        """A rewritten Docker socket would be broken, not a data directory."""
        result, _, _ = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
                volumes: ["/var/run/docker.sock:/var/run/docker.sock:ro"]
        """)
        vol = result["services"]["app"]["volumes"][0]
        self.assertEqual(vol["source"], "/var/run/docker.sock")
        self.assertTrue(vol["read_only"])

    def test_main_is_not_the_database(self):
        """x-casaos.main has to point at the WebUI, not at Postgres."""
        result, info, _ = build("""
            services:
              db: {image: postgres:16, ports: ["5432:5432"]}
              web: {image: myapp, ports: ["8080:80"]}
        """)
        self.assertEqual(info["main"], "web")
        self.assertEqual(result["x-casaos"]["main"], "web")

    def test_app_id_comes_from_the_main_service(self):
        """The first service is often the broker — then /DATA/AppData would be named wrongly."""
        doc = yaml.safe_load(textwrap.dedent("""
            services:
              broker: {image: redis:8}
              webserver: {image: ghcr.io/paperless-ngx/paperless-ngx, ports: ["8000:8000"]}
        """))
        result, _ = core.convert(doc, {"category": "Documents"}, {})
        self.assertEqual(result["name"], "paperless-ngx")

    def test_all_services_share_one_network(self):
        """Without a shared network the app does not find its database via DNS (§3.4)."""
        result, _, _ = build("""
            services:
              db: {image: postgres:16}
              web: {image: myapp, ports: ["8080:80"]}
        """)
        self.assertEqual(list(result["networks"]), ["demo-network"])
        for svc in result["services"].values():
            self.assertEqual(svc["networks"], ["demo-network"])

    def test_build_without_image_is_an_error(self):
        """ZimaOS does not build images (§4.4.1) — that must not slip through silently."""
        with self.assertRaises(core.ConvertError):
            build("""
                services:
                  app: {build: ., ports: ["8080:80"]}
            """)

    def test_service_without_a_port_is_an_error(self):
        with self.assertRaises(core.ConvertError):
            build("""
                services:
                  db: {image: postgres:16}
            """)

    def test_env_file_is_resolved(self):
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], env_file: .env}
        """, options={"env_defaults": {"FOO": "bar"}, "env_source": "http://x/.env"})
        self.assertNotIn("env_file", result["services"]["app"])
        self.assertIn("FOO=bar", result["services"]["app"]["environment"])

    def test_env_file_without_values_is_reported(self):
        result, info, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], env_file: .env}
        """)
        self.assertNotIn("env_file", result["services"]["app"])
        self.assertTrue(any("env_file" in w for w in info["warnings"]))

    def test_tz_is_added_but_not_overwritten(self):
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], environment: ["TZ=UTC"]}
              db: {image: postgres:16}
        """)
        self.assertIn("TZ=UTC", result["services"]["app"]["environment"])
        # ZimaOS fills $TZ with the box's own zone — a fixed one would be wrong
        # for every install outside it (measured 2026-10-12).
        self.assertIn("TZ=$TZ", result["services"]["db"]["environment"])
        self.assertFalse(any("Europe/Berlin" in str(e)
                             for s in result["services"].values()
                             for e in s.get("environment") or []))


class Variables(unittest.TestCase):

    def test_default_is_used(self):
        text, generated = core.resolve_variables("a: ${FOO:-bar}", {})
        self.assertEqual(text, "a: bar")
        self.assertEqual(generated, {})

    def test_user_value_beats_the_default(self):
        text, _ = core.resolve_variables("a: ${FOO:-bar}", {"FOO": "baz"})
        self.assertEqual(text, "a: baz")

    def test_secret_is_generated_and_reported(self):
        text, generated = core.resolve_variables("p: ${DB_PASSWORD}", {})
        self.assertIn("DB_PASSWORD", generated)
        self.assertNotIn("${", text)

    def test_same_variable_gets_the_same_value(self):
        """Otherwise the app and the database know different passwords."""
        text, _ = core.resolve_variables("a: ${DB_PASSWORD}\nb: ${DB_PASSWORD}", {})
        a, b = [line.split(": ", 1)[1] for line in text.splitlines()]
        self.assertEqual(a, b)

    def test_without_autofill_it_stays_unresolved(self):
        text, generated = core.resolve_variables("p: ${DB_PASSWORD}", {}, autofill_secrets=False)
        self.assertIn("${DB_PASSWORD}", text)
        self.assertEqual(generated, {})

    def test_dotenv_parser(self):
        values = core.parse_dotenv("# comment\nexport A=1\nB=\"two\"\nbroken\n")
        self.assertEqual(values, {"A": "1", "B": "two"})


class Validator(unittest.TestCase):

    def _minimal(self, **over):
        doc = {
            "name": "demo",
            "services": {"app": {"image": "nginx", "ports": [
                {"mode": "ingress", "target": 80, "published": "8080", "protocol": "tcp"}]}},
            "x-casaos": {"main": "app", "port_map": "8080", "icon": "http://x/i.png",
                         "title": {"en_us": "Demo"}, "description": {"en_us": "Demo"},
                         "category": "Utilities"},
        }
        doc.update(over)
        return core.dump(doc)

    def test_clean_compose_has_no_problems(self):
        problems, _ = core.validate(self._minimal())
        self.assertEqual(problems, [])

    def test_int_port_map_is_detected(self):
        text = self._minimal().replace("port_map: '8080'", "port_map: 8080")
        problems, _ = core.validate(text)
        self.assertTrue(any("port_map" in p for p in problems))

    def test_port_map_without_a_matching_port_is_detected(self):
        text = self._minimal().replace("port_map: '8080'", "port_map: '9999'")
        problems, _ = core.validate(text)
        self.assertTrue(any("9999" in p for p in problems))

    def test_comma_in_memory_is_detected(self):
        text = self._minimal().replace(
            "ports:", "deploy:\n      resources:\n        limits:\n          memory: 14,92GB\n    ports:")
        problems, _ = core.validate(text)
        self.assertTrue(any("comma" in p for p in problems))

    def test_unresolved_variable_is_a_blocker(self):
        problems, _ = core.validate(self._minimal().replace("nginx", "nginx:${TAG}"))
        self.assertTrue(any("Unresolved variables" in p for p in problems))

    def test_a_variable_in_a_COMMENT_is_not_a_blocker(self):
        """Measured 2026-08-24: a ${...} in a comment was reported as a blocker.

        Comments never reach the compose parser — they cannot start the stack
        faulty. The docstring of validate() says "works structurally on the
        parsed YAML", but the variable check ran as a regex over the raw text.
        A check that complains during normal work gets clicked away — and after
        that it no longer protects where it would be right.
        """
        text = "# Note: do NOT use ${PLACEHOLDERS}, ZimaOS ships no variable file\n" \
               + self._minimal()
        problems, _ = core.validate(text)
        self.assertFalse(any("Unresolved variables" in p for p in problems), problems)

    def test_a_variable_in_a_VALUE_is_still_a_blocker(self):
        """Counter-check to the test above.

        Without this half, a check that no longer reports anything at all would
        pass without complaint.
        """
        text = "# harmless comment without variables\n" \
               + self._minimal().replace("nginx", "nginx:${TAG}")
        problems, _ = core.validate(text)
        self.assertTrue(any("Unresolved variables" in p for p in problems), problems)

    def test_a_hash_inside_a_quoted_string_is_not_a_comment(self):
        """A '#' inside quotes is text, not a comment.

        Cutting comments off line by line mangles exactly such values and
        misses the variable behind it.
        """
        doc = yaml.safe_load(self._minimal())
        doc["services"]["app"]["environment"] = ["MOTTO=hash # no ${VARIABLE} here"]
        problems, _ = core.validate(core.dump(doc))
        self.assertTrue(any("Unresolved variables" in p for p in problems), problems)

    def test_literal_dollar_in_a_value_is_a_blocker(self):
        """Measured: ZimaOS stores '$$' as '$', then compose eats it.

        The file that broke was an nginx config written by the container's own
        command — it arrived as `try_files  / /index.php?;`, nginx answered 502
        and no layer in between said a word.
        """
        doc = yaml.safe_load(self._minimal())
        doc["services"]["app"]["command"] = ["/bin/sh", "-c", "echo try_files $$uri; nginx"]
        problems, _ = core.validate(core.dump(doc))
        self.assertTrue(any("literal '$'" in p for p in problems), problems)
        self.assertTrue(any("services.app.command[2]" in p for p in problems), problems)

    def test_a_password_with_a_dollar_is_caught_too(self):
        """Same trap, undramatic disguise: a generated secret containing '$'."""
        doc = yaml.safe_load(self._minimal())
        doc["services"]["app"]["environment"] = ["ADMIN_PASSWORD=abc$def"]
        problems, _ = core.validate(core.dump(doc))
        # '$def' is a reference compose substitutes — ZimaOS turns it into
        # 'abc'. It must block, and say where, or nobody finds the password.
        self.assertTrue(any("${def} (services.app.environment[0])" in p for p in problems),
                        problems)

    def test_a_dollar_that_starts_no_reference_is_a_literal(self):
        doc = yaml.safe_load(self._minimal())
        doc["services"]["app"]["environment"] = ["ADMIN_PASSWORD=abc$1x"]
        problems, _ = core.validate(core.dump(doc))
        self.assertTrue(any("literal '$'" in p for p in problems), problems)

    def test_a_variable_reference_is_not_reported_twice(self):
        """${TAG} already has its own message — it must not also count as a '$'."""
        problems, _ = core.validate(self._minimal().replace("nginx", "nginx:${TAG}"))
        self.assertFalse(any("literal '$'" in p for p in problems), problems)

    def test_main_must_exist(self):
        text = self._minimal().replace("main: app", "main: doesnotexist")
        problems, _ = core.validate(text)
        self.assertTrue(any("doesnotexist" in p for p in problems))

    def test_env_file_is_a_blocker(self):
        text = self._minimal().replace("image: nginx", "image: nginx\n    env_file: .env")
        problems, _ = core.validate(text)
        self.assertTrue(any("env_file" in p for p in problems))

    def test_env_file_with_an_absolute_host_path_is_only_a_warning(self):
        """An installed app can read a file ZimaOS keeps on the host.

        Immich on the test NAS was installed with env_file /var/lib/casaos/apps/immich/.env
        (310 bytes, root, measured 2026-11-10). The blocker made `zimapp update`
        refuse every image bump AND the rollback with the unchanged compose — the
        Hermes rollback had already stopped the containers, Immich stayed down 24 h.
        A relative .env still blocks (it never exists on the host, KB §5)."""
        for form in ("env_file: /var/lib/casaos/apps/app/.env",
                     "env_file:\n    - /var/lib/casaos/apps/app/.env"):
            text = self._minimal().replace("image: nginx", "image: nginx\n    " + form)
            problems, warnings = core.validate(text)
            self.assertFalse(any("env_file" in p for p in problems), (form, problems))
            self.assertTrue(any("/var/lib/casaos/apps/app/.env" in w for w in warnings), (form, warnings))
        mixed = self._minimal().replace("image: nginx", "image: nginx\n    env_file:\n    - /abs/.env\n    - .env")
        problems, _ = core.validate(mixed)
        self.assertTrue(any("'.env'" in p for p in problems), problems)

    def test_duplicate_host_port_is_detected(self):
        doc = yaml.safe_load(self._minimal())
        doc["services"]["b"] = {"image": "x", "ports": [
            {"mode": "ingress", "target": 90, "published": "8080", "protocol": "tcp"}]}
        problems, _ = core.validate(core.dump(doc))
        self.assertTrue(any("8080" in p for p in problems))

    def test_broken_yaml_is_the_first_error(self):
        problems, _ = core.validate("name: [unclosed\n")
        self.assertEqual(len(problems), 1)
        self.assertIn("not parsable", problems[0])


class ZimaosVariables(unittest.TestCase):
    """What the install API substitutes, measured 2026-10-12 on the second test NAS (v1.8.0-beta2).

    A throwaway app carried every form below; `docker inspect` showed TZ, PUID,
    PGID and AppID filled in, everything else empty — ${FOO:-bar} included.
    """

    def _with_env(self, env, volumes=None):
        doc = yaml.safe_load(Validator._minimal(Validator()))
        doc["services"]["app"]["environment"] = env
        if volumes:
            doc["services"]["app"]["volumes"] = volumes
        return core.validate(core.dump(doc))[0]

    def test_zimaos_variables_pass_bare_and_braced(self):
        problems = self._with_env(
            ["TZ=$TZ", "B=${TZ}", "PUID=$PUID", "PGID=${PGID}", "ID=$AppID"],
            [{"type": "bind", "source": "/DATA/AppData/$AppID", "target": "/data"}])
        self.assertEqual(problems, [])

    def test_the_names_are_case_sensitive(self):
        """$appid arrived empty — only $AppID is filled in."""
        problems = self._with_env(["ID=$appid"])
        self.assertTrue(any("${appid}" in p for p in problems), problems)

    def test_listed_but_empty_variables_are_named(self):
        for name in ("PORT", "DATA_DIR", "APP_DATA_DIR"):
            with self.subTest(name=name):
                problems = self._with_env([f"X=${name}"])
                self.assertTrue(any("Unresolved variables" in p and "measured empty" in p
                                    for p in problems), problems)

    def test_a_default_does_not_rescue_a_variable(self):
        """${FOO:-bar} arrived as '' — the default is dropped, not used."""
        problems = self._with_env(["X=${FOO:-bar}"])
        self.assertTrue(any("${FOO}" in p for p in problems), problems)

    def test_a_bare_unknown_variable_blocks(self):
        problems = self._with_env(["X=$FOO"])
        self.assertTrue(any("${FOO}" in p for p in problems), problems)

    def test_double_dollar_is_still_a_literal(self):
        """'a$$b' arrived as 'a'."""
        problems = self._with_env(["X=a$$b"])
        self.assertTrue(any("literal '$'" in p for p in problems), problems)

    def test_resolve_keeps_zimaos_variables_for_zimaos(self):
        text, _ = core.resolve_variables("a: ${TZ:-Etc/UTC}\nb: ${PUID}\n", {})
        self.assertEqual(text, "a: ${TZ}\nb: ${PUID}\n")

    def test_a_user_value_still_wins_over_zimaos(self):
        text, _ = core.resolve_variables("a: ${TZ:-Etc/UTC}", {"TZ": "Asia/Tokyo"})
        self.assertEqual(text, "a: Asia/Tokyo")

    def test_zimaos_variables_are_not_asked_for(self):
        names = [v["name"] for v in core.find_variables("a: ${TZ}\nb: ${DB_PASS}\n")]
        self.assertEqual(names, ["DB_PASS"])

    # The stored compose as the API returned it for the probe (values only).
    STORED = {"name": "dollarprobe", "services": {"dollarprobe": {
        "image": "alpine:3.20",
        "environment": {"P_TZ": "Europe/Berlin", "P_PUID": "1000", "P_APPID": "dollarprobe"},
        "volumes": [{"type": "bind", "source": "/DATA/AppData/dollarprobe", "target": "/data",
                     "bind": {"create_host_path": True}}]}},
        "x-casaos": {"main": "dollarprobe"}}
    SENT = {"name": "dollarprobe", "services": {"dollarprobe": {
        "image": "alpine:3.20",
        "environment": ["P_TZ=$TZ", "P_PUID=${PUID}", "P_APPID=$AppID"],
        "volumes": [{"type": "bind", "source": "/DATA/AppData/$AppID", "target": "/data",
                     "bind": {"create_host_path": True}}]}},
        "x-casaos": {"main": "dollarprobe"}}

    def test_a_substituted_value_is_not_a_change(self):
        """Without this, wait_for_update would never see a $TZ compose applied."""
        self.assertEqual(core.compose_diff(self.STORED, self.SENT), [])

    def test_a_real_change_next_to_a_variable_still_shows(self):
        sent = json.loads(json.dumps(self.SENT))
        sent["services"]["dollarprobe"]["image"] = "alpine:3.21"
        paths = [c["path"] for c in core.compose_diff(self.STORED, sent)]
        self.assertEqual(paths, ["services.dollarprobe.image"])

    def test_an_update_gets_the_installed_values_written_in(self):
        """A PUT does not substitute: the container got the literal 'TZ=$TZ'."""
        text = core.text_for_update(core.dump(self.SENT), self.STORED)
        env = yaml.safe_load(text)["services"]["dollarprobe"]["environment"]
        self.assertEqual(env, ["P_TZ=Europe/Berlin", "P_PUID=1000", "P_APPID=dollarprobe"])
        self.assertNotIn("$", text)

    def test_a_text_without_zimaos_variables_is_sent_as_is(self):
        text = "name: x\nservices:\n  a:\n    image: nginx  # kept\n"
        self.assertEqual(core.text_for_update(text, self.STORED), text)

    def test_a_leftover_literal_is_not_learned(self):
        """An earlier unsubstituted update left 'TZ: $TZ' stored — that is no value."""
        stored = json.loads(json.dumps(self.STORED))
        stored["services"]["dollarprobe"]["environment"]["P_TZ"] = "$TZ"
        with self.assertRaises(core.ConvertError) as ctx:
            core.text_for_update(core.dump(self.SENT), stored)
        self.assertIn("$TZ", str(ctx.exception))

    def test_a_value_nobody_can_name_is_refused(self):
        sent = json.loads(json.dumps(self.SENT))
        sent["services"]["dollarprobe"]["environment"].append("NEW_TZ=$PGID")
        with self.assertRaises(core.ConvertError):
            core.text_for_update(core.dump(sent), self.STORED)

    def test_an_unchanged_container_id_is_not_applied(self):
        """Measured: stored compose said MARK=v3, image matched, container ran v2."""
        before = {"dollarprobe": "aaa111"}
        same = {"dollarprobe": {"id": "aaa111"}}
        fresh = {"dollarprobe": {"id": "bbb222"}}
        self.assertEqual(len(core.not_recreated(before, same, ["dollarprobe"])), 1)
        self.assertEqual(core.not_recreated(before, fresh, ["dollarprobe"]), [])
        self.assertEqual(core.not_recreated(before, same, []), [])

    def test_only_touched_services_must_be_recreated(self):
        changes = [{"path": "services.app.environment.MARK"}, {"path": "x-casaos.title"}]
        self.assertEqual(core.changed_services(changes), ["app"])

    def test_the_caller_document_is_not_touched(self):
        sent = json.loads(json.dumps(self.SENT))
        core.compose_diff(self.STORED, sent)
        self.assertEqual(sent, self.SENT)


class SingleFileMounts(unittest.TestCase):
    """Measured 2026-10-12 on the second test NAS: './nginx.conf:/etc/nginx/nginx.conf' became the
    directory /DATA/AppData/filemount/nginx-conf, and the container stayed
    'created' with "Are you trying to mount a directory onto a file"."""

    def _warnings(self, volumes):
        doc = yaml.safe_load(Validator._minimal(Validator()))
        doc["services"]["app"]["volumes"] = volumes
        return core.validate(core.dump(doc))[1]

    def test_the_measured_case_warns(self):
        w = self._warnings([{"type": "bind", "source": "/DATA/AppData/demo/nginx-conf",
                             "target": "/etc/nginx/nginx.conf", "read_only": True}])
        self.assertTrue(any("single FILE" in x for x in w), w)

    def test_a_directory_does_not_warn(self):
        for target in ("/usr/share/nginx/html", "/etc/nginx/conf.d", "/data", "/srv/.config"):
            with self.subTest(target=target):
                w = self._warnings([{"type": "bind", "source": "/DATA/AppData/demo/x",
                                     "target": target}])
                self.assertFalse(any("single FILE" in x for x in w), w)

    def test_a_host_passthrough_file_does_not_warn(self):
        """The docker socket exists on the host — nothing gets created."""
        w = self._warnings(["/var/run/docker.sock:/var/run/docker.sock"])
        self.assertFalse(any("single FILE" in x for x in w), w)


class PortSources(unittest.TestCase):
    """Port collection from the app grid API and from docker-over-SSH.

    Both sources are stubbed — the point is the combination logic and, above
    all, that a failing source becomes a visible note instead of silence.
    """

    GRID = json.dumps({"data": [
        {"name": "uptime-kuma", "port": "3001", "status": "running"},
        {"name": "paperless-ngx", "port": "8000", "status": "running"},
        {"name": "broken", "port": "", "status": "failed"},      # must not crash
        {"name": "noport", "status": "running"},                 # key missing entirely
    ]})

    def setUp(self):
        self._api, self._login, self._ssh = core.api, core.login, core.used_host_ports
        core.login = lambda h, u, p: "token"
        core.api = lambda *a, **kw: (200, self.GRID)

    def tearDown(self):
        core.api, core.login, core.used_host_ports = self._api, self._login, self._ssh

    def test_api_reads_app_ports(self):
        self.assertEqual(core.used_app_ports("h", "u", "p"), {3001, 8000})

    def test_api_rejects_non_200(self):
        core.api = lambda *a, **kw: (401, "nope")
        with self.assertRaises(core.ConvertError):
            core.used_app_ports("h", "u", "p")

    def test_both_sources_are_merged(self):
        core.used_host_ports = lambda host, ssh_user: {8000, 9000}
        ports, notes = core.collect_used_ports("h", ssh_user="zima", user="u", password="p")
        self.assertEqual(ports, {3001, 8000, 9000})
        self.assertEqual(len(notes), 2)

    def test_api_alone_is_enough(self):
        """Inside a container there is no SSH key — the API has to carry it."""
        def no_ssh(host, ssh_user):
            raise core.ConvertError("permission denied")
        core.used_host_ports = no_ssh
        ports, notes = core.collect_used_ports("h", ssh_user="zima", user="u", password="p")
        self.assertEqual(ports, {3001, 8000})
        self.assertTrue(any("unusable" in n for n in notes))

    def test_missing_credentials_are_named(self):
        core.used_host_ports = lambda host, ssh_user: {9000}
        ports, notes = core.collect_used_ports("h", ssh_user="zima")
        self.assertEqual(ports, {9000})
        self.assertTrue(any("no credentials" in n for n in notes))

    def test_no_working_source_is_an_error(self):
        """Never return an empty set quietly — that would look like 'nothing taken'."""
        def no_ssh(host, ssh_user):
            raise core.ConvertError("permission denied")
        core.used_host_ports = no_ssh
        with self.assertRaises(core.ConvertError) as ctx:
            core.collect_used_ports("h", ssh_user="zima")
        self.assertIn("no source worked", str(ctx.exception))

    def test_nothing_given_names_both_missing_inputs(self):
        """With neither source configured, both have to appear — one alone reads
        like the other was never planned."""
        with self.assertRaises(core.ConvertError) as ctx:
            core.collect_used_ports("h")
        message = str(ctx.exception)
        self.assertIn("no credentials given", message)
        self.assertIn("no SSH user given", message)
        self.assertIn("username and password", message)
        self.assertIn("SSH user that has a key login", message)

    def test_advice_does_not_ask_for_what_was_already_given(self):
        """The regression in the advice line: it told a user who had just typed
        their login to 'pass credentials', while the real fault was the host.
        """
        def refused(host, user, password):
            raise core.ConvertError("h not reachable: [Errno 111] Connection refused")

        def no_ssh(host, ssh_user):
            raise core.ConvertError("permission denied")

        real_api = core.used_app_ports
        core.used_app_ports = refused
        core.used_host_ports = no_ssh          # tearDown puts the real one back
        try:
            with self.assertRaises(core.ConvertError) as ctx:
                core.collect_used_ports("h", ssh_user="zima", user="u", password="p")
        finally:
            core.used_app_ports = real_api
        message = str(ctx.exception)
        self.assertNotIn("username and password", message)
        self.assertNotIn("SSH user that has a key login", message)
        self.assertIn("check host and login", message)

    def test_missing_ssh_binary_degrades(self):
        """Inside the container there is no ssh binary at all.

        FileNotFoundError is not a ConvertError, so without translation it
        escapes collect_used_ports and kills the whole request with a 500 —
        which is exactly what happened live before this was fixed.
        """
        core.used_host_ports = self._ssh                       # real implementation
        real_run = core.subprocess.run

        def no_ssh_binary(*a, **kw):
            raise FileNotFoundError(2, "No such file or directory: 'ssh'")
        core.subprocess.run = no_ssh_binary
        try:
            ports, notes = core.collect_used_ports("h", ssh_user="zima", user="u", password="p")
        finally:
            core.subprocess.run = real_run
        self.assertEqual(ports, {3001, 8000})                  # API carried it
        self.assertTrue(any("no 'ssh' client" in n for n in notes))

    def test_source_selection_is_respected(self):
        core.used_host_ports = lambda host, ssh_user: {9000}
        ports, _ = core.collect_used_ports("h", ssh_user="zima", user="u", password="p",
                                           sources=("api",))
        self.assertEqual(ports, {3001, 8000})

    def test_taken_port_is_avoided_end_to_end(self):
        """The whole point: a port the grid reports must not be proposed again."""
        doc = yaml.safe_load("services:\n  app: {image: x, ports: ['8000:80']}\n")
        result, _ = core.convert(doc, dict(META), {"used_ports": core.used_app_ports("h", "u", "p")})
        self.assertNotEqual(result["x-casaos"]["port_map"], "8000")


class Blueprints(unittest.TestCase):
    """The catalogue itself is data — a broken blueprint must be caught here."""

    def test_shipped_blueprints_load(self):
        entries = core.list_blueprints()
        self.assertTrue(entries, "no blueprints found — the catalogue is empty")
        for entry in entries:
            bp = core.load_blueprint(entry["name"])
            self.assertTrue(bp["source"].startswith("http"), bp["name"])
            self.assertTrue(bp.get("expect"),
                            f"{bp['name']} has no expect block — then 'tested' means nothing")

    def test_verified_block_uses_host_not_on(self):
        """`on:` in YAML 1.1 is the boolean True, so verified.on is unreadable by name."""
        for entry in core.list_blueprints():
            bp = core.load_blueprint(entry["name"])
            verified = bp.get("verified") or {}
            self.assertNotIn(True, verified.keys(),
                             f"{bp['name']}: use 'host:' instead of 'on:' in the verified block")
            if verified:
                self.assertIn("host", verified)

    def test_listing_is_json_serialisable(self):
        """An unquoted YAML date becomes datetime.date — json chokes on it.

        That crashed /api/defaults with a 500 and no body at all, so the UI
        could not even show the catalogue.
        """
        json.dumps(core.list_blueprints())

    def test_missing_field_is_an_error(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as fh:
            fh.write("name: broken\n")            # source missing
        with self.assertRaises(core.ConvertError):
            core.load_blueprint(fh.name)

    def test_unknown_blueprint_names_the_alternatives(self):
        with self.assertRaises(core.ConvertError) as ctx:
            core.load_blueprint("does-not-exist")
        self.assertIn("Available", str(ctx.exception))

    def test_pin_rewrites_the_raw_url(self):
        bp = {"source": "https://raw.githubusercontent.com/o/r/main/d/c.yml", "pin": "abc123"}
        url, pinned = core.blueprint_source_url(bp)
        self.assertTrue(pinned)
        self.assertIn("/abc123/", url)
        self.assertNotIn("/main/", url)

    def test_without_pin_the_url_stays(self):
        bp = {"source": "https://example.invalid/c.yml"}
        url, pinned = core.blueprint_source_url(bp)
        self.assertFalse(pinned)
        self.assertEqual(url, bp["source"])

    def test_env_placeholders_use_the_assigned_port(self):
        """The whole reason env is applied after convert(): the port is only known then."""
        doc = {"services": {"web": {"environment": ["TZ=Europe/Berlin"]}}}
        bp = {"name": "t", "env": {"web": {"URL": "${scheme}://${host}:${port}",
                                          "KEY": "${generate:16}"}}}
        generated = core.apply_blueprint_env(doc, bp, "10.0.0.5", "8001", "t")
        env = doc["services"]["web"]["environment"]
        self.assertIn("URL=http://10.0.0.5:8001", env)
        self.assertIn("KEY", generated)
        self.assertTrue(any(e.startswith("KEY=") and len(e) > 12 for e in env))

    def test_env_overrides_an_existing_value(self):
        doc = {"services": {"web": {"environment": ["TZ=UTC", "A=old"]}}}
        core.apply_blueprint_env(doc, {"name": "t", "env": {"web": {"A": "new"}}}, "h", "1", "t")
        self.assertIn("A=new", doc["services"]["web"]["environment"])
        self.assertNotIn("A=old", doc["services"]["web"]["environment"])

    def test_renamed_upstream_service_is_an_error(self):
        """If upstream renames the service, the blueprint must fail loudly, not quietly skip."""
        doc = {"services": {"webserver": {}}}
        with self.assertRaises(core.ConvertError) as ctx:
            core.apply_blueprint_env(doc, {"name": "t", "env": {"web": {"A": "1"}}}, "h", "1", "t")
        self.assertIn("does not exist", str(ctx.exception))


class Expectations(unittest.TestCase):
    """Expectations run against a real server — a stub would not prove much."""

    @classmethod
    def setUpClass(cls):
        import threading

        import zimapp_web
        cls.httpd = zimapp_web.ThreadingHTTPServer(("127.0.0.1", 0), zimapp_web.Handler)
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_status_and_payload_hold(self):
        results = core.run_expectations(self.base, [
            {"http": "/icon.svg", "status": 200, "contains": "<svg", "min_bytes": 200},
        ])
        self.assertTrue(results[0]["ok"], results[0]["detail"])

    def test_status_alone_is_not_enough(self):
        """A 200 with the wrong payload must fail — that is the entire point."""
        results = core.run_expectations(self.base, [
            {"http": "/icon.svg", "status": 200, "contains": "this is not in there"},
        ])
        self.assertFalse(results[0]["ok"])
        self.assertIn("missing in body", results[0]["detail"])

    def test_absent_catches_error_text(self):
        results = core.run_expectations(self.base, [
            {"http": "/icon.svg", "absent": "svg"},
        ])
        self.assertFalse(results[0]["ok"])
        self.assertIn("must not appear", results[0]["detail"])

    def test_missing_page_fails(self):
        results = core.run_expectations(self.base, [{"http": "/nope", "status": 200}])
        self.assertFalse(results[0]["ok"])

    def test_unreachable_host_fails_without_raising(self):
        results = core.run_expectations("http://127.0.0.1:9", [{"http": "/", "status": 200}])
        self.assertFalse(results[0]["ok"])
        self.assertIn("not reachable", results[0]["detail"])

    def test_min_bytes_catches_an_empty_body(self):
        results = core.run_expectations(self.base, [{"http": "/icon.svg", "min_bytes": 999999}])
        self.assertFalse(results[0]["ok"])
        self.assertIn("bytes", results[0]["detail"])


class PostInstall(unittest.TestCase):
    """The follow-up between "accepted" and "actually usable".

    The grid and SSH are stubbed; what is under test is the sequencing and —
    above all — that a failure names its cause instead of just saying "failed".
    """

    def setUp(self):
        self._login, self._api, self._ssh_docker = core.login, core.api, core.ssh_docker
        self._sleep = core.time.sleep
        core.login = lambda h, u, p: "token"
        core.time.sleep = lambda s: None                  # no real waiting in tests

    def tearDown(self):
        core.login, core.api, core.ssh_docker = self._login, self._api, self._ssh_docker
        core.time.sleep = self._sleep

    def _grid(self, *states):
        """Return a different grid on each call, so a transition can be tested."""
        seq = list(states)

        def fake(*a, **kw):
            state = seq.pop(0) if len(seq) > 1 else seq[0]
            data = [] if state is None else [{"name": "app", "status": state, "port": "8080"}]
            return 200, json.dumps({"data": data})
        return fake

    def test_waits_until_running(self):
        core.api = self._grid(None, "installing", "running")
        ok, status, port, waited = core.wait_for_app("h", "app", "u", "p", timeout=30, interval=1)
        self.assertTrue(ok)
        self.assertEqual((status, port), ("running", "8080"))

    def test_timeout_does_not_raise(self):
        core.api = self._grid(None)
        ok, status, port, waited = core.wait_for_app("h", "app", "u", "p", timeout=5, interval=1)
        self.assertFalse(ok)
        self.assertIsNone(status)

    def test_missing_image_is_named_as_the_cause(self):
        """The real failure from 2026-07-19: uninstall deleted the locally built image."""
        core.api = self._grid(None)
        core.ssh_docker = lambda host, user, args: "other:latest\n"
        steps = core.post_install_check(
            "h", "app", "u", "p", ssh_user="zima", timeout=3,
            compose_text="services:\n  a:\n    image: zimapp:local\n")
        self.assertFalse(steps[0]["ok"])
        self.assertIn("zimapp:local", steps[0]["hint"])
        self.assertIn("deletes", steps[0]["hint"])

    def test_present_image_is_not_blamed(self):
        core.api = self._grid(None)
        core.ssh_docker = lambda host, user, args: "zimapp:local\n"
        steps = core.post_install_check(
            "h", "app", "u", "p", ssh_user="zima", timeout=3,
            compose_text="services:\n  a:\n    image: zimapp:local\n")
        self.assertIn("all images are present", steps[0]["hint"])

    def _with_probe(self, reachable, zfw, status=200):
        """Stub the probe and the firewall check — no real port may decide this."""
        probe, zfw_fn = core.http_probe, core.zfw_active
        core.http_probe = lambda url, timeout=10: (reachable, "stub", status if reachable else None)
        core.zfw_active = lambda host, ssh_user: zfw
        self.addCleanup(lambda: (setattr(core, "http_probe", probe),
                                 setattr(core, "zfw_active", zfw_fn)))

    def test_unreachable_port_with_active_zfw_names_apply_and_commit(self):
        core.api = self._grid("running")
        self._with_probe(reachable=False, zfw=True)
        steps = core.post_install_check("h", "app", "u", "p", ssh_user="zima",
                                        timeout=3, serve_timeout=0)
        self.assertFalse(steps[1]["ok"])
        self.assertIn("zfw apply", steps[1]["hint"])
        self.assertIn("commit", steps[1]["hint"])

    def test_unreachable_port_without_zfw_blames_the_container(self):
        """Wrong advice is worse than none: no ZFW means it is not the firewall."""
        core.api = self._grid("running")
        self._with_probe(reachable=False, zfw=False)
        steps = core.post_install_check("h", "app", "u", "p", ssh_user="zima",
                                        timeout=3, serve_timeout=0)
        self.assertIn("not active", steps[1]["hint"])
        self.assertIn("docker logs", steps[1]["hint"])

    def test_unknown_firewall_state_is_admitted(self):
        core.api = self._grid("running")
        self._with_probe(reachable=False, zfw=None)
        steps = core.post_install_check("h", "app", "u", "p", timeout=3, serve_timeout=0)
        self.assertIn("could not determine", steps[1]["hint"])

    def test_reachable_app_passes(self):
        core.api = self._grid("running")
        self._with_probe(reachable=True, zfw=None)
        steps = core.post_install_check("h", "app", "u", "p", timeout=3, serve_timeout=0)
        self.assertTrue(all(s["ok"] for s in steps))

    def test_a_502_is_not_reported_as_up(self):
        """Measured on Invoice Ninja: nginx answers long before the app does.

        An open port with a 5xx behind it is neither a firewall problem nor a
        running app — reporting it as 'reachable, ok' is the green tick that
        makes nobody look further.
        """
        core.api = self._grid("running")
        self._with_probe(reachable=True, zfw=None, status=502)
        steps = core.post_install_check("h", "app", "u", "p", timeout=3, serve_timeout=0)
        self.assertFalse(steps[1]["ok"])
        self.assertIn("the port is open", steps[1]["hint"])
        self.assertNotIn("firewall is active", steps[1]["hint"])

    def test_http_probe_counts_any_answer_as_reachable(self):
        """401/302 mean the app is up and doing its job — only silence is a failure."""
        ok, detail, status = core.http_probe("http://127.0.0.1:9")
        self.assertFalse(ok)
        self.assertIsNone(status)

    def test_missing_images_without_ssh_returns_none(self):
        """No SSH means 'cannot tell' — which must not be reported as 'nothing missing'."""
        self.assertIsNone(core.missing_images("h", None, "services: {}"))


class IconCheck(unittest.TestCase):
    """Against our own server, without network access to the outside."""

    @classmethod
    def setUpClass(cls):
        import threading

        import zimapp_web
        cls.httpd = zimapp_web.ThreadingHTTPServer(("127.0.0.1", 0), zimapp_web.Handler)
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_reachable_icon(self):
        self.assertIsNone(core.check_icon(self.base + "/icon.svg"))

    def test_head_is_answered(self):
        """Without do_HEAD, BaseHTTPRequestHandler answers 501 — a healthy icon would look dead."""
        import urllib.request
        req = urllib.request.Request(self.base + "/icon.svg", method="HEAD")
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), b"")            # HEAD: headers yes, body no
            self.assertEqual(resp.headers["Content-Type"], "image/svg+xml")

    def test_missing_icon_is_reported(self):
        self.assertIn("404", core.check_icon(self.base + "/doesnotexist.png"))

    def test_empty_and_broken_icon(self):
        self.assertIn("no icon", core.check_icon(""))
        self.assertIn("not an http", core.check_icon("data:image/png;base64,xxx"))


class BlueprintValuesReachTheOutput(unittest.TestCase):
    """A recipe's memory/cpus/tagline must not be overridden by form defaults.

    The form shipped hard-coded value= defaults, so `if blueprint.get(k) and not
    meta.get(k)` was never true and the recipe was silently ignored (review
    2026-07-21). The fields are placeholders now, and an empty value must not be
    mistaken for a set one.
    """

    COMPOSE = 'services:\n  app:\n    image: nginx\n    ports: ["8080:80"]\n'

    def test_empty_strings_do_not_win_over_the_default(self):
        result, _, _ = build(self.COMPOSE, meta={"memory": "", "cpus": "",
                                                 "tagline": "", "index": ""})
        limits = result["services"]["app"]["deploy"]["resources"]["limits"]
        self.assertEqual(limits["memory"], "2GB")
        self.assertEqual(limits["cpus"], "2.00")
        self.assertEqual(result["x-casaos"]["tagline"]["en_us"], "Self-hosted app")
        self.assertEqual(result["x-casaos"]["index"], "/")

    def test_a_set_value_still_wins(self):
        result, _, _ = build(self.COMPOSE, meta={"memory": "4GB", "cpus": "4.00"})
        limits = result["services"]["app"]["deploy"]["resources"]["limits"]
        self.assertEqual(limits["memory"], "4GB")
        self.assertEqual(limits["cpus"], "4.00")

    def test_the_listing_carries_the_fields_the_form_needs(self):
        bp = [b for b in core.list_blueprints() if b["name"] == "paperless-ngx"][0]
        for key in ("memory", "icon", "main"):
            self.assertIn(key, bp)

    def test_the_listing_never_carries_vars(self):
        """It is served unauthenticated and a saved blueprint may hold a password."""
        for bp in core.list_blueprints():
            self.assertNotIn("vars", bp)
            self.assertNotIn("env", bp)


class OneSourceOnly(unittest.TestCase):
    """The server refuses contradicting sources instead of picking a winner.

    The UI kept file/URL/blueprint mutually exclusive — except a blueprint
    selection writes the URL field programmatically, which fires no `input` event,
    so the clearing never ran. The generated compose then took its YAML from the
    file and its env_file from the URL's directory: a foreign project's passwords,
    silently (review 2026-07-21).
    """

    COMPOSE = 'services:\n  app:\n    image: nginx\n    ports: ["8080:80"]\n'

    def setUp(self):
        import zimapp_web
        self.web = zimapp_web

    def test_file_plus_url_is_refused(self):
        with self.assertRaises(core.ConvertError) as cm:
            self.web.api_analyze({"text": self.COMPOSE, "url": "https://example.invalid/c.yml"})
        self.assertIn("Pick one source", str(cm.exception))
        self.assertIn("Nothing was converted", str(cm.exception))

    def test_file_plus_blueprint_is_refused(self):
        with self.assertRaises(core.ConvertError) as cm:
            self.web.api_generate({"text": self.COMPOSE, "blueprint": "paperless-ngx"})
        self.assertIn("Pick one source", str(cm.exception))

    def test_a_file_alone_is_fine(self):
        result = self.web.api_analyze({"text": self.COMPOSE, "filename": "x.yml"})
        self.assertEqual(result["kind"], "compose")

    def test_blueprint_with_its_own_url_still_works(self):
        """The UI echoes the blueprint source into the URL field — that must pass."""
        bp = core.load_blueprint("paperless-ngx")
        url = core.blueprint_source_url(bp)[0]
        self.web._one_source_only({"url": url, "blueprint": "paperless-ngx"})   # no raise

    def test_the_two_size_limits_do_not_contradict_each_other(self):
        """The UI advertised 2 MB while the server applied 2 MB to the JSON body,
        which is larger than the file — a 1.9 MB file was accepted and then 413'd."""
        import re as _re
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "static", "app.js"), encoding="utf-8") as fh:
            js = fh.read()
        m = _re.search(r"MAX_OPEN_FILE\s*=\s*(\d+)\s*\*\s*1024\s*\*\s*1024", js)
        self.assertTrue(m, "MAX_OPEN_FILE not found in app.js")
        self.assertLess(int(m.group(1)) * 1024 * 1024, self.web.MAX_BODY,
                        "the file the UI accepts must fit into the request body")

    def test_blueprint_with_a_different_url_is_refused(self):
        with self.assertRaises(core.ConvertError) as cm:
            self.web.api_generate({"url": "https://example.invalid/other.yml",
                                   "blueprint": "paperless-ngx", "meta": {}})
        self.assertIn("Clear one of the two", str(cm.exception))


class BlueprintNameIsNotAPath(unittest.TestCase):
    """A blueprint name arriving over HTTP must never be usable as a file path.

    Found by review 2026-07-21: the container serves on 0.0.0.0 without any
    authentication, and blueprint_path() returned anything containing a separator
    verbatim — so POST /api/verify {"name": "/etc/shadow"} opened that file, and
    the YAML parse error echoed its content back line by line.
    """

    ATTEMPTS = ["/etc/passwd", "../../etc/passwd", "blueprints/../../../etc/passwd",
                "/DATA/AppData/immich/docker-compose.yml", "sub/dir/x.yml", "x.yml"]

    def test_paths_are_refused_by_default(self):
        for name in self.ATTEMPTS:
            with self.subTest(name=name):
                with self.assertRaises(core.ConvertError) as cm:
                    core.load_blueprint(name)
                self.assertIn("name, not a path", str(cm.exception))

    def test_a_plain_name_still_resolves(self):
        bp = core.load_blueprint("paperless-ngx")
        self.assertEqual(bp["name"], "paperless-ngx")

    def test_the_local_cli_may_still_pass_a_path(self):
        """`zimapp convert --blueprint ./my.yml` runs in the user's own shell."""
        path = os.path.join(core.BLUEPRINT_DIR, "paperless-ngx.yml")
        bp = core.load_blueprint(path, allow_paths=True)
        self.assertEqual(bp["name"], "paperless-ngx")

    def test_the_error_does_not_echo_file_content(self):
        """The leak was the parser error quoting the file — a refusal must not."""
        with self.assertRaises(core.ConvertError) as cm:
            core.load_blueprint("/etc/hostname")
        self.assertNotIn("not parsable", str(cm.exception))


class OpenedFile(unittest.TestCase):
    """A .yml opened in the browser: the content arrives, there is no URL to fetch.

    The web UI used to claim "a local file path works too" — it does not: the path
    is resolved inside the container, where the user's file does not exist.
    """

    COMPOSE = textwrap.dedent("""
        services:
          app:
            image: nginx
            ports: ["8080:80"]
    """)

    def test_text_is_used_instead_of_fetching(self):
        text, info = core.build_from_source(
            None, {"name": "demo", "title": "Demo", "main": "app"}, {},
            {"source_text": self.COMPOSE, "source_name": "my.yml", "check_icon": False})
        self.assertIn("image: nginx", text)
        self.assertEqual(info["source"], "my.yml")

    def test_an_empty_file_is_an_error(self):
        with self.assertRaises(core.ConvertError) as cm:
            core.build_from_source(None, {"name": "demo"}, {},
                                   {"source_text": "   \n", "check_icon": False})
        self.assertIn("empty", str(cm.exception))

    def test_env_values_without_env_file_are_not_claimed_as_applied(self):
        """convert() only writes env_defaults where a service declares env_file.

        The analyze note said "N values land directly in 'environment'" even when
        no service had env_file — none of them did (review 2026-07-21).
        """
        import zimapp_web
        real = core.fetch_env_files
        core.fetch_env_files = lambda src, names: ({"A": "1", "B": "2"}, "http://x/example.env")
        try:
            result = zimapp_web.api_analyze({"text": 'services:\n  app:\n'
                                                     '    image: nginx:${TAG:-1}\n'
                                                     '    ports: ["8080:80"]\n'})
        finally:
            core.fetch_env_files = real
        note = " ".join(result["warnings"])
        self.assertIn("do NOT go into", note)
        self.assertNotIn("land directly in 'environment'", note)

    def test_env_file_note_says_nothing_was_searched(self):
        """'could not be found next to it' would imply we looked. There is no next to."""
        compose = self.COMPOSE.replace('ports: ["8080:80"]',
                                       'ports: ["8080:80"]\n    env_file: .env')
        _, info = core.build_from_source(
            None, {"name": "demo", "title": "Demo", "main": "app"}, {},
            {"source_text": compose, "source_name": "my.yml", "check_icon": False})
        note = [w for w in info["warnings"] if "no directory to look next to" in w]
        self.assertTrue(note, info["warnings"])
        self.assertIn("nothing was searched", note[0])

    def test_a_broken_file_is_diagnosed_as_broken_yaml(self):
        with self.assertRaises(core.ConvertError) as cm:
            core.build_from_source(None, {"name": "demo"}, {},
                                   {"source_text": 'services:\n  a:\n\t  b: 1\n',
                                    "check_icon": False})
        self.assertIn("does not parse", str(cm.exception))


class SaveBlueprint(unittest.TestCase):
    """Saving the form as a blueprint — delta + source, never a compose copy."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.real = core.USER_BLUEPRINT_DIR
        core.USER_BLUEPRINT_DIR = self.tmp.name

    def tearDown(self):
        core.USER_BLUEPRINT_DIR = self.real
        self.tmp.cleanup()

    DATA = {"name": "my-app", "title": "My App", "category": "Utilities",
            "source": "https://example.invalid/docker-compose.yml",
            "vars": {"DB_PASSWORD": "hunter2", "TZ": "Europe/Berlin"}}

    def test_it_writes_the_delta_not_the_compose(self):
        path, _ = core.save_blueprint(dict(self.DATA))
        with open(path, encoding="utf-8") as fh:
            bp = yaml.safe_load(fh)
        self.assertEqual(bp["source"], self.DATA["source"])
        self.assertEqual(bp["vars"]["DB_PASSWORD"], "hunter2")
        self.assertNotIn("services", bp)

    def test_it_does_not_claim_to_be_verified(self):
        """`verified:` records what was observed. Nothing was observed here."""
        path, warnings = core.save_blueprint(dict(self.DATA))
        with open(path, encoding="utf-8") as fh:
            bp = yaml.safe_load(fh)
        self.assertNotIn("verified", bp)
        self.assertIn("not a verified recipe", " ".join(warnings))

    def test_secrets_are_named_out_loud(self):
        _, warnings = core.save_blueprint(dict(self.DATA))
        joined = " ".join(warnings)
        self.assertIn("DB_PASSWORD", joined)
        self.assertNotIn("TZ,", joined)                  # not everything is a secret

    def test_file_mode_is_660_not_600(self):
        """0600 would lock the user out: the app writes under its own uid, not theirs."""
        import stat
        path, _ = core.save_blueprint(dict(self.DATA))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o660)

    def test_no_overwrite_without_being_asked(self):
        core.save_blueprint(dict(self.DATA))
        with self.assertRaises(core.ConvertError) as cm:
            core.save_blueprint(dict(self.DATA))
        self.assertIn("already exists", str(cm.exception))
        core.save_blueprint(dict(self.DATA), overwrite=True)     # explicit is fine

    def test_a_shipped_blueprint_cannot_be_shadowed(self):
        data = dict(self.DATA, name="paperless-ngx")
        with self.assertRaises(core.ConvertError) as cm:
            core.save_blueprint(data)
        self.assertIn("ships with zimapp", str(cm.exception))

    def test_missing_directory_fails_loudly(self):
        """The encrypted-folder case: locked → absent. Must not fail silently."""
        core.USER_BLUEPRINT_DIR = os.path.join(self.tmp.name, "not-mounted")
        with self.assertRaises(core.ConvertError) as cm:
            core.save_blueprint(dict(self.DATA))
        self.assertIn("locked", str(cm.exception))

    def test_unwritable_directory_names_the_cause(self):
        """A bare 'Permission denied: /blueprints/x.tmp' does not tell anyone what to do.

        Hit live 2026-07-21: the container runs as uid 1000, the mounted host
        directory belonged to 999 with mode 755.
        """
        import stat
        os.chmod(self.tmp.name, 0o500)
        try:
            with self.assertRaises(core.ConvertError) as cm:
                core.save_blueprint(dict(self.DATA))
        finally:
            os.chmod(self.tmp.name, stat.S_IRWXU)
        message = str(cm.exception)
        self.assertIn("write access", message)
        self.assertIn("mode 0o500", message)
        self.assertIn("Nothing was written", message)

    def test_saving_switched_off_says_so(self):
        core.USER_BLUEPRINT_DIR = None
        with self.assertRaises(core.ConvertError) as cm:
            core.save_blueprint(dict(self.DATA))
        self.assertIn("ZIMAPP_BLUEPRINT_DIR", str(cm.exception))

    def test_without_a_source_it_refuses(self):
        with self.assertRaises(core.ConvertError):
            core.save_blueprint(dict(self.DATA, source=""))

    def test_saved_blueprints_show_up_in_the_listing(self):
        core.save_blueprint(dict(self.DATA))
        names = {b["name"]: b for b in core.list_blueprints()}
        self.assertIn("my-app", names)
        self.assertTrue(names["my-app"]["saved"])
        self.assertFalse(names["paperless-ngx"]["saved"])       # shipped one still there

    def test_dockerfile_fields_survive(self):
        """image/port/author were dropped silently — the saved recipe was unusable."""
        data = dict(self.DATA, image="ghcr.io/dir/app:1.2", port="8080", author="Someone")
        path, _ = core.save_blueprint(data)
        with open(path, encoding="utf-8") as fh:
            bp = yaml.safe_load(fh)
        self.assertEqual(bp["image"], "ghcr.io/dir/app:1.2")
        self.assertEqual(bp["port"], "8080")
        self.assertEqual(bp["author"], "Someone")

    def test_the_generator_reads_those_fields_back(self):
        """Writing them is only half — zimapp_web's merge list has to name them too."""
        import zimapp_web
        for key in ("index", "image", "port", "author"):
            self.assertIn(key, zimapp_web.BLUEPRINT_META_KEYS)

    def test_a_saved_blueprint_can_be_loaded_again(self):
        core.save_blueprint(dict(self.DATA))
        bp = core.load_blueprint("my-app")
        self.assertEqual(bp["vars"]["TZ"], "Europe/Berlin")


class BrokenYamlDiagnosis(unittest.TestCase):
    """A compose that does not parse must not be reported as 'not a compose'.

    Real case: pterodactyl/wings' own docker-compose.example.yml indents one
    volume line with a tab, which YAML forbids. zimapp said "neither a compose
    file nor a Dockerfile" — which sends you hunting for the wrong problem.
    """

    BROKEN = 'services:\n  wings:\n    volumes:\n      - "/a:/a"\n\t  - "/b:/b"\n'

    def test_it_says_the_yaml_is_broken(self):
        with self.assertRaises(core.ConvertError) as cm:
            core.detect_kind(self.BROKEN)
        self.assertIn("services:", str(cm.exception))
        self.assertIn("does not parse", str(cm.exception))

    def test_content_without_services_still_says_so(self):
        with self.assertRaises(core.ConvertError) as cm:
            core.detect_kind("hello: world\n")
        self.assertIn("neither a compose file", str(cm.exception))


class AbsoluteBindMounts(unittest.TestCase):
    """Absolute paths outside /DATA cannot work on ZimaOS — root is read-only.

    Measured on an older test NAS (2026-07-21): `docker run -v /srv/x:/y` fails with
    "error while creating mount source path '/srv/x': mkdir /srv: read-only
    file system". The pterodactyl example compose has four of them; zimapp used
    to pass them through with a note and report "satisfies every rule".
    """

    def test_absolute_path_is_moved_under_data(self):
        result, info, _ = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
                volumes: ["/srv/pterodactyl/database:/var/lib/mysql"]
        """, meta={"name": "pterodactyl"})
        vol = result["services"]["app"]["volumes"][0]
        self.assertEqual(vol["source"], "/DATA/AppData/pterodactyl/database")
        self.assertTrue(any("/srv/pterodactyl/database →" in w for w in info["warnings"]))

    def test_dockers_own_state_is_not_moved(self):
        """wings mounts /var/lib/docker/containers to read logs — moving it breaks it.

        Docker Root Dir on that NAS is /var/lib/docker, so that path means the daemon's
        own directory, not app data.
        """
        result, _, _ = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
                volumes: ["/var/lib/docker/containers/:/var/lib/docker/containers/"]
        """, meta={"name": "wings"})
        self.assertEqual(result["services"]["app"]["volumes"][0]["source"],
                         "/var/lib/docker/containers/")

    def test_tmp_stays_tmp(self):
        """/tmp is a writable tmpfs on the host — moving it makes scratch data persistent.

        wings additionally needs /tmp/pterodactyl to be the same path inside and
        outside, because it hands that path to the docker daemon.
        """
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["/tmp/pterodactyl:/tmp/pterodactyl"]}
        """, meta={"name": "wings"})
        vol = result["services"]["app"]["volumes"][0]
        self.assertEqual(vol["source"], "/tmp/pterodactyl")
        self.assertEqual(vol["source"], vol["target"])

    def test_tmpfs_mounts_are_warned_about(self):
        """Measured: wings died at every boot with exit 127 because /run/wings was gone."""
        _, info, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["/run/wings:/run/wings"]}
        """, meta={"name": "wings"})
        w = [x for x in info["warnings"] if "/run/wings" in x]
        self.assertTrue(w, info["warnings"])
        self.assertIn("after a reboot", w[0])
        self.assertIn("exit 127", w[0])

    def test_the_docker_socket_is_not_warned_about(self):
        """It is a socket the daemon recreates at boot — warning about it is noise."""
        _, info, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["/var/run/docker.sock:/var/run/docker.sock"]}
        """, meta={"name": "app"})
        self.assertEqual([x for x in info["warnings"] if "docker.sock" in x], [])

    def test_the_reason_is_not_overstated(self):
        """/etc and /var/lib ARE writable as root — claiming otherwise is inventing.

        Measured 2026-07-21: mkdir works in /etc, /opt, /var/lib; only /srv and
        /usr/local fail. Both cases still get moved, but for different reasons.
        """
        _, info, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["/etc/myapp:/config"]}
        """, meta={"name": "app"})
        moved = [w for w in info["warnings"] if "/etc/myapp →" in w][0]
        self.assertNotIn("root filesystem is read-only", moved)
        self.assertIn("Parts of the root filesystem", moved)

    def test_the_move_is_named_in_the_warning(self):
        """Silently relocating data is its own kind of lie — the target has to be visible."""
        _, info, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["/srv/x/logs:/logs"]}
        """, meta={"name": "app"})
        self.assertTrue(any("/srv/x/logs → /DATA/AppData/app/logs" in w for w in info["warnings"]))

    def test_sockets_and_devices_stay(self):
        result, _, _ = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
                volumes:
                - "/var/run/docker.sock:/var/run/docker.sock"
                - "/etc/localtime:/etc/localtime:ro"
                - "/dev/dri:/dev/dri"
        """, meta={"name": "app"})
        sources = [v["source"] for v in result["services"]["app"]["volumes"]]
        self.assertEqual(sources, ["/var/run/docker.sock", "/etc/localtime", "/dev/dri"])

    def test_real_host_locations_stay(self):
        """/media and /mnt exist on a ZimaOS box — moving them would break the point."""
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["/media/disk1/films:/films"]}
        """, meta={"name": "app"})
        self.assertEqual(result["services"]["app"]["volumes"][0]["source"], "/media/disk1/films")

    def test_two_services_sharing_a_path_keep_sharing_it(self):
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["/srv/p/shared:/a"]}
              worker: {image: nginx, volumes: ["/srv/p/shared:/b"]}
        """, meta={"name": "app"})
        self.assertEqual(result["services"]["app"]["volumes"][0]["source"],
                         result["services"]["worker"]["volumes"][0]["source"])

    def test_a_named_volume_never_collides_with_a_relocated_path(self):
        """Found by review: only absolute paths consulted the shared mapping.

        `db-data:/x` and `/opt/foo/db-data:/y` both became
        /DATA/AppData/app/db-data — an app writing into the database directory.
        """
        result, info, _ = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
                volumes: ["db-data:/x", "/opt/foo/db-data:/y"]
            volumes:
              db-data:
        """, meta={"name": "app"})
        sources = [v["source"] for v in result["services"]["app"]["volumes"]]
        self.assertEqual(len(set(sources)), 2, sources)
        self.assertTrue(any("db-data" in w and "already taken" in w for w in info["warnings"]),
                        info["warnings"])

    def test_a_relative_bind_never_collides_either(self):
        result, _, _ = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
                volumes: ["./data:/a", "/srv/x/data:/b"]
        """, meta={"name": "app"})
        sources = [v["source"] for v in result["services"]["app"]["volumes"]]
        self.assertEqual(len(set(sources)), 2, sources)

    def test_the_same_named_volume_stays_shared(self):
        result, _, _ = build("""
            services:
              app: {image: nginx, ports: ["8080:80"], volumes: ["shared:/a"]}
              worker: {image: nginx, volumes: ["shared:/b"]}
            volumes:
              shared:
        """, meta={"name": "app"})
        self.assertEqual(result["services"]["app"]["volumes"][0]["source"],
                         result["services"]["worker"]["volumes"][0]["source"])

    def test_different_paths_never_collide(self):
        """/srv/a/data and /srv/b/data must not silently become one directory."""
        result, _, _ = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
                volumes: ["/srv/a/data:/a", "/srv/b/data:/b"]
        """, meta={"name": "app"})
        sources = [v["source"] for v in result["services"]["app"]["volumes"]]
        self.assertEqual(len(set(sources)), 2, sources)


class EnvFileVersusInlineDefault(unittest.TestCase):
    """A compose default AND an env_file value for the same variable.

    Served from our own directory, so no network. This is the immich shape:
    `image: …:${APP_VERSION:-release}` in the compose, `APP_VERSION=v3` in the
    example.env. Compose semantics say the env file wins — and on 2026-07-21 the
    form showed 'release' while the generated tag was ':v3', and a value typed
    into the field only reached the image, not the environment block.
    """

    COMPOSE = textwrap.dedent("""
        services:
          app:
            image: app:${APP_VERSION:-release}
            ports: ["8080:80"]
            env_file: .env
    """)
    ENV = "APP_VERSION=v3\nDB_PASSWORD=pg\n"

    @classmethod
    def setUpClass(cls):
        import functools
        import http.server
        import tempfile
        import threading

        cls.tmp = tempfile.TemporaryDirectory()
        with open(cls.tmp.name + "/docker-compose.yml", "w", encoding="utf-8") as fh:
            fh.write(cls.COMPOSE)
        with open(cls.tmp.name + "/example.env", "w", encoding="utf-8") as fh:
            fh.write(cls.ENV)
        handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                    directory=cls.tmp.name)
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.url = "http://127.0.0.1:%d/docker-compose.yml" % cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def _build(self, variables):
        text, _ = core.build_from_source(
            self.url, {"name": "app", "title": "App", "main": "app"},
            variables, {"check_icon": False})
        doc = yaml.safe_load(text)
        return doc["services"]["app"]

    def test_env_file_wins_over_the_inline_default(self):
        """That is what compose itself does with a .env — so the tag must say v3."""
        svc = self._build({})
        self.assertEqual(svc["image"], "app:v3")
        self.assertIn("APP_VERSION=v3", svc["environment"])

    def test_a_typed_value_reaches_the_environment_too(self):
        """The regression: image said v2.1.0 while environment still said v3."""
        svc = self._build({"APP_VERSION": "v2.1.0"})
        self.assertEqual(svc["image"], "app:v2.1.0")
        self.assertIn("APP_VERSION=v2.1.0", svc["environment"])
        self.assertNotIn("APP_VERSION=v3", svc["environment"])

    def test_untouched_env_values_stay(self):
        svc = self._build({"APP_VERSION": "v2.1.0"})
        self.assertIn("DB_PASSWORD=pg", svc["environment"])

    def test_analyze_shows_the_value_that_will_be_used(self):
        import zimapp_web
        result = zimapp_web.api_analyze({"url": self.url})
        var = [v for v in result["variables"] if v["name"] == "APP_VERSION"][0]
        self.assertEqual(var["default"], "v3")               # not 'release'
        self.assertEqual(var["inline_default"], "release")   # named, not hidden
        self.assertTrue(var["from_env_file"].endswith("example.env"))


class IconSuggestion(unittest.TestCase):
    """Against our own server too — the lookup order has to hold without network.

    Background: the form used to prefill the icon field with a hardcoded
    placeholder. It was reachable, so Rule 8 reported green, and an Immich tile
    went live in the grid showing the Box.com logo (2026-07-21).
    """

    @classmethod
    def setUpClass(cls):
        import threading

        import zimapp_web
        cls.httpd = zimapp_web.ThreadingHTTPServer(("127.0.0.1", 0), zimapp_web.Handler)
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.real_sources = core.ICON_SOURCES
        # First source always misses, the second one exists for app id 'icon'.
        core.ICON_SOURCES = (cls.base + "/{app_id}-missing.png", cls.base + "/{app_id}.svg")

    @classmethod
    def tearDownClass(cls):
        core.ICON_SOURCES = cls.real_sources
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_falls_through_to_the_next_source(self):
        url, tried = core.suggest_icon("icon")
        self.assertEqual(url, self.base + "/icon.svg")
        self.assertEqual(len(tried), 2)
        self.assertIn("404", tried[0][1])                  # first one was really asked
        self.assertIsNone(tried[1][1])

    def test_nothing_found_stays_empty(self):
        """No placeholder as a last resort — an empty tile is honest, a foreign logo is not."""
        url, tried = core.suggest_icon("no-such-app")
        self.assertIsNone(url)
        self.assertEqual(len(tried), 2)
        self.assertTrue(all(reason for _, reason in tried))

    def test_no_app_id(self):
        self.assertEqual(core.suggest_icon(""), (None, []))

    def test_form_does_not_prefill_an_icon(self):
        """The regression itself: no icon URL hardcoded in the form."""
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
        line = [ln for ln in html.splitlines() if 'id="m-icon"' in ln]
        self.assertTrue(line, "icon field not found in the form")
        self.assertNotIn("value=", line[0].split('id="m-icon"')[1])


class TileTarget(unittest.TestCase):
    """post_install_check has to probe what the TILE opens, not the bare port.

    The regression, live on a host 2026-08-16: ubooquity installed with the
    form's default `index: /` and the tile opened an HTTP 500 Jetty error page
    while the app was perfectly healthy on /ubooquity/. The check asked
    http://host:port — a proxy signal: it measures the port, the claim is about
    the tile. Both directions of that error are real, so the probe follows the
    index now.
    """

    def test_defaults_when_nothing_says_otherwise(self):
        self.assertEqual(core.tile_target(None), ("http", "/"))
        self.assertEqual(core.tile_target("name: x\n"), ("http", "/"))

    def test_reads_scheme_and_index(self):
        self.assertEqual(
            core.tile_target("x-casaos:\n  scheme: https\n  index: /ubooquity/\n"),
            ("https", "/ubooquity/"))

    def test_a_missing_slash_is_not_pasted_onto_the_port(self):
        """'ubooquity' would otherwise become http://host:2202ubooquity."""
        self.assertEqual(core.tile_target("x-casaos:\n  index: ubooquity/\n")[1], "/ubooquity/")

    def test_broken_yaml_does_not_take_the_check_down(self):
        self.assertEqual(core.tile_target("x-casaos: [unclosed\n"), ("http", "/"))

    def test_empty_values_fall_back_instead_of_producing_an_empty_url(self):
        self.assertEqual(core.tile_target("x-casaos:\n  scheme: ''\n  index: ''\n"), ("http", "/"))


class PostInstallProbesTheTileUrl(unittest.TestCase):
    """Against a real server shaped like Ubooquity: 500 at /, 200 at /ubooquity/.

    A stub returning one status for everything could not tell the two URLs
    apart, and the test would pass whichever one the code asked for.
    """

    @classmethod
    def setUpClass(cls):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Ubooquityish(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.rstrip("/") == "/ubooquity":
                    body = b"<html>Ubooquity</html>"
                    self.send_response(200)
                else:
                    body = b"HTTP ERROR 500 Could not find matching provider (wrong URL)"
                    self.send_response(500)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Ubooquityish)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _run(self, index):
        """post_install_check with the grid step stubbed — only the HTTP step is under test."""
        real_wait = core.wait_for_app
        core.wait_for_app = lambda *a, **kw: (True, "running", self.port, 0)
        try:
            return core.post_install_check(
                "127.0.0.1", "ubooquity", "u", "p",
                compose_text=f"x-casaos:\n  index: {index}\n",
                serve_timeout=1)
        finally:
            core.wait_for_app = real_wait

    def test_the_configured_index_is_what_gets_probed(self):
        step = self._run("/ubooquity/")[1]
        self.assertTrue(step["ok"], step)
        self.assertIn(f"http://127.0.0.1:{self.port}/ubooquity/", step["step"])

    def test_the_root_default_fails_exactly_as_it_did_on_the_host(self):
        step = self._run("/")[1]
        self.assertFalse(step["ok"])
        self.assertIn("500", step["detail"])

    def test_a_root_that_500s_names_the_sub_path_as_a_candidate(self):
        """Maintainer's actual case: index '/' and a 500 there.

        The root gives no evidence either way, so the hint must name BOTH
        candidates. The old wording pointed at 'docker logs' alone and would
        have sent him hunting for a fault in a healthy container.
        """
        step = self._run("/")[1]
        self.assertFalse(step["ok"])
        self.assertIn("docker logs", step["hint"])
        self.assertIn("x-casaos.index", step["hint"])
        self.assertIn("sub-path", step["hint"])

    def test_a_wrong_index_on_an_app_that_serves_the_root_blames_the_index(self):
        """The distinguishable case: root answers, so it is not the container.

        Its own server, because the Ubooquity-shaped one 500s at the root too —
        with that fixture this branch cannot fire, and a test asserting it would
        be asserting the fixture rather than the code.
        """
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class RootServes(BaseHTTPRequestHandler):
            def do_GET(self):
                ok = self.path.rstrip("/") in ("", "/")
                body = b"<html>app</html>" if ok else b"not found"
                self.send_response(200 if ok else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), RootServes)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        real_wait = core.wait_for_app
        core.wait_for_app = lambda *a, **kw: (True, "running", port, 0)
        try:
            step = core.post_install_check(
                "127.0.0.1", "app", "u", "p",
                compose_text="x-casaos:\n  index: /does-not-exist/\n", serve_timeout=1)[1]
        finally:
            core.wait_for_app = real_wait
            httpd.shutdown()
            httpd.server_close()
        # A 404 is not a 5xx, so wait_for_http returns at once and `serving` is
        # true — the tile page exists as far as HTTP is concerned. The value here
        # is that the probed URL is the tile's, which the step text has to show.
        self.assertIn(f"http://127.0.0.1:{port}/does-not-exist/", step["step"])


class FormCategories(unittest.TestCase):
    """The dropdown must offer what the validator accepts, and nothing else.

    The regression: static/app.js carried its own CATEGORIES constant, and it
    was the CasaOS list that commit "The categories were the CasaOS ones" had
    already removed from the core. Measured 2026-08-16: 9 of its 15 options
    failed core.validate(), "AI"/"Home"/"Others" could not be picked at all,
    and the preselected "Utilities" meant *every* conversion through the web UI
    produced a category note — including the one Maintainer hit on ubooquity.yml.
    Two lists that have to agree will drift; there is one now.
    """

    def setUp(self):
        import zimapp_web
        self.web = zimapp_web
        self.defaults = zimapp_web.defaults()

    def test_the_form_offers_exactly_what_the_validator_accepts(self):
        self.assertEqual(sorted(self.defaults["categories"]), sorted(core.VALID_CATEGORIES))

    def test_the_preselected_category_produces_no_note(self):
        """The property, not the membership: does the default actually warn?

        Set membership would have passed for a category the validator happens to
        accept but never uses. This runs the real check on a real compose.
        """
        _, _, text = build("""
            services:
              app:
                image: nginx
                ports: ["8080:80"]
        """, meta={"category": self.defaults["category_default"]})
        problems, warnings = core.validate(text)
        self.assertEqual(problems, [])
        self.assertFalse([w for w in warnings if "category" in w.lower()],
                         f'the form preselects {self.defaults["category_default"]!r} and the '
                         f'validator complains about it: {warnings}')

    def test_the_old_hardcoded_list_is_gone_from_the_form(self):
        """A second copy of the list is the bug itself, not a style question."""
        import re
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "app.js")
        with open(path, encoding="utf-8") as fh:
            js = fh.read()
        # Comments out first — the note explaining this very fix quotes the old
        # names, and a raw substring search over the whole file would fail on the
        # documentation of its own bug.
        code = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
        code = re.sub(r"^\s*//.*$", "", code, flags=re.M)
        for gone in ("Utilities", "Home Automation", "Entertainment", "Photography"):
            self.assertNotIn(f'"{gone}"', code,
                             f'{gone!r} is a CasaOS category and is quoted in app.js code again '
                             f'— the list must come from /api/defaults, not from the form')
        self.assertNotIn("Others", code,
                         "even the right names must not be hard-coded here a second time")


class ConversionNotesAreNotShownTwice(unittest.TestCase):
    """Re-validate printed three notes twice, verbatim, under two headings.

    /api/validate only sees the finished YAML, so the UI shows the conversion
    warnings again next to it — that part is deliberate (a green "satisfies
    every rule" banner once certified a compose with four unstartable bind
    mounts). But the metadata notes are visible in the finished YAML too, so
    both sides report them. Measured in the browser on 2026-08-16: 3 of the 7
    conversion notes came back word for word in the validation block, and the
    reader had to work out which heading was the current one.

    This pins the data contract the client filter relies on: the two lists
    overlap, and the difference is exactly the notes validation cannot see.
    """

    SRC = textwrap.dedent("""
        services:
          app:
            image: nginx:latest
            ports: ["8080:80"]
            volumes:
              - /path/to/data:/config
    """)

    def setUp(self):
        # build_from_source, not convert(): convert() alone returns only the
        # rewrite notes, while the Generate response merges the validation
        # warnings into the same list — and that merge is precisely what makes
        # the two blocks overlap. A fixture built on convert() shows an empty
        # overlap and would have declared the bug impossible.
        self.generated, self.info = core.build_from_source(
            "ubooquity.yml", dict(META, category="Utilities", icon=""), {},
            {"check_icon": False, "source_text": self.SRC, "source_name": "ubooquity.yml"})
        _, self.revalidated = core.validate(self.generated)

    def test_the_two_lists_really_do_overlap(self):
        """Without this the client-side filter would be guarding nothing."""
        overlap = set(self.info["warnings"]) & set(self.revalidated)
        self.assertTrue(overlap, "no overlap — the duplicate-notes bug could not occur, "
                                 "so either the fixture or the assumption is wrong")

    def test_what_survives_the_filter_is_only_what_validation_cannot_see(self):
        fresh = set(self.revalidated)
        only_from_conversion = [w for w in self.info["warnings"] if w not in fresh]
        self.assertTrue(only_from_conversion, "the conversion block would be empty")
        # The bind-mount rewrite is the whole reason the second block exists:
        # the finished YAML says /DATA/AppData/..., the original path is gone.
        self.assertTrue(any("/path/to/data" in w for w in only_from_conversion))
        for note in only_from_conversion:
            self.assertNotIn(note, fresh)


class FormReachability(unittest.TestCase):
    """Everything Generate reads has to be on screen before Generate is pressed.

    The regression: the port-check box sat in step 5 (revealed by Analyze) while
    the username/password it needs sat in step 7 — and app.js reveals step 7 only
    *after* a successful Generate. So ticking the box on a fresh page sent two
    empty credentials, collect_used_ports raised "no source worked", the whole
    request died, and step 7 stayed hidden. There was no way out of that loop
    except ZIMA_USER/ZIMA_PASS in the container's environment: an option that
    asked for a field the user could not reach (2026-08-16, ubooquity.yml).
    """

    # id → the request field it fills in app.js generate()
    GENERATE_INPUTS = {"opt-ports": "check_ports", "t-host": "host", "t-ssh": "ssh_user",
                       "i-user": "user", "i-pass": "password", "opt-secrets": "autofill_secrets"}
    # Sections app.js unhides on a successful Analyze, i.e. before Generate exists.
    REVEALED_BEFORE_GENERATE = {"card-meta", "card-vars", "card-target"}

    @staticmethod
    def _section_of(html, element_id):
        """Which <section> encloses this id — real nesting, not line proximity."""
        from html.parser import HTMLParser

        class Finder(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack, self.found = [], None

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "section":
                    self.stack.append(attrs.get("id"))
                if attrs.get("id") == element_id and self.stack:
                    self.found = self.stack[-1]

            def handle_endtag(self, tag):
                if tag == "section" and self.stack:
                    self.stack.pop()

        parser = Finder()
        parser.feed(html)
        return parser.found

    def setUp(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")
        with open(path, encoding="utf-8") as fh:
            self.html = fh.read()

    def test_every_generate_input_is_visible_before_generate(self):
        for element_id, field in self.GENERATE_INPUTS.items():
            with self.subTest(id=element_id, field=field):
                section = self._section_of(self.html, element_id)
                self.assertIsNotNone(section, f'#{element_id} is in no <section> at all')
                self.assertIn(
                    section, self.REVEALED_BEFORE_GENERATE,
                    f'#{element_id} fills options.{field} of the Generate request, but it '
                    f'sits in <section id="{section}">, which app.js only unhides later. '
                    f'The user cannot fill it before pressing Generate.')

    def test_the_parser_would_notice_a_move(self):
        """Positive control: the check above must be able to go red.

        Without it the assertion could be passing because _section_of returns
        something harmless for everything — a check with only one outcome.
        """
        self.assertEqual(self._section_of(self.html, "i-pass"), "card-target")
        self.assertEqual(self._section_of(self.html, "btn-install"), "card-install")
        self.assertNotIn("card-install", self.REVEALED_BEFORE_GENERATE)


class Dockerfile(unittest.TestCase):

    SRC = textwrap.dedent("""
        FROM alpine:3.20
        ENV APP_HOME=/app TZ=UTC
        EXPOSE 8080 9090/udp
        VOLUME ["/data", "/config"]
        CMD ["/app/run"]
    """)

    def test_expose_env_volume(self):
        meta = core.parse_dockerfile(self.SRC)
        self.assertEqual(meta["base"], "alpine:3.20")
        self.assertEqual(meta["ports"], [8080])          # /udp does not count as the WebUI
        self.assertEqual(meta["volumes"], ["/config", "/data"])
        self.assertIn("APP_HOME=/app", meta["env"])

    def test_kind_detection(self):
        self.assertEqual(core.detect_kind(self.SRC), "dockerfile")
        self.assertEqual(core.detect_kind("services:\n  app:\n    image: x\n"), "compose")
        with self.assertRaises(core.ConvertError):
            core.detect_kind("something: without services\n")



class UpdateComparison(unittest.TestCase):
    """What ZimaOS stores is not what we sent — the diff has to know that.

    Every transformation below was read off the live system on 2026-07-21 by
    installing a known file and fetching it back. Without them, `update` would
    report changes on an app nobody touched, and the real ones would drown.
    """

    SENT = yaml.safe_load(textwrap.dedent("""
        name: demo
        services:
          app:
            image: demo/app:1.0
            environment:
            - TZ=Europe/Berlin
            - KEY=value
            deploy:
              resources:
                limits:
                  memory: 1GB
                  cpus: '1.00'
            ports:
            - mode: ingress
              target: 8080
              published: '8080'
              protocol: tcp
            networks:
            - demo-network
            depends_on:
            - db
            x-casaos:
              ports:
              - container: '8080'
                description:
                  en_us: WebUI
          db:
            image: postgres:18
        networks:
          demo-network:
            driver: bridge
        x-casaos:
          main: app
          title:
            en_us: Demo
    """))

    STORED = yaml.safe_load(textwrap.dedent("""
        name: demo
        services:
          app:
            command: null
            entrypoint: null
            image: demo/app:1.0
            environment:
              TZ: Europe/Berlin
              KEY: value
            deploy:
              placement: {}
              resources:
                limits:
                  memory: '1073741824'
                  cpus: '1.00'
            ports:
            - mode: ingress
              target: 8080
              published: '8080'
              protocol: tcp
            networks:
              demo-network: null
            depends_on:
              db:
                condition: service_started
                required: true
          db:
            command: null
            entrypoint: null
            image: postgres:18
        networks:
          default:
            name: demo_default
          demo-network:
            name: demo_demo-network
            driver: bridge
            external: false
            ipam: {}
        x-casaos:
          main: app
          store_app_id: demo
          title:
            en_us: Demo
    """))

    def test_storage_format_alone_is_not_a_change(self):
        self.assertEqual(core.compose_diff(self.STORED, self.SENT), [])

    def test_a_real_change_survives_the_normalisation(self):
        desired = yaml.safe_load(yaml.safe_dump(self.SENT))
        desired["services"]["app"]["image"] = "demo/app:2.0"
        changes = core.compose_diff(self.STORED, desired)
        self.assertEqual([c["path"] for c in changes], ["services.app.image"])
        self.assertEqual(changes[0]["installed"], "demo/app:1.0")
        self.assertEqual(changes[0]["desired"], "demo/app:2.0")

    def test_a_stricter_depends_on_condition_is_a_change(self):
        desired = yaml.safe_load(yaml.safe_dump(self.SENT))
        desired["services"]["app"]["depends_on"] = {"db": {"condition": "service_healthy"}}
        changes = core.compose_diff(self.STORED, desired)
        self.assertEqual([c["path"] for c in changes], ["services.app.depends_on.db"])

    def test_added_and_removed_are_named_as_such(self):
        desired = yaml.safe_load(yaml.safe_dump(self.SENT))
        desired["services"]["app"]["environment"].append("NEW=1")
        desired["services"]["app"]["environment"].remove("KEY=value")
        kinds = {c["path"]: c["kind"] for c in core.compose_diff(self.STORED, desired)}
        self.assertEqual(kinds, {"services.app.environment.NEW": "add",
                                 "services.app.environment.KEY": "remove"})

    def test_image_reference_is_compared_by_meaning(self):
        self.assertEqual(core._image_key("redis"), "redis:latest")
        self.assertEqual(core._image_key("docker.io/library/redis:8"), "redis:8")
        self.assertEqual(core._image_key("ghcr.io/a/b"), "ghcr.io/a/b:latest")
        self.assertEqual(core._image_key("a/b@sha256:abc"), "a/b@sha256:abc")


class UpdateKeepsWhatRuns(unittest.TestCase):
    """A regenerated password is not a new password, it is a broken app."""

    INSTALLED = {"services": {"db": {"environment": {"POSTGRES_PASSWORD": "old-secret",
                                                     "POSTGRES_USER": "paperless"}}}}

    def _doc(self):
        return {"services": {"db": {"environment": ["POSTGRES_PASSWORD=fresh-secret",
                                                    "POSTGRES_USER=admin"]}}}

    def test_generated_values_do_not_overwrite_running_ones(self):
        doc = self._doc()
        kept = core.keep_installed_values(doc, self.INSTALLED, {"POSTGRES_PASSWORD": "fresh-secret"})
        self.assertEqual(kept, ["POSTGRES_PASSWORD"])
        self.assertIn("POSTGRES_PASSWORD=old-secret", doc["services"]["db"]["environment"])

    def test_an_explicit_value_stays_a_visible_change(self):
        doc = self._doc()
        core.keep_installed_values(doc, self.INSTALLED, {"POSTGRES_PASSWORD": "fresh-secret"})
        # POSTGRES_USER was not generated — it is a deliberate change and stays.
        self.assertIn("POSTGRES_USER=admin", doc["services"]["db"]["environment"])

    def test_force_keeps_a_value_that_was_not_generated(self):
        doc = self._doc()
        kept = core.keep_installed_values(doc, self.INSTALLED, {}, force=["POSTGRES_USER"])
        self.assertEqual(kept, ["POSTGRES_USER"])
        self.assertIn("POSTGRES_USER=paperless", doc["services"]["db"]["environment"])

    def test_a_renamed_service_keeps_nothing_and_says_so_by_omission(self):
        doc = {"services": {"database": {"environment": ["POSTGRES_PASSWORD=fresh-secret"]}}}
        kept = core.keep_installed_values(doc, self.INSTALLED, {"POSTGRES_PASSWORD": "fresh-secret"})
        self.assertEqual(kept, [])
        self.assertIn("POSTGRES_PASSWORD=fresh-secret", doc["services"]["database"]["environment"])

    def test_metadata_comes_back_out_of_the_installation(self):
        installed = {"name": "demo", "services": {"app": {"deploy": {"resources": {"limits": {
            "memory": "1073741824", "cpus": "1.00"}}}}},
            "x-casaos": {"main": "app", "author": "someone", "category": "Documents",
                         "icon": "http://i/x.png", "title": {"en_us": "Demo", "custom": "Demo!"},
                         "tagline": {"en_us": "short"}}}
        meta = core.meta_from_installed(installed)
        self.assertEqual(meta["title"], "Demo!")
        self.assertEqual(meta["category"], "Documents")
        self.assertEqual(meta["memory"], "1073741824")
        self.assertEqual(meta["main"], "app")

    def test_values_for_source_variables_are_carried_over(self):
        installed = {"services": {"app": {"environment": {"UPLOAD_LOCATION": "/DATA/x",
                                                          "OTHER": "y"}}}}
        self.assertEqual(core.carry_over_values(installed, {"UPLOAD_LOCATION", "MISSING"}),
                         {"UPLOAD_LOCATION": "/DATA/x"})


class UpdateCompletionSignal(unittest.TestCase):
    """The stored compose is not a witness for what an app runs.

    Measured 2026-07-21 on the live system: a PUT with an image that cannot be
    pulled answers HTTP 200, appears in the stored compose (in one run for ~7s,
    in the next for over 21s), and the app keeps reporting 'running' the whole
    time — because the OLD container never stopped. Only GET .../containers
    tells the truth. These tests keep that lesson from being optimised away.
    """

    DESIRED = {"services": {"app": {"image": "demo/app:2.0"}}}

    def setUp(self):
        self._login, self._sleep = core.login, core.time.sleep
        self._installed, self._containers = core.installed_compose, core.running_containers
        core.login = lambda h, u, p: "token"
        core.time.sleep = lambda s: None

    def tearDown(self):
        core.login, core.time.sleep = self._login, self._sleep
        core.installed_compose, core.running_containers = self._installed, self._containers

    def test_a_stored_compose_alone_does_not_count_as_applied(self):
        core.installed_compose = lambda *a, **kw: (self.DESIRED, "running(1)", "token")
        core.running_containers = lambda *a, **kw: (
            {"app": {"image": "demo/app:1.0", "state": "running", "status": "Up 2 hours",
                     "exit_code": 0, "health": "", "id": "abc"}}, "token")
        result = core.wait_for_update("h", "demo", self.DESIRED, token="token",
                                      timeout=6, interval=3)
        self.assertFalse(result["applied"])
        self.assertEqual(result["remaining"], [])
        self.assertIn("runs demo/app:1.0", result["running_problems"][0])

    def test_applied_needs_the_container_to_run_it(self):
        core.installed_compose = lambda *a, **kw: (self.DESIRED, "running(1)", "token")
        core.running_containers = lambda *a, **kw: (
            {"app": {"image": "demo/app:2.0", "state": "running", "status": "Up 3 seconds",
                     "exit_code": 0, "health": "", "id": "def"}}, "token")
        result = core.wait_for_update("h", "demo", self.DESIRED, token="token",
                                      timeout=6, interval=3)
        self.assertTrue(result["applied"])

    def test_a_container_that_exited_is_not_applied(self):
        core.installed_compose = lambda *a, **kw: (self.DESIRED, "running(1)", "token")
        core.running_containers = lambda *a, **kw: (
            {"app": {"image": "demo/app:2.0", "state": "exited", "status": "Exited (127)",
                     "exit_code": 127, "health": "", "id": "def"}}, "token")
        result = core.wait_for_update("h", "demo", self.DESIRED, token="token",
                                      timeout=6, interval=3)
        self.assertFalse(result["applied"])
        self.assertIn("exited", result["running_problems"][0])

    def test_a_missing_container_is_named(self):
        core.installed_compose = lambda *a, **kw: (self.DESIRED, "running(1)", "token")
        core.running_containers = lambda *a, **kw: ({}, "token")
        result = core.wait_for_update("h", "demo", self.DESIRED, token="token",
                                      timeout=3, interval=3)
        self.assertFalse(result["applied"])
        self.assertIn("no container at all", result["running_problems"][0])

    def test_zimaos_marking_a_store_app_uncontrolled_does_not_block_applied(self):
        """Measured 2026-11-23 on the test NAS (big-bear-dozzle v11.4.3 -> v11.5.0): the compose sent
        carried `is_uncontrolled: false` (read back from the installation at 07:12), the PUT
        made ZimaOS store `true`, the containers matched — and update waited 900 s and failed
        on 'x-casaos.is_uncontrolled: True != None'. The rollback failed the same way."""
        desired = {"services": {"app": {"image": "demo/app:2.0"}},
                   "x-casaos": {"main": "app", "is_uncontrolled": False}}
        stored = {"services": {"app": {"image": "demo/app:2.0"}},
                  "x-casaos": {"main": "app", "is_uncontrolled": True}}
        core.installed_compose = lambda *a, **kw: (stored, "running(1)", "token")
        core.running_containers = lambda *a, **kw: (
            {"app": {"image": "demo/app:2.0", "state": "running", "status": "Up 3 seconds",
                     "exit_code": 0, "health": "", "id": "def"}}, "token")
        result = core.wait_for_update("h", "demo", desired, token="token", timeout=6, interval=3)
        self.assertTrue(result["applied"], result)

    def test_an_uncontrolled_flag_that_was_asked_for_must_still_arrive(self):
        desired = {"services": {"app": {"image": "demo/app:2.0"}},
                   "x-casaos": {"main": "app", "is_uncontrolled": True}}
        stored = {"services": {"app": {"image": "demo/app:2.0"}}, "x-casaos": {"main": "app"}}
        core.installed_compose = lambda *a, **kw: (stored, "running(1)", "token")
        core.running_containers = lambda *a, **kw: (
            {"app": {"image": "demo/app:2.0", "state": "running", "status": "Up 3 seconds",
                     "exit_code": 0, "health": "", "id": "def"}}, "token")
        result = core.wait_for_update("h", "demo", desired, token="token", timeout=3, interval=3)
        self.assertFalse(result["applied"])
        self.assertEqual([c["path"] for c in result["remaining"]], ["x-casaos.is_uncontrolled"])




class UpdateReviewFindings(unittest.TestCase):
    """Four defects the review of `update` turned up, each measured before the fix.

    They are one family: a check that silently covers less than it claims to.
    """

    def test_deploy_settings_beyond_memory_and_cpus_are_compared(self):
        # Before the fix the comparison kept only memory/cpus, so this was []
        # while `update` claimed to list every difference.
        old = {"services": {"app": {"deploy": {"replicas": 1,
                                               "restart_policy": {"condition": "any"}}}}}
        new = {"services": {"app": {"deploy": {"replicas": 3,
                                               "restart_policy": {"condition": "none"}}}}}
        paths = [c["path"] for c in core.compose_diff(old, new)]
        self.assertIn("services.app.deploy.replicas", paths)
        self.assertIn("services.app.deploy.restart_policy.condition", paths)

    def test_the_storage_format_of_deploy_is_still_no_difference(self):
        stored = {"services": {"app": {"deploy": {"placement": {}, "resources": {
            "limits": {"memory": "1073741824", "cpus": "1.00"}}}}}}
        sent = {"services": {"app": {"deploy": {"resources": {
            "limits": {"memory": "1GB", "cpus": "1.00"}}}}}}
        self.assertEqual(core.compose_diff(stored, sent), [])

    def test_what_zimaos_adds_on_update_is_no_difference(self):
        # Measured 2026-10-19 on the test NAS (casadrop 2.5.1 -> 2.5.3): after the PUT the stored compose
        # had `is_uncontrolled: false` and the app icon as a label on a service that had none.
        icon = "http://192.168.10.100:8086/static/logo.png"
        sent = {"services": {"app": {"image": "x:2", "labels": {"icon": icon}}, "clamav": {"image": "c:1"}},
                "x-casaos": {"icon": icon, "main": "app"}}
        stored = {"services": {"app": {"image": "x:2", "labels": {"icon": icon}},
                               "clamav": {"image": "c:1", "labels": {"icon": icon}}},
                  "x-casaos": {"icon": icon, "main": "app", "is_uncontrolled": False}}
        self.assertEqual(core.compose_diff(stored, sent), [])

    def test_default_network_and_duration_spelling_are_no_difference(self):
        # Store update tests on the test NAS, 02.–10.11.2026: containers matched after 3 s, but update --apply
        # waited 900 s and failed on 'services.craftsuite.networks: ['default'] != None' (6 runs) and
        # 'services.soulsync.healthcheck.start_period: '1m0s' != '60s'' (2 runs).
        sent = {"services": {"craftsuite": {"image": "c:1.0.3"},
                             "soulsync": {"image": "s:2", "healthcheck": {"test": ["CMD", "true"], "start_period": "60s",
                                                                           "interval": "30s", "timeout": "1m30s"}}}}
        stored = {"services": {"craftsuite": {"image": "c:1.0.3", "networks": ["default"]},
                               "soulsync": {"image": "s:2", "healthcheck": {"test": ["CMD", "true"], "start_period": "1m0s",
                                                                             "interval": "30s", "timeout": "90s"}}}}
        self.assertEqual(core.compose_diff(stored, sent), [])
        self.assertEqual(core.compose_diff(dict(stored, services=dict(stored["services"], craftsuite={
            "image": "c:1.0.3", "networks": {"default": None}})), sent), [])

    def test_a_real_network_or_duration_change_is_still_a_difference(self):
        sent = {"services": {"app": {"image": "x:2", "healthcheck": {"start_period": "60s"}}}}
        other_net = {"services": {"app": {"image": "x:2", "networks": ["default", "backend"],
                                          "healthcheck": {"start_period": "60s"}}}}
        longer = {"services": {"app": {"image": "x:2", "healthcheck": {"start_period": "2m0s"}}}}
        self.assertTrue(core.compose_diff(other_net, sent))
        self.assertTrue(core.compose_diff(longer, sent))

    def test_a_real_label_or_flag_change_is_still_a_difference(self):
        icon = "http://h/logo.png"
        sent = {"services": {"app": {"image": "x:2"}}, "x-casaos": {"icon": icon}}
        other_icon = {"services": {"app": {"image": "x:2", "labels": {"icon": "http://h/other.png"}}}, "x-casaos": {"icon": icon}}
        uncontrolled = {"services": {"app": {"image": "x:2"}}, "x-casaos": {"icon": icon, "is_uncontrolled": True}}
        self.assertTrue(core.compose_diff(other_icon, sent))
        self.assertTrue(core.compose_diff(uncontrolled, sent))

    def test_normalising_does_not_change_the_document_it_was_given(self):
        doc = {"services": {"app": {"deploy": {"placement": {}, "resources": {
            "limits": {"memory": "1GB"}}}}}}
        core.normalize_for_compare(doc)
        self.assertEqual(doc["services"]["app"]["deploy"]["placement"], {})
        self.assertEqual(doc["services"]["app"]["deploy"]["resources"]["limits"]["memory"], "1GB")

    def test_a_container_the_new_definition_no_longer_has_is_reported(self):
        desired = {"services": {"app": {"image": "x:1"}}}
        containers = {"app": {"image": "x:1", "state": "running", "status": "Up",
                              "exit_code": 0, "health": "", "id": "1"},
                      "db": {"image": "postgres:18", "state": "running", "status": "Up 3 hours",
                             "exit_code": 0, "health": "", "id": "2"}}
        problems = core.running_mismatch(desired, containers)
        self.assertEqual(len(problems), 1)
        self.assertIn("db", problems[0])
        self.assertIn("no longer has that service", problems[0])

    def test_a_run_once_service_that_exited_0_is_not_a_problem(self):
        # MediaCMS 9.4.0 update test on the test NAS, 13.11.2026: `migrations` is a run-once service
        # (depends_on condition service_completed_successfully, exit 0). The check wanted
        # state 'running' for it, waited 900 s and reported 'The app does not run the new definition'
        # although everything else was up and healthy.
        desired = {"services": {
            "migrations": {"image": "m:1"},
            "web": {"image": "m:1", "depends_on": {"migrations": {"condition": "service_completed_successfully"}}}}}
        up = {"image": "m:1", "state": "running", "status": "Up", "exit_code": 0, "health": "", "id": "1"}
        done = dict(up, state="exited", status="Exited (0) 15 minutes ago")
        self.assertEqual(core.running_mismatch(desired, {"migrations": done, "web": up}), [])
        # exit code != 0 is still a failure, and so is an ordinary service that exited
        failed = dict(done, exit_code=1, status="Exited (1) 1 minute ago")
        self.assertTrue(core.running_mismatch(desired, {"migrations": failed, "web": up}))
        self.assertTrue(core.running_mismatch(desired, {"migrations": done, "web": dict(done)}))

    def test_a_restart_on_failure_service_that_exited_0_is_not_a_problem(self):
        # Pterodactyl 1.15.3 update test on the test NAS, 01.12.2026: `provision` is a one-shot
        # (restart: on-failure, no service waits for it with service_completed_successfully)
        # that ends with exit 0. The check waited 900 s for state 'running'.
        desired = {"services": {
            "provision": {"image": "p:2", "restart": "on-failure"},
            "panel": {"image": "p:2", "restart": "unless-stopped"}}}
        up = {"image": "p:2", "state": "running", "status": "Up", "exit_code": 0, "health": "", "id": "1"}
        done = dict(up, state="exited", status="Exited (0) 15 minutes ago")
        self.assertEqual(core.running_mismatch(desired, {"provision": done, "panel": up}), [])
        failed = dict(done, exit_code=1, status="Exited (1) 1 minute ago")
        self.assertTrue(core.running_mismatch(desired, {"provision": failed, "panel": up}))
        # a service that is meant to stay up (unless-stopped) and exited 0 is still a problem
        self.assertTrue(core.running_mismatch(desired, {"provision": done, "panel": dict(done)}))

    def test_a_restart_no_service_that_exited_0_is_not_a_problem(self):
        # ERPNext on a ZimaCube Pro, 21.12.2026: adding one service with `update --apply` ended in
        # "does not run the new definition" because `create-site` (restart: "no", exit 0, untouched by
        # the update) was 'exited' — Docker never restarts such a service, it has finished.
        desired = {"services": {
            "create-site": {"image": "e:16", "restart": "no"},
            "setup": {"image": "e:16", "restart": False},          # YAML `restart: no` parses to False
            "web": {"image": "e:16", "restart": "unless-stopped"},
            "plain": {"image": "e:16"}}}                          # no restart key: not a declared one-shot
        up = {"image": "e:16", "state": "running", "status": "Up", "exit_code": 0, "health": "", "id": "1"}
        done = dict(up, state="exited", status="Exited (0) 2 minutes ago")
        self.assertEqual(core.running_mismatch(desired, {"create-site": done, "setup": done, "web": up, "plain": up}), [])
        failed = dict(done, exit_code=1, status="Exited (1) 1 minute ago")
        self.assertTrue(core.running_mismatch(desired, {"create-site": failed, "setup": done, "web": up, "plain": up}))
        # a long-running service that stopped is still reported, with or without a restart key
        self.assertTrue(core.running_mismatch(desired, {"create-site": done, "setup": done, "web": dict(done), "plain": up}))
        self.assertTrue(core.running_mismatch(desired, {"create-site": done, "setup": done, "web": up, "plain": dict(done)}))

    def test_mem_limit_in_short_form_is_no_difference(self):
        # ZimaCube Pro 21.12.2026: sent `mem_limit: 1g`, ZimaOS stored '1073741824' — update waited
        # 180 s and reported "Stored compose still differs" although the container ran with 1 GiB.
        stored = {"services": {"app": {"mem_limit": "1073741824"}}}
        self.assertEqual(core.compose_diff(stored, {"services": {"app": {"mem_limit": "1g"}}}), [])
        self.assertEqual(core.compose_diff(stored, {"services": {"app": {"mem_limit": 1073741824}}}), [])
        # a real change still shows
        self.assertTrue(core.compose_diff(stored, {"services": {"app": {"mem_limit": "2g"}}}))

    def test_a_digest_pinned_image_matches_the_name_the_api_reports(self):
        # Immich update on the test NAS, 10.11.2026: compose has 'valkey/valkey:9@sha256:3eeb…', the ZimaOS
        # containers API reports 'docker.io/valkey/valkey:9' (no digest) — update --apply failed and
        # Hermes rolled Immich back although redis ran exactly that image.
        pin = "valkey/valkey:9@sha256:3eeb09785cd61ec8e3be35f8804c8892080f3ca21934d628abc24ee4ed1698f6"
        up = {"state": "running", "status": "Up", "exit_code": 0, "health": "", "id": "1"}
        self.assertEqual(core.running_mismatch({"services": {"redis": {"image": pin}}},
                                               {"redis": dict(up, image="docker.io/valkey/valkey:9")}), [])
        # a different name or tag is still a mismatch, and so is a different reported digest
        self.assertTrue(core.running_mismatch({"services": {"redis": {"image": pin}}},
                                              {"redis": dict(up, image="docker.io/valkey/valkey:8")}))
        self.assertTrue(core.running_mismatch({"services": {"redis": {"image": pin}}},
                                              {"redis": dict(up, image="valkey/valkey:9@sha256:" + "0" * 64)}))

    def test_a_secret_that_moves_to_a_renamed_service_is_called_out(self):
        doc = {"services": {"database": {"environment": ["POSTGRES_PASSWORD=fresh"]}}}
        installed = {"services": {"db": {"environment": {"POSTGRES_PASSWORD": "old"}}}}
        generated = {"POSTGRES_PASSWORD": "fresh"}
        kept = core.keep_installed_values(doc, installed, generated)
        self.assertEqual(kept, [])          # the service name no longer matches
        notes = core.regenerated_elsewhere(doc, installed, generated, kept)
        self.assertEqual(len(notes), 1)
        self.assertIn("REGENERATED", notes[0])
        self.assertIn("'db'", notes[0])
        self.assertIn("'database'", notes[0])

    def test_no_note_when_the_value_was_kept(self):
        doc = {"services": {"db": {"environment": ["POSTGRES_PASSWORD=fresh"]}}}
        installed = {"services": {"db": {"environment": {"POSTGRES_PASSWORD": "old"}}}}
        generated = {"POSTGRES_PASSWORD": "fresh"}
        kept = core.keep_installed_values(doc, installed, generated)
        self.assertEqual(core.regenerated_elsewhere(doc, installed, generated, kept), [])

    def test_flags_that_cannot_act_are_refused_before_the_network(self):
        """--keep with --file was a silent no-op. It has to fail, and fail early."""
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as tmp:
            compose = os.path.join(tmp, "app.yml")
            with open(compose, "w", encoding="utf-8") as fh:
                fh.write("name: demo\nservices:\n  app:\n    image: x:1\n")
            proc = subprocess.run(
                [sys.executable, os.path.join(here, "zimapp.py"), "update", "demo",
                 "--file", compose, "--keep", "SECRET",
                 # a host that must never be contacted: the guard comes first
                 "--host", "192.0.2.1", "--user", "u", "--pass", "p"],
                capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--keep would do nothing", proc.stderr)




class FrameworkTraps(unittest.TestCase):
    """Three ways an app comes up healthy and is still unusable.

    ZimaOS sees none of them: container running, port answering, tile there.
    The checks read their evidence out of the compose — none of them guesses a
    framework from the image name, because "looks like Django" is not a
    measurement.
    """

    def _svc(self, env, ports=None):
        return {"app": {"image": "x:1", "ports": ports or [
            {"mode": "ingress", "target": 8000, "published": "8123", "protocol": "tcp"}],
            "environment": env}}

    def test_own_url_naming_a_port_it_is_not_reachable_on(self):
        _, warnings = core.framework_checks(self._svc(["APP_URL=http://host.lan:8000"]))
        self.assertEqual(len(warnings), 1)
        self.assertIn("names port 8000", warnings[0])
        self.assertIn("8123", warnings[0])
        self.assertIn("reverse proxy", warnings[0])      # the case where it IS correct

    def test_a_matching_url_says_nothing(self):
        problems, warnings = core.framework_checks(self._svc(["APP_URL=http://host.lan:8123"]))
        self.assertEqual((problems, warnings), ([], []))

    def test_https_without_a_port_means_443(self):
        _, warnings = core.framework_checks(self._svc(["SITE_URL=https://host.lan"]))
        self.assertIn("names port 443", warnings[0])
        _, none = core.framework_checks(self._svc(
            ["SITE_URL=https://host.lan"],
            ports=[{"mode": "ingress", "target": 8000, "published": "443", "protocol": "tcp"}]))
        self.assertEqual(none, [])

    def test_a_url_that_is_not_a_url_is_not_guessed_at(self):
        problems, warnings = core.framework_checks(self._svc(["APP_URL=host.lan"]))
        self.assertEqual((problems, warnings), ([], []))

    def test_a_well_known_placeholder_secret_is_an_error(self):
        problems, _ = core.framework_checks(self._svc(["SECRET_KEY=change_me"]))
        self.assertEqual(len(problems), 1)
        self.assertIn("well-known placeholder", problems[0])

    def test_an_empty_secret_is_a_warning_and_not_an_error(self):
        """Measured on the live pterodactyl install: MAIL_PASSWORD is empty on
        purpose and everything works. Calling that an error would teach people
        to ignore the whole class of message."""
        problems, warnings = core.framework_checks(self._svc(["MAIL_PASSWORD="]))
        self.assertEqual(problems, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("optional feature", warnings[0])

    def test_a_generated_secret_says_nothing(self):
        problems, warnings = core.framework_checks(
            self._svc(["SECRET_KEY=U4UD8EnwGUoELp-5kxyA1k7lLur"]))
        self.assertEqual((problems, warnings), ([], []))

    def test_an_admin_user_without_a_password(self):
        _, warnings = core.framework_checks(self._svc(["PAPERLESS_ADMIN_USER=admin"]))
        self.assertEqual(len(warnings), 1)
        self.assertIn("nobody can log in", warnings[0])

    def test_a_complete_admin_account_says_nothing(self):
        problems, warnings = core.framework_checks(
            self._svc(["PAPERLESS_ADMIN_USER=admin", "PAPERLESS_ADMIN_PASSWORD=s3cr3t"]))
        self.assertEqual((problems, warnings), ([], []))

    def test_the_checks_reach_the_validator(self):
        text = textwrap.dedent("""
            name: demo
            services:
              app:
                image: x:1
                ports:
                - mode: ingress
                  target: 8000
                  published: '8123'
                  protocol: tcp
                environment:
                - SECRET_KEY=changeme
            x-casaos:
              main: app
              port_map: '8123'
              icon: http://i/x.png
              title:
                en_us: Demo
              description:
                en_us: Demo
        """)
        problems, _ = core.validate(text)
        self.assertTrue(any("well-known placeholder" in p for p in problems), problems)



class BlueprintDrift(unittest.TestCase):
    """Has upstream moved under a blueprint — without needing a ZimaOS host.

    The fingerprint is deliberately a hash and not a stored compose: a copy is
    what makes a catalogue rot. A hash answers only "is this still the file
    someone looked at", which is exactly what a "tested" badge cannot answer
    for itself.
    """

    VALID_COMPOSE = textwrap.dedent("""
        name: demo
        services:
          app:
            image: x:1
            ports:
            - mode: ingress
              target: 8000
              published: '8123'
              protocol: tcp
        x-casaos:
          main: app
          port_map: '8123'
          icon: http://i/x.png
          title:
            en_us: Demo
          description:
            en_us: Demo
    """)

    def test_line_endings_do_not_change_the_fingerprint(self):
        self.assertEqual(core.source_fingerprint("a\nb\n"), core.source_fingerprint("a\r\nb\r\n"))

    def test_content_does(self):
        self.assertNotEqual(core.source_fingerprint("a\n"), core.source_fingerprint("b\n"))

    def _blueprint(self, tmp, recorded, source):
        path = os.path.join(tmp, "demo.yml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(f"""
                name: demo
                title: Demo
                source: {source}
                verified:
                  date: '2026-07-01'
                  source_seen: '2026-07-01'
                  source_sha256: {recorded}
            """))
        return path

    def _run(self, tmp, recorded, upstream="services:\n  app:\n    image: x:1\n    ports:\n      - '8123:8000'\n"):
        """Drift check with the network and the conversion stubbed out."""
        original_dir, original_fetch, original_build = (
            core.BLUEPRINT_DIR, core.fetch_source, core.build_from_source)
        core.BLUEPRINT_DIR = tmp
        core.fetch_source = lambda url, timeout=30: (upstream, url)
        core.build_from_source = lambda *a, **kw: (self.VALID_COMPOSE,
                                                   {"web_port": "8123", "app_id": "demo"})
        try:
            return core.check_blueprint_drift("demo")
        finally:
            core.BLUEPRINT_DIR, core.fetch_source, core.build_from_source = (
                original_dir, original_fetch, original_build)

    def test_an_unchanged_source_is_ok(self):
        upstream = "services: {}\n"
        with tempfile.TemporaryDirectory() as tmp:
            self._blueprint(tmp, core.source_fingerprint(upstream), "http://u/x.yml")
            result = self._run(tmp, None, upstream)
        self.assertEqual(result["status"], "ok")

    def test_a_changed_source_is_reported_with_the_date_it_was_last_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._blueprint(tmp, "a" * 64, "http://u/x.yml")
            result = self._run(tmp, None)
        self.assertEqual(result["status"], "moved")
        self.assertIn("2026-07-01", result["notes"][0])

    def test_a_hash_yaml_turned_into_a_number_is_named_as_such(self):
        """0000... is an int to YAML, and a falsy one. Without the str() this
        read as 'no fingerprint recorded' — the check would have gone quiet."""
        with tempfile.TemporaryDirectory() as tmp:
            self._blueprint(tmp, "0" * 64, "http://u/x.yml")
            result = self._run(tmp, None)
        self.assertEqual(result["status"], "moved")
        self.assertTrue(any("not a sha256" in n for n in result["notes"]), result["notes"])

    def test_a_blueprint_without_a_fingerprint_is_not_called_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._blueprint(tmp, "x" * 64, "http://u/x.yml")
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text.replace(f"  source_sha256: {'x' * 64}\n", ""))
            result = self._run(tmp, None)
        self.assertEqual(result["status"], "unrecorded")
        self.assertIn("nothing to compare against", result["notes"][0])




class UpdateFromTheWebUI(unittest.TestCase):
    """The two endpoints behind the update buttons.

    The app name comes out of the compose, never out of a separate field —
    otherwise app A's definition could be sent to app B, and an update does not
    rename, it overwrites.
    """

    VALID = textwrap.dedent("""
        name: demo
        services:
          app:
            image: x:2
            ports:
            - mode: ingress
              target: 8000
              published: '8123'
              protocol: tcp
        x-casaos:
          main: app
          port_map: '8123'
          icon: http://i/x.png
          title:
            en_us: Demo
          description:
            en_us: Demo
    """)

    def setUp(self):
        import zimapp_web
        self.web = zimapp_web
        self._installed, self._apply, self._wait, self._running = (
            core.installed_compose, core.apply_update, core.wait_for_update,
            core.running_containers)
        self.sent = []
        self.waited_with = {}
        core.running_containers = lambda host, name, **kw: (
            {"app": {"image": "x:1", "state": "running", "id": "old-id"}}, "token")
        core.installed_compose = lambda host, name, *a, **kw: (
            {"name": name, "services": {"app": {"image": "x:1"}}}, "running(1)", "token")
        core.apply_update = lambda host, name, text, **kw: (
            self.sent.append((name, text)) or (200, "accepted", "token"))
        core.wait_for_update = lambda *a, **kw: self.waited_with.update(kw) or {
            "applied": True, "remaining": [], "running_problems": [], "status": "running(1)",
            "waited": 9}

    def tearDown(self):
        core.installed_compose, core.apply_update, core.wait_for_update, \
            core.running_containers = (self._installed, self._apply, self._wait, self._running)

    def test_apply_hands_over_the_containers_from_before_the_put(self):
        """Without them an environment-only change counts as applied too early."""
        self.web.api_update_apply(self._payload())
        self.assertEqual(self.waited_with.get("previous_ids"), {"app": "old-id"})
        self.assertEqual(self.waited_with.get("recreate"), ["app"])

    def _payload(self, **extra):
        return dict({"yaml": self.VALID, "host": "h", "user": "u", "password": "p"}, **extra)

    def test_the_diff_sends_nothing(self):
        result = self.web.api_update_diff(self._payload())
        self.assertEqual(result["name"], "demo")
        self.assertIn("services.app.image", [c["path"] for c in result["changes"]])
        self.assertEqual(self.sent, [])
        self.assertIn("x-casaos", result["not_compared"])

    def test_an_invalid_compose_is_never_sent(self):
        with self.assertRaises(core.ConvertError) as cm:
            self.web.api_update_diff(self._payload(yaml="name: demo\nservices: {}\n"))
        self.assertIn("Nothing was sent", str(cm.exception))
        self.assertEqual(self.sent, [])

    def test_a_compose_without_a_name_is_stopped_by_the_validator(self):
        """The name check inside the endpoint is a second lock: the validator
        already refuses a compose without a top-level name, and this test says
        which of the two actually fires — so nobody removes the wrong one."""
        with self.assertRaises(core.ConvertError) as cm:
            self.web.api_update_diff(self._payload(yaml=self.VALID.replace("name: demo\n", "", 1)))
        self.assertIn("Nothing was sent", str(cm.exception))
        self.assertIn("Top-level 'name:' is missing", str(cm.exception))
        self.assertEqual(self.sent, [])

    def test_apply_sends_the_compose_under_its_own_name(self):
        result = self.web.api_update_apply(self._payload())
        self.assertTrue(result["applied"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "demo")

    def test_nothing_is_sent_when_there_is_nothing_to_change(self):
        core.installed_compose = lambda host, name, *a, **kw: (
            core.yaml.safe_load(self.VALID), "running(1)", "token")
        result = self.web.api_update_apply(self._payload())
        self.assertFalse(result["sent"])
        self.assertEqual(self.sent, [])

    def test_a_refused_change_is_an_error_and_not_a_result(self):
        core.apply_update = lambda *a, **kw: (400, "nope", "token")
        with self.assertRaises(core.ConvertError) as cm:
            self.web.api_update_apply(self._payload())
        self.assertIn("refused", str(cm.exception))

    def test_an_update_that_did_not_take_is_reported_as_not_applied(self):
        core.wait_for_update = lambda *a, **kw: {
            "applied": False, "remaining": [], "waited": 60, "status": "running(1)",
            "running_problems": ["app: runs x:1, should run x:2"]}
        result = self.web.api_update_apply(self._payload())
        self.assertFalse(result["applied"])
        self.assertIn("should run x:2", result["running_problems"][0])

    def test_the_ui_only_applies_what_it_compared(self):
        """The Apply button must refuse a compose that changed after the diff —
        a button acting on a diff nobody saw is a green banner with no check."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "static", "app.js"), encoding="utf-8") as fh:
            js = fh.read()
        self.assertIn("yaml !== state.updateDiffFor", js)
        self.assertIn("Compare again before applying", js)



class StoreMetadata(unittest.TestCase):
    """x-casaos fields the ZimaOS app store (v2 protocol) requires.

    Measured on 2026-07-24: `id`, `version`, `port_map` (string), `icon`,
    `title`, `category` and — in practice — `index` are required by
    docs/specs/compose-and-x-casaos.md. None of them stops an installation,
    which is exactly why their absence has to be reported.
    """

    def _minimal(self, **over):
        doc = {
            "name": "demo",
            "services": {"app": {"image": "nginx:1.29", "ports": [
                {"mode": "ingress", "target": 80, "published": "8080", "protocol": "tcp"}]}},
            "x-casaos": {"main": "app", "port_map": "8080", "icon": "http://x/i.png",
                         "title": {"en_us": "Demo"}, "description": {"en_us": "Demo"},
                         "category": "Utilities", "id": "io.github.you.demo", "version": "1.29"},
        }
        doc.update(over)
        return core.dump(doc)

    def test_the_categories_are_the_ones_zimaos_actually_offers(self):
        """Read from the store's own category-list.json on a v1.7.0-beta1 host.

        The list zimapp shipped before was the CasaOS one — `Games`,
        `Utilities`, `Entertainment` and friends. Not one of them exists in
        ZimaOS' catalogue, so the validator waved through every category that
        lands nowhere and warned about every one that works.
        """
        measured = {"AI", "Developer", "Finance", "Home", "Media",
                    "Networking", "Others", "Productivity", "Social"}
        self.assertEqual(core.VALID_CATEGORIES, measured)
        for gone in ("Games", "Utilities", "Entertainment", "Backup", "Cloud"):
            self.assertNotIn(gone, core.VALID_CATEGORIES)

    def test_a_category_zimaos_does_not_know_is_reported(self):
        _, notes = core.validate(self._minimal())
        self.assertTrue(any("Utilities" in n for n in notes),
                        f"expected a note about the category, got {notes}")
        _, ok = core.validate(core.dump({
            "name": "demo",
            "services": {"app": {"image": "nginx:1.29", "ports": [
                {"mode": "ingress", "target": 80, "published": "8080", "protocol": "tcp"}]}},
            "x-casaos": {"main": "app", "port_map": "8080", "icon": "http://x/i.png",
                         "title": {"en_us": "Demo"}, "description": {"en_us": "Demo"},
                         "category": "Others", "id": "io.github.you.demo", "version": "1.29"},
        }))
        self.assertFalse(any("categor" in n.lower() for n in ok),
                         f"'Others' is a real ZimaOS category, got {ok}")

    def test_store_id_is_derived_from_a_github_source(self):
        self.assertEqual(core.suggest_store_id(
            "https://raw.githubusercontent.com/paperless-ngx/paperless-ngx/main/docker-compose.yml",
            "paperless-ngx"), "io.github.paperlessngx.paperlessngx")
        self.assertEqual(core.suggest_store_id(
            "https://cdn.jsdelivr.net/gh/someone/repo@main/compose.yml", "myapp"),
            "io.github.someone.myapp")

    def test_no_store_id_is_invented_for_other_sources(self):
        """An invented domain in an identifier is worse than a missing field:
        a store deduplicates on exactly this value."""
        for url in ("https://example.com/docker-compose.yml", "", None,
                    "https://gitlab.com/owner/repo/-/raw/main/compose.yml"):
            self.assertEqual(core.suggest_store_id(url, "myapp"), "", url)

    def test_version_comes_from_a_concrete_image_tag(self):
        self.assertEqual(core.image_version("mysql:8"), "8")
        self.assertEqual(core.image_version("ghcr.io/owner/app:v1.2.3"), "v1.2.3")
        self.assertEqual(core.image_version("invoiceninja/invoiceninja:5.13.26@sha256:abc"), "5.13.26")

    def test_a_moving_tag_is_not_a_version(self):
        """'latest' as a version is a filled-looking field with no information."""
        for image in ("nginx", "nginx:latest", "app:stable", "app@sha256:abc", ""):
            self.assertEqual(core.image_version(image), "", image)

    def test_convert_writes_id_version_and_scheme(self):
        doc = {"services": {"web": {"image": "ghcr.io/owner/app:2.1.0", "ports": ["8099:80"]}}}
        result, info = core.convert(doc, {"name": "demo", "title": "Demo"}, {
            "source_url": "https://github.com/owner/app/blob/main/docker-compose.yml"})
        xc = result["x-casaos"]
        self.assertEqual(xc["id"], "io.github.owner.demo")
        self.assertEqual(xc["version"], "2.1.0")
        self.assertEqual(xc["scheme"], "http")

    def test_an_unknown_id_stays_absent_instead_of_guessed(self):
        doc = {"services": {"web": {"image": "app:latest", "ports": ["8099:80"]}}}
        result, _ = core.convert(doc, {"name": "demo"}, {"source_url": "https://example.com/c.yml"})
        self.assertNotIn("id", result["x-casaos"])
        self.assertNotIn("version", result["x-casaos"])

    def test_explicit_values_win_over_derivation(self):
        doc = {"services": {"web": {"image": "app:1.0", "ports": ["8099:80"]}}}
        result, _ = core.convert(doc, {"name": "demo", "store_id": "com.example.thing",
                                       "version": "9.9"},
                                 {"source_url": "https://github.com/owner/app"})
        self.assertEqual(result["x-casaos"]["id"], "com.example.thing")
        self.assertEqual(result["x-casaos"]["version"], "9.9")

    def test_missing_store_fields_are_a_warning_not_a_blocker(self):
        """Store-readiness must not block an install — but it must be said."""
        doc = yaml.safe_load(self._minimal())
        del doc["x-casaos"]["id"]
        del doc["x-casaos"]["version"]
        problems, warnings = core.validate(core.dump(doc))
        self.assertEqual(problems, [])
        self.assertTrue(any("x-casaos.id is missing" in w for w in warnings), warnings)
        self.assertTrue(any("x-casaos.version is missing" in w for w in warnings), warnings)

    def test_a_malformed_store_id_is_a_blocker(self):
        doc = yaml.safe_load(self._minimal())
        doc["x-casaos"]["id"] = "demo"
        problems, _ = core.validate(core.dump(doc))
        self.assertTrue(any("reverse-domain" in p for p in problems), problems)

    def test_the_store_spelling_of_the_locale_key_is_accepted(self):
        """We write en_us, the official store writes en_US — in every app it has.

        Measured 2026-07-24: a compose with en_US installs and its tile renders.
        A validator that rejects it would reject the store's own files.
        """
        doc = yaml.safe_load(self._minimal())
        doc["x-casaos"]["title"] = {"en_US": "Demo", "custom": "Demo"}
        doc["x-casaos"]["description"] = {"en_US": "Demo"}
        problems, warnings = core.validate(core.dump(doc))
        self.assertEqual(problems, [])
        self.assertFalse([w for w in warnings if "description" in w], warnings)

    def test_a_title_without_any_english_is_still_a_blocker(self):
        doc = yaml.safe_load(self._minimal())
        doc["x-casaos"]["title"] = {"de_DE": "Beispiel"}
        problems, _ = core.validate(core.dump(doc))
        self.assertTrue(any("no English text" in p for p in problems), problems)

    def test_the_cli_ships_no_placeholder_icon(self):
        """box.png resolves — and is the Box.com logo. A default that passes the
        reachability check while showing a foreign brand is the worst case:
        it looks verified. (It shipped on an Immich tile for days.)"""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "zimapp.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn('default="https://icon.casaos.io/main/all/box.png"', source)


class TileNotebook(unittest.TestCase):
    """`tips.before_install` also goes into the tile's notebook after installing.

    The store dialog renders that field only for someone who installs from the
    store; a hand-imported compose never shows it. The notebook is the one
    channel that reaches both, so the same text is written there — and the
    merging is what decides whether that is a service or a data loss.
    """

    def _compose(self, tip="Set the password before you start.", key="en_us"):
        return {"name": "demo", "x-casaos": {"tips": {"before_install": {key: tip}}}}

    def test_the_tip_is_read_in_either_locale_spelling(self):
        """We write en_us, the official store writes en_US — both must count,
        exactly as everywhere else (see english_text)."""
        self.assertEqual(core.notebook_text(self._compose(key="en_us")),
                         "Set the password before you start.")
        self.assertEqual(core.notebook_text(self._compose(key="en_US")),
                         "Set the password before you start.")

    def test_a_compose_without_tips_yields_nothing_to_write(self):
        """Most composes have no tip. Inventing a note would be worse than an
        empty notebook — the caller must be able to tell 'nothing to say' from
        'something to say'."""
        for doc in ({"name": "demo"},
                    {"name": "demo", "x-casaos": {}},
                    {"name": "demo", "x-casaos": {"tips": {}}},
                    {"name": "demo", "x-casaos": {"tips": {"before_install": {"de_DE": "nur deutsch"}}}}):
            self.assertEqual(core.notebook_text(doc), "", doc)

    def test_an_empty_notebook_gets_the_block_and_the_notice(self):
        merged = core.merge_notebook("", "Set the password.")
        self.assertIn(core.NOTEBOOK_BEGIN, merged)
        self.assertIn(core.NOTEBOOK_END, merged)
        self.assertIn("Set the password.", merged)
        self.assertIn("replaced on the next", merged,
                      "the block has to say that it is overwritten, or the next "
                      "update eats someone's notes without warning")

    def test_an_update_replaces_only_our_block_and_keeps_the_rest(self):
        """The decisive one. The rule was 'overwrite their notes if there is
        no other way' — there is another way, and this is it."""
        first = core.merge_notebook("", "Old text.")
        with_user = first + "\n\n## My own notes\n\nrepo password is in the safe"
        second = core.merge_notebook(with_user, "New text.")
        self.assertIn("New text.", second)
        self.assertNotIn("Old text.", second)
        self.assertIn("repo password is in the safe", second,
                      "a user's own note must survive an update")
        self.assertIn("## My own notes", second)
        self.assertEqual(second.count(core.NOTEBOOK_BEGIN), 1,
                         "repeated updates must not stack block after block")

    def test_repeated_updates_are_idempotent(self):
        once = core.merge_notebook("", "Same text.")
        twice = core.merge_notebook(once, "Same text.")
        self.assertEqual(once, twice)

    def test_notes_that_are_not_ours_are_never_destroyed(self):
        """Someone wrote in the notebook before zimapp ever touched it. That text
        predates us and is not ours to replace."""
        merged = core.merge_notebook("mounted the NAS share manually, see ticket 41", "Fresh tip.")
        self.assertIn("mounted the NAS share manually, see ticket 41", merged)
        self.assertIn("Fresh tip.", merged)

    def test_a_truncated_marker_pair_does_not_swallow_the_notebook(self):
        """If only the begin marker survives someone's editing, the safe move is
        to leave their text alone and add ours — not to treat the rest of the
        file as our block and delete it."""
        damaged = f"{core.NOTEBOOK_BEGIN}\nhalf a block\n\n## mine\nkeep me"
        merged = core.merge_notebook(damaged, "Fresh tip.")
        self.assertIn("keep me", merged)
        self.assertIn("Fresh tip.", merged)

    def test_the_resource_id_has_the_shape_the_dashboard_returned(self):
        """Measured on v1.7.1-beta1: GET /v2/dashboard/list gives
        `zimaapp://v2app/kopia` for a v2 app. An unknown id answers 200 with an
        empty item map — same as 'no notebook yet' — so this shape is not
        something to get subtly wrong."""
        self.assertEqual(core.dashboard_resource_id("kopia"), "zimaapp://v2app/kopia")

    def test_the_managed_block_survives_the_servers_rstrip(self):
        """The server rstrips `notes` on save (isolated with a minimal probe:
        'a\\nb\\n\\n   ' comes back as 'a\\nb'). If our block ended in trailing
        whitespace, the read-back comparison would fail on every single write."""
        merged = core.merge_notebook("", "Tip.")
        self.assertEqual(merged, merged.rstrip())
        self.assertTrue(merged.endswith(core.NOTEBOOK_END))


if __name__ == "__main__":
    unittest.main()
