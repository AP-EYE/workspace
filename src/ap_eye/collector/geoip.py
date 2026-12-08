"""Local country lookup from the DB-IP Lite CSV. Only the fixed monthly file download leaves this service.

Credit: IP Geolocation by DB-IP (https://db-ip.com), CC BY 4.0. Country only; the raw IP is never stored.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timezone
import gzip
import ipaddress
from pathlib import Path
import re
import socket
import threading
import time
import urllib.request

PROVIDER = 'DB-IP Lite'
STATUSES = {'found', 'not_found', 'not_applicable', 'invalid', 'unavailable'}
FILE = 'dbip-country-lite.csv.gz'
RETRY = 24 * 3600  # Monthly file; one download attempt per day is enough.
MAX_BYTES = 50_000_000
_COUNTRY = re.compile(r'[A-Z]{2}\Z')


def sanitize(value):
    """Whitelist the lookup result when crossing the gateway/collector boundary."""
    if not isinstance(value, dict) or value.get('provider') != PROVIDER or value.get('status') not in STATUSES:
        return {'provider': PROVIDER, 'status': 'unavailable'}
    if value['status'] == 'found':
        country = value.get('country')
        if not isinstance(country, str) or not _COUNTRY.fullmatch(country):
            return {'provider': PROVIDER, 'status': 'unavailable'}
        return {'provider': PROVIDER, 'status': 'found', 'country': country}
    return {'provider': PROVIDER, 'status': value['status']}


def parse(raw: bytes) -> dict:
    """`start,end,CC` rows -> per-version sorted ranges. ZZ (unassigned) rows are left out."""
    tables = {4: ([], [], []), 6: ([], [], [])}
    for line in gzip.decompress(raw).decode('ascii').splitlines():
        if not line.strip():
            continue
        start, end, country = line.strip().split(',')
        version, family = (6, socket.AF_INET6) if ':' in start else (4, socket.AF_INET)
        try:  # inet_pton is ~20x faster than ipaddress for ~700k rows
            first, last = (int.from_bytes(socket.inet_pton(family, value), 'big') for value in (start, end))
        except OSError:
            raise ValueError('invalid geoip row') from None
        if first > last or not _COUNTRY.fullmatch(country):
            raise ValueError('invalid geoip row')
        if country == 'ZZ':
            continue
        starts, ends, codes = tables[version]
        if starts and first <= ends[-1]:
            raise ValueError('geoip rows must be sorted and disjoint')
        starts.append(first), ends.append(last), codes.append(country)
    if not tables[4][0]:
        raise ValueError('empty geoip file')
    return tables


class GeoIP:
    def __init__(self, directory, *, clock=time.time):
        self.directory, self.clock = Path(directory), clock
        self.lock = threading.Lock()
        self.tables = None
        try:
            self.tables = parse((self.directory / FILE).read_bytes())
        except (OSError, ValueError, EOFError):
            pass

    def refresh(self):
        """Download this month's file (or last month's, early in the month) when the cache is missing or old."""
        path, attempt = self.directory / FILE, self.directory / 'geoip_attempt'
        now = self.clock()
        month = datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m')
        if self.tables and path.exists() and datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime('%Y-%m') == month:
            return
        if attempt.exists() and now - attempt.stat().st_mtime < RETRY:
            return
        attempt.touch()
        first = datetime.fromtimestamp(now, timezone.utc).replace(day=1)
        previous = datetime.fromtimestamp(first.timestamp() - 86400, timezone.utc).strftime('%Y-%m')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for name in (month, previous):
            url = f'https://download.db-ip.com/free/dbip-country-lite-{name}.csv.gz'
            try:
                request = urllib.request.Request(url, headers={'User-Agent': 'AP-EYE local-geoip/1'})
                with opener.open(request, timeout=60) as response:
                    raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ValueError('oversize geoip file')
                tables = parse(raw)
            except Exception:
                continue
            temporary = path.with_suffix('.tmp')
            temporary.write_bytes(raw)
            temporary.replace(path)
            with self.lock:
                self.tables = tables
            return

    def lookup(self, address):
        try:
            ip = ipaddress.ip_address(address)
            ip = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip
        except ValueError:
            return {'provider': PROVIDER, 'status': 'invalid'}
        if not ip.is_global or ip.is_multicast:
            return {'provider': PROVIDER, 'status': 'not_applicable'}
        with self.lock:
            tables = self.tables
        if not tables:
            return {'provider': PROVIDER, 'status': 'unavailable'}
        starts, ends, codes = tables[ip.version]
        i = bisect_right(starts, int(ip)) - 1
        if i >= 0 and int(ip) <= ends[i]:
            return {'provider': PROVIDER, 'status': 'found', 'country': codes[i]}
        return {'provider': PROVIDER, 'status': 'not_found'}


def summarize(values):
    """Request counts per country for one window; anything without a country is counted as unknown."""
    countries, unknown = {}, 0
    for value in values:
        item = sanitize(value)
        if item['status'] == 'found':
            countries[item['country']] = countries.get(item['country'], 0) + 1
        else:
            unknown += 1
    return {'provider': PROVIDER, 'countries': countries, 'unknown': unknown}
