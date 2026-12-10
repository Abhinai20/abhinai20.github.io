"""
Resubmit the DevOps Toolbox sitemap to Google Search Console, then CHECK WHAT
GOOGLE DID WITH IT.

WHY THIS WAS REWRITTEN (2026-12-10)
-----------------------------------
Search Console showed "Sitemap could not be read", last read 2026-10-26,
0 discovered pages - while this workflow had been green on every push for
months. Three bugs let that contradiction stand:

1. RACE WITH THE DEPLOY. The workflow fires on push and submitted to Google
   immediately. GitHub Pages builds in a separate job that takes tens of
   seconds, so Google was being told "fetch this now" while the old content,
   or no content, was still being served. A fetch that lands mid-deploy can
   read as unreadable.

2. IT NEVER VERIFIED ANYTHING. The script PUT the sitemap and exited. The
   exception handler also exited 0. So a green run only ever meant "the PUT
   returned 2xx" - never that the sitemap was fetched, parsed, or accepted.
   That is why six weeks of green runs sat on top of a sitemap Google could
   not read.

3. IT NEVER READ THE RESULT BACK. The sitemaps endpoint reports errors,
   warnings, lastDownloaded and the URL count. Nothing looked at them, so
   Google's own complaint was sitting in an API this repo already had
   credentials for.

Now: wait for the live file to match the repo, validate it, submit it, then
poll the status back and FAIL LOUDLY if Google reports it could not be read.

Requires GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / GOOGLE_REFRESH_TOKEN.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

SITE_URL = "https://abhinai20.github.io/devops-toolbox/"
SITEMAP_URL = SITE_URL + "sitemap.xml"
LOCAL_SITEMAP = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devops-toolbox", "sitemap.xml"
)

# GitHub Pages usually deploys within a minute, but the build job is separate
# and unordered relative to this one.
DEPLOY_WAIT_SECONDS = 300
POLL_EVERY = 15
# Google records the fetch asynchronously; the status does not update the
# instant the PUT returns.
STATUS_WAIT_SECONDS = 120


def get_access_token():
    data = urllib.parse.urlencode(
        {
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "refresh_token": os.environ["GOOGLE_REFRESH_TOKEN"],
            "grant_type": "refresh_token",
        }
    ).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)["access_token"]


def fetch_live(url):
    req = urllib.request.Request(url, headers={"User-Agent": "resubmit-sitemap"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, resp.headers.get("Content-Type", ""), resp.read()


def parse_locs(raw):
    """Parse and return the <loc> values, or raise. Google rejects the whole
    file on a parse error, so this must be strict rather than forgiving."""
    root = ET.fromstring(raw)
    return [e.text.strip() for e in root.iter() if e.tag.endswith("loc") and e.text]


def wait_for_deploy():
    """Block until the live sitemap matches the one in this commit.

    Submitting before the deploy lands is bug 1 above. Comparing URL sets
    rather than bytes, since lastmod formatting is not what matters.
    """
    want = set(parse_locs(open(LOCAL_SITEMAP, "rb").read()))
    print(f"Repo sitemap declares {len(want)} URLs. Waiting for Pages to serve the same set...")

    deadline = time.time() + DEPLOY_WAIT_SECONDS
    last = ""
    while time.time() < deadline:
        try:
            status, ctype, raw = fetch_live(SITEMAP_URL)
            if status == 200:
                got = set(parse_locs(raw))
                if got == want:
                    print(f"  live sitemap matches ({len(got)} URLs, {ctype}).")
                    return raw
                last = f"live has {len(got)} URLs, repo has {len(want)}"
            else:
                last = f"HTTP {status}"
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
        except ET.ParseError as e:
            last = f"live sitemap does not parse: {e}"
        except Exception as e:
            last = str(e)
        print(f"  not ready ({last}); retrying in {POLL_EVERY}s")
        time.sleep(POLL_EVERY)

    raise RuntimeError(
        f"Live sitemap never matched the repo within {DEPLOY_WAIT_SECONDS}s ({last}). "
        "Not submitting - telling Google to fetch something that is not being served "
        "is what got this sitemap marked unreadable in the first place."
    )


def validate(raw):
    """Catch what Google would reject, before Google sees it."""
    problems = []
    if raw[:3] == b"\xef\xbb\xbf":
        problems.append("file starts with a UTF-8 BOM")
    if raw[:1] in (b" ", b"\n", b"\r", b"\t"):
        problems.append("file starts with whitespace before the XML declaration")
    try:
        locs = parse_locs(raw)
    except ET.ParseError as e:
        problems.append(f"XML does not parse: {e}")
        return problems
    if not locs:
        problems.append("sitemap contains no <loc> entries")
    # Every URL must sit inside the property, or Google ignores it.
    outside = [u for u in locs if not u.startswith(SITE_URL)]
    if outside:
        problems.append(f"{len(outside)} URL(s) outside {SITE_URL}, e.g. {outside[0]}")
    if len(locs) > 50000:
        problems.append(f"{len(locs)} URLs exceeds the 50,000 limit")
    if len(raw) > 50 * 1024 * 1024:
        problems.append("uncompressed size exceeds 50MB")
    return problems


def submit(token):
    site = urllib.parse.quote(SITE_URL, safe="")
    feed = urllib.parse.quote(SITEMAP_URL, safe="")
    url = f"https://www.googleapis.com/webmasters/v3/sites/{site}/sitemaps/{feed}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}, method="PUT")
    with urllib.request.urlopen(req, timeout=30):
        pass


def status(token):
    site = urllib.parse.quote(SITE_URL, safe="")
    feed = urllib.parse.quote(SITEMAP_URL, safe="")
    url = f"https://www.googleapis.com/webmasters/v3/sites/{site}/sitemaps/{feed}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def main():
    raw = wait_for_deploy()

    problems = validate(raw)
    if problems:
        print("\nSitemap is not valid - refusing to submit:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        sys.exit(1)
    print("Sitemap validates.")

    token = get_access_token()
    submit(token)
    print(f"Submitted {SITEMAP_URL}")

    # Read Google's own verdict back rather than assuming the PUT meant success.
    print(f"Waiting {STATUS_WAIT_SECONDS}s for Google to record the fetch...")
    time.sleep(STATUS_WAIT_SECONDS)
    try:
        s = status(token)
    except Exception as e:
        print(f"Could not read sitemap status back: {e}", file=sys.stderr)
        return

    errors = int(s.get("errors", 0))
    warnings = int(s.get("warnings", 0))
    downloaded = s.get("lastDownloaded", "never")
    submitted_count = sum(int(c.get("submitted", 0)) for c in s.get("contents", []))

    print("\nGoogle reports:")
    print(f"  last downloaded : {downloaded}")
    print(f"  URLs discovered : {submitted_count}")
    print(f"  errors          : {errors}")
    print(f"  warnings        : {warnings}")
    print(f"  pending         : {s.get('isPending', '?')}")

    if errors:
        print(
            f"\n::error::Google reports {errors} error(s) on {SITEMAP_URL}. "
            "Open Search Console -> Sitemaps for the detail.",
            file=sys.stderr,
        )
        sys.exit(1)

    if downloaded == "never":
        # Not necessarily a failure - Google queues the fetch - but it must be
        # visible, because six weeks of silence on exactly this is what hid the
        # original problem.
        print(
            "\n::warning::Google has still never downloaded this sitemap. "
            "If this persists for more than a few days, remove and re-add it "
            "in Search Console -> Sitemaps.",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
