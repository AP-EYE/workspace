"""Local Spamhaus DROP lookup. Only fixed public feed downloads leave this service.

Credit: The Spamhaus Project. Copyright/date/terms stay in cached source files.
Not listed is not a safety verdict, and this signal never establishes BOLA.
"""
from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request

PROVIDER = 'Spamhaus DROP'
MAX_AGE = 48 * 3600
REFRESH = 3600  # Provider policy: never auto-download more than once per hour.
STATUSES = {'listed', 'not_listed', 'not_applicable', 'invalid', 'unavailable', 'stale', 'rate_limited'}


def utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def sanitize(value):
    """Whitelist fixed result metadata when crossing the gateway/collector boundary."""
    if not isinstance(value, dict) or value.get('provider') != PROVIDER or value.get('status') not in STATUSES:
        return {'provider': PROVIDER, 'status': 'unavailable', 'listed': -1}
    state = value['status']
    if type(value.get('listed')) is not int or value['listed'] != (1 if state == 'listed' else 0 if state == 'not_listed' else -1):
        return {'provider': PROVIDER, 'status': 'unavailable', 'listed': -1}
    clean = {'provider': PROVIDER, 'status': state, 'listed': value['listed']}
    for key in ('checked_at', 'fetched_at', 'feed_at'):
        text = value.get(key)
        if isinstance(text, str) and len(text) <= 40:
            try:
                if datetime.fromisoformat(text).tzinfo is not None:
                    clean[key] = text
            except ValueError:
                pass
    if value.get('cache') in ('hit', 'missing', 'stale'):
        clean['cache'] = value['cache']
    if value.get('refresh_error') in ('rate_limited', 'unavailable'):
        clean['refresh_error'] = value['refresh_error']
    return clean


def summarize(values):
    """Bounded provenance for a window, without duplicating metadata for every request."""
    counts, results = {}, {}
    for value in values:
        item = sanitize(value)
        counts[item['status']] = counts.get(item['status'], 0) + 1
        # Last 8 distinct provenance snapshots; counts still cover the whole window.
        key = json.dumps({k: v for k, v in item.items() if k != 'checked_at'}, sort_keys=True)
        results[key] = item
        if len(results) > 8:
            results.pop(next(iter(results)))
    return {'provider': PROVIDER, 'counts': counts, 'results': list(results.values())}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Reputation:
    def __init__(self, directory, *, clock=time.time):
        self.directory, self.clock = Path(directory), clock
        self.directory.mkdir(parents=True, exist_ok=True)
        self.feeds, self.errors = {}, {}
        self.lock = threading.Lock()
        for version in (4, 6):
            try:
                error = (self.directory / f'attempt_v{version}').read_text()[:32]
                if error in ('unavailable', 'rate_limited'):
                    self.errors[version] = error
            except OSError:
                pass
            try:
                path = self.directory / f'drop_v{version}.json'
                self.feeds[version] = self.parse(path.read_bytes(), version, path.stat().st_mtime)
            except (OSError, ValueError, KeyError, TypeError):
                pass

    @staticmethod
    def parse(raw, version, fetched):
        if len(raw) > 5_000_000:
            raise ValueError('oversize feed')
        rows = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
        if not rows or not all(isinstance(row, dict) for row in rows):
            raise ValueError('invalid feed format')
        metadata = rows[-1]
        if (metadata.get('type') != 'metadata' or type(metadata.get('timestamp')) is not int
                or metadata.get('records') != len(rows) - 1 or not metadata.get('copyright')):
            raise ValueError('invalid feed metadata')
        networks = [ipaddress.ip_network(row['cidr']) for row in rows[:-1]]
        if not networks or any(n.version != version or n.prefixlen == 0 for n in networks):
            raise ValueError('invalid feed networks')
        return {'networks': networks, 'feed_at': metadata['timestamp'], 'fetched_at': fetched}

    def refresh(self):
        """Persist attempt time too, so retries/restarts respect the provider's rate limit."""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        for version in (4, 6):
            attempt = self.directory / f'attempt_v{version}'
            now = self.clock()
            if version in self.feeds and now - self.feeds[version]['fetched_at'] < REFRESH:
                continue
            if attempt.exists() and now - attempt.stat().st_mtime < REFRESH:
                continue
            try:
                attempt.touch()
                url = f'https://www.spamhaus.org/drop/drop_v{version}.json'
                request = urllib.request.Request(url, headers={'User-Agent': 'AP-EYE local-reputation/1'})
                with opener.open(request, timeout=15) as response:
                    raw = response.read(5_000_001)
                parsed = self.parse(raw, version, now)
                path = self.directory / f'drop_v{version}.json'
                temporary = path.with_suffix('.tmp')
                temporary.write_bytes(raw)
                temporary.replace(path)
                attempt.write_text('')
                with self.lock:
                    self.feeds[version] = parsed
                    self.errors.pop(version, None)
            except Exception as error:
                code = ('rate_limited' if isinstance(error, urllib.error.HTTPError)
                        and error.code == 429 else 'unavailable')
                try:
                    attempt.write_text(code)
                except OSError:
                    pass
                with self.lock:
                    self.errors[version] = code

    def lookup(self, address):
        now = self.clock()
        base = {'provider': PROVIDER, 'checked_at': utc(now), 'listed': -1}
        try:
            ip = ipaddress.ip_address(address)
            ip = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip
        except ValueError:
            return {**base, 'status': 'invalid', 'cache': 'missing'}
        if not ip.is_global or ip.is_multicast:
            return {**base, 'status': 'not_applicable', 'cache': 'missing'}
        with self.lock:
            feed, error = self.feeds.get(ip.version), self.errors.get(ip.version)
        if not feed:
            return {**base, 'status': error or 'unavailable', 'cache': 'missing'}
        base.update(feed_at=utc(feed['feed_at']), fetched_at=utc(feed['fetched_at']))
        if error:
            base['refresh_error'] = error
        if not 0 <= now - feed['feed_at'] <= MAX_AGE or not 0 <= now - feed['fetched_at'] <= MAX_AGE:
            return {**base, 'status': 'stale', 'cache': 'stale'}
        listed = any(ip in network for network in feed['networks'])
        return {**base, 'status': 'listed' if listed else 'not_listed', 'listed': int(listed), 'cache': 'hit'}


def main():
    from .geoip import GeoIP
    reputation = Reputation(os.environ.get('AP_EYE_REPUTATION_CACHE', '/data'))
    geo = GeoIP(os.environ.get('AP_EYE_REPUTATION_CACHE', '/data'))

    def update():
        while True:
            reputation.refresh()
            geo.refresh()
            time.sleep(REFRESH)

    threading.Thread(target=update, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Never log raw IPs, bodies, URLs, or user headers.

        def do_GET(self):
            self.send_response(200 if self.path == '/health' else 404)
            self.end_headers()

        def do_POST(self):
            try:
                self.connection.settimeout(1)
                size = int(self.headers.get('Content-Length', 0))
                if self.path != '/lookup' or not 1 <= size <= 64:
                    raise ValueError()
                address = self.rfile.read(size).decode('ascii')
                result = {**reputation.lookup(address), 'geo': geo.lookup(address)}
                body = json.dumps(result).encode()
            except (ValueError, UnicodeError, OSError):
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    ThreadingHTTPServer(('0.0.0.0', 8081), Handler).serve_forever()


if __name__ == '__main__':
    main()
