#!/usr/bin/env python3
"""Points downloads.jlr.nz at a published JLR release.

    python3 tools/update_site.py v0.15              change the files in docs/
    python3 tools/update_site.py v0.15 --check      check everything, change nothing

Run it after the release is published and its downloads have been tried. It changes the
three download pages and, for each platform that updates itself, the list JLR reads.
Nothing reaches players until docs/ is pushed to main. Pushing is what sends the update.

    --no-updates windows    only change that platform's download page (can be repeated)

If any check fails, no file is changed. To take an update back, revert the commit and push.
Needs only Python 3.
"""
import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

RELEASES = "https://github.com/chainzster/jlr-downloads/releases/download"
PACKAGE_ID = "nz.jlr.jlr-next"
KEEP_VERSIONS = 10  # how many versions stay in each list
DOCS = Path(__file__).resolve().parent.parent / "docs"

# folder: (name shown, Velopack's channel, guide, installer names to look for, best first)
PLATFORMS = {
    "windows": ("Windows", "win", "https://jlr.nz/windows.html",
                ["JLR-Next-{v}-Windows-Setup.exe", "JLR-Next-{v}-Windows.zip"]),
    "mac": ("Mac", "osx", "https://jlr.nz/mac.html",
            ["JLR-Next-{v}-Mac.dmg", "JLR-Next-{v}.dmg"]),
    "steam-deck": ("Steam Deck", "linux", "https://jlr.nz/steam-deck.html",
                   ["JLR-Next.AppImage", "JLR-Next-{v}-SteamDeck.zip"]),
}

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta http-equiv="refresh" content="{delay}; url={url}">
<title>{title}</title>
<style>
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #000139; color: #fff; font: 18px/1.5 system-ui, sans-serif; }}
main {{ max-width: 32rem; padding: 2rem; }}
h1 {{ font-size: 1.75rem; line-height: 1.2; }}
a {{ color: #ff8000; }}
</style>
</head>
<body>
<main>
<h1>{title}</h1>
{body}
</main>
</body>
</html>
"""


class Problem(Exception):
    pass


def version_key(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise Problem(f"{version!r} isn't a three-part version")
    return tuple(int(part) for part in version.split("."))


def tag_for(version):
    """0.15.0 is released as v0.15, and 0.14.1 as v0.14.1."""
    return "v" + (version[:-2] if version.endswith(".0") else version)


def fetch(url):
    with urllib.request.urlopen(url, timeout=60) as reply:
        return reply.read()


def size_of(url):
    """The size of a file anyone can download, or None if it isn't there."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as reply:
            return int(reply.headers.get("Content-Length") or 0)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def download_page(name, version, url, guide):
    body = (f"<p>Your download should start by itself. If it doesn't, "
            f'<a href="{html.escape(url)}">download JLR {version} for {name}</a>.</p>\n'
            f'<p><a href="{guide}">How to install it</a></p>')
    return PAGE.format(title=f"JLR for {name}", delay=1, url=html.escape(url), body=body)


def new_list(channel, version, base):
    """The list on the site now, with the new release's packages added."""
    file_name = f"releases.{channel}.json"
    try:
        released = json.loads(fetch(f"{base}/{tag_for(version)}/{file_name}").decode("utf-8-sig"))["Assets"]
    except urllib.error.HTTPError as error:
        raise Problem(f"{file_name} isn't in the release ({error.code}). If this platform doesn't "
                      "update itself yet, use --no-updates.")

    # A release's list can also name the version before it, which is in its own release.
    added = [dict(asset) for asset in released if asset["Version"] == version]
    if not any(asset["Type"] == "Full" for asset in added):
        raise Problem(f"{file_name} has no full package for {version}")
    for asset in added:
        if asset["PackageId"] != PACKAGE_ID:
            raise Problem(f"{file_name} is for {asset['PackageId']!r}, not {PACKAGE_ID!r}")
        if not asset.get("SHA256"):
            raise Problem(f"{asset['FileName']} has no SHA256 checksum")
        asset["FileName"] = f"{base}/{tag_for(version)}/{urllib.parse.quote(asset['FileName'])}"

    current = json.loads((DOCS / "next" / file_name).read_text())["Assets"]
    for asset in current:
        if version_key(asset["Version"]) > version_key(version):
            raise Problem(f"{file_name} already has {asset['Version']}, which is newer than {version}")
    old = [asset for asset in current if asset["Version"] == version]
    if old and {a["SHA256"] for a in old} != {a["SHA256"] for a in added}:
        raise Problem(f"{version} was already sent out with different files. Release a higher version.")

    assets = added + [asset for asset in current if asset["Version"] != version]
    versions = sorted({a["Version"] for a in assets}, key=version_key, reverse=True)[:KEEP_VERSIONS]
    assets = [a for a in assets if a["Version"] in versions]
    assets.sort(key=lambda a: (version_key(a["Version"]), a["Type"]), reverse=True)

    for asset in assets:
        size = size_of(asset["FileName"])
        if size is None:
            raise Problem(f"{asset['FileName']} can't be downloaded. If that version was taken "
                          f"down, remove it from docs/next/{file_name}.")
        if size != asset["Size"]:
            raise Problem(f"{asset['FileName']} is {size} bytes, but the list says {asset['Size']}")
    return json.dumps({"Assets": assets}, indent=2) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tag", help="the release's tag, such as v0.15")
    parser.add_argument("--check", action="store_true", help="change nothing")
    parser.add_argument("--no-updates", action="append", default=[], choices=list(PLATFORMS), metavar="PLATFORM")
    parser.add_argument("--base", default=RELEASES, help=argparse.SUPPRESS)  # for tests
    options = parser.parse_args()

    match = re.fullmatch(r"v(\d+\.\d+)(\.\d+)?", options.tag)
    if not match:
        sys.exit("The tag has to look like v0.15 or v0.15.1")
    shown = options.tag[1:]
    version = match[1] + (match[2] or ".0")
    if tag_for(version) != options.tag:
        sys.exit(f"Use {tag_for(version)}, not {options.tag}")

    changes, problems = {}, []
    for folder, (name, channel, guide, installers) in PLATFORMS.items():
        try:
            urls = [f"{options.base}/{options.tag}/{file.format(v=shown)}" for file in installers]
            url = next((u for u in urls if size_of(u)), None)
            if url is None:
                raise Problem("no installer in the release. Looked for " +
                              " and ".join(u.rsplit("/", 1)[1] for u in urls))
            changes[DOCS / "next" / folder / "index.html"] = download_page(name, shown, url, guide)
            print(f"{name}: download page -> {url.rsplit('/', 1)[1]}")
            if folder in options.no_updates:
                print(f"{name}: update list left as it is")
            else:
                changes[DOCS / "next" / f"releases.{channel}.json"] = new_list(channel, version, options.base)
                print(f"{name}: update list -> {version}")
        except (Problem, KeyError, ValueError, OSError) as error:
            problems.append(f"{name}: {error}")

    if problems:
        sys.exit("\nNothing was changed:\n  " + "\n  ".join(problems))
    if options.check:
        print("\nAll good. Nothing was changed, because of --check.")
        return
    for path, text in changes.items():
        path.write_text(text)
    print("\nChanged docs/. Look over `git diff`, then commit and push to main to send the update.")


if __name__ == "__main__":
    main()
