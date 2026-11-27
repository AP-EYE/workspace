"""Real downloaded DROP membership, plus unknown/failure semantics. No remote target requests."""
import ipaddress
import json
from pathlib import Path
import tempfile
from urllib.request import Request, urlopen

from ap_eye.collector.ip_reputation import Reputation


def verify_reputation():
    # Select an address from the provider's cached data, mounted read-only into ops.
    # Do not contact the listed host or pretend this is an observed client's origin.
    root = Path('/reputation-cache')
    rows = [json.loads(line) for line in (root / 'drop_v4.json').read_text().splitlines()]
    address = next(str(ipaddress.ip_network(row['cidr']).network_address + 1)
                   for row in rows if 'cidr' in row and ipaddress.ip_network(row['cidr']).network_address.is_global)

    def lookup(ip):
        with urlopen(Request('http://reputation:8081/lookup', data=ip.encode(), method='POST'), timeout=3) as response:
            return json.load(response)

    listed, absent, private = lookup(address), lookup('1.1.1.1'), lookup('127.0.0.1')
    v6 = [json.loads(line) for line in (root / 'drop_v6.json').read_text().splitlines()]
    address6 = next(str(ipaddress.ip_network(row['cidr']).network_address + 1)
                    for row in v6 if 'cidr' in row and ipaddress.ip_network(row['cidr']).network_address.is_global)
    listed6 = lookup(address6)
    assert listed['status'] == 'listed' and listed['listed'] == 1
    assert listed6['status'] == 'listed' and listed6['listed'] == 1
    assert absent['status'] == 'not_listed' and absent['listed'] == 0
    assert private['status'] == 'not_applicable' and private['listed'] == -1
    with tempfile.TemporaryDirectory() as directory:
        failed = Reputation(directory).lookup('1.1.1.1')
    assert failed['status'] == 'unavailable' and failed['listed'] == -1
    return {'listed_example': listed, 'not_listed_example': absent, 'private_example': private,
            'listed_ipv6_example': listed6,
            'empty_cache_example': failed, 'query_scope': 'local service only; no requests to listed hosts'}
