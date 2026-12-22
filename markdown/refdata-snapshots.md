# Release reference-data snapshots

New releases store each original archive in S3 as
`sha256/<lowercase SHA-256>.tar`. The suffix is a label. Compression and bytes
are preserved. The schema 2 lock records the HTTPS distribution URL, release,
repository, upstream URLs, sizes, hashes and dataset settings. Identical bytes
share an object across releases. Each notebook downloads one file per requested
archive and checks its size and SHA-256 before extraction. Downloading a source
ZIP fetches no reference data.

The existing 2026.1.2 lock stays in place until the next release. Schema 1 locks
continue to use the original GitHub assets, including split archives. Keep those
assets available. Releases snapshot the five installable datasets, including
all nine Synphot archives. CRDS and other remote products remain external.

The YAML's `version` is a declared package/version label, copied into the lock;
it is not inferred from the downloaded data or a compatibility assertion. In
local validation on 2026-11-19, the existing STPSF URL served data whose
`version.txt` reads `2.3.0`, while the YAML label was `2.1.0`. The STIPS archive's
`VERSION.txt` reads `1.0.10`, distinct from the YAML's software label `2.3.0`.
The snapshot preserves the exact bytes returned by those existing URLs without
changing notebook software requirements.

Both real snapshots passed checksum verification and fresh installation through
a local HTTP asset server, including `setup_env` and repeated-install skipping:

| Dataset | Archive bytes | Extracted files | SHA-256 |
| --- | ---: | ---: | --- |
| STPSF | 183,641,655 | 539 | `c1bcaacea472b424795ae8b202ade2a330328ee01bc2de1f8d0030a4b14e7431` |
| STIPS | 153,097,868 | 93 | `15a430e67c7526abb4bd0f56379631ef7cb10a93f72b5d5dbd7919b441422d6a` |

## Notebook usage

```python
import notebook_data_dependencies as ndd

result = ndd.install_files(packages=["pandeia_data", "pandeia_psf"])
ndd.setup_env(result)
```

Choose `stpsf`, `stips` or `synphot` the same way. Omitting `packages` requests
all datasets. Existing installations are still skipped. For a clean verification
use a fresh installation directory and unset the dataset environment variables.
No AWS credentials or AWS libraries are required for readers.

An explicit `dependencies` path or URL takes priority over
`ROMAN_REFDATA_MANIFEST`, then the checkout and current directory are searched
for a lock before YAML. For upstream development set
`ROMAN_REFDATA_MANIFEST` to the absolute path of `refdata_dependencies.yaml`.
A failed locked download stops installation without falling back to upstream.

## Roman CRDS context

Before downloading archives, Cut release resolves `roman-edit` using the
configured Roman CRDS server. A temporary manifest passes the numbered
`roman_NNNN.pmap` into `other_variables.CRDS_CONTEXT` in the tagged lock.
An existing numbered Roman context is preserved. In both cases CI checks that
the server lists the exact mapping before writing the temporary manifest.
A missing mapping, lookup failure, unsupported alias or invalid result stops
the release. The development YAML stays unchanged.

This applies to releases built after 2026.1.3. CRDS mappings and calibration
files still come from CRDS or a local cache. To use the release default, unset
any existing `CRDS_CONTEXT` before calling `ndd.setup_env(result)`.

## Configure the fork

Set these repository Actions variables before cutting a release.

| Variable | Development value |
| --- | --- |
| REFDATA_BUCKET | `roman-notebooks-refdata-dev` |
| REFDATA_BASE_URL | `https://d2onvqzs2e8r5y.cloudfront.net` |
| REFDATA_AWS_ROLE_ARN | ARN of the dedicated upload role |
| REFDATA_RUNNER | Optional Linux runner label with 30 GiB free |

Keep S3 public access blocked and versioning on. The distribution must read
objects from the bucket root via origin access control and allow anonymous HTTPS
GET and HEAD requests. Only publish material suitable for public distribution.

Follow [GitHub's AWS OIDC setup](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws).
Use the GitHub OIDC provider with `sts:AssumeRoleWithWebIdentity` and restrict
the trust policy with both of these StringEquals conditions.

```json
{
  "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
  "token.actions.githubusercontent.com:sub": "repo:mgough-970/roman_notebooks:ref:refs/heads/main"
}
```

Grant the role `s3:ListBucket` on `arn:aws:s3:::roman-notebooks-refdata-dev`
with StringLike `s3:prefix` equal to `sha256/*`, plus `s3:PutObject` and
`s3:AbortMultipartUpload` on `arn:aws:s3:::roman-notebooks-refdata-dev/sha256/*`.
Keep the role dedicated to this repository. No delete permissions or static
AWS keys are needed. Protect main because workflows there can assume this role.

## Test without cutting a release

```sh
python -m pip install requests pyyaml
python -m unittest discover -s tests -v
python -m shared.refdata_snapshot prepare --repository mgough-970/roman_notebooks --release local
python -m shared.refdata_snapshot verify --lock refdata-assets/refdata-lock.json
```

The last two commands download and check just Pandeia. Start with an empty
output directory. Local locks default to an intentionally unreachable host
unless you supply `--base-url`. No upload occurs during prepare or verify.

**Test reference-data snapshot (no release)** defaults to offline tests.
The optional real-data inputs only download and validate their respective
archives locally. After merge, select main and enable only `aws_smoke` for an
OIDC test. It uploads one small synthetic tar, verifies it through CloudFront
and leaves it for reuse. The AWS job skips other branches. It never uploads
the optional real downloads, pushes tags or creates releases.

## Release ordering

**Cut release** runs on main. It calculates SemVer and CalVer as before, tests
the code and checks for 30 GiB free. AWS authentication in us-east-1 runs
after the upstream downloads so those transfers consume no role session time.
Downloads report byte counts and average speed about every 30 seconds while
receiving data. Each file gets up to three attempts on transient failures,
with a 120-second read timeout. A partial file can resume when the server
confirms the same strong ETag and byte range. A full response starts over.
It prepares the archives, checks the local files and tar structure, skips
existing object keys and uses [Boto3 managed transfers](https://boto3.amazonaws.com/v1/documentation/api/latest/guide/s3.html)
for new uploads. Each unique object, including reused ones, is downloaded
through CloudFront and verified before committing the lock. Allow for a full
snapshot of CloudFront traffic on each release and check the transfer budget.

Both tags point to the version commit containing the lock. The draft GitHub
release attaches only the lock and compares it with the committed copy before
publication. PyPI publication remains disabled. An AWS failure can leave
reusable objects. A later GitHub failure can leave a commit, tags or a draft.
Inspect those before retrying. Never overwrite or expire referenced keys.
Versioning helps recovery, but readers use the current object at each key.
