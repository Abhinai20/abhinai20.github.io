"""
Site health and reach report -> HEALTH.md.

WHAT THIS IS FOR
----------------
Two questions were being answered by guesswork:

  1. Is anything on the site broken, missing or 404ing?
  2. Is anyone actually reaching any of it?

Neither had a committed, dated answer. This produces one, so a regression
shows up as a diff rather than as a surprise months later.

WHAT IT CANNOT DO, AND WHY
--------------------------
It cannot tell you WHO visited. GitHub Pages exposes no server access logs,
and the only way to get per-visitor data on a static site is to embed a
third-party tracking script.

That is deliberately not done here. The whole pitch of this site is "nothing
you paste is uploaded", and the AdSense script was removed on 2026-12-10
precisely because it contradicted that. Adding an analytics beacon would
reintroduce the same contradiction for weaker reasons.

So reach is measured only from sources that require no script on the page:
Search Console (how often Google showed it), the GitHub traffic API (repo
views and clones), and release download counts.

Usage:
    python scripts/health_report.py              # write HEALTH.md
    python scripts/health_report.py --no-write   # print only, leave the file alone
"""

import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORT = os.path.join(REPO_ROOT, "HEALTH.md")

SITE = "https://abhinai20.github.io/"
SITEMAPS = [
    "https://abhinai20.github.io/sitemap.xml",
    "https://abhinai20.github.io/devops-toolbox/sitemap.xml",
]
TIMEOUT = 25
UA = {"User-Agent": "health-report (+https://abhinai20.github.io/)"}

# Repos to pull reach numbers for. Traffic needs push access, so it only works
# for repos the running token owns; failures degrade to "unavailable".
REPOS = ["abhinai20.github.io", "devops-toolbox-vscode"]
RELEASE_REPO = "devops-toolbox-vscode"


def fetch(url, token=None, raw=False):
    headers = dict(UA)
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["Accept"] = "application/vnd.github+json"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        body = resp.read()
        return (resp.status, body if raw else body.decode("utf-8", "replace"))


def head(url):
    """Status for one URL. GET, not HEAD - GitHub Pages and Blogger both
    answer HEAD inconsistently, and a wrong 405 reads as a broken link."""
    try:
        status, body = fetch(url)
        return status, len(body)
    except urllib.error.HTTPError as e:
        return e.code, 0
    except Exception:
        return 0, 0


# --------------------------------------------------------------- local checks


def local_pages():
    out = []
    for rel in ["index.html", os.path.join("devops-toolbox", "index.html")]:
        p = os.path.join(REPO_ROOT, rel)
        if os.path.isfile(p):
            out.append(rel.replace("\\", "/"))
    tools = os.path.join(REPO_ROOT, "devops-toolbox", "tools")
    if os.path.isdir(tools):
        out += [f"devops-toolbox/tools/{f}" for f in sorted(os.listdir(tools)) if f.endswith(".html")]
    return out


def check_local_links():
    """Every relative href/src must resolve to a file that exists.

    This is the check that catches a renamed tool page or a typo'd asset
    before a visitor does, and it needs no network at all.
    """
    problems = []
    for rel in local_pages():
        path = os.path.join(REPO_ROOT, rel)
        base = os.path.dirname(path)
        html = open(path, encoding="utf-8").read()
        for ref in re.findall(r'(?:href|src)="([^"]+)"', html):
            if ref.startswith(("http://", "https://", "data:", "#", "mailto:", "//")):
                continue
            target = ref.split("?")[0].split("#")[0]
            if not target:
                continue
            if target.startswith("/"):
                resolved = os.path.join(REPO_ROOT, target.lstrip("/"))
            else:
                resolved = os.path.join(base, target)
            if target.endswith("/"):
                resolved = os.path.join(resolved, "index.html")
            if not os.path.exists(resolved):
                problems.append((rel, ref))
    return problems


def check_page_requirements():
    """Things every published page must carry. A page that silently loses its
    canonical or its title still renders fine, which is exactly why it goes
    unnoticed."""
    problems = []
    for rel in local_pages():
        html = open(os.path.join(REPO_ROOT, rel), encoding="utf-8").read()
        if "<title>" not in html:
            problems.append((rel, "no <title>"))
        if 'rel="canonical"' not in html:
            problems.append((rel, "no canonical link"))
        if 'name="description"' not in html:
            problems.append((rel, "no meta description"))
        # The site's central claim. If this ever comes back, it is a
        # regression, not a feature - see the 2026-12-10 removal.
        if "googlesyndication" in html or "adsbygoogle" in html:
            problems.append((rel, "AD SCRIPT PRESENT - contradicts the privacy claim"))
    return problems


def sitemap_vs_disk():
    """A sitemap entry with no page is a 404 waiting to be crawled; a page
    with no sitemap entry is one Google will probably never find."""
    listed = set()
    for sm in SITEMAPS:
        try:
            _, xml = fetch(sm)
        except Exception:
            continue
        listed |= {u for u in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)}

    on_disk = set()
    for rel in local_pages():
        if rel == "index.html":
            on_disk.add(SITE)
        elif rel.endswith("/index.html"):
            on_disk.add(urllib.parse.urljoin(SITE, rel[: -len("index.html")]))
        else:
            on_disk.add(urllib.parse.urljoin(SITE, rel))

    return sorted(listed - on_disk), sorted(on_disk - listed)


# --------------------------------------------------------------- live checks


def check_live():
    urls = set()
    for sm in SITEMAPS:
        try:
            _, xml = fetch(sm)
            urls |= set(re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml))
        except Exception:
            pass
    urls |= {SITE + "robots.txt", SITE + "ads.txt"}
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(lambda u: (u,) + head(u), sorted(urls)))
    return results


def check_outbound():
    """External links we control the target of. A dead link to our own repo or
    blog is our problem; a dead link to a third party is worth knowing too."""
    targets = set()
    for rel in local_pages():
        html = open(os.path.join(REPO_ROOT, rel), encoding="utf-8").read()
        # preconnect/dns-prefetch point at a bare origin as a performance hint,
        # never at a document. fonts.googleapis.com answers 404 at "/" and is
        # working perfectly - checking them as links reports two permanent
        # false positives that train you to ignore this section.
        hints = set(re.findall(r'<link[^>]+rel="(?:preconnect|dns-prefetch)"[^>]+href="([^"]+)"', html))
        hints |= set(re.findall(r'<link[^>]+href="([^"]+)"[^>]+rel="(?:preconnect|dns-prefetch)"', html))
        for ref in re.findall(r'href="(https?://[^"]+)"', html):
            if ref in hints:
                continue
            host = urllib.parse.urlparse(ref).netloc
            if host and "abhinai20.github.io" not in host:
                targets.add(ref.split("#")[0])
    with ThreadPoolExecutor(6) as ex:
        return sorted(ex.map(lambda u: (u,) + head(u), sorted(targets)))


# ----------------------------------------------------------------- reach


def reach(token):
    out = {"traffic": {}, "downloads": [], "errors": []}
    for repo in REPOS:
        entry = {}
        for kind in ("views", "clones"):
            try:
                _, body = fetch(
                    f"https://api.github.com/repos/Abhinai20/{repo}/traffic/{kind}", token=token
                )
                d = json.loads(body)
                entry[kind] = (d.get("count", 0), d.get("uniques", 0))
            except Exception as e:
                entry[kind] = None
                out["errors"].append(f"{repo} {kind}: {e}")
        try:
            _, body = fetch(
                f"https://api.github.com/repos/Abhinai20/{repo}/traffic/popular/referrers",
                token=token,
            )
            entry["referrers"] = [(r["referrer"], r["count"], r["uniques"]) for r in json.loads(body)]
        except Exception:
            entry["referrers"] = []
        out["traffic"][repo] = entry

    try:
        _, body = fetch(f"https://api.github.com/repos/Abhinai20/{RELEASE_REPO}/releases", token=token)
        for rel in json.loads(body):
            for a in rel.get("assets", []):
                out["downloads"].append((rel["tag_name"], a["name"], a["download_count"]))
    except Exception as e:
        out["errors"].append(f"releases: {e}")
    return out


# ----------------------------------------------------------------- render


def render(live, local_links, reqs, sm_extra, sm_missing, outbound, r):
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    bad_live = [x for x in live if x[1] != 200]
    bad_out = [x for x in outbound if x[1] not in (200, 0)]
    unreachable = [x for x in outbound if x[1] == 0]

    blockers = len(bad_live) + len(local_links) + len(reqs) + len(sm_extra)

    L = [
        "# Site health and reach",
        "",
        f"Generated {now:%Y-%m-%d %H:%M} IST by `scripts/health_report.py`.",
        "",
        f"**{blockers} problem(s) needing a fix.**" if blockers else "**No problems found.**",
        "",
        "## Problems",
        "",
    ]

    if not blockers:
        L += ["_Nothing broken: every sitemap URL returns 200, every relative link resolves,",
              "every page carries a title, canonical and description, and the sitemaps match disk._", ""]

    if bad_live:
        L += ["### Live URLs not returning 200", "", "| URL | Status |", "|---|---:|"]
        L += [f"| {u} | {'unreachable' if s == 0 else s} |" for u, s, _ in bad_live] + [""]

    if local_links:
        L += ["### Relative links pointing at files that do not exist", "",
              "| Page | Broken reference |", "|---|---|"]
        L += [f"| {p} | `{r_}` |" for p, r_ in local_links] + [""]

    if reqs:
        L += ["### Pages missing required elements", "", "| Page | Missing |", "|---|---|"]
        L += [f"| {p} | {w} |" for p, w in reqs] + [""]

    if sm_extra:
        L += ["### In the sitemap but not on disk (will 404 when crawled)", ""]
        L += [f"- {u}" for u in sm_extra] + [""]

    if sm_missing:
        L += ["### On disk but not in any sitemap (Google will likely never find these)", ""]
        L += [f"- {u}" for u in sm_missing] + [""]

    L += ["## Outbound links", ""]
    if bad_out:
        L += ["| Link | Status |", "|---|---:|"] + [f"| {u} | {s} |" for u, s, _ in bad_out] + [""]
    else:
        L += [f"All {len(outbound)} outbound links resolve.", ""]
    if unreachable:
        L += ["_Could not be reached from the runner (may be fine; often rate limiting):_", ""]
        L += [f"- {u}" for u, _, _ in unreachable] + [""]

    L += [
        "## Reach",
        "",
        "There are no visitor logs here, and that is deliberate. GitHub Pages",
        "exposes no server access logs, and per-visitor data on a static site",
        "requires embedding a third-party tracking script. The AdSense script was",
        "removed on 2026-12-10 for contradicting this site's \"nothing you paste is",
        "uploaded\" claim; an analytics beacon would reintroduce that contradiction.",
        "",
        "So reach is only what can be measured without a script on the page.",
        "",
        "### GitHub repo traffic (trailing 14 days)",
        "",
        "| Repo | Page views | Unique visitors | Clones | Unique cloners |",
        "|---|---:|---:|---:|---:|",
    ]
    for repo, e in r["traffic"].items():
        v, c = e.get("views"), e.get("clones")
        L.append(
            f"| `{repo}` | {v[0] if v else '?'} | {v[1] if v else '?'} "
            f"| {c[0] if c else '?'} | {c[1] if c else '?'} |"
        )
    L += [
        "",
        "Clones without page views are almost always automated mirrors and scrapers,",
        "not people. Page views are the human number.",
        "",
    ]

    refs = [(repo, t) for repo, e in r["traffic"].items() for t in e.get("referrers", [])]
    if refs:
        L += ["### Referrers", "", "| Repo | Source | Views | Uniques |", "|---|---|---:|---:|"]
        L += [f"| `{repo}` | {s} | {c} | {u} |" for repo, (s, c, u) in refs] + [""]

    if r["downloads"]:
        L += ["### Extension downloads", "", "| Release | Asset | Downloads |", "|---|---|---:|"]
        L += [f"| {t} | {n} | {d} |" for t, n, d in r["downloads"]] + [""]

    L += [
        "### Search visibility",
        "",
        "Impressions, clicks, index coverage and sitemap fetch status live in",
        "`SEARCH_PERFORMANCE.md` in the `blogspot-automation` repo, which covers all",
        "three properties on one Search Console token and updates every Monday.",
        "",
    ]

    if r["errors"]:
        L += ["### Collection errors", ""] + [f"- {e}" for e in r["errors"]] + [""]

    return "\n".join(L)


def main():
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    print("Checking live URLs...")
    live = check_live()
    print("Checking relative links...")
    local_links = check_local_links()
    reqs = check_page_requirements()
    sm_extra, sm_missing = sitemap_vs_disk()
    print("Checking outbound links...")
    outbound = check_outbound()
    print("Collecting reach...")
    r = reach(token)

    report = render(live, local_links, reqs, sm_extra, sm_missing, outbound, r)
    # The report carries a generation timestamp, so writing it on every local
    # run leaves the repo permanently dirty - which makes a "repos are clean"
    # check fail forever and teaches everyone to ignore it. CI writes and
    # commits it; local runs just print.
    if "--no-write" not in sys.argv:
        with open(REPORT, "w", encoding="utf-8") as f:
            f.write(report)
    print("\n" + report)
    if "--no-write" in sys.argv:
        print("\n(--no-write: HEALTH.md left untouched)", file=sys.stderr)

    blockers = (
        len([x for x in live if x[1] != 200]) + len(local_links) + len(reqs) + len(sm_extra)
    )
    # Exit non-zero on real breakage so a scheduled run surfaces it, but never
    # on reach numbers being low - that is a finding, not a fault.
    if blockers and "--no-fail" not in sys.argv:
        print(f"\n{blockers} problem(s) found.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
