"""Prepare, verify and publish reference-data snapshots."""

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
import time
from urllib.parse import quote

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError
import yaml


MAX_ASSET_SIZE = 2 * 1024**3 - 1
LOCAL_BASE = "https://snapshot.invalid"
CHUNK_SIZE = 1024**2


def checksum(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(CHUNK_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()


def check_file(path, record):
    if path.stat().st_size != record["size"] or checksum(path) != record["sha256"]:
        raise ValueError(f"Size or SHA-256 mismatch: {path}")


def download(url, destination):
    """Stream original bytes. Resume only with a matching strong ETag."""
    offset = 0
    etag = None
    total = None
    for attempt in range(1, 4):
        headers = {"Accept-Encoding": "identity"}
        if offset and etag:
            headers.update({"Range": f"bytes={offset}-", "If-Range": etag})
        try:
            with requests.get(url, stream=True, timeout=(10, 120), headers=headers) as response:
                response.raise_for_status()
                if response.status_code == 206:
                    expected = f"bytes {offset}-{total - 1}/{total}" if total else None
                    if ("Range" not in headers or response.headers.get("ETag") != etag
                            or response.headers.get("Content-Range") != expected):
                        raise ValueError("Unexpected partial archive response")
                elif response.status_code == 200:
                    offset = 0
                    total = int(response.headers.get("Content-Length", 0))
                    tag = response.headers.get("ETag", "")
                    etag = tag if total and tag.startswith('"') else None
                else:
                    raise ValueError(f"Unexpected download status {response.status_code}")
                start = last = time.monotonic()
                initial = offset
                with open(destination, "ab" if offset else "wb") as output:
                    for block in response.raw.stream(CHUNK_SIZE, decode_content=False):
                        output.write(block)
                        offset += len(block)
                        now = time.monotonic()
                        if now - last >= 30:
                            speed = (offset - initial) / (now - start) / CHUNK_SIZE
                            print(f"Received {offset:,} of {total or 'unknown'} bytes "
                                  f"({speed:.2f} MiB/s)", flush=True)
                            last = now
                if total and offset != total:
                    raise ProtocolError("Incomplete archive")
                return
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError,
                ProtocolError, ReadTimeoutError) as exc:
            if isinstance(exc, requests.HTTPError) and exc.response.status_code not in (
                    408, 429, 500, 502, 503, 504):
                raise
            if attempt == 3:
                raise
            action = "resuming" if offset and etag else "restarting"
            print(f"{type(exc).__name__} after {offset:,} bytes, {action} "
                  f"(attempt {attempt + 1}/3)", flush=True)
            time.sleep(2 ** attempt)


def asset_name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", ".."):
        raise ValueError(f"Invalid asset name: {name!r}")
    return name


def load_lock(path):
    with open(path, encoding="utf-8") as source:
        lock = json.load(source)
    if lock.get("schema_version") not in (1, 2) or not lock.get("install_files"):
        raise ValueError("Unsupported or empty reference-data lock")
    release_url(lock, "validation")
    if lock["schema_version"] == 2:
        validate_base(lock["base_url"])
    seen = set()
    for definition in lock["install_files"].values():
        if not definition.get("archives"):
            raise ValueError("Locked dataset has no archives")
        for archive in definition["archives"]:
            asset_name(archive["name"])
            if lock["schema_version"] == 2:
                if (archive["name"] in seen or "parts" in archive or archive["size"] <= 0
                        or not re.fullmatch(r"[a-f0-9]{64}", archive["sha256"])):
                    raise ValueError("Invalid archive record")
                seen.add(archive["name"])
                continue
            records = [archive] + archive["parts"]
            if not archive["parts"] or sum(p["size"] for p in archive["parts"]) != archive["size"]:
                raise ValueError("Invalid archive parts")
            for record in records:
                if record["size"] < 0 or not re.fullmatch(r"[a-f0-9]{64}", record["sha256"]):
                    raise ValueError("Invalid size or SHA-256")
            for part in archive["parts"]:
                name = asset_name(part["name"])
                if name in seen or part["size"] > MAX_ASSET_SIZE:
                    raise ValueError("Duplicate or oversized release asset")
                seen.add(name)
    return lock


def release_url(lock, name):
    repository = lock["repository"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Invalid GitHub repository")
    if not isinstance(lock["release"], str) or not re.fullmatch(r"\S+", lock["release"]):
        raise ValueError("Invalid release tag")
    return f"https://github.com/{repository}/releases/download/{quote(lock['release'], safe='')}/{asset_name(name)}"


def assemble(archive, destination, get_part):
    """Verify every part and the joined archive before returning it for extraction."""
    destination = Path(destination)
    try:
        with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
            with destination.open("wb") as output:
                for part in archive["parts"]:
                    path = Path(temporary) / asset_name(part["name"])
                    get_part(part, path)
                    check_file(path, part)
                    with path.open("rb") as source:
                        for block in iter(lambda: source.read(CHUNK_SIZE), b""):
                            output.write(block)
                    # A multi-GiB archive must not retain all temporary parts.
                    path.unlink()
        check_file(destination, archive)
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def validate_base(url):
    if not re.fullmatch(r"https://[a-z0-9.-]+", url):
        raise ValueError("Expected an HTTPS distribution URL without path or trailing slash")


def object_key(archive):
    return f"sha256/{archive['sha256']}.tar"


def fetch_archive(lock, archive, destination):
    if lock["schema_version"] == 1:
        # Older tagged locks still reference GitHub assets.
        assemble(archive, destination, lambda part, target: download(
            release_url(lock, part["name"]), target))
    else:
        download(f"{lock['base_url']}/{object_key(archive)}", destination)
        check_file(Path(destination), archive)


def prepare(manifest, output, repository, release, packages=None, base_url=LOCAL_BASE):
    validate_base(base_url)
    with open(manifest, encoding="utf-8") as source:
        lock = copy.deepcopy(yaml.safe_load(source))
    definitions = lock["install_files"]
    selected = list(definitions) if packages == ["all"] else (packages or ["pandeia_data", "pandeia_psf"])
    unknown = set(selected) - definitions.keys()
    if unknown:
        raise ValueError(f"Unknown packages: {sorted(unknown)}")
    lock["install_files"] = {name: definitions[name] for name in selected}
    lock.update(schema_version=2, base_url=base_url, repository=repository, release=release)
    release_url(lock, "validation")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Snapshot output directory must be empty (avoid stale assets)")
    for package, definition in lock["install_files"].items():
        asset_name(package)
        urls = definition.pop("data_url")
        if isinstance(urls, str):
            urls = [urls]
        definition["archives"] = []
        for index, url in enumerate(urls, 1):
            name = f"refdata-{package}-{index:03d}.tar"
            print(f"Snapshotting {package} archive {index}/{len(urls)}...", flush=True)
            original = output / name
            download(url, original)
            definition["archives"].append(dict(
                name=name, source_url=url, size=original.stat().st_size,
                sha256=checksum(original)))
    path = output / "refdata-lock.json"
    path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    load_lock(path)
    return path


def archives(lock):
    for definition in lock["install_files"].values():
        yield from definition["archives"]


def verify(lock_path, assets):
    lock = load_lock(lock_path)
    for archive in archives(lock):
        with tempfile.TemporaryDirectory() as temporary:
            if lock["schema_version"] == 1:
                destination = Path(temporary) / archive["name"]
                assemble(archive, destination, lambda part, target: shutil.copyfile(
                    Path(assets) / part["name"], target))
            else:
                destination = Path(assets) / archive["name"]
                check_file(destination, archive)
            # Reject error documents served with HTTP 200.
            with tarfile.open(destination) as tarball:
                for member in tarball:
                    pass
    return lock


def publish(lock_path, assets, bucket, s3):
    """Upload each unique archive once and verify the anonymous reader path."""
    lock = verify(lock_path, assets)
    if lock["schema_version"] != 2 or lock["base_url"] == LOCAL_BASE:
        raise ValueError("Publication requires a CloudFront snapshot URL")
    verified = set()
    for archive in archives(lock):
        key = object_key(archive)
        if key in verified:
            continue
        existing = s3.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=1)
        if not any(item["Key"] == key for item in existing.get("Contents", [])):
            print(f"Uploading {key}", flush=True)
            s3.upload_file(str(Path(assets) / archive["name"]), bucket, key)
        print(f"Verifying {key} via CloudFront", flush=True)
        with tempfile.TemporaryDirectory(dir=assets) as temporary:
            fetch_archive(lock, archive, Path(temporary) / archive["name"])
        verified.add(key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("prepare")
    snapshot.add_argument("--manifest", default="refdata_dependencies.yaml")
    snapshot.add_argument("--output", default="refdata-assets")
    snapshot.add_argument("--repository", required=True)
    snapshot.add_argument("--release", required=True)
    snapshot.add_argument("--packages", nargs="+", default=["pandeia_data", "pandeia_psf"])
    snapshot.add_argument("--base-url", default=LOCAL_BASE)
    upload = commands.add_parser("publish")
    upload.add_argument("--bucket", required=True)
    upload.add_argument("--assets", default="refdata-assets")
    validation = commands.add_parser("verify")
    validation.add_argument("--lock", default="refdata-lock.json")
    validation.add_argument("--assets", default="refdata-assets")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.manifest, args.output, args.repository, args.release, args.packages, args.base_url)
    elif args.command == "publish":
        import boto3  # Release runners only
        publish(Path(args.assets) / "refdata-lock.json", args.assets, args.bucket, boto3.client("s3"))
    else:
        verify(args.lock, args.assets)


if __name__ == "__main__":
    main()
