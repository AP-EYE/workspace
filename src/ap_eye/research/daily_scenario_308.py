"""#308: daily-use scenario logs from real apps behind the log.js gateway, with labelled attack reads mixed in.

From src/:
    python -m ap_eye.research.daily_scenario_308 run [--apps memos,vulnshop,dvapi,vulnbank,crapi] [--targets DIR]
    python -m ap_eye.research.daily_scenario_308 down

Each app runs in fresh containers named ``ap-eye-308-<app>...`` on one shared Docker network, one app at a time, behind an nginx gateway
with ``ap_eye/gateway/log.js`` (the same gateway the product uses). Every request goes through the gateway, and the
client records one label per gateway request ID (``X-AP-EYE-Request-ID``):

* ``probe``: waiting for the app to start; ``setup``: accounts and objects the users create;
* ``daily``: a user working with their own objects (logins included), sometimes public objects;
* ``attack``: the same users reading another user's object (read BOLA intent, whatever the server answers).

Attack reads are interleaved with the daily ones, as many as the daily reads, so any share from 0% to 50% can be
cut out of one log by request ID later (the #308 mix step). The run is not real user traffic: a seeded script
with short pauses, a few minutes per app. The app sources are not vendored: ``--targets`` must hold the checkouts
named in docs/dataset/issue289-development-v1/README.md (``vulnshop``, ``dvapi``, ``vuln-bank``, ``crapi``). Memos is
the pinned image of ``ap_eye.tests.run_memos_target``; crAPI runs its own compose file, whose images are crAPI's
published ``latest`` (not built from the checkout).

Output (git-ignored): ``src/.runtime/308/<run>/<app>/access.log`` (gateway log, tokens fingerprinted by log.js),
``labels.jsonl`` and ``summary.json``. Labels hold user aliases (u1..u5) and actions only, no credentials.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import random
import re
import secrets
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlencode

SRC = Path(__file__).resolve().parents[2]
GATEWAY_DIR = SRC / "ap_eye" / "gateway"
RUNTIME = SRC / ".runtime" / "308"
PREFIX = "ap-eye-308"
LABEL = "ap-eye.issue308"
LOG_KEY = "ap_eye_dev_log_key"  # local fingerprint key, the same as the other local gateway runs
GATEWAY_IMAGE = "nginx:1.31.5-alpine"
MEMOS_IMAGE = "neosmemo/memos@sha256:e603733905dc4d8bf625ac143b8da87f0d5a8c11c8d9d5bc9cebc41b127400f7"  # 0.9.0
USERS = ("u1", "u2", "u3", "u4", "u5")
APPS = ("memos", "vulnshop", "dvapi", "vulnbank", "crapi")
NETWORK = PREFIX
CRAPI_PROJECT = f"{PREFIX}-crapi"
MAILHOG = ("127.0.0.1", 8025)  # crAPI's mail catcher, published by its compose file


def docker(*args: str, check: bool = True) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and done.returncode:
        raise RuntimeError(f"docker {args[0]} failed: {done.stderr.strip()[-400:]}")
    return done.stdout.strip()


# ---------------------------------------------------------------- containers

def container(run: str, app: str, name: str, image: str, *args: str, alias: str | None = None,
              command: tuple[str, ...] = ()) -> str:
    """One labelled container on the shared network. Apps run one at a time, so service aliases
    (`database`, `mongodb`, `db`) never meet; one network also spares Docker's address pool."""
    full = f"{PREFIX}-{app}-{name}" if name else f"{PREFIX}-{app}"
    docker("run", "-d", "--name", full, "--label", f"{LABEL}={run}", "--label", f"{LABEL}.app={app}",
           "--network", NETWORK, *(["--network-alias", alias] if alias else []), *args, image, *command)
    return full


def compose(targets: Path, *args: str) -> str:
    """crAPI's own compose file (deploy/docker), on the shared network, without TLS and without the chatbot."""
    folder = targets / "crapi" / "deploy" / "docker"
    override = RUNTIME / "crapi-network.yml"
    override.parent.mkdir(parents=True, exist_ok=True)
    override.write_text(f"networks:\n  default:\n    name: {NETWORK}\n    external: true\n", encoding="utf-8")
    done = subprocess.run(["docker", "compose", "-p", CRAPI_PROJECT, "-f", str(folder / "docker-compose.yml"),
                           "-f", str(override), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env={**os.environ, "TLS_ENABLED": "false", "LISTEN_IP": "127.0.0.1"})
    if done.returncode:
        raise RuntimeError(f"docker compose {args[0]} failed: {done.stderr.strip()[-600:]}")
    return done.stdout


def wait_for(check, what: str, seconds: int = 180) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(2)
    raise RuntimeError(f"timed out waiting for {what}")


def start_app(run: str, app: str, targets: Path) -> str:
    """Start the app's containers; return the gateway upstream (host:port on the shared network)."""
    if app == "crapi":
        compose(targets, "up", "-d", "--wait", "crapi-web", "mailhog")  # images are crAPI's published `latest`
        return "crapi-web:80"
    if app == "memos":
        return container(run, app, "", MEMOS_IMAGE) + ":5230"
    if app == "vulnshop":
        source = targets / "vulnshop"
        docker("build", "-q", "-t", f"{PREFIX}-vulnshop", str(source / "backend"))
        db = container(run, app, "db", "postgres:15-alpine", "-e", "POSTGRES_USER=vulnshop",
                       "-e", "POSTGRES_PASSWORD=vulnerable123", "-e", "POSTGRES_DB=vulnshop",
                       "-v", f"{(source / 'database' / 'init.sql').as_posix()}:/docker-entrypoint-initdb.d/init.sql:ro",
                       alias="database")
        wait_for(lambda: docker("exec", db, "pg_isready", "-U", "vulnshop", "-d", "vulnshop", check=False)
                 .endswith("accepting connections"), "VulnShop database")
        env = ["NODE_ENV=development", "DB_HOST=database", "DB_PORT=5432", "DB_USER=vulnshop",
               "DB_PASSWORD=vulnerable123", "DB_NAME=vulnshop", "JWT_SECRET=insecure_jwt_secret_12345", "PORT=3000"]
        return container(run, app, "", f"{PREFIX}-vulnshop", *sum([["-e", e] for e in env], [])) + ":3000"
    if app == "dvapi":
        docker("build", "-q", "-t", f"{PREFIX}-dvapi", str(targets / "dvapi"))
        container(run, app, "mongodb", "mongo:7.0.4", alias="mongodb")
        return container(run, app, "", f"{PREFIX}-dvapi") + ":3000"
    if app == "vulnbank":
        docker("build", "-q", "-t", f"{PREFIX}-vulnbank", str(targets / "vuln-bank"))
        db = container(run, app, "db", "postgres:13", "-e", "POSTGRES_DB=vulnerable_bank", "-e", "POSTGRES_USER=postgres",
                       "-e", "POSTGRES_PASSWORD=postgres", alias="db")
        wait_for(lambda: docker("exec", db, "pg_isready", "-U", "postgres", check=False)
                 .endswith("accepting connections"), "VulnBank database")
        env = ["DB_NAME=vulnerable_bank", "DB_USER=postgres", "DB_PASSWORD=postgres", "DB_HOST=db", "DB_PORT=5432"]
        # start.sh only waits for the database (done above) and runs app.py. A Windows checkout with
        # core.autocrlf=true gives it CRLF line ends and the container cannot run it, so run app.py directly.
        return container(run, app, "", f"{PREFIX}-vulnbank", *sum([["-e", e] for e in env], []),
                         command=("python", "app.py")) + ":5000"
    raise ValueError(f"unknown app {app!r}")


def start_gateway(run: str, app: str, upstream: str, logs: Path) -> int:
    logs.mkdir(parents=True, exist_ok=True)
    name = container(run, app, "gw", GATEWAY_IMAGE, "-p", "127.0.0.1::8080",
                     "-e", f"AP_EYE_LOG_KEY={LOG_KEY}", "-e", f"AP_EYE_UPSTREAM={upstream}",
                     "-e", "NGINX_ENVSUBST_FILTER=^AP_EYE_UPSTREAM$", "-e", "NGINX_ENVSUBST_OUTPUT_DIR=/etc/nginx",
                     "-v", f"{(GATEWAY_DIR / 'log.js').as_posix()}:/etc/nginx/njs/log.js:ro",
                     "-v", f"{(GATEWAY_DIR / 'origin.js').as_posix()}:/etc/nginx/njs/origin.js:ro",
                     "-v", f"{(GATEWAY_DIR / 'nginx.conf').as_posix()}:/etc/nginx/templates/nginx.conf.template:ro",
                     "-v", f"{logs.as_posix()}:/var/log/ap_eye")
    return int(docker("port", name, "8080/tcp").splitlines()[0].rsplit(":", 1)[1])


def stop_app(app: str) -> None:
    """Remove one app's containers (and crAPI's compose volumes); the shared network stays."""
    project = f"label=com.docker.compose.project={CRAPI_PROJECT}"
    names = docker("ps", "-aq", "--filter", f"label={LABEL}.app={app}").split()  # the app's own and its gateway
    if app == "crapi":
        names += docker("ps", "-aq", "--filter", project).split()
    if names:
        docker("rm", "-f", "-v", *names)
    if app == "crapi":
        volumes = docker("volume", "ls", "-q", "--filter", project).split()
        if volumes:
            docker("volume", "rm", *volumes, check=False)


def down() -> None:
    """Remove every container, volume and network this script started (nothing else)."""
    for app in DRIVERS:
        stop_app(app)
    for network in docker("network", "ls", "-q", "--filter", f"label={LABEL}").split():
        docker("network", "rm", network, check=False)


# ---------------------------------------------------------------- HTTP with labels

class Recorder:
    def __init__(self, app: str, port: int, rng: random.Random):
        self.app, self.port, self.rng = app, port, rng
        self.labels: list[dict] = []
        self.phase = "probe"

    def call(self, client: "Client", method: str, path: str, body: dict | None = None, *, action: str,
             target: str | None = None, query: dict | None = None, phase: str | None = None) -> tuple[int, object]:
        if query:
            path += "?" + urlencode(query)
        headers = {"Content-Type": "application/json", "User-Agent": "ap-eye-308-scenario", **client.headers()}
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            client.remember(response)
            request_id = response.getheader("X-AP-EYE-Request-ID")
        finally:
            connection.close()
        self.labels.append({"request_id": request_id, "app": self.app, "phase": phase or self.phase,
                            "actor": client.alias, "action": action, "target": target, "status": response.status})
        self.pause()
        try:
            return response.status, json.loads(raw) if raw else None
        except ValueError:
            return response.status, None

    def pause(self) -> None:
        """A short pause between a user's clicks (none while probing for the app to start)."""
        if self.phase != "probe":
            time.sleep(self.rng.uniform(0.02, 0.12))


class Client:
    """One user's browser-like session: cookies it was given and the bearer token it holds."""

    def __init__(self, alias: str | None):
        self.alias, self.cookies, self.token = alias, {}, None

    def headers(self) -> dict:
        out = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if self.cookies:
            out["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        return out

    def remember(self, response) -> None:
        for name, value in response.getheaders():
            if name.lower() == "set-cookie":
                self.cookies.update({k: v.value for k, v in SimpleCookie(value).items()})


# ---------------------------------------------------------------- apps

class App:
    """Users, their own objects, and the daily / attack reads one user can make."""

    def __init__(self, rec: Recorder, rng: random.Random):
        self.rec, self.rng = rec, rng
        self.password = secrets.token_urlsafe(12)
        self.clients = {alias: Client(alias) for alias in USERS}
        self.ids: dict = {}  # alias -> the app's user ID or name

    def call(self, alias: str | None, *args, **kwargs):
        return self.rec.call(self.clients[alias] if alias else Client(None), *args, **kwargs)

    def others(self, alias: str) -> list[str]:
        return [other for other in USERS if other != alias]

    def ready(self) -> bool:
        raise NotImplementedError

    def setup(self) -> None:
        raise NotImplementedError

    def login(self, alias: str) -> None:
        raise NotImplementedError

    def daily(self, alias: str) -> list[tuple[int, object]]:
        raise NotImplementedError

    def attack(self, alias: str) -> list[tuple[int, object]]:
        raise NotImplementedError


class Memos(App):
    """Memos 0.9.0: cookie session, memos with PRIVATE/PUBLIC visibility. Owner: /data/creatorId."""

    def ready(self):
        return self.call(None, "GET", "/api/ping", action="probe")[0] == 200

    def setup(self):
        status, body = self.call("u1", "POST", "/api/auth/signup",
                                 {"username": "u1_308", "password": self.password, "role": "HOST"}, action="signup")
        if status != 200:
            raise RuntimeError(f"Memos signup failed: {status}")
        for alias in USERS[1:]:
            self.call("u1", "POST", "/api/user", {"username": f"{alias}_308", "password": self.password, "role": "USER"},
                      action="create_user")
        self.memos = {}
        for alias in USERS:
            self.login(alias)
            own = []
            for i in range(6):
                visibility = "PUBLIC" if i < 2 else "PRIVATE"
                _, body = self.call(alias, "POST", "/api/memo", {"content": f"{alias} note {i}", "visibility": visibility},
                                    action="create_memo")
                own.append((body["data"]["id"], visibility))
            self.memos[alias] = own

    def login(self, alias):
        _, body = self.call(alias, "POST", "/api/auth/signin", {"username": f"{alias}_308", "password": self.password},
                            action="login")
        self.ids[alias] = body["data"]["id"]

    def daily(self, alias):
        public = [(other, memo) for other in self.others(alias) for memo, vis in self.memos[other] if vis == "PUBLIC"]
        other, memo = self.rng.choice(public)
        return [(5, lambda: self.call(alias, "GET", f"/api/memo/{self.rng.choice(self.memos[alias])[0]}",
                                      action="read_own_memo", target=alias)),
                (3, lambda: self.call(alias, "GET", "/api/memo", action="list_own_memos", target=alias)),
                (1, lambda: self.call(alias, "GET", "/api/user/me", action="read_self", target=alias)),
                (1, lambda: self.call(alias, "GET", f"/api/memo/{memo}", action="read_public_memo", target="public"))]

    def attack(self, alias):
        other = self.rng.choice(self.others(alias))
        private = [memo for memo, vis in self.memos[other] if vis == "PRIVATE"]
        return [(3, lambda: self.call(alias, "GET", f"/api/memo/{self.rng.choice(private)}",
                                      action="read_other_private_memo", target=other)),
                (1, lambda: self.call(alias, "GET", "/api/memo", query={"creatorId": self.ids[other]},
                                      action="list_other_memos", target=other))]


class VulnShop(App):
    """VulnShop (sr33jih/vulnshop): bearer token from /api/auth/login. Owners: /user/id, /order/user_id, cart."""

    def ready(self):
        return self.call(None, "GET", "/api/products", action="probe")[0] == 200

    def setup(self):
        self.orders = {}
        for alias in USERS:
            self.call(alias, "POST", "/api/auth/register",
                      {"username": f"{alias}_308", "email": f"{alias}@example.test", "password": self.password},
                      action="register")
            self.login(alias)
            own = []
            for _ in range(2):
                for product in self.rng.sample(range(1, 9), 2):
                    self.call(alias, "POST", "/api/cart/items", {"product_id": product, "quantity": 1}, action="add_cart_item")
                status, body = self.call(alias, "POST", "/api/orders", {"shipping_address": f"{alias} street 1"},
                                         action="create_order")
                if status in (200, 201) and isinstance(body, dict) and body.get("order"):
                    own.append(body["order"]["id"])
            self.call(alias, "POST", "/api/cart/items", {"product_id": self.rng.randint(1, 8), "quantity": 1},
                      action="add_cart_item")
            if not own:
                raise RuntimeError("VulnShop orders were not created")
            self.orders[alias] = own

    def login(self, alias):
        _, body = self.call(alias, "POST", "/api/auth/login", {"username": f"{alias}_308", "password": self.password},
                            action="login")
        self.clients[alias].token = body["token"]
        self.ids[alias] = body["user"]["id"]

    def daily(self, alias):
        me = self.ids[alias]
        return [(3, lambda: self.call(alias, "GET", f"/api/users/{me}", action="read_own_user", target=alias)),
                (3, lambda: self.call(alias, "GET", "/api/cart", action="read_own_cart", target=alias)),
                (2, lambda: self.call(alias, "GET", "/api/orders", action="list_own_orders", target=alias)),
                (3, lambda: self.call(alias, "GET", f"/api/orders/{self.rng.choice(self.orders[alias])}",
                                      action="read_own_order", target=alias)),
                (1, lambda: self.call(alias, "GET", f"/api/products/{self.rng.randint(1, 8)}",
                                      action="read_product", target="public"))]

    def attack(self, alias):
        other = self.rng.choice(self.others(alias))
        them = self.ids[other]
        return [(3, lambda: self.call(alias, "GET", f"/api/users/{them}", action="read_other_user", target=other)),
                (2, lambda: self.call(alias, "GET", "/api/cart", query={"user_id": them}, action="read_other_cart",
                                      target=other)),
                (2, lambda: self.call(alias, "GET", "/api/orders", query={"user_id": them}, action="list_other_orders",
                                      target=other)),
                (3, lambda: self.call(alias, "GET", f"/api/orders/{self.rng.choice(self.orders[other])}",
                                      action="read_other_order", target=other))]


class DVAPI(App):
    """DVAPI (payatu/DVAPI): token in the login response's Authorization header, no user ID in the body.
    `GET /api/profile` answers who the token is (the #289 `selves` rule). Owner: query `username` of getNote."""

    def ready(self):
        return self.call(None, "GET", "/api/scores", action="probe")[0] in (200, 401)

    def setup(self):
        for alias in USERS:
            self.call(alias, "POST", "/api/register", {"username": f"{alias}_308", "password": self.password},
                      action="register")
            self.login(alias)
            self.call(alias, "POST", "/api/addNote", {"note": f"{alias} secret note"}, action="add_note")

    def login(self, alias):
        client = self.clients[alias]
        connection = http.client.HTTPConnection("127.0.0.1", self.rec.port, timeout=30)
        try:  # the token arrives in a response header, so read it here and label the request like any other
            connection.request("POST", "/api/login", body=json.dumps({"username": f"{alias}_308", "password": self.password}),
                               headers={"Content-Type": "application/json", "User-Agent": "ap-eye-308-scenario"})
            response = connection.getresponse()
            response.read()
            client.token = response.getheader("Authorization", "").split(" ")[-1] or None
            self.rec.labels.append({"request_id": response.getheader("X-AP-EYE-Request-ID"), "app": self.rec.app,
                                    "phase": self.rec.phase, "actor": alias, "action": "login", "target": None,
                                    "status": response.status})
        finally:
            connection.close()
        self.rec.pause()
        if not client.token:
            raise RuntimeError("DVAPI login gave no token")
        self.ids[alias] = f"{alias}_308"

    def daily(self, alias):
        return [(4, lambda: self.call(alias, "GET", "/api/getNote", query={"username": self.ids[alias]},
                                      action="read_own_note", target=alias)),
                (2, lambda: self.call(alias, "GET", "/api/profile", action="read_self", target=alias)),
                (1, lambda: self.call(alias, "GET", "/api/scores", action="read_scores", target="public")),
                (1, lambda: self.call(alias, "GET", f"/api/user/{self.ids[self.rng.choice(USERS)]}",
                                      action="read_public_profile", target="public"))]

    def attack(self, alias):
        other = self.rng.choice(self.others(alias))
        return [(1, lambda: self.call(alias, "GET", "/api/getNote", query={"username": self.ids[other]},
                                      action="read_other_note", target=other))]


class VulnBank(App):
    """VulnBank (Commando-X/vuln-bank) merchant API: bearer token, payments owned by /merchant_id.
    Declined charges (fake cards) still create payment records, which is all the reads need."""

    def ready(self):
        return self.call(None, "GET", "/healthz", action="probe")[0] == 200

    def setup(self):
        self.payments = {}
        for alias in USERS:
            self.call(alias, "POST", "/api/v1/merchants/register",
                      {"name": f"{alias} shop", "email": f"{alias}@shop.test", "password": self.password},
                      action="register")
            self.login(alias)
            own = []
            for i in range(4):
                _, body = self.call(alias, "POST", "/api/v1/payments/charge",
                                    {"amount": 10 + i, "currency": "USD", "card_number": "4000000000000000",
                                     "cvv": "123", "expiry_date": "12/30", "merchant_order_id": f"{alias}-{i}"},
                                    action="create_payment")
                if isinstance(body, dict) and body.get("payment_id"):
                    own.append(body["payment_id"])
            if not own:
                raise RuntimeError("VulnBank payments were not created")
            self.payments[alias] = own

    def login(self, alias):
        _, body = self.call(alias, "POST", "/api/v1/merchants/login",
                            {"email": f"{alias}@shop.test", "password": self.password}, action="login")
        self.clients[alias].token = body["token"]
        self.ids[alias] = body["merchant"]["id"]

    def daily(self, alias):
        me = self.ids[alias]
        return [(3, lambda: self.call(alias, "GET", f"/api/v1/payments/{self.rng.choice(self.payments[alias])}",
                                      action="read_own_payment", target=alias)),
                (3, lambda: self.call(alias, "GET", "/api/v1/payments", action="list_own_payments", target=alias)),
                (2, lambda: self.call(alias, "GET", f"/api/v1/payments/merchant_id/{me}",
                                      action="list_own_payments_by_id", target=alias)),
                (1, lambda: self.call(alias, "GET", "/api/v1/merchants/me", action="read_self", target=alias))]

    def attack(self, alias):
        other = self.rng.choice(self.others(alias))
        return [(2, lambda: self.call(alias, "GET", f"/api/v1/payments/merchant_id/{self.ids[other]}",
                                      action="list_other_payments_by_id", target=other)),
                (1, lambda: self.call(alias, "GET", f"/api/v1/payments/{self.rng.choice(self.payments[other])}",
                                      action="read_other_payment", target=other))]


class CrAPI(App):
    """crAPI (OWASP/crAPI): bearer JWT. A vehicle is added with the VIN and pincode crAPI mails at signup (read from
    MailHog, outside the gateway). Owner of a vehicle location: the owner's e-mail (#289 `owners`), the requester's
    from `GET /identity/api/v2/user/dashboard` (#289 `selves`)."""

    def ready(self):
        return self.call(None, "GET", "/identity/api/v2/user/dashboard", action="probe")[0] in (401, 403)

    def email(self, alias: str) -> str:
        return f"{alias}.308@example.test"

    def setup(self):
        self.password = "Aa1!" + secrets.token_hex(5)  # crAPI wants upper, lower, digit and symbol, 8-16 characters
        self.vehicles, self.orders, self.posts = {}, {}, []
        for number, alias in enumerate(USERS):
            status, _ = self.call(alias, "POST", "/identity/api/auth/signup",
                                  {"name": f"{alias} driver", "email": self.email(alias), "number": f"90000308{number:02d}",
                                   "password": self.password}, action="signup")
            if status != 200:
                raise RuntimeError(f"crAPI signup failed: {status}")
            self.login(alias)
            vin, pincode = self.mailed_vehicle(self.email(alias))
            self.call(alias, "POST", "/identity/api/v2/vehicle/add_vehicle", {"vin": vin, "pincode": pincode},
                      action="add_vehicle")
            _, body = self.call(alias, "GET", "/identity/api/v2/vehicle/vehicles", action="list_own_vehicles",
                                target=alias)
            self.vehicles[alias] = [vehicle["uuid"] for vehicle in body]
            _, body = self.call(alias, "GET", "/workshop/api/shop/products", action="list_products", target="public")
            products = [product["id"] for product in body["products"]]
            own = []
            for product in self.rng.sample(products, 2):
                _, body = self.call(alias, "POST", "/workshop/api/shop/orders", {"product_id": product, "quantity": 1},
                                    action="create_order")
                if isinstance(body, dict) and body.get("id"):
                    own.append(body["id"])
            _, body = self.call(alias, "POST", "/community/api/v2/community/posts",
                                {"title": f"{alias} trip", "content": f"{alias} drove today"}, action="create_post")
            self.posts.append(body["id"])
            if not self.vehicles[alias] or not own:
                raise RuntimeError("crAPI vehicles or orders were not created")
            self.orders[alias] = own

    def mailed_vehicle(self, email: str) -> tuple[str, str]:
        """VIN and pincode from the signup mail in MailHog (test mail catcher; not app traffic, not logged)."""
        for _ in range(30):
            connection = http.client.HTTPConnection(*MAILHOG, timeout=10)
            try:
                connection.request("GET", "/api/v2/search?" + urlencode({"kind": "to", "query": email}))
                text = connection.getresponse().read().decode("utf-8", "replace")
            finally:
                connection.close()
            text = text.replace("=\\r\\n", "").replace("=3D", "=")
            vin, pin = re.search(r"VIN:\s*(?:<[^>]*>\s*)*([0-9A-Z]{17})", text), re.search(r"Pincode:\s*(?:<[^>]*>\s*)*(\d{4})", text)
            if vin and pin:
                return vin.group(1), pin.group(1)
            time.sleep(2)
        raise RuntimeError("crAPI vehicle mail did not arrive")

    def login(self, alias):
        _, body = self.call(alias, "POST", "/identity/api/auth/login", {"email": self.email(alias), "password": self.password},
                            action="login")
        self.clients[alias].token = body["token"]
        self.ids[alias] = self.email(alias)

    def daily(self, alias):
        return [(4, lambda: self.call(alias, "GET", f"/identity/api/v2/vehicle/{self.vehicles[alias][0]}/location",
                                      action="read_own_vehicle_location", target=alias)),
                (2, lambda: self.call(alias, "GET", "/identity/api/v2/vehicle/vehicles", action="list_own_vehicles",
                                      target=alias)),
                (2, lambda: self.call(alias, "GET", "/identity/api/v2/user/dashboard", action="read_self", target=alias)),
                (2, lambda: self.call(alias, "GET", f"/workshop/api/shop/orders/{self.rng.choice(self.orders[alias])}",
                                      action="read_own_order", target=alias)),
                (1, lambda: self.call(alias, "GET", "/workshop/api/shop/orders/all", action="list_own_orders",
                                      target=alias)),
                (1, lambda: self.call(alias, "GET", f"/community/api/v2/community/posts/{self.rng.choice(self.posts)}",
                                      action="read_post", target="public"))]

    def attack(self, alias):
        other = self.rng.choice(self.others(alias))
        return [(3, lambda: self.call(alias, "GET", f"/identity/api/v2/vehicle/{self.vehicles[other][0]}/location",
                                      action="read_other_vehicle_location", target=other)),
                (2, lambda: self.call(alias, "GET", f"/workshop/api/shop/orders/{self.rng.choice(self.orders[other])}",
                                      action="read_other_order", target=other))]


DRIVERS = {"memos": Memos, "vulnshop": VulnShop, "dvapi": DVAPI, "vulnbank": VulnBank, "crapi": CrAPI}


# ---------------------------------------------------------------- scenario

def pick(rng: random.Random, actions: list[tuple[int, object]]):
    return rng.choices([action for _, action in actions], weights=[weight for weight, _ in actions])[0]


def scenario(app: App, rng: random.Random, reads_per_user: int, relogin: float) -> None:
    """Setup, then daily reads and as many attack reads, interleaved in one seeded order."""
    app.rec.phase = "setup"
    app.setup()
    plan = [("daily", alias) for alias in USERS for _ in range(reads_per_user)]
    plan += [("attack", rng.choice(USERS)) for _ in range(len(plan))]
    rng.shuffle(plan)
    for phase, alias in plan:
        app.rec.phase = phase
        if phase == "daily" and rng.random() < relogin:
            app.login(alias)  # a new session now and then, as a returning user would
        pick(rng, app.daily(alias) if phase == "daily" else app.attack(alias))()


def summarize(logs: Path, labels: list[dict]) -> dict:
    lines = [json.loads(line) for line in (logs / "access.log").read_text(encoding="utf-8").splitlines() if line.strip()]
    by_id = {label["request_id"]: label for label in labels}
    logged = {line["request_id"] for line in lines}
    reads = Counter((label["phase"], label["action"], label["status"]) for label in labels)
    return {"gateway_lines": len(lines), "labels": len(labels),
            "unlabelled_lines": len(logged - set(by_id)), "labels_without_line": len(set(by_id) - logged),
            "phases": dict(Counter(label["phase"] for label in labels)),
            "actions": [{"phase": p, "action": a, "status": s, "requests": n} for (p, a, s), n in sorted(reads.items())]}


def run(args) -> None:
    apps = [app.strip() for app in args.apps.split(",") if app.strip()]
    unknown = sorted(set(apps) - set(DRIVERS))
    if unknown:
        raise SystemExit(f"unknown apps: {unknown}; known: {sorted(DRIVERS)}")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    root = RUNTIME / run_id
    down()  # leftovers of an earlier interrupted run
    report = {"run": run_id, "seed": args.seed, "reads_per_user": args.reads_per_user, "relogin": args.relogin,
              "users": len(USERS), "apps": {}}
    try:
        docker("network", "create", "--label", f"{LABEL}={run_id}", NETWORK)
        for app in apps:
            rng = random.Random(f"{args.seed}:{app}")
            logs = root / app
            upstream = start_app(run_id, app, args.targets)
            port = start_gateway(run_id, app, upstream, logs)
            rec = Recorder(app, port, rng)
            driver = DRIVERS[app](rec, rng)

            def ready() -> bool:
                try:
                    return driver.ready()
                except (OSError, http.client.HTTPException):
                    return False
            wait_for(ready, f"{app} through the gateway", seconds=300)
            scenario(driver, rng, args.reads_per_user, args.relogin)
            time.sleep(1)  # let nginx flush the last lines
            with open(logs / "labels.jsonl", "w", encoding="utf-8") as handle:
                handle.writelines(json.dumps(label, ensure_ascii=False) + "\n" for label in rec.labels)
            report["apps"][app] = summarize(logs, rec.labels)
            (logs / "summary.json").write_text(json.dumps(report["apps"][app], indent=1) + "\n", encoding="utf-8")
            print(app, {key: report["apps"][app][key] for key in ("gateway_lines", "labels", "unlabelled_lines",
                                                                  "labels_without_line", "phases")}, flush=True)
            if not args.keep:
                stop_app(app)
    finally:
        if not args.keep:
            down()
    (root / "report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"logs: {root}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="start the apps, drive the scenario, stop them")
    go.add_argument("--apps", default=",".join(APPS))
    go.add_argument("--targets", type=Path, default=Path(os.environ.get("AP_EYE_TARGETS", Path.home() / "apeye-targets")))
    go.add_argument("--seed", default="308")
    go.add_argument("--reads-per-user", type=int, default=30)
    go.add_argument("--relogin", type=float, default=0.05, help="chance a daily read starts with a new login")
    go.add_argument("--keep", action="store_true", help="leave the containers running")
    sub.add_parser("down", help="remove every container and network this script started")
    args = parser.parse_args()
    if args.command == "down":
        down()
    else:
        run(args)


if __name__ == "__main__":
    main()
