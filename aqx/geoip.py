"""Local-only geolocation, performed exclusively while rendering the admin page."""
import ipaddress
import os

import maxminddb

DB_PATH = os.environ.get('AQX_GEOIP_DB', '/geoip/city.mmdb')


def named(record):
    names = record.get('names', {})
    return names.get('fr') or names.get('en') or ''


def lookup_many(addresses):
    result = {}
    public = []
    for raw in set(addresses):
        if not raw:
            result[raw] = '—'
            continue
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            result[raw] = 'IP invalide'
            continue
        if not address.is_global:
            result[raw] = 'Adresse locale / réservée'
        else:
            public.append(raw)
    if not public:
        return result
    try:
        with maxminddb.open_database(DB_PATH) as reader:
            for raw in public:
                record = reader.get(raw) or {}
                country = named(record.get('country', {}))
                region = ' / '.join(filter(None, (named(r) for r in record.get('subdivisions', []))))
                city = named(record.get('city', {}))
                result[raw] = ' · '.join(filter(None, (country, region, city))) or 'Localisation inconnue'
    except (OSError, ValueError, maxminddb.InvalidDatabaseError):
        result.update({raw: 'Localisation indisponible' for raw in public})
    return result
