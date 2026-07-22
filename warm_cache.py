#!/usr/bin/env python3
"""
Bulk-import a list of VINs into the local archive.

Useful on day one: feed it the VINs you've already looked up through the old
provider so the archive starts warm and those lookups never hit bid.cars.

Usage:
    python warm_cache.py vins.txt            # one VIN per line, '#' comments ok
    python warm_cache.py vins.txt --refresh  # re-scrape even if cached

Rate limiting is inherited from the scraper (MIN_REQUEST_INTERVAL), so this
can be left running unattended: ~3,000 fresh VINs take about an hour at the
default 1 req/sec — cached VINs are skipped in microseconds.
"""
import argparse
import re
import sys

from service import UpstreamError, get_service

VIN_RE = re.compile(r'^[A-HJ-NPR-Z0-9]{17}$')


def main() -> int:
    ap = argparse.ArgumentParser(description='Warm the VIN archive from a file')
    ap.add_argument('file', help='text file with one VIN per line')
    ap.add_argument('--refresh', action='store_true',
                    help='force re-scrape even for VINs already archived')
    args = ap.parse_args()

    with open(args.file) as fh:
        vins = []
        for line in fh:
            vin = line.split('#')[0].strip().upper()
            if not vin:
                continue
            if VIN_RE.match(vin):
                vins.append(vin)
            else:
                print(f'skipping invalid VIN: {vin!r}', file=sys.stderr)

    vins = list(dict.fromkeys(vins))
    print(f'{len(vins)} VINs to process')

    service = get_service()
    found = missed = errors = 0
    for index, vin in enumerate(vins, 1):
        try:
            outcome = service.resolve(vin, force_refresh=args.refresh)
            if outcome['found']:
                found += 1
                tag = outcome['source']
            else:
                missed += 1
                tag = f"not found ({outcome['source']})"
        except UpstreamError as exc:
            errors += 1
            tag = f'ERROR: {exc}'
        print(f'[{index}/{len(vins)}] {vin}  {tag}', flush=True)

    print(f'\ndone: {found} found, {missed} not found, {errors} errors')
    return 0 if errors == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
