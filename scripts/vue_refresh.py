"""Look up Vue links from this machine and update data/vue-cache.json.

Vue's website turns away requests from cloud servers such as GitHub's, so the scheduled build can only use Vue links that are already cached. Run this from a home connection to fill the gaps. It reads the published reviews.json, so it needs no secrets.

    python3 scripts/vue_refresh.py
    scripts/vue-refresh.sh   # the same, then commits and pushes the cache, which redeploys the site
"""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import build

SITE_DATA = "https://birdslikewires.github.io/doctors-orders/reviews.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="source", default=SITE_DATA, help="reviews.json URL or file (default: the published site)")
    args = parser.parse_args()

    if args.source.startswith(("http://", "https://")):
        data = json.loads(build.fetch(args.source))
    else:
        data = json.loads(Path(args.source).read_text())

    episodes = {e["id"]: e for e in data["episodes"]}
    reviews = [{"film": r["film"], "ep": r["ep"], "tv": r.get("tv", False)} for r in data["reviews"]]
    cache_path = build.DATA / "vue-cache.json"
    cache = build.load_json(cache_path, {})
    overrides = build.load_json(build.DATA / "overrides.json", {})
    before = json.dumps(cache, sort_keys=True)

    build.add_vue(reviews, episodes, cache, overrides, dt.date.today())

    if json.dumps(cache, sort_keys=True) != before:
        cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True) + "\n")
    linked = len({r["film"] for r in reviews if r.get("vue")})
    print(f"{linked} films with Vue links -> {cache_path.relative_to(build.ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
