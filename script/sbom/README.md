# SBOM

An SBOM (software bill of materials) lists every component, library and dependency we ship. `generate_sbom.py` creates it with [Trivy](https://trivy.dev).

## What it covers

| Scan | Contents |
| --- | --- |
| `source-code` | Every dependency lock file in this repository, including development dependencies |
| `website` | The website image, built from `z1sandbox-website` because 01cloud builds it outside Helm |
| One per image | Every image the Helm chart deploys, ours and third-party: system packages, language packages and Go binaries |

Images are read from the rendered Helm chart, so new ones are picked up automatically. `values-local.yaml` is left out because it is for development only. If you add a new values file for a cluster, add it to `VALUES_FILES` in the script.

## Output

| File | Use |
| --- | --- |
| `inventory.csv` | Every component in one table: source, name, version, type, severity, license, location |
| `vulnerabilities.csv` | Every known vulnerability: severity, CVE, component, installed version, the version that fixes it, link |
| `*.cdx.json` | One standard CycloneDX SBOM per scan, for security tools and customers |
| `summary.md` | Totals by severity, critical items with a fix, and anything that could not be scanned |

### Severity

`severity` is the most serious known vulnerability in that exact version: `CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `UNKNOWN` (known, but not rated yet) or `NONE`. The columns after it count the vulnerabilities at each level.

- Both CSV files are sorted with the most serious first.
- `NONE` means no known vulnerability on the day of the scan. New ones are published daily, so re-run the scan for a current answer.
- Severity doesn't say whether our code uses the affected part. Start with `CRITICAL` rows that have a `fixed_in` version.
- Findings don't fail the pipeline or block a release.

## Where to find it

- **Each release:** `inventory-vX.Y.Z.csv` and `sbom-vX.Y.Z.zip` are attached to the GitHub release.
- **Each website change on `main`, or a manual run:** open the **SBOM** workflow in GitHub Actions and download the `sbom` artifact (kept for 90 days).

If an image can't be scanned, the SBOM job fails and names it, but the other results are still saved and the deploy isn't blocked.

## Run it locally

Needs Trivy, Helm, Git and Docker. A full run downloads several GB.

```bash
python3 script/sbom/generate_sbom.py                      # everything
python3 script/sbom/generate_sbom.py --only source-code   # one scan
python3 script/sbom/generate_sbom.py --list               # show what would be scanned
```

The results are written to `sbom-output/`, which Git ignores.

## Known gaps

- Programs downloaded as plain binaries in a Dockerfile, such as `tokei` and `shellcheck`, usually carry no package information, so Trivy can't list them. Go programs are listed.
- Images with a single program and no package information, such as `pause`, appear in `summary.md` instead of the inventory.
- Some packages don't declare a license, so that column can be empty.
