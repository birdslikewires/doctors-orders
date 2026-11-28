# Doctor's Orders

A small, mobile-first site listing every film Mark Kermode has reviewed on *Kermode & Mayo's Take*, newest first. Tap a review's time and the built-in player streams that episode from the show's own feed, starting just before the review.

It's an unofficial fan index, with no affiliation to Kermode & Mayo, Sony Music or Vue.

## What it does

- Reads the public podcast feed and pulls each episode's reviews out of the "Timecodes" list in the episode notes. Older episodes without timecodes fall back to the film titles quoted in the notes, and are marked "No timestamp".
- Shows a line from the episode notes about each film, so you can tell at a glance whether it's for you.
- Links each recent film to its page on [myvue.com](https://www.myvue.com) when one exists, with Vue's release date. The "In cinemas" filter shows films released in the last six weeks or still to come.
- Lets you star films you want to see and tick off ones you've seen. These marks live in your browser only.
- Optionally includes Extra Takes (the ad-free show, the weekly bonus episode and Take Two), without publishing your private feed. See below.

## How it updates

A GitHub Actions workflow ([update.yml](.github/workflows/update.yml)) runs daily, plus every couple of hours on Thursday afternoons and Friday mornings when new episodes usually arrive. It runs the tests, builds `site/reviews.json` with [scripts/build.py](scripts/build.py), and deploys the `site` folder to GitHub Pages. The only cached state committed back to the repository is the Apple Podcasts and Vue lookups in `data/`.

The build uses only the Python standard library, apart from `cryptography` for the Extra Takes encryption.

## Vue links

Vue's website sits behind Cloudflare, which refuses requests from cloud servers such as GitHub's, so the scheduled build can only use Vue links that are already in `data/vue-cache.json`. To add links for newly reviewed films, run this from a home connection:

```bash
scripts/vue-refresh.sh
```

It reads the published `reviews.json` (so it needs no secrets), looks up recent films on myvue.com, then commits and pushes the cache, which redeploys the site. When Vue lists a film under a different name, the lookup also checks the slugs on Vue's What's On and Coming Soon pages (so "Hexed" finds `disneys-hexed`). Anything it still misses can go in the `vue` section of the overrides file.

## Setting up GitHub Pages

1. In the repository's Settings, under Pages, set the source to "GitHub Actions".
2. Run the "Update and deploy" workflow from the Actions tab (or push to `main`).

## Extra Takes

The Extra Takes feed URL contains your personal subscriber token, so it never appears on the site or in the repository. To include it:

1. Add a repository secret `PRIVATE_FEED_URL` containing your Supporting Cast feed URL.
2. Add a repository secret `PLAYER_PASSPHRASE` containing a long passphrase of your choice (four or more random words is good).
3. Re-run the workflow, then on your phone open the site's settings and enter the passphrase once.

During the build, film names, episode titles and timecodes from the private feed are published like any other episode, but the private audio URLs are encrypted with AES-GCM using a key derived from the passphrase (PBKDF2-SHA256, 600,000 iterations). Your browser decrypts them locally, and keeps the derived key in local storage so you only enter it once per device. Without the passphrase, Extra Takes episodes still appear in the list but can't be played.

Most weeks the private feed carries both an ad-free copy of the main show and a separate bonus episode. Ad-free copies are matched to their public twins by date and by title or the films reviewed, and the rest are listed as Extra Takes episodes. If the ad-free notes carry their own timecodes they're used for ad-free playback; otherwise the public ones are.

## A note on timings

The public feed has adverts inserted on the fly, so the audio you hear can run a little longer than the episode the timecodes were written for, and a review may start a little later than its listed time. The player starts each review a few seconds early (adjustable in settings) and has 15 second back and 30 second forward buttons for nudging. Ad-free Extra Takes playback doesn't have this problem.

## Fixing mistakes

The timecode lists are written by hand and vary from week to week, so extraction occasionally gets something wrong. [data/overrides.json](data/overrides.json) lets you drop, rename, add or retime a film for a given episode date, mark titles as TV, or point a film at the right Vue page.

## Working on it locally

```bash
python3 scripts/build.py --no-vue
```

```bash
python3 -m http.server 8417 --directory site
```

```bash
python3 -m unittest discover tests
```

`--no-vue` skips the Apple and Vue lookups and uses the cached results instead. `--feed FILE` and `--private-feed FILE` read saved feeds rather than fetching them.
