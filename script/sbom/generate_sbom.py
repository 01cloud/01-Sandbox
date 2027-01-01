#!/usr/bin/env python3
"""
Create an SBOM for everything 01-Sandbox ships, plus one combined inventory that
shows which components have known vulnerabilities.

Covers:
  - source code: every dependency lock file in this repository
  - images: every image the Helm chart deploys, ours and third-party
  - the website image, which 01cloud builds outside the Helm chart

Output (default folder: sbom-output):
  *.cdx.json      one CycloneDX SBOM per source tree or image
  inventory.csv   every component in one table, with its highest severity
  vulnerabilities.csv  every known vulnerability and the version that fixes it
  summary.md      counts, and anything that could not be scanned

Needs: trivy, helm, git, and docker (for the website image only).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "codeInspector"
# Each cluster role has its own values file. values-local.yaml is development only.
VALUES_FILES = [
    "values.yaml",
    "values-secondary.yaml",
    "values-spoke.yaml",
    "values-cortex.yaml",
]
WEBSITE_IMAGE = "z1-sandboxweb:sbom"

# Most serious first. UNKNOWN: a known vulnerability that nobody has rated yet.
SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"]

# [registry[:port]/]name:tag[@digest]
_REF = (
    r"(?:[a-z0-9.-]+:\d+/)?[a-z0-9][A-Za-z0-9._/-]*"
    r":[A-Za-z0-9_][A-Za-z0-9._-]*(?:@sha256:[0-9a-f]{64})?"
)
IMAGE_PATTERNS = [
    # image: x:1, imageName: x:1, execd_image = "x:1", "image": "x:1"
    re.compile(
        rf"""^[\s-]*["']?\w*image\w*["']?\s*[:=]\s*["']?({_REF})["']?[\s,]*$""",
        re.IGNORECASE | re.MULTILINE,
    ),
    # Our scanner images are also listed inside JSON and environment variables
    re.compile(rf"(?<![A-Za-z0-9._/-])(01community/{_REF})"),
]


def run(command: list[str]) -> str:
    """Run a command and return its output, or raise with its last error lines."""
    result = subprocess.run(command, capture_output=True, text=True, cwd=ROOT)
    if result.returncode != 0:
        error = "\n".join(result.stderr.strip().splitlines()[-3:])
        raise RuntimeError(f"{command[0]} failed: {error}")
    return result.stdout


def find_images(rendered: str) -> set[str]:
    """Return every container image named in rendered Helm output."""
    found = {ref for pattern in IMAGE_PATTERNS for ref in pattern.findall(rendered)}
    # The same image can be written with or without Docker Hub's default prefix
    return {re.sub(r"^docker\.io/(library/)?", "", ref) for ref in found}


def deployed_images() -> list[str]:
    images: set[str] = set()
    for name in VALUES_FILES:
        command = ["helm", "template", "sbom", str(CHART), "-f", str(CHART / name)]
        images |= find_images(run(command))
    if not images:
        raise RuntimeError("No images found in the Helm chart")
    return sorted(images)


def scan(kind: str, target: str, output: Path) -> None:
    """Write a CycloneDX SBOM for a folder ("fs") or an image ("image")."""
    command = ["trivy", kind, "--quiet", "--format", "cyclonedx"]
    # The in-memory cache lets several scans run at once
    command += ["--cache-backend", "memory", "--skip-java-db-update"]
    command += ["--timeout", "30m", "--output", str(output)]
    if kind == "fs":
        command += ["--include-dev-deps"]
        for folder in (
            "node_modules",
            "dist",
            "coverage",
            "venv",
            ".venv",
            "sbom-output",
        ):
            command += ["--skip-dirs", f"**/{folder}"]
    run([*command, target])


def find_vulnerabilities(sbom: Path) -> tuple[list[dict], bool]:
    """Check an SBOM against Trivy's database. Also says if the OS is out of support."""
    command = ["trivy", "sbom", "--quiet", "--format", "json"]
    command += ["--cache-backend", "memory", "--skip-db-update"]
    command += ["--skip-java-db-update", "--timeout", "30m", str(sbom)]
    report = json.loads(run(command))
    found = [
        vulnerability
        for result in report.get("Results") or []
        for vulnerability in result.get("Vulnerabilities") or []
    ]
    os_info = (report.get("Metadata") or {}).get("OS") or {}
    return found, bool(os_info.get("EOSL"))


def read_components(
    path: Path, source: str, vulnerabilities: list[dict]
) -> tuple[list[dict], list[dict]]:
    """Turn one SBOM into inventory rows and vulnerability rows."""
    bom = json.loads(path.read_text())
    components = bom.get("components", [])

    # Lock files and binaries are "application" components. Follow their dependencies,
    # direct and indirect, to record which of them each package came from.
    children = {d["ref"]: d.get("dependsOn", []) for d in bom.get("dependencies", [])}
    locations: dict[str, set[str]] = {}
    for application in components:
        if application.get("type") != "application":
            continue
        pending = list(children.get(application["bom-ref"], []))
        seen: set[str] = set()
        while pending:
            ref = pending.pop()
            if ref not in seen:
                seen.add(ref)
                locations.setdefault(ref, set()).add(application["name"])
                pending += children.get(ref, [])

    found: dict[str, list[dict]] = {}
    for v in vulnerabilities:
        found.setdefault(v["PkgIdentifier"]["BOMRef"], []).append(v)
    unmatched = found.keys() - {c["bom-ref"] for c in components}
    if unmatched:
        raise RuntimeError(f"vulnerabilities without a component: {unmatched}")

    rows = []
    details = []
    for c in components:
        purl = c.get("purl", "")
        is_os = c.get("type") == "operating-system"
        if not purl and not is_os:
            continue
        licenses = {
            item.get("expression")
            or item.get("license", {}).get("id")
            or item.get("license", {}).get("name", "")
            for item in c.get("licenses", [])
        }
        file_path = next(
            (
                p["value"]
                for p in c.get("properties", [])
                if p["name"] == "aquasecurity:trivy:FilePath"
            ),
            "",
        )
        group = f"{c['group']}/" if c.get("group") else ""
        counts = Counter(v["Severity"] for v in found.get(c["bom-ref"], []))
        row = {
            "source": source,
            "component": group + c["name"],
            "version": c.get("version", ""),
            "type": "os" if is_os else purl.split("/")[0].removeprefix("pkg:"),
            "severity": next((x for x in SEVERITIES if counts[x]), "NONE"),
            **{x.lower(): counts[x] for x in SEVERITIES},
            "license": " | ".join(sorted(filter(None, licenses))),
            "location": file_path
            or " | ".join(sorted(locations.get(c["bom-ref"], ()))),
            "purl": unquote(purl),
        }
        rows.append(row)
        for v in found.get(c["bom-ref"], []):
            details.append(
                {
                    "severity": v["Severity"],
                    "id": v["VulnerabilityID"],
                    "component": row["component"],
                    "installed": row["version"],
                    "fixed_in": v.get("FixedVersion", ""),
                    "source": source,
                    "location": row["location"],
                    "title": " ".join(v.get("Title", "").split()),
                    "link": v.get("PrimaryURL", ""),
                }
            )
    return rows, details


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> list[dict]:
    """Write rows without duplicates, most serious first, and return them."""
    unique = {tuple(row[f] for f in fields): row for row in rows}
    order = [*SEVERITIES, "NONE"]
    result = sorted(
        unique.values(),
        key=lambda r: (order.index(r["severity"]), [str(r[f]) for f in fields]),
    )
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(result)
    return result


def table(title: str, rows: list[dict], key: str) -> list[str]:
    """Count different components per severity, grouped by one column."""
    groups: dict[str, dict[tuple, str]] = {}
    for r in rows:
        item = (r["component"], r["version"], r["type"])
        # Rows are sorted, so the first one seen has the highest severity
        groups.setdefault(r[key], {}).setdefault(item, r["severity"])
    lines = [
        "",
        f"| {title} | Components | Critical | High | Medium | Low | Unrated |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, items in sorted(groups.items()):
        counts = Counter(items.values())
        numbers = [len(items), *(counts[x] for x in SEVERITIES)]
        lines.append(f"| `{name}` | {' | '.join(map(str, numbers))} |")
    return lines


def write_reports(
    out: Path,
    rows: list[dict],
    details: list[dict],
    failures: dict[str, str],
    empty: list[str],
    unsupported: list[str],
) -> None:
    fields = ["source", "component", "version", "type", "severity"]
    fields += [x.lower() for x in SEVERITIES]
    fields += ["license", "location", "purl"]
    rows = write_csv(out / "inventory.csv", fields, rows)

    fields = ["severity", "id", "component", "installed", "fixed_in"]
    fields += ["source", "location", "title", "link"]
    details = write_csv(out / "vulnerabilities.csv", fields, details)

    distinct = len({(r["component"], r["version"], r["type"]) for r in rows})
    urgent = {
        (d["id"], d["component"], d["installed"], d["fixed_in"])
        for d in details
        if d["severity"] == "CRITICAL" and d["fixed_in"]
    }
    lines = [
        "# SBOM summary",
        "",
        f"**{distinct}** different components. Each is counted once per row below, "
        "under its most serious known vulnerability.",
        *table("Scan", rows, "source"),
        *table("Type", rows, "type"),
    ]
    if urgent:
        lines += [
            "",
            "## Critical, with a fix available",
            "",
            "| Component | Installed | Fixed in | Vulnerability |",
            "| --- | --- | --- | --- |",
        ]
        lines += [
            f"| {name} | {installed} | {fixed} | {cve} |"
            for cve, name, installed, fixed in sorted(urgent, key=lambda x: x[1:])
        ]
    if unsupported:
        lines += [
            "",
            "## Operating system no longer supported",
            "",
            "New vulnerabilities may be missing from these results.",
            "",
        ]
        lines += [f"- `{name}`" for name in sorted(unsupported)]
    if empty:
        lines += ["", "## Scanned, but lists no packages", ""]
        lines += [f"- `{name}`" for name in sorted(empty)]
    if failures:
        lines += ["", "## Not scanned", ""]
        lines += [
            f"- `{name}`: {' '.join(error.split())}"
            for name, error in sorted(failures.items())
        ]
    (out / "summary.md").write_text("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--output", type=Path, default=ROOT / "sbom-output")
    parser.add_argument("--jobs", type=int, default=3, help="scans to run at once")
    parser.add_argument("--only", help="only scan names containing this text")
    parser.add_argument("--list", action="store_true", help="list scans and exit")
    args = parser.parse_args()

    targets = {"source-code": ("fs", ".")}
    targets["website"] = ("image", WEBSITE_IMAGE)
    targets |= {image: ("image", image) for image in deployed_images()}
    if args.only:
        targets = {k: v for k, v in targets.items() if args.only in k}
    if args.list or not targets:
        print("\n".join(targets) or "Nothing matches --only")
        return 0 if targets else 1

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.cdx.json"):
        old.unlink()

    run(["trivy", "image", "--quiet", "--download-db-only"])
    if any(kind == "image" for kind, _ in targets.values()):
        run(["trivy", "image", "--quiet", "--download-java-db-only"])

    rows: list[dict] = []
    details: list[dict] = []
    failures: dict[str, str] = {}
    empty: list[str] = []
    unsupported: list[str] = []

    def process(name: str) -> None:
        kind, target = targets[name]
        path = out / (re.sub(r"[^A-Za-z0-9._-]+", "_", name) + ".cdx.json")
        try:
            if name == "website":
                website = str(ROOT / "z1sandbox-website")
                run(["docker", "build", "--quiet", "--tag", target, website])
            scan(kind, target, path)
            vulnerabilities, end_of_support = find_vulnerabilities(path)
            found, problems = read_components(path, name, vulnerabilities)
            rows.extend(found)
            details.extend(problems)
            if not found:
                empty.append(name)
            if end_of_support:
                unsupported.append(name)
            print(f"ok      {name} ({len(found)})", flush=True)
        except Exception as error:  # keep going: report every failure at the end
            failures[name] = str(error)
            print(f"FAILED  {name}: {error}", flush=True)

    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(process, targets))

    write_reports(out, rows, details, failures, empty, unsupported)
    print(f"\nWrote {out}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
